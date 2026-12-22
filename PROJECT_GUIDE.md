# AccessGate — Project Guide

## 1. What is AccessGate?

AccessGate is a **role-based data access console** for a data platform. It lets people request, approve, deny, revoke, audit, and trace access to datasets across a data pipeline.

The app is built as a single web application:

- **Backend:** Python, FastAPI, PostgreSQL, psycopg
- **Frontend:** React, Vite, TypeScript, React Router, TanStack Query, Cytoscape.js
- **Live updates:** Server-Sent Events (SSE) persisted in PostgreSQL
- **Deployment shape:** FastAPI serves both the API and the built frontend from one origin

---

## 2. What problem does it solve?

In a real data platform, access to datasets is not just a checkbox. Teams need to answer questions like:

- **Who is allowed to see which data?** Dataset sensitivity levels (`public`, `internal`, `personal`, `restricted`) and ownership need to be tracked.
- **Who approved access, when, and why?** Requests need a clear workflow with a history that cannot be secretly edited.
- **What happens if two owners approve the same request at the same time?** AccessGate uses an atomic conditional database update so only one decision can win; the second request gets a clear `409 ALREADY_DECIDED` response with the winning details.
- **How long does access last?** Approved requests get an expiry time, and a background worker marks them `expired` automatically.
- **How do consumers see decisions without refreshing?** Decisions are pushed through SSE and persisted so missed events can be replayed after a disconnect.
- **What data is affected by a dataset or request?** A lineage graph shows dataset relationships, upstream/downstream dependencies, and active access impact.
- **How can an auditor review everything?** A filterable, paginated audit timeline and CSV export provide oversight.
- **What if a user tries to access another user's records?** Server-side permission checks and 404 anti-probing prevent leaking whether another record exists.

In short, AccessGate demonstrates a realistic **data governance and access-control workflow** with strong correctness, security, auditability, and live UI behavior.

---

## 3. Who uses the website?

There are three roles. Each role lands on a different home page after login.

| Role | Demo users | Landing page | Main purpose |
| --- | --- | --- | --- |
| Consumer | `c1`, `c2` | `/datasets` | Browse datasets and request access |
| Owner | `anna`, `ben` | `/inbox` | Review and decide access requests for owned datasets |
| Auditor | `aud` | `/audit` | Read-only oversight of requests and audit history |

### Demo login

All seeded accounts use the demo password from `SEED_PASSWORD` (default: `AccessGateDemo123!`).

Only the 5 required logins are seeded: `c1`, `c2`, `anna`, `ben`, `aud`. The other 28 owner names appear in dataset ownership data for realism, but do not have login accounts. Because requests must always be actionable by a seeded owner, the seed adds `anna` and `ben` as co-owners of every dataset.

---

## 4. What can you do in the website?

### 4.1 As a consumer

Routes: `/datasets`, `/my-requests`, `/my-requests/:id`, `/lineage`

You can:

- Browse all datasets in a paginated card grid.
- Search datasets by name/description (debounced server-side search).
- Filter datasets by sensitivity (`public`, `internal`, `personal`, `restricted`).
- Open a dataset detail view.
- Request access to a dataset:
  - Purpose is required and must be **20–2,000 characters**.
  - Duration must be a whole number from **1 to 90 days**.
  - Duplicate active requests are blocked with a helpful message.
- Track your requests in **My requests**:
  - See status badges (`pending`, `approved`, `denied`, `revoked`, `expired`).
  - See requested/granted days.
  - See a live countdown for approved access and automatic refresh when it expires.
  - Receive live updates when an owner decides your request.
- Open a request detail page to see its status and audit history.
- Open the lineage graph and inspect dataset relationships.
  - Consumers can view the graph and navigation lists, but impact details are restricted to owners/auditors.

### 4.2 As an owner

Routes: `/inbox`, `/inbox/:id`, `/datasets`, `/lineage`, `/audit`

You can:

- Open the **Request inbox** for datasets you own.
- Filter requests by status: `pending`, `approved`, `denied`, `revoked`, `expired`.
- Review pending requests and open a request detail page.
- Approve or deny a single pending request:
  - Approval can optionally grant fewer days than requested (1 to requested days).
  - Denial requires a reason.
