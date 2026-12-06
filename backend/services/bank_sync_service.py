"""
Mock Bank Synchronization Service (Day 11).

Synchronizes deterministic mock bank feeds through the EXISTING ImportService
pipeline (PostgreSQL + data/processed/<business_id>/), guarded by a per-business
PostgreSQL advisory lock and atomic cursor/balance updates.
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import hashlib
from typing import Any, Dict, List, Optional
import uuid
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from sqlalchemy import case, func, select, text
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.integrations.mock_bank.adapter import map_feeds_to_canonical_csv
from backend.integrations.mock_bank.generator import MOCK_ACCOUNTS_SPEC, generate_account_feed
from backend.models.accounts import Account
from backend.models.businesses import Business
from backend.models.constants import (
    INTEGRATION_PROVIDER_MOCK_BANK,
    INTEGRATION_STATUS_ACTIVE,
    INTEGRATION_STATUS_ERROR,
    USER_ROLE_ADMIN,
    USER_ROLE_OWNER,
)
from backend.models.integration_connection import IntegrationConnection
from backend.models.transactions import Transaction
from backend.schemas.integrations import (
    AccountSyncResult,
    IntegrationStatusRead,
    SyncRequest,
    SyncResult,
    SyncTotalsRead,
    SyncWindowRead,
)
from backend.services.audit_service import record_event
from backend.services.import_service import DuplicateFileError, ImportService
from backend.services.query_filters import scoped


def _business_today(biz: Optional[Business]) -> date:
    tz_name = getattr(biz, "timezone", None) or "Asia/Kolkata"
    try:
        return datetime.now(ZoneInfo(tz_name)).date()
    except Exception:
        return datetime.now(timezone.utc).date()


def _advisory_lock_key(business_id: uuid.UUID) -> int:
    digest = hashlib.sha256(f"mock_bank_sync:{business_id}".encode("utf-8")).digest()
    # Signed 63-bit positive int for pg_try_advisory_lock
    return int.from_bytes(digest[:8], "big") & 0x7FFFFFFFFFFFFFFF


def _get_or_create_connection(db: Session, business_id: uuid.UUID) -> IntegrationConnection:
    conn = db.scalars(
        scoped(IntegrationConnection, business_id).where(
            IntegrationConnection.provider == INTEGRATION_PROVIDER_MOCK_BANK
        )
    ).first()
    if conn is None:
        conn = IntegrationConnection(
            business_id=business_id,
            provider=INTEGRATION_PROVIDER_MOCK_BANK,
            status=INTEGRATION_STATUS_ACTIVE,
            cursor={},
        )
        db.add(conn)
        db.commit()
        db.refresh(conn)
    return conn


def _get_or_create_mock_accounts(
    db: Session,
    business_id: uuid.UUID,
    currency: str,
) -> Dict[str, Account]:
    accounts_by_name: Dict[str, Account] = {}
    created_any = False
    for _, acc_name, last4, opening_bal in MOCK_ACCOUNTS_SPEC:
        acc = db.scalars(
            scoped(Account, business_id).where(Account.name == acc_name)
        ).first()
        if acc is None:
            acc = Account(
                business_id=business_id,
                name=acc_name,
                account_type="bank",
                institution_name="Mock Bank",
                account_number_last4=last4,
                currency=currency,
                # The engine derives cash as opening_balance + sum(transactions), so the
                # feed's opening balance must be stored as opening_balance, not only current.
                opening_balance=opening_bal,
                current_balance=opening_bal,
            )
            db.add(acc)
            created_any = True
        elif (
            Decimal(acc.opening_balance or 0) == Decimal("0")
            and (acc.institution_name or "") == "Mock Bank"
            and opening_bal != Decimal("0")
        ):
            # Repair accounts created before opening_balance was stored (Day 11 rows).
            acc.opening_balance = opening_bal
            created_any = True
        accounts_by_name[acc_name] = acc
    if created_any:
        db.commit()
        for acc in accounts_by_name.values():
            db.refresh(acc)
    return accounts_by_name


def _account_net(
    db: Session,
    business_id: uuid.UUID,
    account_id: uuid.UUID,
    *,
    before: Optional[date] = None,
    after: Optional[date] = None,
) -> Decimal:
    """Sum of inflows minus outflows for one account (optionally strictly before/after a date)."""
    signed = func.coalesce(
        func.sum(
            case(
                (Transaction.transaction_type == "inflow", Transaction.amount),
                else_=-Transaction.amount,
            )
        ),
        0,
    )
    stmt = select(signed).where(Transaction.business_id == business_id, Transaction.account_id == account_id)
    if before is not None:
        stmt = stmt.where(Transaction.transaction_date < before)
    if after is not None:
        stmt = stmt.where(Transaction.transaction_date > after)
    return Decimal(str(db.scalar(stmt) or 0)).quantize(Decimal("0.01"))


def _account_row_count(db: Session, business_id: uuid.UUID, account_id: uuid.UUID) -> int:
    return int(
        db.scalar(
            select(func.count(Transaction.id)).where(
                Transaction.business_id == business_id, Transaction.account_id == account_id
            )
        )
        or 0
    )


def sync_mock_bank(
    db: Session,
    *,
    business_id: uuid.UUID,
    user_id: uuid.UUID,
    role: str,
    request_data: SyncRequest,
    request_id: Optional[str] = None,
) -> SyncResult:
    if role not in (USER_ROLE_OWNER, USER_ROLE_ADMIN):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "FORBIDDEN", "message": "Only owner or admin can trigger bank sync."},
        )

    if not settings.MOCK_BANK_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "MOCK_BANK_DISABLED", "message": "Mock bank integration is disabled."},
        )

    lock_key = _advisory_lock_key(business_id)
    acquired = bool(db.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": lock_key}).scalar())
    if not acquired:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "SYNC_IN_PROGRESS", "message": "A bank sync is already running for this business."},
        )

    conn: Optional[IntegrationConnection] = None
    try:
        biz = db.query(Business).filter(Business.id == business_id).first()
        currency = str(getattr(biz, "currency", "INR") or "INR")
        today_d = _business_today(biz)

        conn = _get_or_create_connection(db, business_id)
        accounts_by_name = _get_or_create_mock_accounts(db, business_id, currency)

        # Resolve window
        if request_data.date_from and request_data.date_to:
            d_from, d_to = request_data.date_from, request_data.date_to
        elif request_data.days_back is not None:
            d_to = today_d
            d_from = today_d - timedelta(days=request_data.days_back - 1)
        else:
            last_cursor_date = (conn.cursor or {}).get("last_synced_date")
            if last_cursor_date:
                d_from = date.fromisoformat(str(last_cursor_date)[:10]) + timedelta(days=1)
                d_to = today_d
            else:
                d_to = today_d
                d_from = today_d - timedelta(days=29)

        if d_from > d_to:
            return SyncResult(
                batch_id=conn.last_batch_id,
                provider=INTEGRATION_PROVIDER_MOCK_BANK,
                window=SyncWindowRead(date_from=d_to, date_to=d_to),
                status="no_new_transactions",
                accounts=[
                    AccountSyncResult(id=acc.id, name=acc.name, fetched=0, inserted=0, duplicates=0, errors=0)
                    for acc in accounts_by_name.values()
                ],
                totals=SyncTotalsRead(fetched=0, inserted=0, duplicates=0, errors=0),
                processed_files_written=False,
                warnings=[],
            )

        window_days = (d_to - d_from).days + 1
        max_days = max(1, int(settings.MOCK_BANK_MAX_WINDOW_DAYS))
        if window_days > max_days:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "code": "WINDOW_TOO_LARGE",
                    "message": f"Sync window ({window_days} days) exceeds max {max_days} days.",
                },
            )

        # Generate deterministic feeds
        feeds = []
        for acc_key, acc_name, last4, opening_bal in MOCK_ACCOUNTS_SPEC:
            acc_obj = accounts_by_name[acc_name]
            # Balance at the start of the window = opening + everything already booked before
            # it, so the feed's running balances continue from the previous sync (W-12).
            window_opening = (
                Decimal(acc_obj.opening_balance or 0)
                + _account_net(db, business_id, acc_obj.id, before=d_from)
            ).quantize(Decimal("0.01"))
            feed = generate_account_feed(
                business_id=business_id,
                account_key=acc_key,
                account_name=acc_name,
                last4=last4,
                opening_balance=window_opening,
                date_from=d_from,
                date_to=d_to,
                inject_faults=request_data.inject_faults,
            )
            feeds.append(feed)

        total_fetched = sum(len(f.rows) for f in feeds)
        if total_fetched > int(settings.MOCK_BANK_MAX_ROWS_PER_SYNC):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "code": "ROW_LIMIT_EXCEEDED",
                    "message": f"Sync generated {total_fetched} rows, exceeding max {settings.MOCK_BANK_MAX_ROWS_PER_SYNC}.",
                },
            )

        if total_fetched == 0:
            return SyncResult(
                batch_id=conn.last_batch_id,
                provider=INTEGRATION_PROVIDER_MOCK_BANK,
                window=SyncWindowRead(date_from=d_from, date_to=d_to),
                status="no_new_transactions",
                accounts=[
                    AccountSyncResult(id=acc.id, name=acc.name, fetched=0, inserted=0, duplicates=0, errors=0)
                    for acc in accounts_by_name.values()
                ],
                totals=SyncTotalsRead(fetched=0, inserted=0, duplicates=0, errors=0),
                processed_files_written=False,
                warnings=[],
            )

        id_by_name = {name: acc.id for name, acc in accounts_by_name.items()}
        csv_bytes, fetched_by_acc = map_feeds_to_canonical_csv(
            feeds=feeds,
            account_id_by_name=id_by_name,
            currency=currency,
        )

        rows_before = {name: _account_row_count(db, business_id, acc.id) for name, acc in accounts_by_name.items()}

        # Feed through the existing ImportService pipeline (Postgres + data/processed/<business_id>/)
        importer = ImportService(db)
        filename = f"mock_bank_{d_from.isoformat()}_{d_to.isoformat()}.csv"
        try:
            imp_res = importer.process_import(
                business_id=business_id,
                user_id=user_id,
                import_type="transactions",
                file_bytes=csv_bytes,
                original_filename=filename,
                source_dataset="mock_bank",
                on_error_mode="skip",
            )
        except DuplicateFileError as dup_exc:
            return SyncResult(
                batch_id=dup_exc.existing_batch_id,
                provider=INTEGRATION_PROVIDER_MOCK_BANK,
                window=SyncWindowRead(date_from=d_from, date_to=d_to),
                status="no_new_transactions",
                accounts=[
                    AccountSyncResult(
                        id=accounts_by_name[f.account_name].id,
                        name=f.account_name,
                        fetched=len(f.rows),
                        inserted=0,
                        duplicates=len(f.rows),
                        errors=0,
                    )
                    for f in feeds
                ],
                totals=SyncTotalsRead(fetched=total_fetched, inserted=0, duplicates=total_fetched, errors=0),
                processed_files_written=False,
                warnings=["Identical bank sync window already imported."],
            )

        # Update cursor, last_synced_at, and mock-bank account balances ONLY after import succeeded
        now_utc = datetime.now(timezone.utc)
        prev_cursor_str = (conn.cursor or {}).get("last_synced_date")
        new_cursor_date = d_to.isoformat()
        if prev_cursor_str and prev_cursor_str > new_cursor_date:
            new_cursor_date = prev_cursor_str

        conn.status = INTEGRATION_STATUS_ACTIVE
        conn.last_synced_at = now_utc
        conn.last_batch_id = imp_res.batch_id
        conn.cursor = {"last_synced_date": new_cursor_date}
        conn.last_error_code = None

        balance_warnings: List[str] = []
        for feed in feeds:
            acc = accounts_by_name[feed.account_name]
            # Ledger truth: opening + every booked transaction (all windows, all sources).
            ledger_balance = (Decimal(acc.opening_balance or 0) + _account_net(db, business_id, acc.id)).quantize(
                Decimal("0.01")
            )
            acc.current_balance = ledger_balance
            # Reconcile with the bank's closing balance when nothing is booked after the window.
            if _account_net(db, business_id, acc.id, after=d_to) == Decimal("0") and ledger_balance != feed.closing_balance:
                balance_warnings.append(
                    f"balance_mismatch:{feed.account_name}: ledger {ledger_balance} != bank closing {feed.closing_balance}"
                )

        from backend.services.processed_store import sync_processed_transactions

        sync_processed_transactions(db, business_id=business_id, biz=biz)

        record_event(
            db,
            business_id=business_id,
            event_type="integration.sync.completed",
            actor_type="user",
            actor_id=user_id,
            entity_type="import_batch",
            entity_id=str(imp_res.batch_id),
            request_id=request_id,
            metadata={
                "provider": INTEGRATION_PROVIDER_MOCK_BANK,
                "date_from": d_from.isoformat(),
                "date_to": d_to.isoformat(),
                "fetched": total_fetched,
                "inserted": imp_res.inserted_rows,
                "duplicates": imp_res.duplicate_rows,
                "errors": imp_res.error_rows,
            },
            commit=False,
        )
        db.commit()

        # Build per-account summary from actual DB row counts (exact, no approximation)
        acc_results: List[AccountSyncResult] = []
        for feed in feeds:
            acc = accounts_by_name[feed.account_name]
            f_cnt = len(feed.rows)
            err_cnt = sum(1 for r in feed.rows if r.is_faulty)
            ins_cnt = max(0, _account_row_count(db, business_id, acc.id) - rows_before[feed.account_name])
            acc_results.append(
                AccountSyncResult(
                    id=acc.id,
                    name=feed.account_name,
                    fetched=f_cnt,
                    inserted=ins_cnt,
                    duplicates=max(0, f_cnt - err_cnt - ins_cnt),
                    errors=err_cnt,
                )
            )

        sync_status = "completed" if imp_res.error_rows == 0 else "completed_with_errors"
        if imp_res.inserted_rows == 0 and imp_res.error_rows == 0:
            sync_status = "no_new_transactions"

        return SyncResult(
            batch_id=imp_res.batch_id,
            provider=INTEGRATION_PROVIDER_MOCK_BANK,
            window=SyncWindowRead(date_from=d_from, date_to=d_to),
            status=sync_status,
            accounts=acc_results,
            totals=SyncTotalsRead(
                fetched=total_fetched,
                inserted=imp_res.inserted_rows,
                duplicates=imp_res.duplicate_rows,
                errors=imp_res.error_rows,
            ),
            processed_files_written=True,
            warnings=list(imp_res.warnings or []) + balance_warnings,
        )
    except HTTPException as exc:
        db.rollback()
        if conn is not None:
            try:
                err_code = exc.detail.get("code") if isinstance(exc.detail, dict) else f"HTTP_{exc.status_code}"
                c_row = db.get(IntegrationConnection, conn.id)
                if c_row is not None:
                    c_row.status = INTEGRATION_STATUS_ERROR
                    c_row.last_error_code = str(err_code)[:80]
                    record_event(
                        db,
                        business_id=business_id,
                        event_type="integration.sync.failed",
                        actor_type="user",
                        actor_id=user_id,
                        request_id=request_id,
                        metadata={"provider": INTEGRATION_PROVIDER_MOCK_BANK, "error_code": str(err_code)},
                        commit=False,
                    )
                    db.commit()
            except Exception:
                db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        if conn is not None:
            try:
                c_row = db.get(IntegrationConnection, conn.id)
                if c_row is not None:
                    c_row.status = INTEGRATION_STATUS_ERROR
                    c_row.last_error_code = type(exc).__name__[:80]
                    record_event(
                        db,
                        business_id=business_id,
                        event_type="integration.sync.failed",
                        actor_type="user",
                        actor_id=user_id,
                        request_id=request_id,
                        metadata={"provider": INTEGRATION_PROVIDER_MOCK_BANK, "error_code": type(exc).__name__},
                        commit=False,
                    )
                    db.commit()
            except Exception:
                db.rollback()
        raise
    finally:
        try:
            db.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": lock_key})
        except Exception:
            pass


def get_integration_statuses(
    db: Session,
    *,
    business_id: uuid.UUID,
) -> List[IntegrationStatusRead]:
    conns = list(db.scalars(scoped(IntegrationConnection, business_id)).all())
    acc_count = int(
        db.scalar(
            select(func.count(Account.id)).where(
                Account.business_id == business_id,
                Account.institution_name == "Mock Bank",
            )
        )
        or 0
    )
    if not conns:
        return [
            IntegrationStatusRead(
                provider=INTEGRATION_PROVIDER_MOCK_BANK,
                status="active" if settings.MOCK_BANK_ENABLED else "disabled",
                last_synced_at=None,
                last_batch_id=None,
                account_count=acc_count,
                last_error_code=None,
            )
        ]
    return [
        IntegrationStatusRead(
            provider=c.provider,
            status=c.status,
            last_synced_at=c.last_synced_at,
            last_batch_id=c.last_batch_id,
            account_count=acc_count,
            last_error_code=c.last_error_code,
        )
        for c in conns
    ]
