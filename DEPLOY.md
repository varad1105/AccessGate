# Deploying AccessGate

## 1. Create PostgreSQL on Neon or Supabase
1. Create a free-tier PostgreSQL 16 database on [Neon](https://neon.tech) or [Supabase](https://supabase.com).
2. Copy the connection string (`postgresql://...`).

## 2. Deploy the App on Render
1. In [Render](https://render.com), click **New ? Web Service** (or **Blueprint** using `render.yaml`).
2. Connect your GitHub repo `varad1105/AccessGate`.
3. Choose **Docker** runtime (uses root `Dockerfile`, which builds the React frontend and serves it via FastAPI on `$PORT`).
4. Set these environment variables in Render's secret settings (never commit them to Git):
   - `DATABASE_URL` = your Neon/Supabase connection string
   - `JWT_SECRET` = a long random secret (Render can generate this automatically)
   - `SEED_PASSWORD` = demo password for the 5 seeded accounts
   - `DAY_SECONDS` = `86400` (set to `5` only if demonstrating fast expiry)
   - `COOKIE_SECURE` = `true`
5. Deploy! On startup, FastAPI automatically applies idempotent SQL migrations and seeds `graph.json` + the 5 demo users.

## 3. Post-Deploy Verification
1. Open `<your-render-url>/api/health` and confirm `{"status": "ok"}`.
2. Log in with all 5 accounts: `c1`, `c2`, `anna`, `ben`, `aud`.
3. Run Lighthouse in Chrome Incognito (Mobile mode) on the consumer page **3 times** and record the median Performance, Accessibility, and Best Practices scores in `README.md`.
4. Note any free-tier limits (sleep/cold start, background expiry task, or SSE disconnects) honestly in the Stand-ins table in `README.md`.

## Local Stack
`make run` (or `docker compose up --build`) continues to work locally with `.env.example` copied to `.env`.