- Revoke an already approved request with a required reason.
- Use bulk decisions:
  - Select up to **50 pending requests**.
  - Bulk approve or bulk deny with a shared reason and optional granted-days value.
  - Bulk approval clamps each request to `min(granted days, that request's requested days)`.
  - Failed rows stay selected so you can retry; successful rows are reconciled.
  - Results dialog shows each failure reason, including conflict details when another owner already decided.
- See live inbox updates when another owner decides a request.
- View owner-visible datasets and lineage.
- Open the audit page for read-only history related to your scope.

### 4.3 As an auditor

Routes: `/audit`, `/datasets`, `/lineage`

You can:

- View the **Audit log** timeline across the system.
- Filter by:
  - Actor
  - From state (including `created`)
  - To state
  - Date/time range (converted from local time to ISO timestamps)
  - Dataset (ID or name)
  - Request ID (full UUID)
- Filters are stored in the URL so views can be shared or revisited.
- See pagination (25 events per page).
- Export the currently filtered audit rows as `audit.csv`.
  - CSV cells are protected against spreadsheet formula injection.
- Receive live audit updates through SSE.
- Inspect the full lineage graph, including active access impact on selected datasets.
- Cannot approve, deny, revoke, or create requests (read-only role).

---

## 5. Request lifecycle

A request moves through a controlled state machine:

```text
                 +--> approved --> revoked
                 |          |
  created --> pending        +--> expired
                 |
                 +--> denied
```

Allowed transitions:

- `pending -> approved` (owner only, sets `granted_days` and `expires_at`)
- `pending -> denied` (owner only, reason required)
- `approved -> revoked` (owner only, reason required)
- `approved -> expired` (background worker when `expires_at` passes)
- `pending` or terminal states cannot be arbitrarily changed

Every transition writes an immutable `audit_log` row and emits a persisted event for SSE delivery.

---

## 6. How to use the website

### 6.1 Start locally

Requirements: Docker Desktop (with Docker Compose).

```bash
copy .env.example .env     # Windows
# or: cp .env.example .env  # Mac/Linux
make run                   # or: docker compose up --build
```

Open:

- App: http://localhost:8000
- Health check: http://localhost:8000/api/health

On startup, the backend applies database migrations and seeds the demo data automatically.

To stop:

```bash
make down
```

### 6.2 Try the main workflow

1. **Consumer creates a request**
   - Log in as `c1`.
   - Go to **Datasets**.
   - Search/filter for a dataset.
   - Click **Request access**, enter a purpose of at least 20 characters and a duration from 1 to 90 days.
   - Click **Submit request**.
   - Open **My requests** to see the pending request.

2. **Owner decides the request**
   - Log in as `anna` (or `ben` for datasets owned by both `anna` and `ben`).
   - Go to **Inbox**.
   - Open the pending request.
   - Optionally grant specific days, add a reason, and click **Approve** (or **Deny** with a required reason).
   - For multiple requests, select up to 50 checkboxes and use the bulk **Approve** / **Deny** actions.

3. **Consumer sees the live update**
   - Keep `c1`’s **My requests** page open in another browser/session.
   - After the owner decides, the status updates automatically without a page reload and a countdown appears for approved access.
   - If the request is denied, the reason appears in the audit/history view.

4. **Auditor reviews the history**
   - Log in as `aud`.
   - Open **Audit log**.
   - Apply filters such as actor `anna`, from state `pending`, to state `approved`.
   - Click **Export CSV** to download the filtered rows.

5. **Explore the lineage graph**
   - Open **Lineage**.
   - Search by dataset name or ID, or click a node.
   - View owners, upstream/downstream datasets, and (as owner/auditor) active access impact.
   - The selected node is stored in the URL as `?node=<dataset-id>`.
   - Open `http://localhost:8000/lineage?stress=1000` to load the stress-mode graph with 1,000 nodes and 1,855 edges.

### 6.3 Fast expiry demo

