"""
Internal programmatic read API for Members 3 & 4 (Finance Engine & LangGraph Agents).
Provides fast, tenant-scoped, type-safe data access without going through HTTP endpoints.

Supports passing either a raw business_id (UUID/str) or a server-injected ToolContext.

Edge-case rules shared by every fetch_* function (Day 12):
* ``limit`` must be a positive integer (``0`` / negatives raise instead of meaning "unlimited").
* ``start_date`` after ``end_date`` raises ``ValueError`` instead of silently returning nothing.
* Enum-like filters (``transaction_type``, ``status``) are validated, so a typo raises instead
  of looking like "no data".
* Category filters are case- and whitespace-insensitive ("software" matches "Software").
* A malformed business id raises ``ValueError`` (never a raw stack trace from the DB driver).
"""

from datetime import date, timedelta
from decimal import Decimal
from typing import Iterable, List, Optional, Union
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.models.accounts import Account
from backend.models.businesses import Business
from backend.models.constants import INVOICE_STATUSES, TRANSACTION_TYPES
from backend.models.customers import Customer
from backend.models.expenses import Expense
from backend.models.invoices import Invoice
from backend.models.transactions import Transaction
from backend.models.vendors import Vendor
from backend.schemas.canonical import (
    AccountLookupRead,
    AccountRead,
    BusinessRead,
    CustomerLookupRead,
    CustomerRead,
    DataRangeResponse,
    ExpenseRead,
    InvoiceListItemRead,
    InvoiceRead,
    TransactionRead,
    VendorLookupRead,
    VendorRead,
)
from backend.services.query_filters import scoped
from backend.services.tool_context import ToolContext

MAX_INTERNAL_ROWS = 100000

# Invoice statuses that can still carry an outstanding balance.
OPEN_INVOICE_STATUSES = ("sent", "partially_paid", "overdue")

BusinessTarget = Union[uuid.UUID, str, ToolContext]


# ----------------------------------------------------------------------------- #
# shared validation helpers
# ----------------------------------------------------------------------------- #

def _resolve_business_uuid(target: BusinessTarget) -> uuid.UUID:
    """Helper to safely extract business UUID from ToolContext, str, or UUID."""
    if isinstance(target, ToolContext):
        return target.business_uuid
    if isinstance(target, uuid.UUID):
        return target
    try:
        return uuid.UUID(str(target).strip())
    except (ValueError, AttributeError, TypeError):
        raise ValueError("business_id must be a valid UUID.") from None


def _check_limit(limit: Optional[int]) -> int:
    """Return the effective row limit; reject 0, negatives, bools and values above the cap."""
    if limit is None:
        return MAX_INTERNAL_ROWS
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise ValueError("limit must be a whole number.")
    if limit < 1:
        raise ValueError(f"limit must be at least 1, got {limit}.")
    if limit > MAX_INTERNAL_ROWS:
        raise ValueError(
            f"Requested limit {limit} exceeds maximum allowed internal rows ({MAX_INTERNAL_ROWS})."
        )
    return limit


def _check_window(start_date: Optional[date], end_date: Optional[date]) -> None:
    if start_date and end_date and start_date > end_date:
        raise ValueError(
            f"start_date ({start_date.isoformat()}) cannot be after end_date ({end_date.isoformat()})."
        )


def _check_choice(value: Optional[str], name: str, allowed: Iterable[str]) -> Optional[str]:
    """Normalise an enum-like filter ('  Inflow ' -> 'inflow'); blank means no filter."""
    if value is None:
        return None
    cleaned = str(value).strip().lower()
    if not cleaned:
        return None
    allowed = tuple(allowed)
    if cleaned not in allowed:
        raise ValueError(f"{name} must be one of {', '.join(allowed)}; got '{value}'.")
    return cleaned


def _clean_categories(categories: Optional[Iterable[str]]) -> List[str]:
    """Lower-cased, stripped, de-duplicated category names (blanks dropped)."""
    if not categories:
        return []
    if isinstance(categories, str):
        categories = [categories]
    seen: List[str] = []
    for c in categories:
        if c is None:
            continue
        v = str(c).strip().lower()
        if v and v not in seen:
            seen.append(v)
    return seen


