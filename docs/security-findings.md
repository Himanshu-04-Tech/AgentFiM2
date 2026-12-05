# Day 12 Security Findings Register & Coverage Matrix

- **Date**: 2026-12-05
- **Branch**: `main` (`174f3f7` + Day 12 security suites)
- **Scope**: All 51 HTTP routes, JWT/Auth, RBAC, IDOR/Cross-Tenant Isolation, Uploads, Agent Boundary, Email/Outbox, Config/Headers, Secrets, DB RLS/Roles, Logs & Audit Privacy.

---

## 1. Security Findings Register (Sorted by Severity)

| ID | Severity | Area | Short Description | Reproduction | Impact | Proposed Fix | Effort | Status |
|---|---|---|---|---|---|---|---|---|
| **SEC-001** | **High** | Auth / JWT | Non-UUID `sub` claim in JWT bypasses DB `is_active` check and returns `200` on `/api/auth/me` | `test_jwt_malformed_query_and_forged_tokens_rejected` (`bad_sub`) | Forged/malformed `sub` skips DB user lookup | Reject non-UUID `sub` / `business_id` with `401` in `get_current_user` (or `decode_access_token`) | Small | Open |
| **SEC-002** | **High** | Auth / RBAC | Stale JWT `role` claim trusted after DB role demotion (`200` instead of `403`) | `test_disabled_user_and_stale_role_behavior` | Demoted admin retains privileges up to 60 min | Load `role` and `is_active` from DB in `get_current_user` (with short TTL or per-request) and return updated `role` | Small | Open |
| **SEC-003** | **Medium** | Error Handling / Input | `validation_exception_handler` crashes with `TypeError: Object of type ValueError is not JSON serializable` (`500`) when a validator raises `ValueError` | `test_input_sqli_wildcards_and_malformed_inputs` | Malformed input triggers unhandled `500` instead of clean `422` envelope | Sanitize `ctx` values to strings in `backend/main.py` `validation_exception_handler` | Small | Open |
| **SEC-004** | **Medium** | Auth / Abuse | `POST /api/auth/register` is unconditionally open to anyone | Step 0 config audit | Unlimited tenant/user creation in production | Add `REGISTRATION_ENABLED: bool = True` setting (`403 REGISTRATION_DISABLED` when `False`) | Small | Open |
| **SEC-005** | **Medium** | Auth / Brute Force | `POST /api/auth/login` has no rate limiting | Step 0 config audit | Credential stuffing / brute-force risk | Add in-memory sliding-window rate limiter (`LOGIN_RATE_LIMIT_PER_MINUTE=10`) on `/api/auth/login` | Small | Open |
| **SEC-006** | **Medium** | Configuration | `/docs`, `/redoc`, `/api/openapi.json` remain enabled when `ENVIRONMENT=production` | Step 0 config audit | Exposes full API surface in production | Disable `docs_url`, `redoc_url`, `openapi_url` when `ENVIRONMENT=production` unless `DOCS_ENABLED=true` | Small | Open |
| **SEC-007** | **Medium** | Availability / Input | No `MAX_REQUEST_BODY_BYTES` cap on non-upload JSON endpoints | Step 0 config audit | Large JSON payloads can exhaust memory | Add middleware enforcing `MAX_REQUEST_BODY_BYTES` (default `1_048_576` = 1 MB) for non-multipart requests (`413`) | Small | Open |
| **SEC-008** | **Low** | Database Role | Backend connects as `postgres` (`rolbypassrls=True`), bypassing DB RLS | Step 0 DB audit | Tenant isolation relies on app `scoped()` rather than DB-enforced RLS | Document least-privilege `agentfi_app` role SQL in `docs/predeploy-security-checklist.md` (manual apply) | Info | Accepted (Day 13) |

---

## 2. Passed Security Coverage Summary

| Area | Test Module | Result |
|---|---|---|
| Permission Matrix Sync & Role x Route Matrix | `test_role_matrix.py` | **PASS** (All 42 non-excluded routes covered; denied writes leave DB unchanged) |
| Cross-Tenant Isolation & IDOR (All IDs & Filters) | `test_idor_and_tenant_isolation.py` | **PASS** (Identical 404s, 403 path mismatch, zero `SEC_B` marker leaks, mass assignment 422) |
| Agent Prompt-Injection Boundary & Email Safety | `test_input_upload_and_agent_boundary.py` | **PASS** (Malicious drafts rejected; CR/LF blocked; links stripped; two-key switch off) |
| CORS, Headers, Forced 500, RLS & Audit Privacy | `test_config_headers_db_and_privacy.py` | **PASS** (All public tables RLS-enabled; zero secrets/PII in audit metadata) |
| Day 6 Guards (Route Inventory, AST Scoping, Matrix) | `test_route_inventory.py`, `test_scoping_guard.py`, `test_tenant_isolation_matrix.py` | **PASS** |
| Secret Scan (Working Tree + Git History) | `backend/scripts/scan_secrets.py` | **PASS** (`0` non-placeholder secrets) |
