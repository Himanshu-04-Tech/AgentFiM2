"""
Security Suite 2b: Complete Role x Route Permission Matrix Verification (Day 12).
"""

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select

from backend.database.session import SessionLocal
from backend.main import app
from backend.models import ActionProposal, ImportBatch
from tests.security.permissions import EXCLUDED_ROUTES, PERMISSION_MATRIX

pytestmark = pytest.mark.integration


def test_permission_matrix_matches_all_app_routes():
    """Fail if any registered route is missing from PERMISSION_MATRIX or stale."""
    discovered = set()
    for route in app.routes:
        methods = getattr(route, "methods", None) or set()
        path = getattr(route, "path", None)
        if not path or not methods:
            continue
        for m in methods:
            if m in ("HEAD", "OPTIONS"):
                continue
            pair = (m, path)
            if pair not in EXCLUDED_ROUTES:
                discovered.add(pair)

    missing = discovered - set(PERMISSION_MATRIX.keys())
    extra = set(PERMISSION_MATRIX.keys()) - discovered
    assert not missing, f"Routes missing from permissions.py: {sorted(missing)}"
    assert not extra, f"Stale routes in permissions.py: {sorted(extra)}"


def _format_path(path: str, a: dict) -> str:
    return (
        path.replace("{business_id}", str(a["biz_id"]))
        .replace("{id}", str(a["transaction_id"]))
        .replace("{batch_id}", str(a["batch_id"]))
        .replace("{conversation_id}", str(a["conversation_id"]))
        .replace("{proposal_id}", str(a["proposal_id"]))
        .replace("{outbox_id}", str(a["outbox_id"]))
        .replace("{import_type}", "transactions")
    )


def test_role_x_route_matrix_enforcement_and_no_side_effects(sec_tenants):
    client: TestClient = sec_tenants["client"]
    a = sec_tenants["A"]

    db = SessionLocal()
    try:
        before_props = int(db.scalar(select(func.count(ActionProposal.id)).where(ActionProposal.business_id == a["biz_id"])) or 0)
        before_batches = int(db.scalar(select(func.count(ImportBatch.id)).where(ImportBatch.business_id == a["biz_id"])) or 0)
    finally:
        db.close()

    for (method, path), expected in PERMISSION_MATRIX.items():
        url = _format_path(path, a)
        # Use /invoices/{id} with invoice_id or /expenses/{id} with expense_id
        if "{id}" in path and "invoices" in path:
            url = path.replace("{id}", str(a["invoice_id"]))
        elif "{id}" in path and "expenses" in path:
            url = path.replace("{id}", str(a["expense_id"]))

        for actor in ("anonymous", "viewer"):
            hdrs = {} if actor == "anonymous" else a["users"][actor]["headers"]
            exp_val = expected[actor]
            # Send minimal JSON for POST/PATCH so validation doesn't mask 401/403
            kwargs = {}
            if method == "POST" and "chat" in path:
                kwargs["json"] = {"message": "hello"}
            elif method == "PATCH":
                kwargs["json"] = {"title": "updated"}
            elif method == "POST" and "sync" in path:
                kwargs["json"] = {"days_back": 1}

            res = client.request(method, url, headers=hdrs, **kwargs)
            if exp_val == 401:
                assert res.status_code == 401, f"{actor} {method} {path} -> {res.status_code}"
            elif exp_val == 403:
                assert res.status_code == 403, f"{actor} {method} {path} -> {res.status_code}"
            else:
                assert res.status_code not in (401, 403), f"{actor} {method} {path} -> {res.status_code}"

    # Verify denied writes left DB unchanged
    db = SessionLocal()
    try:
        after_props = int(db.scalar(select(func.count(ActionProposal.id)).where(ActionProposal.business_id == a["biz_id"])) or 0)
        after_batches = int(db.scalar(select(func.count(ImportBatch.id)).where(ImportBatch.business_id == a["biz_id"])) or 0)
        assert after_props == before_props
        assert after_batches == before_batches
    finally:
        db.close()
