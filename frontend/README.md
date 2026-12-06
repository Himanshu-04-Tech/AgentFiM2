# AgentFi Frontend (Member 1)

Next.js 15 (App Router) · React 19 · Tailwind CSS v4 · Recharts · lucide-react

## Run locally

```bash
cd frontend
cp .env.local.example .env.local      # NEXT_PUBLIC_API_URL=http://localhost:8000
npm install
npm run dev                            # http://localhost:3000
```

The backend must be running (see `backend/README.md`). CORS already allows `http://localhost:3000`.
For Vercel (Day 13), set `NEXT_PUBLIC_API_URL` to the Railway/Render URL and ask Member 2 to add the Vercel domain to `CORS_ORIGINS`.

| Script | What it does |
|---|---|
| `npm run dev` | Dev server |
| `npm run build` | Production build |
| `npm run lint` / `npm run typecheck` | ESLint / TypeScript |
| `npm run gen:types` | Regenerate `types/api.ts` from `docs/openapi.json` |

## Pages → backend contracts

| Route | Checklist day | Endpoints |
|---|---|---|
| `/login` | 1 | `POST /api/auth/login`, `POST /api/auth/register`, `GET /api/auth/me` |
| `/imports` | 3 | `POST /api/imports` (multipart), `GET /api/imports`, `GET /api/imports/templates/{type}`, `GET /api/imports/{id}/errors` |
| `/records` | 4 | `GET /api/transactions`, `/api/invoices`, `/api/expenses`, `/api/categories` |
| `/dashboard` | 5, 7, 11, 12 | `GET /api/financial-summary`, `GET /api/transactions` (trend chart), `GET /api/action-proposals`, `POST /api/integrations/mock-bank/sync`, `GET /api/integrations/status` |
| `/chat` | 8, 9 | `POST /api/chat` (reads `X-Conversation-Id`, `X-Proposal-Ids`), `GET /api/chat/status`, `GET/PATCH/DELETE /api/conversations` |
| `/approvals` | 10, 11 | `GET /api/action-proposals`, `/summary`, `/{id}`, `POST …/approve·reject·cancel·execute` |

## Structure

```
app/
  login/                 sign in / create business
  (app)/layout.tsx       auth guard + AppShell
  (app)/dashboard|records|imports|chat|approvals
components/
  AppShell.tsx           pill nav, approvals bell + badge, user chip, mobile menu
  ui.tsx                 BigNumber, Pill, Button, DecisionToggle, StatusTag, RiskTag, Drawer, Ring…
  charts.tsx             cash-flow area chart, category bars
  DataTable.tsx          accessible table + pagination
  AgentAnswer.tsx        renders the 7-field chat response
lib/
  api.ts                 fetch wrapper (JWT, error envelope, timeouts, Retry-After)
  auth.tsx               AuthProvider / useAuth (role → canDecide)
  types.ts               response types; format.ts display helpers; useApi.ts fetch hook
```

## Contract rules the UI follows

- Money arrives as decimal strings; the UI only **formats** them, never recomputes finance figures.
- Chat is non-streaming: Send is disabled while waiting, client timeout 65 s.
- `caveats` starting with `fallback:` show a Retry banner; `429` honours `Retry-After`; `409 CONVERSATION_BUSY/FULL` and `404` are handled.
- Approve/Reject/Execute are shown only to `owner`/`admin`; viewers may cancel their own pending proposals. Execute appears only when `status == approved`; dry-run results are labelled.
- `meta.warnings` → `no_data` shows an upload empty state; `period_outside_data_coverage` shows a hint.

## Accessibility (Day 12)

Skip link, visible focus rings, `aria-current` on nav, `aria-pressed` on pills, labelled icon buttons, table captions, `aria-live` for chat and import results, Escape closes drawers, reduced-motion respected, responsive from 360 px.
