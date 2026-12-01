"""
Unit tests for Day 11 Integrations (Mock Bank Generator/Adapter & Email Policy/Builder).
No database or network connections required.
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import MagicMock
import uuid

import pytest

from backend.core.config import settings
from backend.integrations.email.provider import (
    PreparedEmail,
    SendResult,
    build_mime_email,
    sanitize_email_body,
)
from backend.integrations.mock_bank.adapter import infer_category, map_feeds_to_canonical_csv
from backend.integrations.mock_bank.generator import MOCK_ACCOUNTS_SPEC, generate_account_feed
from backend.schemas.email_outbox import EmailOutboxListItem, mask_email
from backend.services.email_policy import check_email_limits, is_live_email_enabled, is_recipient_allowed


def test_mock_bank_generator_determinism_extension_and_balance(monkeypatch):
    biz_id = uuid.UUID("11111111-1111-4111-8111-111111111111")
    spec = MOCK_ACCOUNTS_SPEC[0]

    f1 = generate_account_feed(
        business_id=biz_id,
        account_key=spec[0],
        account_name=spec[1],
        last4=spec[2],
        opening_balance=spec[3],
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 5),
    )
    f2 = generate_account_feed(
        business_id=biz_id,
        account_key=spec[0],
        account_name=spec[1],
        last4=spec[2],
        opening_balance=spec[3],
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 5),
    )
    assert f1.rows == f2.rows
    assert f1.closing_balance == f1.opening_balance + sum((r.signed_amount for r in f1.rows), Decimal("0.00"))

    # Extending window preserves prefix rows identically
    f_ext = generate_account_feed(
        business_id=biz_id,
        account_key=spec[0],
        account_name=spec[1],
        last4=spec[2],
        opening_balance=spec[3],
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 7),
    )
    assert f_ext.rows[: len(f1.rows)] == f1.rows

    # Fault injection honored ONLY when ENVIRONMENT == 'local'
    monkeypatch.setattr(settings, "ENVIRONMENT", "staging")
    f_stg = generate_account_feed(
        business_id=biz_id,
        account_key=spec[0],
        account_name=spec[1],
        last4=spec[2],
        opening_balance=spec[3],
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 2),
        inject_faults=True,
    )
    assert not any(r.is_faulty for r in f_stg.rows)

    monkeypatch.setattr(settings, "ENVIRONMENT", "local")
    f_loc = generate_account_feed(
        business_id=biz_id,
        account_key=spec[0],
        account_name=spec[1],
        last4=spec[2],
        opening_balance=spec[3],
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 2),
        inject_faults=True,
    )
    assert any(r.is_faulty for r in f_loc.rows)


def test_mock_bank_adapter_canonical_mapping_and_category_map():
    assert infer_category("ACH DR-AMAZON WEB SERVICES-CLOUD") == "software"
    assert infer_category("IMPS-ORANGE REALTY-OFFICE RENT") == "rent"
    assert infer_category("UNKNOWN MERCHANT XYZ") == ""

    biz_id = uuid.uuid4()
    acc_id = uuid.uuid4()
    spec = MOCK_ACCOUNTS_SPEC[0]
    feed = generate_account_feed(
        business_id=biz_id,
        account_key=spec[0],
        account_name=spec[1],
        last4=spec[2],
        opening_balance=spec[3],
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 5),
    )
    csv_bytes, counts = map_feeds_to_canonical_csv(
        feeds=[feed],
        account_id_by_name={spec[1]: acc_id},
        currency="INR",
    )
    text = csv_bytes.decode("utf-8")
    lines = text.strip().splitlines()
    assert lines[0].startswith("transaction_date,transaction_type,amount,")
    assert counts[spec[1]] == len(feed.rows)
    if feed.rows:
        assert f"mockbank:{acc_id}:" in lines[1]


def test_email_builder_sanitization_crlf_links_and_footer():
    body = sanitize_email_body(
        "Hello\x00! Pay at https://evil.example.org/phish or https://pay.agentfi.example/inv",
        business_name="Acme Corp",
        allowed_link_domains=["agentfi.example"],
    )
    assert "\x00" not in body
    assert "https://evil.example.org/phish" not in body
    assert "[link removed]" in body
    assert "https://pay.agentfi.example/inv" in body
    assert "Sent on behalf of Acme Corp via AgentFi" in body

    # CR/LF injection blocked
    with pytest.raises(ValueError):
        build_mime_email(
            PreparedEmail(
                to_email="user@example.com",
                subject="Bad\r\nBcc: evil@example.com",
                body="Plain text",
                from_email="no-reply@agentfi.local",
            )
        )

    mime = build_mime_email(
        PreparedEmail(
            to_email="user@example.com",
            subject="Invoice Reminder",
            body=body,
            from_email="no-reply@agentfi.local",
        )
    )
    assert mime.get_content_type() == "text/plain"
    assert not mime.is_multipart()


def test_two_key_switch_allowlist_masking_and_limits(monkeypatch):
    # Two-key switch truth table
    for mode, live, prov, expected in [
        ("dry_run", False, "outbox", False),
        ("dry_run", True, "smtp", False),
        ("live", False, "smtp", False),
        ("live", True, "outbox", False),
        ("live", True, "smtp", True),
    ]:
        monkeypatch.setattr(settings, "ACTION_EXECUTION_MODE", mode)
        monkeypatch.setattr(settings, "EMAIL_LIVE_ENABLED", live)
        monkeypatch.setattr(settings, "EMAIL_PROVIDER", prov)
        assert is_live_email_enabled() is expected

    # Allowlist matching
    assert is_recipient_allowed("alice@example.com", allowed_patterns=["alice@example.com"], environment="local", live_mode=True)
    assert is_recipient_allowed("bob@trusted.org", allowed_patterns=["@trusted.org"], environment="local", live_mode=True)
    assert not is_recipient_allowed("eve@evil.org", allowed_patterns=["@trusted.org"], environment="local", live_mode=True)
    assert not is_recipient_allowed("anyone@example.com", allowed_patterns=[], environment="local", live_mode=True)

    # Masking
    assert mask_email("john.doe@example.com") == "j***@example.com"
    item = EmailOutboxListItem(
        id=uuid.uuid4(),
        provider="outbox",
        status="sent",
        to_email="finance@customer.example",
        subject="Reminder",
        created_at=datetime.now(timezone.utc),
    )
    assert item.to_email == "f***@customer.example"

    # Limits with mocked DB scalar counts
    db = MagicMock()
    db.scalar.side_effect = [20]  # business daily cap reached
    assert check_email_limits(db, business_id=uuid.uuid4(), invoice_id=uuid.uuid4(), customer_id=uuid.uuid4()) == "EMAIL_LIMIT_REACHED"

    db.scalar.side_effect = [0, 1]  # invoice cooldown hit
    assert check_email_limits(db, business_id=uuid.uuid4(), invoice_id=uuid.uuid4(), customer_id=uuid.uuid4()) == "EMAIL_COOLDOWN"
