"""
Entity & Evidence Verifier for Action Proposals (Day 10, hardened Day 12).

- Verifies linked entities exist in the caller's business via scoped() queries.
- Enforces invoice_reminder_email recipient == Customer.email on file (anti-exfiltration),
  and (Day 12) every ``cc`` address must be the customer or an active user of the business.
- Recomputes verifiable evidence metrics using read_api / Member 3's finance_engine
  (never invents new finance formulas in the backend). Engine inputs are built with the same
  DB -> engine mapping the agent tools use (engine_data_bridge), so the backend checks the
  numbers against exactly what the agent saw.

Verifiable metrics (tolerance 0.01):

| metric                 | needs                                   | recomputed from                              |
|------------------------|-----------------------------------------|----------------------------------------------|
| invoice_outstanding    | payload.invoice_id                      | Invoice.amount_total - amount_paid           |
| invoice_days_overdue   | payload.invoice_id (+ evidence as_of)   | calculate_overdue_invoices                   |
| expense_amount         | payload.expense_id                      | Expense.amount                               |
| category_total         | payload.category, date_from, date_to    | calculate_expenses (incurred, by category)   |
| overdue_total          | evidence as_of                          | calculate_overdue_invoices(...).total_amount |
| overdue_count          | evidence as_of                          | calculate_overdue_invoices(...).count        |
| projected_balance      | payload.projected_date (+ as_of)        | forecast_cash_flow(horizon = date - as_of)   |

Outcomes per evidence item:
* recomputed and equal          -> check passed
* recomputed and different      -> EVIDENCE_MISMATCH (draft rejected)
* known metric, value not a finite number, or as_of not a date -> PAYLOAD_INVALID (rejected)
* unknown metric, missing context, foreign currency, engine error -> check "unverified"
  (draft kept, verification.status = "unverified"; never crashes intake)
"""

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import logging
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional, Tuple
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
from backend.models.users import User
from backend.models.vendors import Vendor
from backend.services.proposal_validation import (
    ERR_ENTITY_NOT_ACTIONABLE,
    ERR_ENTITY_NOT_FOUND,
    ERR_EVIDENCE_MISMATCH,
    ERR_PAYLOAD_INVALID,
    ERR_PAYLOAD_RECIPIENT_MISMATCH,
    ValidationIssue,
)
from backend.services.query_filters import scoped

logger = logging.getLogger(__name__)

EVIDENCE_TOLERANCE = Decimal("0.01")
MAX_FORECAST_HORIZON_DAYS = 365

VERIFIABLE_METRICS = frozenset({
    "invoice_outstanding",
    "invoice_days_overdue",
    "expense_amount",
    "category_total",
    "overdue_total",
    "overdue_count",
    "projected_balance",
})

_ENTITY_MODELS = {
    "invoice": Invoice,
    "expense": Expense,
    "customer": Customer,
    "vendor": Vendor,
    "account": Account,
}


_DEFAULT_BUSINESS = SimpleNamespace(name="Business", currency="INR", industry=None, fiscal_year_start_month=4)


class _Unverifiable(Exception):
    """Raised inside a metric check when it cannot be recomputed (not a mismatch)."""


def _to_decimal(val: Any) -> Optional[Decimal]:
    """Finite Decimal from a number or numeric string ('1,500.00'); None otherwise (incl. NaN/Inf)."""
    if val is None or isinstance(val, bool):
        return None
    try:
        dec = Decimal(str(val).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None
    return dec if dec.is_finite() else None


def _parse_date(raw: Any) -> Optional[date]:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    if isinstance(raw, date):
        return raw
    try:
        return date.fromisoformat(str(raw).strip()[:10])
    except ValueError:
        return None


def _parse_as_of(raw: Optional[str]) -> date:
    """Backward-compatible helper: evidence as_of, defaulting to today."""
    return _parse_date(raw) or date.today()


# ----------------------------------------------------------------------------- #
# Entity verification
# ----------------------------------------------------------------------------- #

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
    Runs at intake and again before execution.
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
        ).first() if inv.customer_id else None
        cust_email = (cust.email or "").strip().lower() if cust and cust.email else ""
        draft_email = str(payload.get("to_email") or "").strip().lower()
        if not cust_email or cust_email != draft_email:
            return [ValidationIssue(
                code=ERR_PAYLOAD_RECIPIENT_MISMATCH,
                field="payload.to_email",
                message="Recipient email does not match customer email on file",
            )]

        cc_issues = _verify_cc(db, business_id=business_id, payload=payload, customer_email=cust_email)
        if cc_issues:
            return cc_issues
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


