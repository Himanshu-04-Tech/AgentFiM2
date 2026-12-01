"""
Day 7 Performance Regression & Concurrency Integration Tests.

Guards against:
1. N+1 query regressions on list endpoints (statement count stays constant between limit=10 and limit=100).
2. Accidental full-table-scan disasters (server-side Server-Timing < 2000ms).
3. Concurrent CSV import races (3 simultaneous imports on same business + 3 on different businesses).
"""

from concurrent.futures import ThreadPoolExecutor
import io
import re
import uuid
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text

from backend.database.session import SessionLocal, engine
from backend.main import app
from backend.models import Transaction

pytestmark = pytest.mark.integration


def _register_owner(client: TestClient, suffix: str):
    email = f"perf_reg_{suffix}_{uuid.uuid4().hex[:6]}@example.com"
    pwd = "Password123!"
    res = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": pwd,
            "full_name": f"Perf Reg {suffix}",
            "business_name": f"Perf Reg Biz {suffix}",
            "country": "IN",
            "currency": "INR",
        },
    )
    assert res.status_code == 201
    biz_id = res.json()["business_id"]
    tok = client.post("/api/auth/login", json={"email": email, "password": pwd}).json()["access_token"]
    return tok, biz_id


def _parse_server_timing_ms(resp) -> float:
    st = resp.headers.get("Server-Timing", "")
    m = re.search(r"dur=([0-9.]+)", st)
    return float(m.group(1)) if m else 0.0


def test_list_endpoints_constant_query_count_and_sanity_timing():
    """
    Statement-count guard: SQL query count must NOT grow between limit=10 and limit=100.
    Also asserts server-side timing < 2000ms.
    """
    client = TestClient(app)
    token, _ = _register_owner(client, "stmt")
    headers = {"Authorization": f"Bearer {token}"}

    # Warm up auth cache
    assert client.get("/api/transactions?limit=10", headers=headers).status_code == 200

    for endpoint in ("/api/transactions", "/api/invoices", "/api/expenses"):
        queries = []

        def _listener(conn, cursor, statement, parameters, context, executemany):
            queries.append(statement)

        event.listen(engine, "before_cursor_execute", _listener)
        try:
            queries.clear()
            r10 = client.get(f"{endpoint}?limit=10", headers=headers)
            assert r10.status_code == 200
            count_10 = len([q for q in queries if "SELECT" in q.upper()])

            queries.clear()
            r100 = client.get(f"{endpoint}?limit=100", headers=headers)
            assert r100.status_code == 200
            count_100 = len([q for q in queries if "SELECT" in q.upper()])

            assert count_100 == count_10, f"{endpoint}: query count grew from {count_10} (limit=10) to {count_100} (limit=100)"
            assert _parse_server_timing_ms(r100) < 2000.0
        finally:
            event.remove(engine, "before_cursor_execute", _listener)


def test_concurrent_csv_imports_same_and_different_businesses():
    """
    Concurrency test: 3 simultaneous CSV imports for the SAME business (different files)
    and 3 for DIFFERENT businesses. Verifies zero lost rows, zero duplicates, and batch math.
    """
    client = TestClient(app)
    tok_main, biz_main = _register_owner(client, "conc_main")
    others = [_register_owner(client, f"conc_other_{i}") for i in range(3)]

    def _make_csv(prefix: str, n_rows: int = 5) -> bytes:
        lines = ["transaction_date,amount,transaction_type,currency,category,description,source_record_id"]
        for i in range(n_rows):
            lines.append(f"2026-11-01,{100 + i}.00,inflow,INR,sales,{prefix}_row_{i},{prefix}_{i}")
        return ("\n".join(lines) + "\n").encode("utf-8")

    def _upload(tok: str, fname: str, prefix: str):
        c = TestClient(app)
        return c.post(
            "/api/imports",
            headers={"Authorization": f"Bearer {tok}"},
            data={"import_type": "transactions", "source_dataset": f"conc_{prefix}"},
            files={"file": (fname, io.BytesIO(_make_csv(prefix, 5)), "text/csv")},
        )

    tasks = [
        (tok_main, "m1.csv", "m1"),
        (tok_main, "m2.csv", "m2"),
        (tok_main, "m3.csv", "m3"),
        (others[0][0], "o0.csv", "o0"),
        (others[1][0], "o1.csv", "o1"),
        (others[2][0], "o2.csv", "o2"),
    ]

    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(_upload, tok, fn, pfx) for tok, fn, pfx in tasks]
        responses = [f.result() for f in futures]

    for resp in responses:
        assert resp.status_code == 201, f"Concurrent import failed: {resp.text}"
        body = resp.json()
        assert body["inserted_rows"] == 5
        assert body["error_rows"] == 0

    # Verify all 15 rows landed for biz_main and 5 each for others
    db = SessionLocal()
    try:
        cnt_main = db.execute(
            text("SELECT COUNT(*) FROM transactions WHERE business_id = :b"),
            {"b": uuid.UUID(biz_main)},
        ).scalar()
        assert cnt_main == 15
        for _, biz_o in others:
            cnt_o = db.execute(
                text("SELECT COUNT(*) FROM transactions WHERE business_id = :b"),
                {"b": uuid.UUID(biz_o)},
            ).scalar()
            assert cnt_o == 5
    finally:
        db.close()
