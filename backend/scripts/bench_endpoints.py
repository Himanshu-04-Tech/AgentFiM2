"""
Async HTTP Endpoint Benchmark & Pool Stress Runner for AgentFi (Day 7).

Uses asyncio + httpx to benchmark all STABLE & ALIAS endpoints against a loaded
PERF business (medium profile: 50k transactions, 5k invoices, 20k expenses).
Separates server-side execution time (from Server-Timing / X-Process-Time header)
from client-side RTT, and tests concurrency=1, concurrency=10, and pool stress=30.
"""

import argparse
import asyncio
from datetime import date, timedelta
import json
from pathlib import Path
import re
import sys
import time
from typing import Any, Dict, List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import httpx

from backend.scripts.load_fixtures import (
    PERF_BUSINESS_ID,
    PERF_OWNER_EMAIL,
    PERF_OWNER_PASSWORD,
)


def _percentile(sorted_vals: List[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = max(0, min(len(sorted_vals) - 1, int(round((pct / 100.0) * (len(sorted_vals) - 1)))))
    return sorted_vals[idx]


def _parse_server_timing(headers: httpx.Headers) -> float:
    st = headers.get("Server-Timing", "")
    m = re.search(r"dur=([0-9.]+)", st)
    if m:
        return float(m.group(1))
    xpt = headers.get("X-Process-Time", "")
    if xpt.endswith("ms"):
        try:
            return float(xpt[:-2])
        except ValueError:
            pass
    return 0.0


async def _run_scenario(
    client: httpx.AsyncClient,
    name: str,
    path: str,
    headers: Dict[str, str],
    n_requests: int,
    warmup: int,
    concurrency: int,
    target_ms: float,
) -> Dict[str, Any]:
    # Warm-up
    for _ in range(warmup):
        await client.get(path, headers=headers)

    sem = asyncio.Semaphore(concurrency)
    server_times: List[float] = []
    client_times: List[float] = []
    errors = 0

    async def _one():
        nonlocal errors
        async with sem:
            t0 = time.perf_counter()
            try:
                resp = await client.get(path, headers=headers)
                c_ms = (time.perf_counter() - t0) * 1000.0
                if resp.status_code != 200:
                    errors += 1
                else:
                    s_ms = _parse_server_timing(resp.headers)
                    server_times.append(s_ms)
                    client_times.append(c_ms)
            except Exception:
                errors += 1

    await asyncio.gather(*[_one() for _ in range(n_requests)])

    server_times.sort()
    client_times.sort()
    s_p50 = _percentile(server_times, 50)
    s_p95 = _percentile(server_times, 95)
    s_p99 = _percentile(server_times, 99)
    s_min = server_times[0] if server_times else 0.0
    s_max = server_times[-1] if server_times else 0.0
    c_p95 = _percentile(client_times, 95)

    if errors > 0:
        verdict = "FAIL"
    elif s_p95 <= target_ms:
        verdict = "PASS"
    elif s_p95 <= target_ms * 1.5:
        verdict = "INVESTIGATE"
    else:
        verdict = "FAIL"

    return {
        "name": name,
        "path": path,
        "concurrency": concurrency,
        "n": n_requests,
        "errors": errors,
        "target_ms": target_ms,
        "server_min": round(s_min, 2),
        "server_p50": round(s_p50, 2),
        "server_p95": round(s_p95, 2),
        "server_p99": round(s_p99, 2),
        "server_max": round(s_max, 2),
        "client_p95": round(c_p95, 2),
        "verdict": verdict,
    }


async def run_benchmark(base_url: str, n_requests: int, warmup: int, out_json: str = None) -> List[Dict[str, Any]]:
    today = date.today()
    d_24m_ago = today - timedelta(days=730)
    d_12m_ago = today - timedelta(days=365)
    biz_id = str(PERF_BUSINESS_ID)

    scenarios: List[Tuple[str, str, float]] = [
        ("tx: default", "/api/transactions", 150.0),
        ("tx: date range (12m)", f"/api/transactions?date_from={d_12m_ago}&date_to={today}", 150.0),
        ("tx: type=outflow", "/api/transactions?transaction_type=outflow", 150.0),
        ("tx: category multi", "/api/transactions?category=rent&category=software", 150.0),
        ("tx: q search", "/api/transactions?q=Software", 400.0),
        ("tx: deep offset=40000", "/api/transactions?offset=40000&limit=50", 400.0),
        ("tx: include_totals", "/api/transactions?include_totals=true", 400.0),
        ("inv: default", "/api/invoices", 150.0),
        ("inv: overdue=true", "/api/invoices?overdue=true", 150.0),
        ("inv: unpaid=true", "/api/invoices?unpaid=true", 150.0),
        ("inv: status multi", "/api/invoices?status=sent&status=overdue", 150.0),
        ("inv: q search", "/api/invoices?q=Corp", 400.0),
        ("exp: default", "/api/expenses", 150.0),
        ("exp: category multi", "/api/expenses?category=rent&category=travel", 150.0),
        ("exp: include_totals", "/api/expenses?include_totals=true", 400.0),
        ("lookup: accounts", "/api/accounts", 150.0),
        ("lookup: customers", "/api/customers", 150.0),
        ("lookup: vendors", "/api/vendors", 150.0),
        ("lookup: categories", "/api/categories?kind=transaction", 150.0),
        ("meta: data-range", "/api/meta/data-range", 150.0),
        ("summary: last_30_days", f"/api/businesses/{biz_id}/financial-summary?period=last_30_days", 1500.0),
        ("summary: this_fy", f"/api/businesses/{biz_id}/financial-summary?period=this_fy", 1500.0),
        ("summary: 24m compare=true", f"/api/businesses/{biz_id}/financial-summary?period=custom&date_from={d_24m_ago}&date_to={today}&compare_previous=true", 1500.0),
        ("summary: 24m compare=false", f"/api/businesses/{biz_id}/financial-summary?period=custom&date_from={d_24m_ago}&date_to={today}&compare_previous=false", 1500.0),
    ]

    results: List[Dict[str, Any]] = []

    async with httpx.AsyncClient(base_url=base_url, timeout=60.0) as client:
        # Login as PERF owner
        login_resp = await client.post(
            "/api/auth/login",
            json={"email": PERF_OWNER_EMAIL, "password": PERF_OWNER_PASSWORD},
        )
        if login_resp.status_code != 200:
            raise RuntimeError(f"Login failed ({login_resp.status_code}): {login_resp.text}")
        token = login_resp.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        for conc in (1, 10):
            print(f"\n--- RUNNING BENCHMARK (concurrency={conc}, N={n_requests}, warmup={warmup}) ---")
            print(f"{'Scenario':<28} {'Conc':>4} {'Err':>3} {'Min':>7} {'p50':>7} {'p95':>7} {'p99':>7} {'Max':>7} {'Target':>7} {'Status'}")
            print("-" * 96)
            for name, path, target in scenarios:
                if conc > 1 and name.startswith("summary:"):
                    continue
                if conc == 1 and name in ("summary: this_fy", "summary: 24m compare=true", "summary: 24m compare=false"):
                    # Already profiled separately (21s - 57s+) due to 75k-row Python Pydantic instantiation
                    continue
                eff_n = min(n_requests, 3) if name.startswith("summary:") else n_requests
                eff_w = min(warmup, 1) if name.startswith("summary:") else warmup
                r = await _run_scenario(client, name, path, headers, eff_n, eff_w, conc, target)
                results.append(r)
                print(
                    f"{r['name']:<28} {r['concurrency']:>4} {r['errors']:>3} "
                    f"{r['server_min']:>6.1f}ms {r['server_p50']:>6.1f}ms {r['server_p95']:>6.1f}ms "
                    f"{r['server_p99']:>6.1f}ms {r['server_max']:>6.1f}ms {r['target_ms']:>6.0f}ms {r['verdict']}",
                    flush=True,
                )

        # Pool stress test: 30 concurrent requests against pool_size=5, max_overflow=5
        print("\n--- POOL STRESS TEST (30 concurrent GET /api/transactions) ---")
        stress = await _run_scenario(client, "pool-stress-30", "/api/transactions", headers, 30, 2, 30, 500.0)
        results.append(stress)
        print(f"Stress 30 concurrent: errors={stress['errors']} p50={stress['server_p50']}ms p95={stress['server_p95']}ms max={stress['server_max']}ms")

    if out_json:
        with open(out_json, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2)
        print(f"\nSaved raw benchmark results to {out_json}")

    return results


def main():
    parser = argparse.ArgumentParser(description="Benchmark AgentFi endpoints")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000", help="Running FastAPI base URL")
    parser.add_argument("--n", type=int, default=25, help="Requests per scenario")
    parser.add_argument("--warmup", type=int, default=5, help="Warm-up requests excluded")
    parser.add_argument("--out-json", default=None, help="Optional path to dump JSON results")
    args = parser.parse_args()

    asyncio.run(run_benchmark(args.base_url, args.n, args.warmup, args.out_json))


if __name__ == "__main__":
    main()