def _verify_cc(
    db: Session,
    *,
    business_id: uuid.UUID,
    payload: Dict[str, Any],
    customer_email: str,
) -> List[ValidationIssue]:
    """
    Each cc must be the customer's own address or an active user of the same business, so a
    draft cannot copy invoice details to an outside address.
    """
    cc_list = payload.get("cc") or []
    if not cc_list:
        return []
    wanted = [str(c or "").strip().lower() for c in cc_list]
    to_email = str(payload.get("to_email") or "").strip().lower()
    if len(set(wanted)) != len(wanted) or to_email in wanted:
        return [ValidationIssue(
            code=ERR_PAYLOAD_INVALID,
            field="payload.cc",
            message="cc must not repeat an address or duplicate to_email",
        )]

    others = [c for c in wanted if c != customer_email]
    if not others:
        return []
    user_emails = {
        (u.email or "").strip().lower()
        for u in db.scalars(
            scoped(User, business_id).where(User.is_active.is_(True))
        ).all()
    }
    for idx, addr in enumerate(wanted):
        if addr != customer_email and addr not in user_emails:
            return [ValidationIssue(
                code=ERR_PAYLOAD_RECIPIENT_MISMATCH,
                field=f"payload.cc[{idx}]",
                message="cc address must be the customer email on file or a user of this business",
            )]
    return []


# ----------------------------------------------------------------------------- #
# Evidence verification
# ----------------------------------------------------------------------------- #

class _EvidenceContext:
    """Lazily loads what each metric needs, at most once per draft."""

    def __init__(self, db: Session, business_id: uuid.UUID, payload: Dict[str, Any]):
        self.db = db
        self.business_id = business_id
        self.payload = payload
        self._cache: Dict[str, Any] = {}

    def _memo(self, key: str, loader: Callable[[], Any]) -> Any:
        if key not in self._cache:
            self._cache[key] = loader()
        return self._cache[key]

    def business(self) -> Optional[Business]:
        return self._memo(
            "business", lambda: self.db.query(Business).filter(Business.id == self.business_id).first()
        )

    def invoice(self) -> Optional[Invoice]:
        def load():
            raw = self.payload.get("invoice_id")
            if not raw:
                return None
            try:
                inv_id = uuid.UUID(str(raw))
            except (ValueError, TypeError):
                return None
            return self.db.scalars(scoped(Invoice, self.business_id).where(Invoice.id == inv_id)).first()
        return self._memo("invoice", load)

    def expense(self) -> Optional[Expense]:
        def load():
            raw = self.payload.get("expense_id")
            if not raw:
                return None
            try:
                exp_id = uuid.UUID(str(raw))
            except (ValueError, TypeError):
                return None
            return self.db.scalars(scoped(Expense, self.business_id).where(Expense.id == exp_id)).first()
        return self._memo("expense", load)

    def tenant_data(self):
        """Whole-tenant FinanceData, mapped exactly like the agent tools see it."""
        def load():
            from backend.services.engine_data_bridge import load_finance_data_from_db

            data = load_finance_data_from_db(str(self.business_id), db=self.db)
            if data is None:
                raise _Unverifiable("business data unavailable")
            return data
        return self._memo("tenant_data", load)

    def base_currency(self) -> str:
        biz = self.business()
        return str(getattr(biz, "currency", None) or "INR").upper()


