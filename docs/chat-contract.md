# AgentFi Chat API Contract (`POST /api/chat` & `GET /api/chat/status`)

---

## For Member 1 (Next.js Frontend)
- **No Streaming Today**: `POST /api/chat` returns a single JSON object (HTTP 200) once the multi-agent pipeline finishes.
- **Loading & Timeout UX**: Disable the send button while awaiting a response. Set the client fetch timeout slightly above `CHAT_TIMEOUT_SECONDS` (e.g., **65 seconds**).
- **Rendering the 7 Fields**:
  - `summary` (`string`): Primary markdown/prose executive answer shown in the chat bubble.
  - `evidence` (`list[any]`): Structured KPIs/rows/citations — render as a collapsible "Supporting Numbers" card/table.
  - `caveats` (`list[string]`): Warnings or fallback indicators. **If any item starts with `"fallback:"`** (`fallback:fallback_timeout`, `fallback:fallback_busy`, `fallback:fallback_error`, `fallback:fallback_invalid`), show a subtle warning banner with a **"Retry"** button.
  - `recommendations` (`list[string]`): Actionable bullet points.
  - `missing_parts` (`list[string]`): Data gaps or unanswerable sub-questions.
  - `report_type` (`string`): `"daily"` or `"monthly"` badge.
  - `currency` (`string`): ISO-4217 code (default `"INR"`).
- **Handling `429 Too Many Requests`**: Honor the `Retry-After` response header (seconds) and show a friendly cooldown message (`CHAT_RATE_LIMITED` or `CHAT_DAILY_LIMIT`).
- **Stateless Server**: The server does not persist chat turns yet (Day 9). Send up to 20 recent `{role, content}` turns in `conversation_history`.

## For Member 4 (LangGraph Pipeline & Agents)
- **What Backend Passes In**: `run_chat_query(business_id: str, message: str, conversation_history: list[dict])`. `business_id` comes **exclusively** from the server-verified JWT (never from client input).
- **What Backend Expects Out**: A `dict` with the exact 7 keys (`summary`, `evidence`, `caveats`, `recommendations`, `missing_parts`, `report_type`, `currency`). Backend normalizes missing/extra keys and converts `Decimal` values safely.
- **Tenant Isolation Rule**: `run_chat_query` and `full_graph` must NEVER cache, share, or read data across different `business_id` values.
- **Worst-Case LLM Calls & Daily Cap Math**: With `router` (1 call) + up to 3 specialists (1–2 calls each) + `intelligence` (1 call) + `reporting` (1 call), a single query can make **~5–9 LLM calls**. With `CHAT_DAILY_LIMIT_PER_BUSINESS = 200`, worst-case daily volume is `1,000–1,800` LLM calls/business/day.

---

## 1. Endpoints

### `POST /api/chat`
- **Auth**: `Authorization: Bearer <jwt>` (any role: `owner`, `admin`, `viewer`).
- **Request Body** (`extra="forbid"` — unknown keys such as `business_id` return `422`):
  ```json
  {
    "message": "What is my net cash flow for the last 30 days?",
    "conversation_history": [
      { "role": "user", "content": "Hi, show me our latest status." },
      { "role": "assistant", "content": "Your revenue last month was INR 250,000.00." }
    ]
  }
  ```
- **Validation & History Trimming Rules**:
  - `message`: `1..4000` characters, trimmed, non-blank, NUL/control characters stripped.
  - `conversation_history`: max `20` items; `role` strictly `"user"` or `"assistant"` (`"system"` / `"tool"` rejected with `422`); `content` `1..4000` chars.
  - Server keeps at most the last `CHAT_HISTORY_MAX_TURNS` (default `10`) turns and drops the oldest turns first until total characters `<= CHAT_HISTORY_MAX_CHARS` (default `12000`).

- **Success / Safe Fallback Response (`200 OK`)**:
  ```json
  {
    "summary": "Your net cash flow for the last 30 days is INR 45,200.00.",
    "evidence": [
      { "metric": "net_cash_flow", "value": "45200.00", "currency": "INR" }
    ],
    "caveats": [],
    "recommendations": [
      "Follow up on 3 overdue invoices totaling INR 18,000.00."
    ],
    "missing_parts": [],
    "report_type": "daily",
    "currency": "INR"
  }
  ```

### `GET /api/chat/status`
- **Auth**: `Authorization: Bearer <jwt>` (any role).
- **Response (`200 OK`)**:
  ```json
  {
    "graph_available": false,
    "llm_configured": false,
    "limits": {
      "per_minute": 20,
      "daily_per_business": 200,
      "timeout_seconds": 60
    }
  }
  ```

---

## 2. Error & Fallback Matrix

| Status | Error Code | When | Client Action |
|---|---|---|---|
| `401` | `UNAUTHORIZED` | Missing/invalid/expired JWT or deactivated user | Redirect to login |
| `422` | `VALIDATION_ERROR` | Blank/oversized message, `business_id` in body, invalid history role | Fix client payload |
| `429` | `CHAT_RATE_LIMITED` | Per-user sliding window (`20/min`) exceeded | Wait `Retry-After` seconds |
| `429` | `CHAT_DAILY_LIMIT` | Per-business 24h quota (`200/day`) exceeded | Show daily quota notice (`Retry-After: 3600`) |
| `200` | `fallback:*` in `caveats` | Internal timeout (`60s`), busy semaphore, graph exception, or invalid output | Display `summary` + Retry button |
