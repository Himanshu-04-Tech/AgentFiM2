"""
Entity & Evidence Verifier for Action Proposals (Day 10).

- Verifies linked entities exist in the caller's business via scoped() queries.
- Enforces invoice_reminder_email recipient == Customer.email on file (anti-exfiltration).
- Recomputes verifiable evidence metrics using read_api / Member 3's finance_engine
  (never invents new finance formulas in the backend).
"""

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple
import uuid

from sqlalchemy.orm import Session

from backend.models.accounts import Account
from backend.models.businesses import Business
from backend.models.constants import (
    INVOICE_STATUS_PAID,
    INVOICE_STATUS_VOID,
    PROPOSAL_ACTION_EXPENSE_REVIEW,
    PROPOSAL_ACTION_INVOICE_REMINDER,
)
from backend.models.customers import Customer
from backend.models.expenses import Expense
from backend.models.invoices import Invoice
from backend.models.vendors import Vendor
from backend.services.proposal_validation import (
    ERR_ENTITY_NOT_ACTIONABLE,
    ERR_ENTITY_NOT_FOUND,
    ERR_EVIDENCE_MISMATCH,
    ERR_PAYLOAD_RECIPIENT_MISMATCH,
    ValidationIssue,
)
from backend.services.query_filters import scoped

EVIDENCE_TOLERANCE = Decimal("0.01")

_ENTITY_MODELS = {
    "invoice": Invoice,
    "expense": Expense,
    "customer": Customer,
    "vendor": Vendor,
    "account": Account,
}