def _single_invoice_data(ctx: _EvidenceContext, inv: Invoice):
    from backend.services.engine_data_bridge import BridgeInputs, build_finance_data

    biz = ctx.business() or _DEFAULT_BUSINESS
    return build_finance_data(str(ctx.business_id), BridgeInputs(business=biz, invoices=[inv])).data


def _check_invoice_outstanding(ctx: _EvidenceContext, as_of: date) -> Tuple[Decimal, str]:
    inv = ctx.invoice()
    if inv is None:
        raise _Unverifiable("payload.invoice_id missing or not found")
    return Decimal(inv.amount_total) - Decimal(inv.amount_paid), ""


def _check_invoice_days_overdue(ctx: _EvidenceContext, as_of: date) -> Tuple[Decimal, str]:
    from finance_engine.calculations import calculate_overdue_invoices

    inv = ctx.invoice()
    if inv is None:
        raise _Unverifiable("payload.invoice_id missing or not found")
    if str(inv.currency or ctx.base_currency()).upper() != ctx.base_currency():
        raise _Unverifiable("foreign-currency invoice (engine excludes it)")
    report = calculate_overdue_invoices(_single_invoice_data(ctx, inv), as_of)
    days = next((o.days_overdue for o in report.invoices if str(o.invoice_id) == str(inv.id)), 0)
    return Decimal(days), f"as_of={as_of.isoformat()}"


def _check_expense_amount(ctx: _EvidenceContext, as_of: date) -> Tuple[Decimal, str]:
    exp = ctx.expense()
    if exp is None:
        raise _Unverifiable("payload.expense_id missing or not found")
    return Decimal(exp.amount), ""


def _check_category_total(ctx: _EvidenceContext, as_of: date) -> Tuple[Decimal, str]:
    from backend.services import read_api
    from backend.services.engine_data_bridge import BridgeInputs, build_finance_data, normalise_category
    from finance_engine.calculations import calculate_expenses
    from finance_engine.periods import Period

    p = ctx.payload
    d_from, d_to = _parse_date(p.get("date_from")), _parse_date(p.get("date_to"))
    raw_cat = str(p.get("category") or "").strip()
    if not raw_cat or d_from is None or d_to is None:
        raise _Unverifiable("payload.category, date_from and date_to are required")
    cat_key = normalise_category(raw_cat)
    if cat_key is None:
        raise _Unverifiable(f"category '{raw_cat}' is not a finance-engine category")

    biz = ctx.business() or _DEFAULT_BUSINESS
    exps = read_api.fetch_expenses(ctx.db, ctx.business_id, start_date=d_from, end_date=d_to)
    fd = build_finance_data(str(ctx.business_id), BridgeInputs(business=biz, expenses=exps)).data
    report = calculate_expenses(fd, Period(label="custom", start=d_from, end=d_to))
    actual = next((b.amount for b in report.incurred_by_category if b.key == cat_key), Decimal("0"))
    return Decimal(str(actual)), f"category={cat_key}, window={d_from.isoformat()}..{d_to.isoformat()}"


def _overdue_report(ctx: _EvidenceContext, as_of: date):
    from finance_engine.calculations import calculate_overdue_invoices

    return ctx._memo(f"overdue:{as_of.isoformat()}", lambda: calculate_overdue_invoices(ctx.tenant_data(), as_of))


def _check_overdue_total(ctx: _EvidenceContext, as_of: date) -> Tuple[Decimal, str]:
    return Decimal(str(_overdue_report(ctx, as_of).total_amount)), f"as_of={as_of.isoformat()}"


def _check_overdue_count(ctx: _EvidenceContext, as_of: date) -> Tuple[Decimal, str]:
    return Decimal(_overdue_report(ctx, as_of).count), f"as_of={as_of.isoformat()}"