def _run_capped(db: Session, stmt, effective_limit: int) -> list:
    """Execute with limit+1 so an over-cap result raises instead of being silently truncated."""
    records = db.scalars(stmt.limit(effective_limit + 1)).all()
    if len(records) > MAX_INTERNAL_ROWS:
        raise ValueError(
            f"Query result exceeds maximum allowed internal rows ({MAX_INTERNAL_ROWS}). Please narrow your date range."
        )
    return list(records[:effective_limit])


# ----------------------------------------------------------------------------- #
# record fetchers
# ----------------------------------------------------------------------------- #

def fetch_transactions(
    db: Session,
    business_id: BusinessTarget,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    account_id: Optional[uuid.UUID] = None,
    categories: Optional[List[str]] = None,
    transaction_type: Optional[str] = None,
    limit: Optional[int] = None,
) -> List[TransactionRead]:
    """
    Programmatic fetch for transactions scoped to business_id or ToolContext.
    Used by cash flow calculations, analytics, and agent tools.
    """
    biz_uuid = _resolve_business_uuid(business_id)
    effective_limit = _check_limit(limit)
    _check_window(start_date, end_date)
    tx_type = _check_choice(transaction_type, "transaction_type", TRANSACTION_TYPES)

    stmt = scoped(Transaction, biz_uuid)

    if start_date:
        stmt = stmt.where(Transaction.transaction_date >= start_date)
    if end_date:
        stmt = stmt.where(Transaction.transaction_date <= end_date)
    if account_id:
        stmt = stmt.where(Transaction.account_id == account_id)
    cleaned = _clean_categories(categories)
    if cleaned:
        stmt = stmt.where(func.lower(func.trim(Transaction.category)).in_(cleaned))
    if tx_type:
        stmt = stmt.where(Transaction.transaction_type == tx_type)

    stmt = stmt.order_by(Transaction.transaction_date.asc(), Transaction.id.asc())
    return [TransactionRead.model_validate(r) for r in _run_capped(db, stmt, effective_limit)]


def fetch_invoices(
    db: Session,
    business_id: BusinessTarget,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    customer_id: Optional[uuid.UUID] = None,
    status: Optional[str] = None,
    limit: Optional[int] = None,
) -> List[InvoiceRead]:
    """
    Programmatic fetch for invoices scoped to business_id or ToolContext.
    Used by AR aging, revenue forecasts, and invoice agents.

    Note: ``status`` is the *stored* status. An unpaid invoice past its due date is usually
    still stored as 'sent'; use :func:`fetch_open_invoices` to ask "what is overdue?".
    """
    biz_uuid = _resolve_business_uuid(business_id)
    effective_limit = _check_limit(limit)
    _check_window(start_date, end_date)
    inv_status = _check_choice(status, "status", INVOICE_STATUSES)

    stmt = scoped(Invoice, biz_uuid)

    if start_date:
        stmt = stmt.where(Invoice.invoice_date >= start_date)
    if end_date:
        stmt = stmt.where(Invoice.invoice_date <= end_date)
    if customer_id:
        stmt = stmt.where(Invoice.customer_id == customer_id)
    if inv_status:
        stmt = stmt.where(Invoice.status == inv_status)

    stmt = stmt.order_by(Invoice.due_date.asc(), Invoice.id.asc())
    return [InvoiceRead.model_validate(r) for r in _run_capped(db, stmt, effective_limit)]


