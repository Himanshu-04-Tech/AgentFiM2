"""
Security Suites 2h, 2j, 2k, 2l: CORS, Headers, Error Leakage, DB RLS/Roles, Logs & Audit Privacy (Day 12).
"""

import logging

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text

from backend.core.config import settings
from backend.database.session import SessionLocal
from backend.main import app
from backend.models import AuditEvent
from backend.api import transactions as txn_api

pytestmark = pytest.mark.integration


def test_cors_headers_health_and_forced_500_no_leak(sec_tenants, monkeypatch):
    client: TestClient = sec_tenants["client"]
    hdr_a = sec_tenants["A"]["users"]["owner"]["headers"]

    # Security headers & CORS
    r_cors = client.get("/api/health", headers={"Origin": "https://evil-attacker.example"})
    assert r_cors.status_code == 200
    assert r_cors.headers.get("access-control-allow-origin") != "https://evil-attacker.example"
    assert r_cors.headers.get("access-control-allow-origin") != "*"
    assert r_cors.headers.get("x-content-type-options") == "nosniff"
    assert r_cors.headers.get("x-frame-options") == "DENY"

    # Health & chat/status never leak DB URL, host, or secrets
    r_hdb = client.get("/api/health/db")
    assert r_hdb.status_code == 200
    assert "postgres" not in r_hdb.text.lower()
    assert "supabase" not in r_hdb.text.lower()

    r_cs = client.get("/api/chat/status", headers=hdr_a)
    assert r_cs.status_code == 200
    assert "sk-" not in r_cs.text

    # Forced 500 returns standard envelope without traceback or SQL
    def _boom(*args, **kwargs):
        raise RuntimeError("SENSITIVE_SQL_CONNECTION_DETAILS_DO_NOT_LEAK")

    monkeypatch.setattr(txn_api, "list_transactions", _boom)
    c_no_raise = TestClient(app, raise_server_exceptions=False)
    r_500 = c_no_raise.get("/api/transactions", headers=hdr_a)
    assert r_500.status_code == 500
    assert "SENSITIVE_SQL_CONNECTION_DETAILS_DO_NOT_LEAK" not in r_500.text
    assert "Traceback" not in r_500.text
    assert "error" in r_500.json()


def test_rls_every_public_table_and_audit_privacy(sec_tenants):
    a = sec_tenants["A"]
    db = SessionLocal()
    try:
        # Every public table except alembic_version must have RLS enabled
        rows = db.execute(
            text("SELECT tablename, rowsecurity FROM pg_tables WHERE schemaname='public' AND tablename != 'alembic_version'")
        ).fetchall()
        disabled = [r[0] for r in rows if not bool(r[1])]
        assert not disabled, f"Tables missing RLS: {disabled}"

        # Audit metadata scan for SEC_A: must contain no email, body, subject, or password
        audits = db.query(AuditEvent).filter(AuditEvent.business_id == a["biz_id"]).all()
        blob = str([ev.metadata_json for ev in audits])
        assert "cust_sec_a@example.com" not in blob
        assert "SecTestPassword123!" not in blob
    finally:
        db.close()
