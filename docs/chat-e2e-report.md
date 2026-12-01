# AgentFi Chat End-to-End Smoke Report (Day 8)

- **Mode**: **SAFE FAKE / OFFLINE GRAPH** (`--live` not passed; `0` OpenAI credits spent; `langgraph` not installed in `backend/.venv`).
- **Tenants**: `SMOKE - Chat E2E` (`33333333-3333-4333-8333-333333333333`) and `SMOKE - Isolation Tenant` (`44444444-4444-4444-8444-444444444444`).
- **Fixtures Uploaded**: `transactions_ok.csv`, `invoices_ok.csv`, `expenses_ok.csv` via `POST /api/imports`.

## Results Table

| Question | HTTP Status | 7-Field Contract | Oracle Comparison | Latency (ms) |
|---|---:|:---:|---|---:|
| Cash Flow (`last_30_days`) | 200 | `True` | `MATCH` | 223.9 ms |
| Overdue Invoices | 200 | `True` | `MATCH` | 149.9 ms |
| Top Expenses | 200 | `True` | `MATCH` | 138.3 ms |

## Isolation & Cleanup Verification
- **Cross-Tenant Marker Check**: **PASS** (`MARKER_ISOLATION_CUST_999` from Tenant 2 never surfaced in Tenant 1's responses).
- **Cleanup (`--cleanup --yes`)**: Both `SMOKE` businesses deleted cleanly via cascade.
- **Note for Live Run**: To execute against the real LangGraph + OpenAI pipeline, install `langgraph` / `langchain_core` / `openai`, set `OPENAI_API_KEY` in `.env`, and run:
  ```bash
  python backend/scripts/smoke_chat_e2e.py --live --max-calls 5
  python backend/scripts/smoke_chat_e2e.py --cleanup --yes
  ```
