# AccessGate (Data Access Console)

Role-based data-space access control console built with **FastAPI + PostgreSQL** and **React + Vite + TypeScript**. Supports atomic race-safe approval workflows, immutable PostgreSQL audit logging, live SSE updates with replay, and Cytoscape.js dataset lineage visualization.

> Full usage guide, problem statement, roles, and architecture overview: [`PROJECT_GUIDE.md`](PROJECT_GUIDE.md)

## Quick Start (Local)

```bash
copy .env.example .env   # On Mac/Linux: cp .env.example .env
make run                 # Or: docker compose up --build
```

* **App URL:** http://localhost:8000
* **Health check:** http://localhost:8000/api/health
* **Public URL:** TODO (paste your Render URL after deploying)

## Demo Credentials (demo-only passwords)

Seeded automatically from `SEED_PASSWORD` (default in `.env.example` is `AccessGateDemo123!`).

| Username | Role | Landing Route | Notes |
| --- | --- | --- | --- |
| `c1` | consumer | `/datasets` | Consumer 1 |
| `c2` | consumer | `/datasets` | Consumer 2 |
| `anna` | owner | `/inbox` | Co-owner of every seeded dataset |
| `ben` | owner | `/inbox` | Co-owner of every seeded dataset |
| `aud` | auditor | `/audit` | Read-only across all records |

*Other 28 owner names from `graph.json` are stored in `dataset_owners` with no login. The seed also adds `anna` and `ben` as co-owners of every dataset so every request can reach a usable owner inbox.*

## Testing & Environment

* **Backend tests:** `make test` (or `docker compose stop backend && docker compose run --rm backend pytest -v && docker compose start backend`)
* **Playwright E2E:** `make e2e` (on Windows with low C: space, set `PLAYWRIGHT_BROWSERS_PATH=D:\ms-playwright`)
  * The Playwright config defaults `DAY_SECONDS` to `5` for E2E, so the fast-expiry test runs by default instead of being skipped.
* **Fast expiry mode:** Set `DAY_SECONDS=5` so 1 granted day expires in 5 seconds (default `86400`).

### Environment Variables (`.env.example`)

| Variable | Default | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql://accessgate:accessgate@db:5432/accessgate` | PostgreSQL connection string |
| `JWT_SECRET` | placeholder | HS256 signing secret (set random value in prod) |
| `SEED_PASSWORD` | `AccessGateDemo123!` | Demo password hashed with Argon2 |
| `DAY_SECONDS` | `86400` | Seconds per granted day (`5` for testing) |
| `COOKIE_SECURE` | `false` | Set `true` in production over HTTPS |

## API Overview

* **Auth:** `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/me`
* **Datasets & Graph:** `GET /api/datasets`, `GET /api/datasets/{id}`, `GET /api/graph`, `GET /api/datasets/{id}/impact`
* **Requests:** `POST /api/requests`, `GET /api/requests`, `GET /api/requests/{id}`, `POST /api/requests/{id}/approve`, `POST /api/requests/{id}/deny`, `POST /api/requests/{id}/revoke`, `POST /api/requests/bulk-decision`
* **Audit & Live Events:** `GET /api/audit`, `GET /api/audit.csv`, `GET /api/events` (SSE), `GET /api/health`

## Lighthouse Mobile Score (Chrome Incognito, 3 runs)

* **Date:** TODO
* **Median Performance / Accessibility / Best Practices:** TODO

## Requirements Table

| Requirement | Status | Where in Code | How Tested |
| --- | --- | --- | --- |
| Schema, seed (`300 / 573 / 1140 / 5`, idempotent) | Done | `backend/migrations/001_initial_schema.sql`, `backend/app/seed.py` | `test_seed.py`, manual psql |
| Auth cookies (`httpOnly`, 30m JWT, rate limit) | Done | `backend/app/auth.py`, `backend/app/rate_limit.py` | `test_auth.py`, manual curl |
| Server-side RBAC + 404 anti-probing | Done | `backend/app/permissions.py` | `test_permissions.py` |
| Dataset search (`pg_trgm`) + gzip `/api/graph` | Done | `backend/app/datasets.py`, `002_dataset_search_indexes.sql` | `test_datasets.py` |
| Atomic race-safe state machine + bulk decisions | Done | `backend/app/requests.py`, `003_request_indexes.sql` | `test_requests.py` |
| Immutable `audit_log` + `app_user` + CSV protection | Done | `backend/app/audit.py`, `004_audit_immutability_and_app_role.sql` | `test_audit.py`, manual psql |
| Expiry worker (`DAY_SECONDS`) + SSE replay | Done | `backend/app/expiry.py`, `backend/app/events.py` | `test_expiry_and_events.py` |
| Recursive CTE impact query (constant queries) | Done | `backend/app/datasets.py` | `test_datasets.py`, BFS (`55` = `55`) |
| Consumer view (`/datasets`, `/my-requests`) | Done | `frontend/src/consumerPages.tsx` | Build + 360px check |
| Owner inbox (`/inbox`, max 50, optimistic rollback) | Done | `frontend/src/ownerPages.tsx` | Build + Playwright mock |
| Lineage graph (`/lineage`, Cytoscape, `?stress=1000`) | Done | `frontend/src/lineagePage.tsx` | Build + headless Chromium check (Q3 measured with mocked API fixture) |
| Auditor view (`/audit`, filters, CSV, live SSE) | Done | `frontend/src/auditPage.tsx`, `backend/app/audit.py` | Build + mocked-API Playwright filter/CSV check |
| Accessibility pass (skip link, alert region, motion) | Done | `App.tsx`, `feedback.tsx`, `hooks/useDialogFocus.ts`, `style.css` | Headless Chromium keyboard/dialog check (mocked API) |
| Playwright E2E (2-owner race + `DAY_SECONDS=5`) | Partial | `e2e/race_and_expiry.spec.ts` | TODO: run 5x cleanly against real Postgres/Docker stack |
| Public deployment & Lighthouse | Partial (unverified) | `Dockerfile`, `render.yaml`, `DEPLOY.md` | Not tested yet: no live URL or Lighthouse results recorded |

## Stand-ins and Assumptions

* Only the 5 required logins (`c1`, `c2`, `anna`, `ben`, `aud`) are seeded; other 28 owner names exist in `dataset_owners` without logins, and `anna`/`ben` are co-owners of every seeded dataset.
* Demo passwords are set via `SEED_PASSWORD` (no real personal data).
* Free-tier cloud hosts may sleep or interrupt long-lived SSE connections / background expiry tasks; local `make run` runs continuously.
* TODO: Note any test or E2E run not completed before submission.
* **Currently unverified:** real Docker/Postgres `make test`, real-stack Playwright E2E (including 5 clean runs), live Render deployment, and Lighthouse scores. The mocked-API checks above do not replace those runs.