def fetch_expenses(
    db: Session,
    business_id: BusinessTarget,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    category: Optional[str] = None,
    vendor_id: Optional[uuid.UUID] = None,
    limit: Optional[int] = None,
    min_amount: Optional[Decimal] = None,
) -> List[ExpenseRead]:
    """
    Programmatic fetch for expenses scoped to business_id or ToolContext.
    Used by spend analytics, burn-rate calculators, and expense agents.

    ``min_amount`` supports the ``get_expense_anomalies`` contract (ignore small expenses).
    """
    biz_uuid = _resolve_business_uuid(business_id)
    effective_limit = _check_limit(limit)
    _check_window(start_date, end_date)

    stmt = scoped(Expense, biz_uuid)

    if start_date:
        stmt = stmt.where(Expense.expense_date >= start_date)
    if end_date:
        stmt = stmt.where(Expense.expense_date <= end_date)
    cleaned = _clean_categories([category] if category else None)
    if cleaned:
        stmt = stmt.where(func.lower(func.trim(Expense.category)) == cleaned[0])
    if vendor_id:
        stmt = stmt.where(Expense.vendor_id == vendor_id)
    if min_amount is not None:
        try:
            threshold = Decimal(str(min_amount))
        except Exception:
            raise ValueError(f"min_amount must be a number, got '{min_amount}'.") from None
        if threshold < 0:
            raise ValueError("min_amount cannot be negative.")
        stmt = stmt.where(Expense.amount >= threshold)

    stmt = stmt.order_by(Expense.expense_date.asc(), Expense.id.asc())
    return [ExpenseRead.model_validate(r) for r in _run_capped(db, stmt, effective_limit)]


def fetch_open_invoices(
    db: Session,
    business_id: BusinessTarget,
    as_of: Optional[date] = None,
    overdue_only: bool = False,
    min_days_overdue: int = 1,
    customer_id: Optional[uuid.UUID] = None,
    sort_by: str = "due_date",
    limit: Optional[int] = None,
) -> List[InvoiceListItemRead]:
    """
    Invoices that still have money owed (``amount_paid < amount_total``), whatever their stored
    status ('sent', 'partially_paid' or 'overdue'). Draft, paid and void invoices are excluded.

    Fills the gap behind ``get_overdue_invoices``: the stored status is rarely flipped to
    'overdue', so ``fetch_invoices(status="sent")`` misses partially paid and overdue rows.

    * ``as_of`` defaults to the ToolContext's ``as_of`` (or today).
    * ``overdue_only`` keeps invoices at least ``min_days_overdue`` days past due on ``as_of``
      (an invoice due ON ``as_of`` is not overdue, matching the finance engine).
    * ``sort_by``: ``due_date`` (oldest first), ``days_overdue`` (most overdue first) or
      ``amount_due`` (largest balance first). Ties break on invoice id, so order is stable.
    * Each item carries ``customer_name`` and ``outstanding_amount``.
    """
    biz_uuid = _resolve_business_uuid(business_id)
    effective_limit = _check_limit(limit)
    if as_of is None:
        as_of = business_id.as_of if isinstance(business_id, ToolContext) else date.today()
    if isinstance(min_days_overdue, bool) or not isinstance(min_days_overdue, int) or min_days_overdue < 1:
        raise ValueError("min_days_overdue must be a whole number of at least 1.")
    sort_key = _check_choice(sort_by, "sort_by", ("due_date", "days_overdue", "amount_due")) or "due_date"

    outstanding = (Invoice.amount_total - Invoice.amount_paid).label("outstanding_amount")
    stmt = (
        select(Invoice, Customer.name.label("customer_name"), outstanding)
        .outerjoin(
            Customer,
            (Customer.id == Invoice.customer_id) & (Customer.business_id == Invoice.business_id),
        )
        .where(Invoice.business_id == biz_uuid)
        .where(Invoice.status.in_(OPEN_INVOICE_STATUSES))
        .where(Invoice.amount_paid < Invoice.amount_total)
    )
    if customer_id:
        stmt = stmt.where(Invoice.customer_id == customer_id)
    if overdue_only:
        # days_overdue = as_of - due_date >= min_days_overdue  <=>  due_date <= as_of - min_days
        stmt = stmt.where(Invoice.due_date <= as_of - timedelta(days=min_days_overdue))

    if sort_key == "amount_due":
        stmt = stmt.order_by(outstanding.desc(), Invoice.id.asc())
    else:  # due_date and days_overdue share an order: oldest due date = most overdue
        stmt = stmt.order_by(Invoice.due_date.asc(), Invoice.id.asc())

    rows = db.execute(stmt.limit(effective_limit + 1)).all()
    if len(rows) > MAX_INTERNAL_ROWS:
        raise ValueError(
            f"Query result exceeds maximum allowed internal rows ({MAX_INTERNAL_ROWS}). Please narrow your filters."
        )

    items: List[InvoiceListItemRead] = []
    for inv, customer_name, owed in rows[:effective_limit]:
        item = InvoiceListItemRead.model_validate(inv)
        item.customer_name = customer_name
        item.outstanding_amount = Decimal(str(owed)).quantize(Decimal("0.01"))
        items.append(item)
    return items


