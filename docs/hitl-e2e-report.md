# Day 11 End-to-End Human-in-the-Loop (HITL) Verification Report

- **Date**: 2026-12-01
- **Branch**: `feat/backend-day11-integrations`
- **Database**: Supabase Managed PostgreSQL (Session Pooler), Alembic head `0006_integrations_and_outbox`
- **Mode**: Safe Fake / Offline Mode (`0` OpenAI credits spent, `EMAIL_PROVIDER=outbox`, `EMAIL_LIVE_ENABLED=false`)

## 1. End-to-End Smoke Verification (`backend/scripts/smoke_hitl_e2e.py`)

Executed against dedicated `SMOKE` businesses (`77777777-7777-4777-8777-777777777777` and `88888888-8888-4888-8888-888888888888`), followed by `--cleanup --yes`:

| Step | Result | Observed Details |
|---|---|---|
| Mock Bank Sync (`POST /api/integrations/mock-bank/sync`) | PASS | `200 OK` (`582.5 ms`), `status=completed`, Postgres + `data/processed/<business_id>/` synced |
| Chat -> Proposals (`POST /api/chat`) | PASS | `200 OK` (`549.9 ms`), `created=2` pending proposals via `X-Proposal-Ids` |
| Role Enforcement (`viewer` approve) | PASS | `403 FORBIDDEN` |
| Admin HITL Flow (`approve` / `reject` / `execute`) | PASS | Approved 1, rejected 1 (`409` on execute), executed approved proposal -> `status=executed`, `mode=email_recorded_not_sent`, `>=3` audit timeline events |
| Tenant Isolation (`Biz 2` access) | PASS | `404` on `GET /api/action-proposals/{id}`, `0` rows in `GET /api/email-outbox` |
| Cleanup (`--cleanup --yes`) | PASS | Both `SMOKE` businesses and processed folders deleted |