By default, one granted day equals 86,400 seconds (24 hours). For testing:

```bash
DAY_SECONDS=5 make run
```

Then approve a 1-day request and watch it expire within about 5 seconds.

Playwright E2E runs default `DAY_SECONDS` to `5` through `playwright.config.ts` so the expiry test runs automatically.

---

## 7. Pages and navigation

| Page | Route | Available to |
| --- | --- | --- |
| Login | `/login` | Everyone |
| Datasets catalog | `/datasets` | Consumer, Owner, Auditor |
| Dataset detail | `/datasets/:id` | Consumer, Owner, Auditor |
| My requests | `/my-requests` | Consumer |
| Request detail | `/my-requests/:id` | Consumer |
| Owner inbox | `/inbox` | Owner |
| Owner request detail | `/inbox/:id` | Owner |
| Lineage graph | `/lineage` | Consumer, Owner, Auditor |
| Audit log | `/audit` | Owner, Auditor |
| Not allowed | role guard screen | Authenticated user without access |
| Not found | `*` fallback | Everyone |

URL state is used for shareable filters:

- Audit filters use query params like `?actor=anna&from_state=pending&page=1`.
- Owner inbox uses `?status=pending&page=1`.
- Lineage selection uses `?node=<id>` and stress mode uses `?stress=1000`.

---

## 8. Architecture and design choices

| Area | Choice | Reason |
| --- | --- | --- |
| Backend | FastAPI + PostgreSQL + psycopg | Strong constraints, triggers, transactions, recursive CTEs |
| Frontend | React + Vite + TypeScript | Fast build and typed UI |
| Routing | React Router | Deep links and role-protected routes |
| Data fetching | TanStack Query | Caching, invalidation, optimistic updates with rollback |
| Auth | JWT in `httpOnly` cookie, 30-minute expiry | Works with EventSource, which cannot set custom headers |
| Password hashing | Argon2 | Safer password storage |
| Race safety | Single conditional `UPDATE ... WHERE id = %s AND status = 'pending'` | Atomic decision with no double approval |
| Audit immutability | Database trigger + restricted `app_user` role | Even application mistakes cannot edit/delete audit rows |
| Live updates | SSE + persisted `events` table + `Last-Event-ID` replay | Reconnect-safe updates without polling |
| Graph | Cytoscape.js canvas with preset layer positions | Handles 300 and 1,000-node views efficiently |
| Deployment | FastAPI serves built frontend | Single origin, no CORS/cookie split |

### Security properties

- All API routes perform server-side authentication and permission checks.
- Consumers only see their own requests; probing another consumer’s request ID returns `404 NOT_FOUND`.
- Owners can only decide requests for datasets they own.
- Auditors can read but cannot write.
- Login is rate-limited after repeated failures.
- Error responses use a consistent shape: `code`, `message`, `details`.
- Audit CSV export sanitizes formula-like cells.
- `audit_log` is append-only in PostgreSQL.
- `graph.json` is seeded and validated against exact expected counts.
- `.env` is ignored; `.env.example` contains only local development placeholders.

---

## 9. API overview

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `POST` | `/api/auth/login` | Sign in and set auth cookie |
| `POST` | `/api/auth/logout` | Clear auth cookie |
| `GET` | `/api/auth/me` | Current authenticated user |
| `GET` | `/api/datasets` | Search/filter/paginated dataset list |
| `GET` | `/api/datasets/{id}` | Dataset detail |
| `GET` | `/api/graph` | Full dataset graph (gzip when large) |
| `GET` | `/api/datasets/{id}/impact` | Downstream datasets + active requests |
| `POST` | `/api/requests` | Create access request |
| `GET` | `/api/requests` | Role-scoped request list |
| `GET` | `/api/requests/{id}` | Request detail + audit history |
| `POST` | `/api/requests/{id}/approve` | Approve pending request |
| `POST` | `/api/requests/{id}/deny` | Deny pending request |
| `POST` | `/api/requests/{id}/revoke` | Revoke approved request |
| `POST` | `/api/requests/bulk-decision` | Bulk approve/deny up to 50 requests |
| `GET` | `/api/audit` | Filtered/paginated audit log |
| `GET` | `/api/audit.csv` | Filtered CSV export |
| `GET` | `/api/events` | SSE stream with replay |
| `GET` | `/api/health` and `/health` | Health check |

