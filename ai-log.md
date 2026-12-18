# AI Log

Real cases caught and fixed while building AccessGate:

## Entry 1 — Missing `/api/health` route

* **What I asked:** Phase 1 skeleton with all API routes under `/api` and a `/health` endpoint.
* **What was wrong / incomplete / unsafe:** The AI mounted the health endpoint only at `/health`, so `GET /api/health` returned `404 Not found`.
* **How I noticed:** Ran `Invoke-RestMethod http://localhost:8000/api/health` during the Phase 1 manual check.
* **What I did:** Asked the AI to add `GET /api/health` (keeping `/health` working too), update the backend test to assert both, and rebuild the container.

## Entry 2 — `graph.json` excluded from initial Git commit

* **What I asked:** Create the Phase 1 repo skeleton and keep `graph.json` untouched.
* **What was wrong / incomplete / unsafe:** The AI left `backend/data/graph.json` untracked, which would cause a clean clone to fail at seed time (score cap at 40).
* **How I noticed:** Ran `git ls-files backend/data/graph.json` and `git status` during the Phase 1 manual check.
* **What I did:** Staged and committed `backend/data/graph.json` untouched before continuing to Phase 2.

## Entry 3 — Playwright browser install filled C: drive (`ENOSPC`)

* **What I asked:** Set up Playwright E2E tests in the repo.
* **What was wrong / incomplete / unsafe:** Default Playwright Chromium install wrote to `C:` (only 4.93 GB free) and failed with `ENOSPC`.
* **How I noticed:** Saw the `ENOSPC` error in the Phase 1/E2E summary and checked Windows drive space.
* **What I did:** Moved Docker Desktop's WSL disk image to `D:\DockerDesktopWSL` (outside the repo) and configured `PLAYWRIGHT_BROWSERS_PATH=D:\ms-playwright` so installs use the drive with 116 GB free.

## Entry 4 — Dialog focus/ARIA gaps, audit filters/CSV, and lineage stress graph drift

* **What I asked:** Finish the accessibility pass, complete the auditor filters/CSV interactions, and produce reproducible normal-vs-stress lineage timings.

* **What was wrong / incomplete / unsafe:** Dialogs did not consistently trap/restore focus or close on Escape; form errors were not tied to inputs with `aria-invalid`/`aria-describedby`; the audit page lacked a `created` from-state filter, local datetime conversion, and a true button for CSV export; the stress graph builder could add edges whose endpoints were not included; timing logs were suppressed in normal mode.
* **How I noticed:** Code review against the Phase 14 requirements plus headless Chromium keyboard checks and mocked-API UI tests.
* **What I did:** Added `useDialogFocus` and applied it to all dialogs; added error associations and `noValidate` where custom validation is used; updated audit filters/local datetime/CSV button; fixed the stress graph builder to emit deterministic 1,000 nodes / 1,855 edges with valid endpoints; enabled timing logs in both modes; re-ran build and mocked-API browser checks.