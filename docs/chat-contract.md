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
- **Persisted Conversations (Day 9 — Option B)**:
  - `POST /api/chat` accepts an optional `conversation_id` (`UUID | null`). Omit it (or pass `null`) on the first turn to auto-create a conversation.
  - Read the **`X-Conversation-Id`** response header (exposed via CORS) and pass that `conversation_id` on subsequent turns.
  - **Client `conversation_history` is ignored** when `conversation_id` is persisted server-side; the server builds history from persisted non-fallback turns (`CHAT_HISTORY_MAX_TURNS` / `CHAT_HISTORY_MAX_CHARS`).
  - **Reloading Past Threads**: Call `GET /api/conversations` for the sidebar list and `GET /api/conversations/{conversation_id}` to restore messages. Assistant messages include `structured` with the 7-field JSON (`summary`, `evidence`, `caveats`, `recommendations`, `missing_parts`, `report_type`, `currency`) so structured UI cards rehydrate cleanly on reload.
  - **Handling `409` & `503`**:
    - `409 CONVERSATION_BUSY`: Another request is already running on that conversation — disable send while in flight or retry shortly.
    - `409 CONVERSATION_FULL`: Conversation reached `CHAT_MAX_MESSAGES_PER_CONVERSATION` (`200`) — prompt the user to start a new conversation.
    - `404 CONVERSATION_NOT_FOUND`: Conversation was deleted or belongs to another user/tenant — clear active `conversation_id` and start a new thread.
    - `503 USER_MESSAGE_PERSISTENCE_FAILED`: Transient DB error saving the user turn — show a retry banner.

## For Member 4 (LangGraph Pipeline & Agents)
- **What Backend Passes In**: `run_chat_query(business_id: str, message: str, conversation_history: list[dict])`. `business_id` comes **exclusively** from the server-verified JWT (never from client input).
- **Server-Built `conversation_history`**: Constructed by the backend from persisted `conversation_messages` (`role` in `"user" | "assistant"`, oldest-first within the `CHAT_HISTORY_MAX_TURNS` / `CHAT_HISTORY_MAX_CHARS` budget). Any turn whose assistant outcome was a fallback (`fallback_*`) is excluded as a `(user, assistant)` pair so failed turns do not pollute future context.
- **Stateless Graph Contract**: `graph/state/agent_state.py` remains stateless per `run_chat_query` invocation — the backend owns multi-turn persistence across HTTP requests.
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
    "conversation_id": "Optional UUID from X-Conversation-Id of turn 1",
    "conversation_history": []
  }
  ```
- **Response Headers**:
  - `X-Conversation-Id`: UUID of the persisted conversation (exposed via CORS `Access-Control-Expose-Headers`).
- **Validation & History Rules**:
  - `message`: `1..4000` characters, trimmed, non-blank, NUL/control characters stripped.
  - `conversation_id`: optional `UUID`; omit or `null` to create a new conversation.
  - `conversation_history`: optional, kept for Day 8 backward compatibility (`max 20` items), **ignored** by the server when persisted conversations are active.
  - Server builds history from persisted non-fallback turns up to `CHAT_HISTORY_MAX_TURNS` (default `10`) and `CHAT_HISTORY_MAX_CHARS` (default `12000`), dropping oldest turns first.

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
| `404` | `CONVERSATION_NOT_FOUND` | `conversation_id` does not exist or belongs to another user/tenant | Clear `conversation_id` and start a new thread |
| `409` | `CONVERSATION_BUSY` | Concurrent turn already processing on this `conversation_id` | Wait and retry |
| `409` | `CONVERSATION_FULL` | Conversation reached `CHAT_MAX_MESSAGES_PER_CONVERSATION` (`200`) | Start a new conversation |
| `422` | `VALIDATION_ERROR` | Blank/oversized message, `business_id` in body, invalid history role | Fix client payload |
| `429` | `CHAT_RATE_LIMITED` | Per-user sliding window (`20/min`) exceeded | Wait `Retry-After` seconds |
| `429` | `CHAT_DAILY_LIMIT` | Per-business 24h quota (`200/day`) exceeded | Show daily quota notice (`Retry-After: 3600`) |
| `503` | `USER_MESSAGE_PERSISTENCE_FAILED` | Transient DB failure persisting initial user turn | Retry request |
| `200` | `fallback:*` in `caveats` | Internal timeout (`60s`), busy semaphore, graph exception, or invalid output | Display `summary` + Retry button (turn excluded from future history) |
