# AccessGate — Decisions

## Architecture Decisions

| Area | Choice | Why |
| --- | --- | --- |
| Backend | Python FastAPI + PostgreSQL + psycopg | Postgres gives triggers, row locks, recursive CTEs |
| Frontend | React + Vite + TypeScript, React Router, TanStack Query | Deep links, cache, optimistic updates with rollback |
| Auth | Server-side permission checks on every route, JWT in httpOnly cookie, 30 min expiry | EventSource cannot send headers, cookies solve SSE auth |
| Hosting shape | FastAPI also serves the built frontend, so one origin and one public URL | Avoids CORS and cookie trouble |
| Race | Single conditional UPDATE: set status where id matches AND status is pending, check rows affected | Atomic, no lock bugs |
| Expiry | `expires_at` stored at approval = `now + granted_days * DAY_SECONDS`; background loop every 1s | `DAY_SECONDS=5` gives testing mode |
| Audit | Trigger raises on UPDATE/DELETE/TRUNCATE, plus restricted `app_user` role with SELECT/INSERT only | Database itself refuses tampering |
| Live updates | SSE with increasing event IDs stored in DB, replayed via `Last-Event-ID` | Fixes 30-second disconnect question |
| Graph | Cytoscape.js (canvas) with preset positions by layer, measured at 300 vs 1,000 nodes | Measured justification required |
| Impact scope | Downstream datasets (transitive) plus active approved requests on the dataset and every downstream dataset | Documented decision |
| Owner logins | Seed exactly the 5 required logins (`c1`, `c2`, `anna`, `ben`, `aud`); other 28 owners stored without login | Matches brief |

## Q1: Authorisation

Checks live in two layers: FastAPI's `require_role(*roles)` dependency (validating JWT cookie, returning `401 UNAUTHENTICATED` when missing, `401 SESSION_EXPIRED` when expired, `403 FORBIDDEN` on wrong role) plus per-query `WHERE` scoping in `permissions.py` and route handlers. Consumers requesting another consumer's request ID receive `404 NOT_FOUND` (not `403`) so IDs cannot be probed.

* Verified with `curl.exe`: no cookie -> `401 UNAUTHENTICATED`; wrong password -> `401 INVALID_CREDENTIALS`.
* Verified with pytest: `test_auth.py` and `test_permissions.py`.

## Q2: Race

Approval and denial execute a single atomic statement: `UPDATE access_requests SET status=%s, decided_by=%s, decided_at=now(), granted_days=%s, expires_at=..., version=version+1 WHERE id=%s AND status='pending' RETURNING *`. If 0 rows are updated, the backend reads the latest `audit_log` row and returns `409 ALREADY_DECIDED` with `{status, decided_by_name, decided_at, granted_days, reason}`. The UI updates the row from the 409 details, keeps failed rows selected for retry in bulk decisions, and refreshes live via SSE.

* Verified with pytest: `test_concurrent_approve_vs_deny_returns_already_decided_with_details`.
* TODO: paste your live concurrent race output here.

## Q3: Graph at 1,000 nodes

Cytoscape.js (canvas) was chosen over d3 SVG (DOM nodes slow down) and React Flow (DOM-based, heavier at 1,000 nodes). Preset layer positions avoid force-layout overhead; `batch()`, `haystack` edges, `textureOnViewport`, and `hideEdgesOnViewport` keep panning fast.

* TODO: record 300 nodes vs `?stress=1000` DevTools timings (initial render, highlight time, pan FPS, bottleneck, before/after).

## Q4: 30-second disconnect

Every event is persisted in the `events` table with an increasing `bigserial` ID. On reconnect, `EventSource` automatically sends `Last-Event-ID`, `/api/events` replays missed rows (`id > last_id`) scoped by role, and the frontend `useEventStream` hook also invalidates active queries on reconnect.

* Verified with pytest: `test_sse_events_auth_replay_role_scoping_and_heartbeat`.
* TODO: record your DevTools 30-second offline test result here.

## Q5: Cuts

* Seeded only the 5 required logins instead of all 32 owner names (keeps demo simple and matches brief).
* Deferred password reset flows and full offline write queuing (outside core access-control workflow).
* TODO: list any other cut you made before submission and why.

## AI Log

See `ai-log.md` (3 real entries recorded).