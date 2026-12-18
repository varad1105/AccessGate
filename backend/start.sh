#!/bin/sh
set -eu

PORT="${PORT:-8000}"
echo "[startup] $(date -u '+%Y-%m-%dT%H:%M:%SZ') entrypoint launching uvicorn on 0.0.0.0:${PORT}"
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT}"