def _to_decimal(val: Any) -> Optional[Decimal]:
    if val is None or isinstance(val, bool):
        return None
    try:
        return Decimal(str(val).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None


def _parse_as_of(raw: Optional[str]) -> date:
    if raw:
        try:
            return date.fromisoformat(str(raw).strip()[:10])
        except ValueError:
            pass
    return date.today()


def _to_finance_data(
    *,
    business_id: uuid.UUID,
    biz: Optional[Business],
    invoices: List[Invoice],
    expenses: List[Expense],
):
    from finance_engine.data import FinanceData
    from finance_engine.schema.canonical import (
        Business as M3Business,
        Expense as M3Expense,
        ExpenseCategory,
        Invoice as M3Invoice,
        InvoiceLineItem,
        InvoiceStatus,
    )

    biz_str = str(business_id)
    currency = str(getattr(biz, "currency", "INR") or "INR")
    m3_biz = M3Business(
        business_id=biz_str,
        name=str(getattr(biz, "name", "Business") or "Business"),
        base_currency=currency,
        fiscal_year_start_month=int(getattr(biz, "fiscal_year_start_month", 4) or 4),
    )

    m3_invoices = []
    for inv in invoices:
        st_val = str(inv.status)
        m3_st = InvoiceStatus(st_val) if st_val in InvoiceStatus._value2member_map_ else InvoiceStatus.sent
        total_amt = Decimal(inv.amount_total)
        paid_amt = Decimal(inv.amount_paid)
        m3_invoices.append(
            M3Invoice(
                invoice_id=str(inv.id),
                business_id=biz_str,
                customer_id=str(inv.customer_id),
                invoice_number=inv.invoice_number,
                issue_date=inv.invoice_date,
                due_date=inv.due_date,
                status=m3_st,
                currency=str(inv.currency or currency),
                line_items=[
                    InvoiceLineItem(
                        description="Invoice total",
                        quantity=Decimal("1"),
                        unit_price=total_amt,
                        tax_rate=Decimal("0"),
                    )
                ],
                total_amount=total_amt,
                paid_amount=paid_amt,
            )
        )

    m3_expenses = []
    for exp in expenses:
        cat_raw = str(exp.category or "other").strip().lower()
        m3_cat = ExpenseCategory(cat_raw) if cat_raw in ExpenseCategory._value2member_map_ else ExpenseCategory.other
        m3_expenses.append(
            M3Expense(
                expense_id=str(exp.id),
                business_id=biz_str,
                vendor_id=str(exp.vendor_id) if exp.vendor_id else None,
                category=m3_cat,
                expense_date=exp.expense_date,
                amount=Decimal(exp.amount),
                currency=str(exp.currency or currency),
                description=exp.description or "",
            )
        )

    return FinanceData(
        business=m3_biz,
        accounts=[],
        counterparties=[],
        transactions=[],
        invoices=m3_invoices,
        expenses=m3_expenses,
    )


def verify_proposal_entity(
    db: Session,
    *,
    business_id: uuid.UUID,
    action_type: str,
    payload: Dict[str, Any],
    related_entity_type: Optional[str],
    related_entity_id: Optional[uuid.UUID],
) -> List[ValidationIssue]:
    """
    Verify target entity ownership, actionability, and recipient binding.
    """
    if action_type == PROPOSAL_ACTION_INVOICE_REMINDER:
        inv_id = uuid.UUID(str(payload["invoice_id"]))
        inv = db.scalars(
            scoped(Invoice, business_id).where(Invoice.id == inv_id)
        ).first()
        if inv is None:
            return [ValidationIssue(
                code=ERR_ENTITY_NOT_FOUND,
                field="payload.invoice_id",
                message="Invoice not found for this business",
            )]

        outstanding = Decimal(inv.amount_total) - Decimal(inv.amount_paid)
        if inv.status in (INVOICE_STATUS_PAID, INVOICE_STATUS_VOID) or outstanding <= Decimal("0"):
            return [ValidationIssue(
                code=ERR_ENTITY_NOT_ACTIONABLE,
                field="payload.invoice_id",
                message=f"Invoice status '{inv.status}' with outstanding {outstanding} is not actionable",
            )]

        cust = db.scalars(
            scoped(Customer, business_id).where(Customer.id == inv.customer_id)
        ).first()
        cust_email = (cust.email or "").strip().lower() if cust and cust.email else ""
        draft_email = str(payload.get("to_email") or "").strip().lower()
        if not cust_email or cust_email != draft_email:
            return [ValidationIssue(
                code=ERR_PAYLOAD_RECIPIENT_MISMATCH,
                field="payload.to_email",
                message="Recipient email does not match customer email on file",
            )]
        return []

    if action_type == PROPOSAL_ACTION_EXPENSE_REVIEW and payload.get("expense_id"):
        exp_id = uuid.UUID(str(payload["expense_id"]))
        exp = db.scalars(
            scoped(Expense, business_id).where(Expense.id == exp_id)
        ).first()
        if exp is None:
            return [ValidationIssue(
                code=ERR_ENTITY_NOT_FOUND,
                field="payload.expense_id",
                message="Expense not found for this business",
            )]
        return []

    if related_entity_id is not None and related_entity_type in _ENTITY_MODELS:
        model = _ENTITY_MODELS[related_entity_type]
        row = db.scalars(
            scoped(model, business_id).where(model.id == related_entity_id)
        ).first()
        if row is None:
            return [ValidationIssue(
                code=ERR_ENTITY_NOT_FOUND,
                field="related_entity_id",
                message=f"{related_entity_type} not found for this business",
            )]

    return []


def verify_proposal_evidence(
    db: Session,
    *,
    business_id: uuid.UUID,
    action_type: str,
    payload: Dict[str, Any],
    evidence: List[Dict[str, Any]],
) -> Tuple[Dict[str, Any], List[ValidationIssue]]:
    """
    Recompute verifiable evidence metrics via DB records + Member 3's finance_engine.
    Any mismatch returns EVIDENCE_MISMATCH; unknown metrics are recorded as 'unverified'.
    """
    checks: List[Dict[str, Any]] = []
    issues: List[ValidationIssue] = []
    has_unverified = False

    if not evidence:
        return {"status": "verified", "checks": []}, []

    biz = db.query(Business).filter(Business.id == business_id).first()

    # Lazy-loaded scoped records only if needed by evidence metrics
    inv_row: Optional[Invoice] = None
    if payload.get("invoice_id"):
        inv_row = db.scalars(
            scoped(Invoice, business_id).where(Invoice.id == uuid.UUID(str(payload["invoice_id"])))
        ).first()

    exp_row: Optional[Expense] = None
    if payload.get("expense_id"):
        exp_row = db.scalars(
            scoped(Expense, business_id).where(Expense.id == uuid.UUID(str(payload["expense_id"])))
        ).first()

    for idx, item in enumerate(evidence):
        metric = str(item.get("metric") or "").strip().lower()
        claimed_dec = _to_decimal(item.get("value"))
        as_of_d = _parse_as_of(item.get("as_of"))

        if metric == "invoice_outstanding" and inv_row is not None and claimed_dec is not None:
            actual = Decimal(inv_row.amount_total) - Decimal(inv_row.amount_paid)
            passed = abs(actual - claimed_dec) <= EVIDENCE_TOLERANCE
            checks.append({
                "name": "evidence:invoice_outstanding",
                "passed": passed,
                "detail": f"expected={actual}, claimed={claimed_dec}",
            })
            if not passed:
                issues.append(ValidationIssue(
                    code=ERR_EVIDENCE_MISMATCH,
                    field=f"evidence[{idx}].value",
                    message=f"invoice_outstanding mismatch: DB has {actual}, draft claims {claimed_dec}",
                ))
        elif metric == "invoice_days_overdue" and inv_row is not None and claimed_dec is not None:
            from finance_engine.calculations import calculate_overdue_invoices

            fd = _to_finance_data(
                business_id=business_id,
                biz=biz,
                invoices=[inv_row],
                expenses=[],
            )
            overdue_report = calculate_overdue_invoices(fd, as_of_d)
            actual_days = Decimal("0")
            for o_inv in overdue_report.invoices:
                if str(o_inv.invoice_id) == str(inv_row.id):
                    actual_days = Decimal(str(o_inv.days_overdue))
                    break
            passed = abs(actual_days - claimed_dec) <= EVIDENCE_TOLERANCE
            checks.append({
                "name": "evidence:invoice_days_overdue",
                "passed": passed,
                "detail": f"expected={actual_days}, claimed={claimed_dec}, as_of={as_of_d.isoformat()}",
            })
            if not passed:
                issues.append(ValidationIssue(
                    code=ERR_EVIDENCE_MISMATCH,
                    field=f"evidence[{idx}].value",
                    message=f"invoice_days_overdue mismatch: engine has {actual_days}, draft claims {claimed_dec}",
                ))
        elif metric == "expense_amount" and exp_row is not None and claimed_dec is not None:
            actual = Decimal(exp_row.amount)
            passed = abs(actual - claimed_dec) <= EVIDENCE_TOLERANCE
            checks.append({
                "name": "evidence:expense_amount",
                "passed": passed,
                "detail": f"expected={actual}, claimed={claimed_dec}",
            })
            if not passed:
                issues.append(ValidationIssue(
                    code=ERR_EVIDENCE_MISMATCH,
                    field=f"evidence[{idx}].value",
                    message=f"expense_amount mismatch: DB has {actual}, draft claims {claimed_dec}",
                ))
        elif (
            metric == "category_total"
            and claimed_dec is not None
            and payload.get("category")
            and payload.get("date_from")
            and payload.get("date_to")
        ):
            from finance_engine.calculations import calculate_expenses
            from finance_engine.periods import Period

            d_from = date.fromisoformat(str(payload["date_from"])[:10])
            d_to = date.fromisoformat(str(payload["date_to"])[:10])
            cat = str(payload["category"]).strip()
            exps = list(db.scalars(scoped(Expense, business_id)).all())
            fd = _to_finance_data(
                business_id=business_id,
                biz=biz,
                invoices=[],
                expenses=exps,
            )
            exp_report = calculate_expenses(fd, Period(name="custom", start_date=d_from, end_date=d_to))
            actual_cat = Decimal("0")
            for cat_key, cat_amt in exp_report.by_category.items():
                if str(cat_key).strip().lower() == cat.lower():
                    actual_cat = Decimal(str(cat_amt))
                    break
            passed = abs(actual_cat - claimed_dec) <= EVIDENCE_TOLERANCE
            checks.append({
                "name": "evidence:category_total",
                "passed": passed,
                "detail": f"category={cat}, expected={actual_cat}, claimed={claimed_dec}",
            })
            if not passed:
                issues.append(ValidationIssue(
                    code=ERR_EVIDENCE_MISMATCH,
                    field=f"evidence[{idx}].value",
                    message=f"category_total mismatch: engine has {actual_cat}, draft claims {claimed_dec}",
                ))
        else:
            has_unverified = True
            checks.append({
                "name": f"evidence:{metric or 'unknown'}",
                "passed": False,
                "detail": "unverified",
            })

    status_val = "unverified" if has_unverified else "verified"
    return {"status": status_val, "checks": checks}, issues
