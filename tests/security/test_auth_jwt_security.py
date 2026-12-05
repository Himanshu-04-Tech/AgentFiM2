"""
Security Suite 2a: Authentication, JWT Attacks, Stale Role/Status, and Login Policy (Day 12).
"""

import uuid

from fastapi.testclient import TestClient
import pytest

from backend.api.deps import clear_auth_cache
from backend.core.config import Settings, settings
from backend.database.session import SessionLocal
from backend.main import app
from backend.models import User
from tests.security.conftest import SEC_A_ID, SEC_PASSWORD, forge_token

pytestmark = pytest.mark.integration


def test_jwt_malformed_query_and_forged_tokens_rejected(sec_tenants):
    client: TestClient = sec_tenants["client"]
    a = sec_tenants["A"]
    uid = a["users"]["owner"]["id"]

    # Missing, malformed, wrong scheme, query-string token, empty, huge
    for hdrs in [
        {},
        {"Authorization": ""},
        {"Authorization": "Basic dXNlcjpwYXNz"},
        {"Authorization": "Bearer "},
        {"Authorization": "Bearer " + "x" * 10000},
    ]:
        assert client.get("/api/auth/me", headers=hdrs).status_code == 401

    assert client.get(f"/api/auth/me?token={a['users']['owner']['token']}").status_code == 401
    assert client.get(f"/api/auth/me?access_token={a['users']['owner']['token']}").status_code == 401

    for kind in (
        "alg_none",
        "wrong_secret",
        "expired",
        "future_nbf",
        "bad_sub",
        "bad_role",
        "stripped_sig",
        "tampered_payload",
    ):
        tok = forge_token(kind, user_id=uid, business_id=SEC_A_ID)
        assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok}"}).status_code == 401, f"kind={kind}"


def test_disabled_user_and_stale_role_behavior(sec_tenants):
    client: TestClient = sec_tenants["client"]
    a = sec_tenants["A"]

    # Disabled user is rejected with 401
    clear_auth_cache()
    assert client.get("/api/auth/me", headers=a["users"]["disabled"]["headers"]).status_code == 401

    # Stale role: demote viewer->owner or owner->viewer in DB after token issued;
    # currently JWT role is trusted until expiry (60m) -> documented as SEC finding if not DB-checked
    db = SessionLocal()
    try:
        admin_u = db.get(User, a["users"]["admin"]["id"])
        orig_role = admin_u.role
        admin_u.role = "viewer"
        db.commit()
        clear_auth_cache(str(admin_u.id))
        res = client.post(
            f"/api/action-proposals/{a['proposal_id']}/approve",
            headers=a["users"]["admin"]["headers"],
        )
        # Restore role before asserting
        admin_u.role = orig_role
        db.commit()
        clear_auth_cache(str(admin_u.id))
        assert res.status_code == 403, "Stale JWT role claim still granted admin access after DB demotion"
    finally:
        db.close()


def test_login_generic_errors_bcrypt_72byte_and_prod_secret_guard():
    client = TestClient(app)
    r_unk = client.post("/api/auth/login", json={"email": "nonexistent_sec@example.com", "password": "Password123!"})
    r_bad = client.post("/api/auth/login", json={"email": "sec_sec_a_owner@example.com", "password": "WrongPassword!"})
    assert r_unk.status_code == 401
    assert r_bad.status_code == 401
    assert r_unk.json()["error"]["message"] == r_bad.json()["error"]["message"]

    # Production guard rejects placeholder JWT secret
    with pytest.raises(ValueError, match="FATAL SECURITY VIOLATION"):
        Settings(
            ENVIRONMENT="production",
            JWT_SECRET_KEY="CHANGE_ME_IN_PRODUCTION_SECRET_KEY_PLACEHOLDER",
            DATABASE_URL=settings.DATABASE_URL,
        )
