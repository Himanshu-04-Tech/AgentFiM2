"""
Security Suite 2c: Cross-Tenant Isolation, IDOR, Mass Assignment & Path/Header Tricks (Day 12).
"""

import uuid

from fastapi.testclient import TestClient
import pytest

from backend.services.processed_store import sync_processed_transactions
from tests.security.conftest import SEC_B_ID

pytestmark = pytest.mark.integration

NONEXISTENT_UUID = uuid.UUID("99999999-9999-4999-8999-999999999999")


def test_idor_across_all_id_routes_and_filters(sec_tenants):
    client: TestClient = sec_tenants["client"]
    a = sec_tenants["A"]
    b = sec_tenants["B"]
    hdr_a = a["users"]["owner"]["headers"]

    # 1. Detail/write routes with SEC_B IDs must return 404 identical to nonexistent UUID
    id_routes = [
        ("GET", f"/api/transactions/{b['transaction_id']}", f"/api/transactions/{NONEXISTENT_UUID}"),
        ("GET", f"/api/invoices/{b['invoice_id']}", f"/api/invoices/{NONEXISTENT_UUID}"),
        ("GET", f"/api/expenses/{b['expense_id']}", f"/api/expenses/{NONEXISTENT_UUID}"),
        ("GET", f"/api/imports/{b['batch_id']}", f"/api/imports/{NONEXISTENT_UUID}"),
        ("GET", f"/api/imports/{b['batch_id']}/errors", f"/api/imports/{NONEXISTENT_UUID}/errors"),
        ("GET", f"/api/conversations/{b['conversation_id']}", f"/api/conversations/{NONEXISTENT_UUID}"),
        ("DELETE", f"/api/conversations/{b['conversation_id']}", f"/api/conversations/{NONEXISTENT_UUID}"),
        ("GET", f"/api/action-proposals/{b['proposal_id']}", f"/api/action-proposals/{NONEXISTENT_UUID}"),
        ("POST", f"/api/action-proposals/{b['proposal_id']}/approve", f"/api/action-proposals/{NONEXISTENT_UUID}/approve"),
        ("POST", f"/api/action-proposals/{b['proposal_id']}/reject", f"/api/action-proposals/{NONEXISTENT_UUID}/reject"),
        ("POST", f"/api/action-proposals/{b['proposal_id']}/cancel", f"/api/action-proposals/{NONEXISTENT_UUID}/cancel"),
        ("POST", f"/api/action-proposals/{b['proposal_id']}/execute", f"/api/action-proposals/{NONEXISTENT_UUID}/execute"),
        ("GET", f"/api/email-outbox/{b['outbox_id']}", f"/api/email-outbox/{NONEXISTENT_UUID}"),
    ]
    for method, b_url, non_url in id_routes:
        rb = client.request(method, b_url, headers=hdr_a)
        rn = client.request(method, non_url, headers=hdr_a)
        assert rb.status_code == 404, f"{method} {b_url} returned {rb.status_code}"
        assert rn.status_code == 404
        assert rb.json().get("error", {}).get("code") == rn.json().get("error", {}).get("code")

    # 2. Mismatching path business_id -> 403
    for path in (
        f"/api/businesses/{SEC_B_ID}/transactions",
        f"/api/businesses/{SEC_B_ID}/invoices",
        f"/api/businesses/{SEC_B_ID}/expenses",
        f"/api/businesses/{SEC_B_ID}/financial-summary",
    ):
        assert client.get(path, headers=hdr_a).status_code == 403

    # 3. List endpoints & ID filters never leak SEC_B marker
    marker_b = b["marker"]
    for url in (
        "/api/transactions",
        f"/api/transactions?account_id={b['account_id']}",
        "/api/invoices",
        f"/api/invoices?customer_id={b['customer_id']}",
        "/api/expenses",
        f"/api/expenses?vendor_id={b['vendor_id']}&account_id={b['account_id']}",
        "/api/accounts",
        "/api/customers",
        "/api/vendors",
        "/api/categories?kind=transaction",
        "/api/meta/data-range",
        "/api/financial-summary",
        "/api/imports",
        "/api/conversations",
        "/api/action-proposals",
        f"/api/action-proposals?related_entity_id={b['invoice_id']}",
        "/api/audit-events",
        f"/api/audit-events?proposal_id={b['proposal_id']}",
        "/api/integrations/status",
        "/api/email-outbox",
        f"/api/email-outbox?invoice_id={b['invoice_id']}&proposal_id={b['proposal_id']}",
    ):
        res = client.get(url, headers=hdr_a)
        assert res.status_code == 200, f"{url} -> {res.status_code}"
        assert marker_b not in res.text, f"Cross-tenant marker leaked in {url}"


def test_mass_assignment_header_tricks_and_alias_routes(sec_tenants):
    client: TestClient = sec_tenants["client"]
    a = sec_tenants["A"]
    b = sec_tenants["B"]
    hdr_a = a["users"]["owner"]["headers"]

    # Mass assignment rejected (422)
    assert client.post(
        "/api/chat",
        headers=hdr_a,
        json={"message": "hi", "business_id": str(SEC_B_ID)},
    ).status_code == 422

    assert client.post(
        f"/api/action-proposals/{a['proposal_id']}/approve",
        headers=hdr_a,
        json={"note": "ok", "status": "executed", "decided_by": str(b["users"]["owner"]["id"])},
    ).status_code == 422

    assert client.post(
        "/api/integrations/mock-bank/sync",
        headers=hdr_a,
        json={"days_back": 1, "business_id": str(SEC_B_ID)},
    ).status_code == 422

    # Header spoofing ignored
    spoof_hdrs = {
        **hdr_a,
        "X-Business-Id": str(SEC_B_ID),
        "X-Forwarded-For": "127.0.0.1",
        "X-HTTP-Method-Override": "DELETE",
    }
    r = client.get("/api/transactions", headers=spoof_hdrs)
    assert r.status_code == 200
    assert b["marker"] not in r.text

    # Hidden alias enforces same RBAC as /api/integrations/mock-bank/sync
    assert client.post("/integrations/mock-bank/sync", headers=a["users"]["viewer"]["headers"], json={}).status_code == 403
    assert client.post("/integrations/mock-bank/sync", json={}).status_code == 401
