"""
Shared Security Test Harness & Fixtures (Day 12).

Creates two isolated tenants (SEC_A and SEC_B) with fixed UUID constants,
owner/admin/viewer/disabled users, and one resource of EVERY business-owned type
tagged with unique marker strings. Cleans up ONLY SEC_A and SEC_B afterwards.
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import shutil
import uuid

from fastapi.testclient import TestClient
from jose import jwt
import pytest
from sqlalchemy import text

from backend.auth.security import create_access_token, hash_password
from backend.core.config import settings
from backend.database.session import SessionLocal
from backend.main import app
from backend.models import (
    Account,
    ActionProposal,
    AuditEvent,
    Business,
    Conversation,
    ConversationMessage,
    Customer,
    EmailOutbox,
    Expense,
    ImportBatch,
    ImportRowError,
    IntegrationConnection,
    Invoice,
    Transaction,
    User,
    Vendor,
)
from backend.services.proposal_validation import compute_payload_sha256

SEC_A_ID = uuid.UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1")
SEC_B_ID = uuid.UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb2")
ALLOWED_SEC_IDS = frozenset({SEC_A_ID, SEC_B_ID})
SEC_PASSWORD = "SecTestPassword123!"


def make_token(user_id: uuid.UUID, business_id: uuid.UUID, role: str, **overrides) -> str:
    now = datetime.now(timezone.utc)
    claims = {
        "sub": str(user_id),
        "business_id": str(business_id),
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=30)).timestamp()),
    }
    claims.update(overrides)
    return jwt.encode(claims, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def forge_token(kind: str, *, user_id: uuid.UUID, business_id: uuid.UUID, role: str = "owner") -> str:
    now = datetime.now(timezone.utc)
    base = {
        "sub": str(user_id),
        "business_id": str(business_id),
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=30)).timestamp()),
    }
    if kind == "alg_none":
        import base64, json
        h = base64.urlsafe_b64encode(b'{"alg":"none","typ":"JWT"}').rstrip(b"=").decode()
        p = base64.urlsafe_b64encode(json.dumps(base).encode()).rstrip(b"=").decode()
        return f"{h}.{p}."
    if kind == "wrong_secret":
        return jwt.encode(base, "wrong-secret-key-000000000000000000000", algorithm="HS256")
    if kind == "expired":
        base["exp"] = int((now - timedelta(minutes=5)).timestamp())
        return jwt.encode(base, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    if kind == "future_nbf":
        base["nbf"] = int((now + timedelta(hours=2)).timestamp())
        return jwt.encode(base, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    if kind == "bad_sub":
        base["sub"] = "not-a-uuid"
        return jwt.encode(base, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    if kind == "bad_role":
        base["role"] = "superadmin"
        return jwt.encode(base, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    if kind == "stripped_sig":
        tok = jwt.encode(base, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
        return ".".join(tok.split(".")[:2]) + "."
    if kind == "tampered_payload":
        import base64, json
        tok = jwt.encode(base, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
        h, _, s = tok.split(".")
        tampered = dict(base, role="owner", business_id=str(SEC_B_ID))
        p = base64.urlsafe_b64encode(json.dumps(tampered).encode()).rstrip(b"=").decode()
        return f"{h}.{p}.{s}"
    raise ValueError(f"Unknown forge kind: {kind}")


def _cleanup_sec_tenants():
    db = SessionLocal()
    try:
        for bid in ALLOWED_SEC_IDS:
            assert bid in ALLOWED_SEC_IDS
            db.execute(text("DELETE FROM businesses WHERE id = :bid"), {"bid": bid})
        db.commit()
    finally:
        db.close()
    for bid in ALLOWED_SEC_IDS:
        proc_dir = Path("data") / "processed" / str(bid)
        if proc_dir.exists():
            shutil.rmtree(proc_dir, ignore_errors=True)


def _seed_sec_tenant(db, bid: uuid.UUID, tag: str) -> dict:
    marker = f"SEC_MARKER_{tag}"
    biz = Business(id=bid, name=f"SecTest {marker}", country="IN", currency="INR", timezone="Asia/Kolkata")
    db.add(biz)
    db.flush()

    users = {}
    for role in ("owner", "admin", "viewer"):
        uid = uuid.uuid5(bid, f"sec-{role}")
        db.add(
            User(
                id=uid,
                business_id=bid,
                email=f"sec_{tag.lower()}_{role}@example.com",
                password_hash=hash_password(SEC_PASSWORD),
                full_name=f"{marker} {role}",
                role=role,
                is_active=True,
            )
        )
        tok = create_access_token(subject=str(uid), business_id=str(bid), role=role)
        users[role] = {"id": uid, "token": tok, "headers": {"Authorization": f"Bearer {tok}"}}

    dis_uid = uuid.uuid5(bid, "sec-disabled")
    db.add(
        User(
            id=dis_uid,
            business_id=bid,
            email=f"sec_{tag.lower()}_disabled@example.com",
            password_hash=hash_password(SEC_PASSWORD),
            full_name=f"{marker} disabled",
            role="owner",
            is_active=False,
        )
    )
    dis_tok = create_access_token(subject=str(dis_uid), business_id=str(bid), role="owner")
    users["disabled"] = {"id": dis_uid, "token": dis_tok, "headers": {"Authorization": f"Bearer {dis_tok}"}}

    acc = Account(id=uuid.uuid5(bid, "sec-acc"), business_id=bid, name=f"Acc {marker}", account_type="bank", currency="INR", current_balance=Decimal("10000.00"))
    cust = Customer(id=uuid.uuid5(bid, "sec-cust"), business_id=bid, name=f"Cust {marker}", email=f"cust_{tag.lower()}@example.com")
    vend = Vendor(id=uuid.uuid5(bid, "sec-vend"), business_id=bid, name=f"Vend {marker}", email=f"vend_{tag.lower()}@example.com")
    db.add_all([acc, cust, vend])
    db.flush()

    txn = Transaction(
        id=uuid.uuid5(bid, "sec-txn"),
        business_id=bid,
        account_id=acc.id,
        transaction_date=date(2026, 11, 1),
        transaction_type="inflow",
        amount=Decimal("500.00"),
        currency="INR",
        description=f"Txn {marker}",
        category=f"Cat_{marker}",
        counterparty=f"Cpty_{marker}",
        source_dataset="sec_test",
        source_record_id=f"sec_txn_{tag}",
    )
    inv = Invoice(
        id=uuid.uuid5(bid, "sec-inv"),
        business_id=bid,
        customer_id=cust.id,
        invoice_number=f"INV-{marker}",
        invoice_date=date(2026, 10, 1),
        due_date=date(2026, 10, 15),
        amount_total=Decimal("1500.00"),
        amount_paid=Decimal("500.00"),
        currency="INR",
        status="overdue",
    )
    exp = Expense(
        id=uuid.uuid5(bid, "sec-exp"),
        business_id=bid,
        vendor_id=vend.id,
        account_id=acc.id,
        expense_date=date(2026, 11, 2),
        category=f"ExpCat_{marker}",
        amount=Decimal("250.00"),
        currency="INR",
        description=f"Exp {marker}",
        source_dataset="sec_test",
        source_record_id=f"sec_exp_{tag}",
    )
    batch = ImportBatch(
        id=uuid.uuid5(bid, "sec-batch"),
        business_id=bid,
        created_by=users["owner"]["id"],
        import_type="transactions",
        source_dataset="sec_test",
        original_filename=f"{marker}.csv",
        file_size_bytes=128,
        file_sha256=uuid.uuid5(bid, "sec-sha").hex * 2,
        status="completed_with_errors",
        total_rows=2,
        inserted_rows=1,
        error_rows=1,
    )
    db.add_all([txn, inv, exp, batch])
    db.flush()

    db.add(
        ImportRowError(
            id=uuid.uuid5(bid, "sec-err"),
            batch_id=batch.id,
            business_id=bid,
            row_number=2,
            field="amount",
            code="INVALID_AMOUNT",
            message=f"Err {marker}",
            raw_row={"raw": marker},
        )
    )

    conv = Conversation(
        id=uuid.uuid5(bid, "sec-conv"),
        business_id=bid,
        user_id=users["owner"]["id"],
        title=f"Conv {marker}",
        status="idle",
        message_count=1,
    )
    db.add(conv)
    db.flush()
    db.add(
        ConversationMessage(
            id=uuid.uuid5(bid, "sec-cmsg"),
            business_id=bid,
            conversation_id=conv.id,
            seq=1,
            role="user",
            content=f"Msg {marker}",
            outcome="ok",
        )
    )

    payload_dict = {
        "invoice_id": str(inv.id),
        "to_email": cust.email,
        "subject": f"Subj {marker}",
        "body": f"Body {marker}",
    }
    prop = ActionProposal(
        id=uuid.uuid5(bid, "sec-prop"),
        business_id=bid,
        created_by_agent="action_planner",
        requested_by=users["owner"]["id"],
        action_type="invoice_reminder_email",
        title=f"Prop {marker}",
        rationale=f"Rat {marker}",
        payload=payload_dict,
        payload_sha256=compute_payload_sha256(payload_dict),
        risk_level="medium",
        requires_approval=True,
        related_entity_type="invoice",
        related_entity_id=inv.id,
        status="pending",
        expires_at=datetime.now(timezone.utc) + timedelta(days=7),
    )
    db.add(prop)
    db.flush()

    outbox = EmailOutbox(
        id=uuid.uuid5(bid, "sec-outbox"),
        business_id=bid,
        proposal_id=None,
        invoice_id=inv.id,
        customer_id=cust.id,
        provider="outbox",
        to_email=cust.email,
        subject=f"Outbox {marker}",
        body=f"Outbox body {marker}",
        status="sent",
        attempts=1,
    )
    conn = IntegrationConnection(
        id=uuid.uuid5(bid, "sec-conn"),
        business_id=bid,
        provider="mock_bank",
        status="active",
        cursor={},
    )
    audit = AuditEvent(
        id=uuid.uuid5(bid, "sec-audit"),
        business_id=bid,
        actor_type="user",
        actor_id=users["owner"]["id"],
        event_type="sec_test.seeded",
        entity_type="business",
        entity_id=str(bid),
        metadata_json={"marker": marker},
    )
    db.add_all([outbox, conn, audit])
    db.flush()

    return {
        "biz_id": bid,
        "marker": marker,
        "users": users,
        "account_id": acc.id,
        "customer_id": cust.id,
        "vendor_id": vend.id,
        "transaction_id": txn.id,
        "invoice_id": inv.id,
        "expense_id": exp.id,
        "batch_id": batch.id,
        "conversation_id": conv.id,
        "proposal_id": prop.id,
        "outbox_id": outbox.id,
    }


@pytest.fixture(scope="module")
def sec_tenants():
    _cleanup_sec_tenants()
    db = SessionLocal()
    try:
        a = _seed_sec_tenant(db, SEC_A_ID, "SEC_A")
        b = _seed_sec_tenant(db, SEC_B_ID, "SEC_B")
        db.commit()
    finally:
        db.close()

    try:
        yield {"A": a, "B": b, "client": TestClient(app)}
    finally:
        _cleanup_sec_tenants()
