"""
DB -> Finance Engine data bridge (Day 12: data gaps for agent tools).

Problem it solves
-----------------
Agent tools (agents/*/finance_tools.py -> finance_engine.tools) load a business with
``finance_engine.data.load_business(business_id)``. That only knows about processed CSVs
(data/processed/<id>/businesses.csv) and raw/sample folders. Real tenants live in PostgreSQL
and are addressed by UUID, and the backend never writes a full processed dataset for them, so
every finance question from a logged-in user ended in BusinessNotFoundError.

This module builds the engine's ``FinanceData`` straight from the database (tenant-scoped via
``read_api``) and registers itself as a fallback loader in ``finance_engine.data``. Nothing
changes for sample/fixture businesses such as ``biz_001``: processed and sample folders are
still tried first.

Edge cases handled while mapping DB rows to canonical engine records
--------------------------------------------------------------------
* Account ``opening_balance`` is passed through (the engine derives cash balance from it);
  ``wallet`` accounts map to ``other``; inactive accounts are kept (their history counts).
* Transactions without an account, or pointing at an unknown account, go to the first account
  (or a synthetic "Primary Account" when the tenant has none).
* Transaction categories are only set on outflows (engine rule) and only when they map to a
  known category; free-text categories are normalised ("Office Supplies" -> supplies).
* Invoices without a customer get a stable "unknown-customer" counterparty (never a random id,
  so results are reproducible). Paid/partially-paid statuses are re-derived from the amounts.
* Expenses: free-text categories normalised, ``transaction_id`` kept only when that
  transaction was loaded.
* Invalid customer/vendor emails are dropped instead of failing the whole load.
* Any single record the engine rejects is skipped and logged, never fatal.

Results are cached per business and invalidated by a cheap signature query (row counts and
latest ``updated_at`` per table), so repeated tool calls in one chat turn hit the DB once.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
import logging
import re
import threading
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

UNKNOWN_CUSTOMER_ID = "unknown-customer"
DEFAULT_ACCOUNT_ID = "default-primary-account"

# Free-text category -> engine ExpenseCategory value
_CATEGORY_ALIASES: Dict[str, str] = {
    "salary": "payroll",
    "salaries": "payroll",
    "wages": "payroll",
    "staff": "payroll",
    "office_rent": "rent",
    "lease": "rent",
    "electricity": "utilities",
    "internet": "utilities",
    "telephone": "utilities",
    "phone": "utilities",
    "utility": "utilities",
    "saas": "software",
    "subscriptions": "software",
    "subscription": "software",
    "cloud": "software",
    "hosting": "software",
    "cloud_hosting": "software",
    "it": "software",
    "advertising": "marketing",
    "ads": "marketing",
    "office_supplies": "supplies",
    "stationery": "supplies",
    "supply": "supplies",
    "stock": "inventory",
    "raw_materials": "inventory",
    "legal": "professional_services",
    "accounting": "professional_services",
    "consulting": "professional_services",
    "professional_fees": "professional_services",
    "tax": "taxes",
    "gst": "taxes",
    "tds": "taxes",
    "loan": "loan_repayment",
    "emi": "loan_repayment",
    "loan_emi": "loan_repayment",
    "miscellaneous": "other",
    "misc": "other",
    "uncategorized": "other",
}

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")


def normalise_category(raw: Optional[str]) -> Optional[str]:
    """'Office Supplies' -> 'supplies'; unknown -> None (caller decides the fallback)."""
    from finance_engine.schema.canonical import ExpenseCategory

    if raw is None:
        return None
    key = re.sub(r"[^a-z0-9]+", "_", str(raw).strip().lower()).strip("_")
    if not key:
        return None
    if key in ExpenseCategory._value2member_map_:
        return key
    return _CATEGORY_ALIASES.get(key)


_INV_TOKEN_RE = re.compile(r"[A-Z0-9][A-Z0-9/_-]*")


def _invoice_key(number: Optional[str]) -> str:
    """'inv/1001', 'INV 1001', 'Inv-1001' -> 'INV-1001' (the ETL's normalisation)."""
    return re.sub(r"[\s/_]+", "-", str(number or "").strip().upper())


def find_linked_invoice(text: str, invoice_by_key: Dict[str, str]) -> Optional[str]:
    """
    Invoice id referenced by a bank line's narration/reference, if that invoice exists.

    Same rule as the ETL (finance_engine.etl.pipeline._link, W-11): an inflow whose narration
    mentions an invoice number settles that invoice; unknown numbers are ignored, never guessed.
    Checks the ETL pattern ('INV-1001') first, then whole tokens equal to a stored number
    (covers formats like 'INV-2026-001').
    """
    from finance_engine.etl.parsing import find_invoice_number

    if not text or not invoice_by_key:
        return None
    found = find_invoice_number(text)
    if found and _invoice_key(found) in invoice_by_key:
        return invoice_by_key[_invoice_key(found)]
    for token in _INV_TOKEN_RE.findall(text.upper()):
        key = _invoice_key(token.strip("-/_"))
        if key in invoice_by_key:
            return invoice_by_key[key]
    return None


def _clean_email(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    v = str(value).strip().lower()
    return v if _EMAIL_RE.match(v) else None


def _currency(value: Optional[str], default: str) -> str:
    v = (value or "").strip().upper()
    return v if len(v) == 3 and v.isalpha() else default


@dataclass
class BridgeInputs:
    """Tenant-scoped rows as returned by read_api (any objects with the same attributes work)."""
    business: Any
    accounts: Sequence[Any] = ()
    customers: Sequence[Any] = ()
    vendors: Sequence[Any] = ()
    transactions: Sequence[Any] = ()
    invoices: Sequence[Any] = ()
    expenses: Sequence[Any] = ()


@dataclass
class BridgeResult:
    data: Any  # finance_engine.data.FinanceData
    skipped: List[str] = field(default_factory=list)


def build_finance_data(business_id: str, inputs: BridgeInputs) -> BridgeResult:
    """Map DB rows to an in-memory ``FinanceData``. Pure: no DB access, deterministic."""
    from finance_engine.data import FinanceData
    from finance_engine.schema.canonical import (
        Account as M3Account,
        AccountType,
        Business as M3Business,
        Counterparty as M3Counterparty,
        CounterpartyType,
        Expense as M3Expense,
        ExpenseCategory,
        Invoice as M3Invoice,
        InvoiceLineItem,
        InvoiceStatus,
        Transaction as M3Transaction,
        TransactionDirection,
    )

    biz_id = str(business_id)
    skipped: List[str] = []
    biz = inputs.business
    base_ccy = _currency(getattr(biz, "currency", None), "INR")
    fy_month = getattr(biz, "fiscal_year_start_month", None) or 4
    if not (1 <= int(fy_month) <= 12):
        fy_month = 4

    m3_biz = M3Business(
        business_id=biz_id,
        name=(getattr(biz, "name", None) or "Business").strip() or "Business",
        base_currency=base_ccy,
        industry=getattr(biz, "industry", None),
        fiscal_year_start_month=int(fy_month),
    )

    def _try(kind: str, rec_id: Any, build: Callable[[], Any]) -> Optional[Any]:
        try:
            return build()
        except Exception as exc:  # pydantic ValidationError, bad enum, ...
            skipped.append(f"{kind}:{rec_id}")
            logger.warning(f"engine_data_bridge skipped {kind} {rec_id}: {type(exc).__name__}")
            return None

    # --- accounts --------------------------------------------------------------
    accounts: List[Any] = []
    for a in inputs.accounts:
        raw_type = (getattr(a, "account_type", "") or "").strip().lower()
        acc_type = AccountType(raw_type) if raw_type in AccountType._value2member_map_ else AccountType.other
        rec = _try("account", a.id, lambda a=a, acc_type=acc_type: M3Account(
            account_id=str(a.id),
            business_id=biz_id,
            name=(a.name or "Account").strip() or "Account",
            account_type=acc_type,
            currency=_currency(getattr(a, "currency", None), base_ccy),
            opening_balance=Decimal(str(getattr(a, "opening_balance", None) or "0")),
            source="db",
        ))
        if rec is not None:
            accounts.append(rec)
    if not accounts:
        accounts.append(M3Account(
            account_id=DEFAULT_ACCOUNT_ID, business_id=biz_id, name="Primary Account",
            account_type=AccountType.bank, currency=base_ccy, source="db",
        ))
    known_accounts = {a.account_id for a in accounts}
    fallback_account = accounts[0].account_id

    # --- counterparties --------------------------------------------------------
    counterparties: List[Any] = []
    for c in inputs.customers:
        terms = getattr(c, "payment_terms_days", None)
        rec = _try("customer", c.id, lambda c=c, terms=terms: M3Counterparty(
            counterparty_id=str(c.id), business_id=biz_id, name=(c.name or "Customer").strip() or "Customer",
            counterparty_type=CounterpartyType.customer, email=_clean_email(getattr(c, "email", None)),
            payment_terms_days=terms if isinstance(terms, int) and terms >= 0 else None, source="db",
        ))
        if rec is not None:
            counterparties.append(rec)
    for v in inputs.vendors:
        rec = _try("vendor", v.id, lambda v=v: M3Counterparty(
            counterparty_id=str(v.id), business_id=biz_id, name=(v.name or "Vendor").strip() or "Vendor",
            counterparty_type=CounterpartyType.vendor, email=_clean_email(getattr(v, "email", None)), source="db",
        ))
        if rec is not None:
            counterparties.append(rec)
    known_customers = {c.counterparty_id for c in counterparties if c.counterparty_type == CounterpartyType.customer}
    known_vendors = {c.counterparty_id for c in counterparties if c.counterparty_type == CounterpartyType.vendor}

    # --- transactions ----------------------------------------------------------
    # The DB has no transaction -> invoice link column, so links are rebuilt from the narration
    # (as the ETL does). Without them the engine counts invoice receipts twice in the forecast
    # (once as expected collections, once in the "other inflows" run rate) and reports
    # revenue_collected = 0.
    invoice_by_key: Dict[str, str] = {}
    for inv in inputs.invoices:
        key = _invoice_key(getattr(inv, "invoice_number", None))
        if key:
            invoice_by_key.setdefault(key, str(inv.id))
    transactions: List[Any] = []
    for t in inputs.transactions:
        is_out = (getattr(t, "transaction_type", "") or "").strip().lower() == "outflow"
        acc_id = str(t.account_id) if t.account_id and str(t.account_id) in known_accounts else fallback_account
        cat = normalise_category(getattr(t, "category", None)) if is_out else None
        linked = None if is_out else find_linked_invoice(
            " ".join(filter(None, [getattr(t, "description", None), getattr(t, "reference", None)])),
            invoice_by_key,
        )
        rec = _try("transaction", t.id, lambda t=t, is_out=is_out, acc_id=acc_id, cat=cat, linked=linked: M3Transaction(
            transaction_id=str(t.id), business_id=biz_id, account_id=acc_id,
            transaction_date=t.transaction_date, amount=Decimal(str(t.amount)).quantize(Decimal("0.01")),
            currency=_currency(getattr(t, "currency", None), base_ccy),
            direction=TransactionDirection.outflow if is_out else TransactionDirection.inflow,
            description=(t.description or getattr(t, "counterparty", None) or "").strip(),
            category=ExpenseCategory(cat) if cat else None,
            invoice_id=linked,
            source=getattr(t, "source_dataset", None) or "db", source_ref=getattr(t, "source_record_id", None),
        ))
        if rec is not None:
            transactions.append(rec)
    known_txns = {t.transaction_id for t in transactions}

    # --- invoices --------------------------------------------------------------
    invoices: List[Any] = []
    need_unknown_customer = False
    for inv in inputs.invoices:
        total = Decimal(str(inv.amount_total)).quantize(Decimal("0.01"))
        paid = min(Decimal(str(inv.amount_paid or 0)).quantize(Decimal("0.01")), total)
        raw_status = (inv.status or "sent").strip().lower()
        if raw_status in ("void", "draft") and paid == 0:
            status = InvoiceStatus(raw_status)
        elif total > 0 and paid >= total:
            status = InvoiceStatus.paid
        elif paid > 0:
            # a stored 'overdue' label is kept (the engine allows it with a part payment)
            status = InvoiceStatus.overdue if raw_status == "overdue" else InvoiceStatus.partially_paid
        elif total == 0:
            status = InvoiceStatus.paid  # zero-value invoice: nothing owed
        elif raw_status == "overdue":
            status = InvoiceStatus.overdue
        else:
            status = InvoiceStatus.sent
        cust = str(inv.customer_id) if inv.customer_id and str(inv.customer_id) in known_customers else None
        if cust is None:
            cust = UNKNOWN_CUSTOMER_ID
            need_unknown_customer = True
        due = inv.due_date if inv.due_date and inv.due_date >= inv.invoice_date else inv.invoice_date
        rec = _try("invoice", inv.id, lambda inv=inv, total=total, paid=paid, status=status, cust=cust, due=due: M3Invoice(
            invoice_id=str(inv.id), business_id=biz_id, invoice_number=(inv.invoice_number or str(inv.id)).strip(),
            customer_id=cust, issue_date=inv.invoice_date, due_date=due,
            currency=_currency(getattr(inv, "currency", None), base_ccy),
            line_items=[InvoiceLineItem(description="Invoice total", quantity=Decimal("1"),
                                        unit_price=total, tax_rate=Decimal("0"))],
            amount_paid=paid, status=status,
            source=getattr(inv, "source_dataset", None) or "db", source_ref=getattr(inv, "source_record_id", None),
        ))
        if rec is not None:
            invoices.append(rec)
    if need_unknown_customer:
        counterparties.append(M3Counterparty(
            counterparty_id=UNKNOWN_CUSTOMER_ID, business_id=biz_id, name="Unknown customer",
            counterparty_type=CounterpartyType.customer, source="db",
        ))

    # --- expenses --------------------------------------------------------------
    expenses: List[Any] = []
    for e in inputs.expenses:
        cat = normalise_category(getattr(e, "category", None)) or "other"
        txn_id = str(e.transaction_id) if getattr(e, "transaction_id", None) and str(e.transaction_id) in known_txns else None
        vendor = str(e.vendor_id) if e.vendor_id and str(e.vendor_id) in known_vendors else None
        rec = _try("expense", e.id, lambda e=e, cat=cat, txn_id=txn_id, vendor=vendor: M3Expense(
            expense_id=str(e.id), business_id=biz_id, vendor_id=vendor, expense_date=e.expense_date,
            amount=Decimal(str(e.amount)).quantize(Decimal("0.01")),
            currency=_currency(getattr(e, "currency", None), base_ccy),
            category=ExpenseCategory(cat), description=(e.description or "").strip(),
            # The DB records spend that already happened (bank/card/cash), so it is paid.
            is_paid=True, transaction_id=txn_id,
            source=getattr(e, "source_dataset", None) or "db", source_ref=getattr(e, "source_record_id", None),
        ))
        if rec is not None:
            expenses.append(rec)

    data = FinanceData(
        business=m3_biz,
        accounts=tuple(sorted(accounts, key=lambda a: a.account_id)),
        counterparties=tuple(sorted(counterparties, key=lambda c: c.counterparty_id)),
        transactions=tuple(sorted(transactions, key=lambda t: (t.transaction_date, t.transaction_id))),
        invoices=tuple(sorted(invoices, key=lambda i: (i.issue_date, i.invoice_id))),
        expenses=tuple(sorted(expenses, key=lambda x: (x.expense_date, x.expense_id))),
    )
    return BridgeResult(data=data, skipped=skipped)


# ============================================================================= #
# DB loading + cache
# ============================================================================= #

_CACHE: Dict[str, Tuple[tuple, Any]] = {}
_CACHE_LOCK = threading.Lock()


def _signature(db: Session, biz_uuid: uuid.UUID) -> tuple:
    """Row count and latest updated_at per table: changes whenever any row is added/edited/deleted."""
    from backend.models.accounts import Account
    from backend.models.businesses import Business
    from backend.models.customers import Customer
    from backend.models.expenses import Expense
    from backend.models.invoices import Invoice
    from backend.models.transactions import Transaction
    from backend.models.vendors import Vendor

    sig: List[Any] = []
    biz_row = db.execute(select(Business.updated_at).where(Business.id == biz_uuid)).first()
    sig.append(biz_row[0] if biz_row else None)
    for model in (Account, Customer, Vendor, Transaction, Invoice, Expense):
        row = db.execute(
            select(func.count(model.id), func.max(model.updated_at)).where(model.business_id == biz_uuid)
        ).one()
        sig.append((row[0], row[1]))
    return tuple(sig)


def load_finance_data_from_db(business_id: str, db: Optional[Session] = None) -> Optional[Any]:
    """
    Load one tenant's ``FinanceData`` from PostgreSQL.

    Returns None when ``business_id`` is not a UUID or the business does not exist, so the
    caller can raise its usual BusinessNotFoundError. Raises ValueError when the tenant is too
    large for an in-memory load (read_api row cap).
    """
    from backend.services import read_api

    try:
        biz_uuid = uuid.UUID(str(business_id).strip())
    except (ValueError, AttributeError, TypeError):
        return None

    own_session = db is None
    if own_session:
        from backend.database.session import SessionLocal

        db = SessionLocal()
    try:
        business = read_api.fetch_business(db, biz_uuid)
        if business is None:
            return None

        key = str(biz_uuid)
        sig = _signature(db, biz_uuid)
        with _CACHE_LOCK:
            hit = _CACHE.get(key)
            if hit is not None and hit[0] == sig:
                return hit[1]

        inputs = BridgeInputs(
            business=business,
            accounts=read_api.fetch_accounts_detail(db, biz_uuid, is_active=None),
            customers=read_api.fetch_customers_detail(db, biz_uuid),
            vendors=read_api.fetch_vendors_detail(db, biz_uuid),
            transactions=read_api.fetch_transactions(db, biz_uuid),
            invoices=read_api.fetch_invoices(db, biz_uuid),
            expenses=read_api.fetch_expenses(db, biz_uuid),
        )
        result = build_finance_data(key, inputs)
        if result.skipped:
            logger.warning(
                f"engine_data_bridge business={key} skipped {len(result.skipped)} record(s) the engine rejected"
            )
        with _CACHE_LOCK:
            _CACHE[key] = (sig, result.data)
        return result.data
    finally:
        if own_session:
            db.close()


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def _engine_loader(business_id: str) -> Optional[Any]:
    """Fallback loader registered with finance_engine.data (never raises for 'not found')."""
    try:
        return load_finance_data_from_db(business_id)
    except ValueError:
        raise  # too many rows: surface the "narrow your window" message
    except Exception as exc:
        # DB unreachable / misconfigured: behave as "no data" rather than crashing the agent.
        logger.warning(f"engine_data_bridge could not load business from DB: {type(exc).__name__}")
        return None


def install() -> None:
    """Register the DB loader with the finance engine. Idempotent."""
    from finance_engine.data import register_fallback_loader

    register_fallback_loader("backend_db", _engine_loader)