def _check_projected_balance(ctx: _EvidenceContext, as_of: date) -> Tuple[Decimal, str]:
    from finance_engine.forecasting import forecast_cash_flow

    target = _parse_date(ctx.payload.get("projected_date"))
    if target is None:
        raise _Unverifiable("payload.projected_date is required")
    horizon = (target - as_of).days
    if not 1 <= horizon <= MAX_FORECAST_HORIZON_DAYS:
        raise _Unverifiable(f"horizon {horizon} days outside 1..{MAX_FORECAST_HORIZON_DAYS}")
    report = forecast_cash_flow(ctx.tenant_data(), as_of, horizon)
    return Decimal(str(report.projected_balance)), f"as_of={as_of.isoformat()}, horizon_days={horizon}"


_METRIC_CHECKS: Dict[str, Callable[[_EvidenceContext, date], Tuple[Decimal, str]]] = {
    "invoice_outstanding": _check_invoice_outstanding,
    "invoice_days_overdue": _check_invoice_days_overdue,
    "expense_amount": _check_expense_amount,
    "category_total": _check_category_total,
    "overdue_total": _check_overdue_total,
    "overdue_count": _check_overdue_count,
    "projected_balance": _check_projected_balance,
}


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
    Any mismatch returns EVIDENCE_MISMATCH; malformed values on verifiable metrics return
    PAYLOAD_INVALID; anything that cannot be recomputed is recorded as 'unverified'.
    """
    checks: List[Dict[str, Any]] = []
    issues: List[ValidationIssue] = []
    has_unverified = False

    if not evidence:
        return {"status": "verified", "checks": []}, []

    ctx = _EvidenceContext(db, business_id, payload or {})

    for idx, item in enumerate(evidence):
        metric = str(item.get("metric") or "").strip().lower()
        check_fn = _METRIC_CHECKS.get(metric)

        if check_fn is None:
            has_unverified = True
            checks.append({"name": f"evidence:{metric or 'unknown'}", "passed": False, "detail": "unverified"})
            continue

        claimed = _to_decimal(item.get("value"))
        if claimed is None:
            issues.append(ValidationIssue(
                code=ERR_PAYLOAD_INVALID,
                field=f"evidence[{idx}].value",
                message=f"{metric} value must be a finite number",
            ))
            continue

        raw_as_of = item.get("as_of")
        as_of_d = _parse_date(raw_as_of)
        if raw_as_of not in (None, "") and as_of_d is None:
            issues.append(ValidationIssue(
                code=ERR_PAYLOAD_INVALID,
                field=f"evidence[{idx}].as_of",
                message="as_of must be a date in YYYY-MM-DD format",
            ))
            continue
        as_of_d = as_of_d or date.today()

        try:
            actual, extra = check_fn(ctx, as_of_d)
        except _Unverifiable as why:
            has_unverified = True
            checks.append({"name": f"evidence:{metric}", "passed": False, "detail": f"unverified: {why}"})
            continue
        except Exception as exc:  # engine/DB failure must never crash intake
            logger.warning(f"proposal evidence check {metric} failed: {type(exc).__name__}")
            has_unverified = True
            checks.append({"name": f"evidence:{metric}", "passed": False, "detail": "unverified: verification_error"})
            continue

        passed = abs(actual - claimed) <= EVIDENCE_TOLERANCE
        detail = f"expected={actual}, claimed={claimed}"
        if extra:
            detail = f"{detail}, {extra}"
        checks.append({"name": f"evidence:{metric}", "passed": passed, "detail": detail})
        if not passed:
            source = "DB" if metric in ("invoice_outstanding", "expense_amount") else "engine"
            issues.append(ValidationIssue(
                code=ERR_EVIDENCE_MISMATCH,
                field=f"evidence[{idx}].value",
                message=f"{metric} mismatch: {source} has {actual}, draft claims {claimed}",
            ))

    status_val = "unverified" if has_unverified else "verified"
    return {"status": status_val, "checks": checks}, issues