---

## 10. Configuration

Copy `.env.example` to `.env` for local Docker Compose use.

| Variable | Default | Meaning |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql://accessgate:accessgate@db:5432/accessgate` | PostgreSQL connection string |
| `JWT_SECRET` | local placeholder | JWT signing secret; set a strong random value in production |
| `SEED_PASSWORD` | `AccessGateDemo123!` | Password for the 5 seeded demo accounts |
| `DAY_SECONDS` | `86400` | Seconds per granted day; use `5` for fast expiry testing |
| `COOKIE_SECURE` | `false` | Set `true` in production over HTTPS |

---

## 11. Testing and verification commands

| Purpose | Command |
| --- | --- |
| Backend tests (Docker/Postgres) | `make test` |
| Playwright E2E | `make e2e` |
| Seed database manually | `make seed` |
| Frontend production build | `cd frontend && npm run build` |

Current test assets in the repo:

- 36 backend test functions covering auth, RBAC, datasets/search/graph/impact, requests/race/bulk, audit, expiry, SSE, health, and seed validation.
- 10 Playwright E2E tests covering role routing, consumer flows, audit filters/CSV, bulk inbox, selection limit, lineage, two-owner race, and `DAY_SECONDS=5` expiry.

---

## 12. Current verification status (important)

Be honest about what has and has not been run.

Verified locally in this project workspace:

- Frontend TypeScript + Vite production build passes.
- Headless Chromium checks with a mocked API passed for login errors, dialog focus/ARIA behavior, audit filters/CSV, and lineage normal/stress modes.
- Playwright test discovery lists 10 tests.
- Graph fixture validated: 300 nodes, 573 edges, 600 graph owner entries (1,140 seeded `dataset_owners` rows after adding demo co-owners `anna`/`ben`), deterministic stress graph of 1,000 nodes / 1,855 edges.

Still pending against a real Docker/PostgreSQL stack:

- `make test` full backend test run.
- `make e2e` full E2E run (including repeated clean runs and the expiry test).
- Live concurrent race transcript for `decisions.md` Q2.
- 30-second offline/reconnect DevTools recording for `decisions.md` Q4.
- Public Render/Neon deployment URL verification.
- Real Lighthouse mobile runs and median scores.

See `README.md`, `decisions.md`, `DEPLOY.md`, and `ai-log.md` for the latest evidence and TODOs.

---

## 13. Project files

| File / folder | Purpose |
| --- | --- |
| `backend/app/` | FastAPI application and route modules |
| `backend/migrations/` | SQL schema, indexes, search, audit immutability |
| `backend/tests/` | Backend pytest suite |
| `backend/data/graph.json` | Seed dataset graph (must remain untouched) |
| `frontend/src/` | React pages, components, hooks, styles |
| `e2e/` | Playwright browser tests |
| `Dockerfile` | Multi-stage frontend build + backend image |
| `docker-compose.yml` | Local Postgres + app stack |
| `render.yaml` | Render deployment blueprint |
| `DEPLOY.md` | Deployment steps |
| `decisions.md` | Architecture decisions and Q1–Q5 evidence |
| `ai-log.md` | Real AI-assisted issues caught and fixed |
| `README.md` | Quick start, credentials, requirements status |

---

## 14. Known limitations and assumptions

- Only the 5 required demo logins are seeded; other owners exist only as ownership records, and `anna`/`ben` are added as co-owners of every dataset so all requests are actionable in the demo.
- Password reset, email notifications, and full offline write queues are not implemented.
- Free-tier cloud hosts may sleep or interrupt long-lived SSE connections and background expiry tasks.
- Accessibility checks were done with headless Chromium keyboard/dialog scenarios, not a full screen-reader or axe audit.
- Real-stack test/E2E/deployment/Lighthouse evidence is still marked pending until actually run and recorded.
