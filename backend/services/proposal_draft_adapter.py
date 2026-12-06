"""
Agent proposal -> backend draft adapter (Day 12).

The action planner (agents/actions/planner.py) emits ``graph.state.models.ActionProposal``
objects in its own shape:

    {"proposal_id": "<biz>:<invoice_id>:<as_of>", "action_type": "send_payment_reminder",
     "target": "<invoice_id>", "business_id": "<biz>", "status": "pending",
     "requires_approval": true, "rationale": "...",
     "payload": {"invoice_id", "customer_id", "due_date", "amount" (float), "days_overdue",
                 "currency", "message_preview"},
     "evidence": ["get_overdue_invoices", "<as_of>"]}

Sent as-is, every such draft is rejected (unknown action_type, server-controlled fields,
no recipient, evidence not structured), so none of its numbers are ever verified.

``adapt_agent_draft`` converts that shape into the documented draft contract
(docs/action-approval-contract.md) so the normal validation + verification pipeline checks it:

* action_type 'send_payment_reminder' -> 'invoice_reminder_email'
* ``to_email`` is filled from the customer's email ON FILE (server-side, never from the agent),
  so the recipient binding is preserved by construction
* subject/body are rendered server-side from DB values (invoice number, customer name)
* the planner's amount and days_overdue become structured evidence
  (``invoice_outstanding``, ``invoice_days_overdue`` with ``as_of``), which the verifier
  recomputes. A wrong number is rejected with EVIDENCE_MISMATCH
* ``proposal_id`` becomes the idempotency_key; agent-set ``status``/``requires_approval``/
  ``business_id`` are dropped (a ``business_id`` for another tenant is rejected)

Drafts already in the backend contract are returned unchanged.
"""

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple
import uuid

from sqlalchemy.orm import Session

from backend.models.customers import Customer
from backend.models.invoices import Invoice
from backend.models.constants import PROPOSAL_ACTION_INVOICE_REMINDER
from backend.services.proposal_validation import (
    ERR_ENTITY_NOT_FOUND,
    ERR_PAYLOAD_INVALID,
    ERR_PAYLOAD_RECIPIENT_MISMATCH,
    ValidationIssue,
)
from backend.services.query_filters import scoped

LEGACY_REMINDER_TYPES = frozenset({"send_payment_reminder"})
_AGENT_ONLY_FIELDS = ("proposal_id", "target", "status", "requires_approval", "business_id")


def _as_dict(raw: Any) -> Any:
    """Accept pydantic models (graph.state.models.ActionProposal) as well as dicts."""
    if hasattr(raw, "model_dump") and callable(raw.model_dump):
        try:
            return raw.model_dump(mode="json")
        except Exception:
            return raw
    return raw


def _money(value: Any) -> Optional[str]:
    if value is None or isinstance(value, bool):
        return None
    try:
        dec = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None
    if not dec.is_finite():
        return None
    return str(dec.quantize(Decimal("0.01")))


def _as_of_from(draft: Dict[str, Any]) -> Optional[str]:
    """The planner puts the reference date in evidence ['tool', 'YYYY-MM-DD'] and proposal_id."""
    candidates: List[Any] = []
    ev = draft.get("evidence")
    if isinstance(ev, list):
        candidates.extend(ev)
    elif isinstance(ev, str):
        candidates.append(ev)
    pid = draft.get("proposal_id")
    if isinstance(pid, str) and ":" in pid:
        candidates.append(pid.rsplit(":", 1)[-1])
    for c in candidates:
        try:
            return date.fromisoformat(str(c).strip()[:10]).isoformat()
        except ValueError:
            continue
    return None


def is_legacy_agent_draft(raw: Any) -> bool:
    raw = _as_dict(raw)
    return isinstance(raw, dict) and str(raw.get("action_type") or "").strip() in LEGACY_REMINDER_TYPES


