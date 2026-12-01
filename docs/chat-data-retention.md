# AgentFi Chat Data Retention & Privacy Policy

This document describes how persisted chat conversations (`conversations` and `conversation_messages`) are stored, secured, retained, and deleted in AgentFi.

---

## 1. What Is Stored & Where
- **`conversations` (Supabase PostgreSQL)**: `id`, `business_id`, `user_id`, sanitized `title` (<=80 chars), `status` (`idle` | `processing`), `message_count`, `is_archived`, `last_message_at`, `created_at`, `updated_at`.
- **`conversation_messages` (Supabase PostgreSQL)**: `conversation_id`, `business_id`, `seq`, `role` (`user` | `assistant`), `content` (user prompt text or assistant `summary` text, <=8000 chars), `structured` (7-field JSONB capped at 64 KB, may contain financial figures), `outcome`, `request_id`, `created_at`.

## 2. Access Control & Isolation
- **User-Private via API**: Every `/api/conversations*` and `/api/chat` query scopes by **both** `business_id` (via `scoped()`) **and** `user_id` from the verified JWT. Other users in the same business (including `owner` and `admin`), and users of other businesses, receive `404 Not Found`.
- **Direct Database Access**: Row-Level Security (RLS) is enabled with zero permissive policies on both tables, blocking Supabase public `anon` / `authenticated` REST access. Database administrators / backend service role retain direct PostgreSQL access.

## 3. What Is Never Stored or Logged
- **Never Stored in DB**: JWTs, passwords, OpenAI API keys, raw CSV uploads, or `conversation_history` submitted by untrusted clients when continuing an existing conversation.
- **`audit_events` & Application Logs**: Store **metadata only** (`request_id`, `conversation_id`, `turn_index`, `message_len`, `history_turns_used`, `duration_ms`, `outcome`). Message text and assistant answers are **never** logged or placed in `audit_events`.
- **Public Repository Rule**: Never commit real SME conversations, transcripts, or production exports to tests, fixtures, or docs.

## 4. User Deletion & Retention Schedule
- **User-Initiated Deletion**: `DELETE /api/conversations/{conversation_id}` immediately hard-deletes the conversation and cascades to all `conversation_messages`, recording a metadata-only `conversation.deleted` audit event.
- **Automated Retention (`CHAT_RETENTION_DAYS`, default `30`, `0` = keep forever)**:
  Schedule `backend/scripts/purge_old_conversations.py --yes` externally via cron or a Railway/Render scheduled job (no background scheduler runs inside the FastAPI web process):
  ```bash
  # Dry run (default)
  python backend/scripts/purge_old_conversations.py

  # Execute deletion in 500-row batches
  python backend/scripts/purge_old_conversations.py --yes
  ```