# ----------------------------------------------------------------------------- #
# reference data
# ----------------------------------------------------------------------------- #

def fetch_business(
    db: Session,
    business_id: BusinessTarget,
) -> Optional[BusinessRead]:
    """The tenant's business profile (currency, timezone, fiscal year start) or None."""
    biz_uuid = _resolve_business_uuid(business_id)
    record = db.scalars(select(Business).where(Business.id == biz_uuid)).first()
    return BusinessRead.model_validate(record) if record else None


def fetch_accounts(
    db: Session,
    business_id: BusinessTarget,
    is_active: Optional[bool] = True,
) -> List[AccountLookupRead]:
    """
    Programmatic fetch for financial accounts scoped to business tenant.
    ``is_active=None`` returns active and inactive accounts.
    """
    biz_uuid = _resolve_business_uuid(business_id)
    stmt = scoped(Account, biz_uuid)
    if is_active is not None:
        stmt = stmt.where(Account.is_active == is_active)
    records = db.scalars(stmt.order_by(Account.name.asc(), Account.id.asc())).all()
    return [AccountLookupRead.model_validate(r) for r in records]


def fetch_accounts_detail(
    db: Session,
    business_id: BusinessTarget,
    is_active: Optional[bool] = None,
) -> List[AccountRead]:
    """
    Full account rows including ``opening_balance`` (needed by the finance engine, which derives
    cash balance as opening_balance + sum(transactions)). Default includes inactive accounts,
    because their historical transactions still count.
    """
    biz_uuid = _resolve_business_uuid(business_id)
    stmt = scoped(Account, biz_uuid)
    if is_active is not None:
        stmt = stmt.where(Account.is_active == is_active)
    records = db.scalars(stmt.order_by(Account.name.asc(), Account.id.asc())).all()
    return [AccountRead.model_validate(r) for r in records]


def fetch_customers(
    db: Session,
    business_id: BusinessTarget,
) -> List[CustomerLookupRead]:
    """
    Programmatic fetch for customers scoped to business tenant.
    """
    biz_uuid = _resolve_business_uuid(business_id)
    stmt = scoped(Customer, biz_uuid).order_by(Customer.name.asc(), Customer.id.asc())
    records = db.scalars(stmt).all()
    return [CustomerLookupRead.model_validate(r) for r in records]


def fetch_customers_detail(
    db: Session,
    business_id: BusinessTarget,
) -> List[CustomerRead]:
    """Full customer rows (email, payment_terms_days) for reminders and aging by customer."""
    biz_uuid = _resolve_business_uuid(business_id)
    stmt = scoped(Customer, biz_uuid).order_by(Customer.name.asc(), Customer.id.asc())
    return [CustomerRead.model_validate(r) for r in db.scalars(stmt).all()]


def fetch_vendors(
    db: Session,
    business_id: BusinessTarget,
) -> List[VendorLookupRead]:
    """
    Programmatic fetch for vendors scoped to business tenant.
    """
    biz_uuid = _resolve_business_uuid(business_id)
    stmt = scoped(Vendor, biz_uuid).order_by(Vendor.name.asc(), Vendor.id.asc())
    records = db.scalars(stmt).all()
    return [VendorLookupRead.model_validate(r) for r in records]


def fetch_vendors_detail(
    db: Session,
    business_id: BusinessTarget,
) -> List[VendorRead]:
    """Full vendor rows (email, category)."""
    biz_uuid = _resolve_business_uuid(business_id)
    stmt = scoped(Vendor, biz_uuid).order_by(Vendor.name.asc(), Vendor.id.asc())
    return [VendorRead.model_validate(r) for r in db.scalars(stmt).all()]


def fetch_data_coverage(
    db: Session,
    business_id: BusinessTarget,
) -> DataRangeResponse:
    """
    First/last date and row count per dataset. Lets an agent tell "no data yet" or
    "the question is outside the data we have" apart from a genuine zero.
    """
    from backend.services.lookup_service import get_data_range

    return get_data_range(db, _resolve_business_uuid(business_id))