def adapt_agent_draft(
    db: Session,
    *,
    business_id: uuid.UUID,
    raw_draft: Any,
) -> Tuple[Any, List[ValidationIssue]]:
    """
    Return ``(draft, issues)``. Non-legacy drafts pass through untouched (dicts or models
    converted to dicts). On issues, the draft must be rejected with them.
    """
    raw = _as_dict(raw_draft)
    if not is_legacy_agent_draft(raw):
        return raw, []

    agent_biz = raw.get("business_id")
    if agent_biz not in (None, "") and str(agent_biz).strip().lower() != str(business_id).lower():
        return None, [ValidationIssue(
            code=ERR_PAYLOAD_INVALID,
            field="business_id",
            message="Draft business_id does not match the authenticated business",
        )]

    payload = raw.get("payload") if isinstance(raw.get("payload"), dict) else {}
    inv_raw = payload.get("invoice_id") or raw.get("target")
    try:
        inv_id = uuid.UUID(str(inv_raw).strip())
    except (ValueError, TypeError, AttributeError):
        return None, [ValidationIssue(
            code=ERR_PAYLOAD_INVALID,
            field="payload.invoice_id",
            message="invoice_id must be the invoice UUID",
        )]

    inv = db.scalars(scoped(Invoice, business_id).where(Invoice.id == inv_id)).first()
    if inv is None:
        return None, [ValidationIssue(
            code=ERR_ENTITY_NOT_FOUND,
            field="payload.invoice_id",
            message="Invoice not found for this business",
        )]

    cust = (
        db.scalars(scoped(Customer, business_id).where(Customer.id == inv.customer_id)).first()
        if inv.customer_id else None
    )
    to_email = (cust.email or "").strip() if cust and cust.email else ""
    if not to_email:
        return None, [ValidationIssue(
            code=ERR_PAYLOAD_RECIPIENT_MISMATCH,
            field="payload.to_email",
            message="Customer has no email address on file; reminder cannot be addressed",
        )]

    as_of = _as_of_from(raw)
    currency = str(payload.get("currency") or inv.currency or "INR").upper()[:3]
    amount = _money(payload.get("amount"))
    days = payload.get("days_overdue")
    cust_name = (cust.name or "").strip() or "Customer"
    number = inv.invoice_number

    body_lines = [
        f"Dear {cust_name},",
        "",
        f"This is a friendly reminder that invoice {number} dated {inv.invoice_date.isoformat()} "
        f"was due on {inv.due_date.isoformat()}.",
    ]
    if amount is not None:
        body_lines.append(f"The outstanding balance is {currency} {amount}.")
    body_lines += ["", "Please arrange payment at your earliest convenience. "
                       "If you have already paid, please ignore this message.", "", "Thank you."]

    evidence: List[Dict[str, Any]] = []
    if amount is not None:
        evidence.append({"tool": "get_overdue_invoices", "metric": "invoice_outstanding",
                         "value": amount, "as_of": as_of})
    if isinstance(days, int) and not isinstance(days, bool):
        evidence.append({"tool": "get_overdue_invoices", "metric": "invoice_days_overdue",
                         "value": days, "as_of": as_of})

    draft: Dict[str, Any] = {
        "action_type": PROPOSAL_ACTION_INVOICE_REMINDER,
        "title": f"Send payment reminder for {number}"[:200],
        "rationale": str(raw.get("rationale") or f"Invoice {number} is overdue.").strip(),
        "risk_level": "medium",
        "related_entity_type": "invoice",
        "related_entity_id": str(inv.id),
        "payload": {
            "invoice_id": str(inv.id),
            "to_email": to_email,
            "subject": f"Payment reminder: invoice {number}"[:200],
            "body": "\n".join(body_lines),
        },
        "evidence": evidence,
    }
    pid = raw.get("proposal_id")
    if isinstance(pid, str) and pid.strip():
        draft["idempotency_key"] = pid.strip()[:160]
    return draft, []
