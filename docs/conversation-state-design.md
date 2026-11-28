# Conversation State Design Note (Day 9 Finalized — Option B)

> **Status**: **Implemented on Day 9 (Migration `0004_conversations`)**. Option (b) Persisted Conversations is active; `POST /api/chat` keeps the exact 7-field response body and returns `X-Conversation-Id` as a CORS-exposed header.

---

## 1. Options Compared

| Dimension | (a) Stateless Server + Client History *(Current Day 8)* | (b) Persisted `conversations` + `messages` Tables | (c) Hybrid (Server Persists, Client May Pass `conversation_id` OR History) |
|---|---|---|---|
| **Multi-turn continuity across reloads/devices** | None (lost on browser refresh) | Full persistence across devices & reloads | Full when `conversation_id` is passed; stateless fallback otherwise |
| **Tampering / Prompt Injection Risk** | Client controls `conversation_history` (mitigated via `user`/`assistant` role allowlist) | Server-authoritative assistant turns; client cannot forge prior AI answers | Server-authoritative when `conversation_id` is used |
| **PII & Data Retention** | Zero message content stored in DB (`audit_events` stores metadata only) | Stores user prompts & financial summaries -> requires retention/deletion policy & RLS | Same as (b) when `conversation_id` is used |
| **Payload Size** | Grows with every turn (capped at 20 turns / 12k chars) | Small (`conversation_id` + new `message` only) | Small when `conversation_id` is used |

---

## 2. Recommendation: Option (c) Hybrid -> Full Option (b)

We recommend **Option (c) Hybrid** for Day 9:
- Add optional `conversation_id: Optional[UUID] = None` to `POST /api/chat` (additive, non-breaking for Day 8's frozen contract!).
- When `conversation_id` is omitted, create a new `conversations` row (or run stateless if `persist=false`) and return `conversation_id` in an additive field.
- When `conversation_id` is provided, load the last `CHAT_HISTORY_MAX_TURNS` turns strictly scoped to `business_id` (`scoped(Conversation, biz_id)` -> 404 if another tenant's ID is passed!).

### Proposed Schema (Day 9 Migration `0004`)
1. `conversations`:
   - `id` (UUID PK), `business_id` (UUID FK NOT NULL, indexed), `user_id` (UUID FK NOT NULL), `title` (VARCHAR(200), auto-derived from first message), `created_at`, `updated_at`, `deleted_at` (soft delete).
   - **RLS enabled** + composite index `(business_id, user_id, updated_at DESC)`.
2. `conversation_messages`:
   - `id` (UUID PK), `business_id` (UUID FK NOT NULL, indexed), `conversation_id` (UUID FK ON DELETE CASCADE), `role` (`'user' | 'assistant'`), `content` (`TEXT`), `structured_payload` (`JSONB` for the 7-field evidence/recommendations), `request_id` (UUID), `created_at`.
   - **RLS enabled** + composite index `(business_id, conversation_id, created_at ASC)`.

### Proposed Endpoints (Day 9)
- `GET /api/conversations` — paginated list of caller's conversations (scoped by `business_id` and `user_id`).
- `GET /api/conversations/{id}` — conversation metadata + ordered messages (404 on cross-tenant).
- `DELETE /api/conversations/{id}` — soft/hard delete for user privacy & retention compliance.

### PII & Retention Policy
- Never store raw JWTs or bank account numbers in `conversation_messages`.
- Support user-triggered deletion (`DELETE /api/conversations/{id}`) and a configurable retention window (e.g., 90 days) for SME compliance.

---

## 3. Open Questions for M1 & M4 Before Day 9
- **M1 (Frontend)**: Do you want a sidebar conversation list (`GET /api/conversations`) on Day 9, or a single persistent thread per user session?
- **M4 (Agents)**: Should `conversation_messages` store only `summary` text for `assistant` history turns, or also inject prior `evidence` JSON into LangGraph context?
