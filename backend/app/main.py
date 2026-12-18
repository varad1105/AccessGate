import asyncio
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

# Record from before third-party/app imports so startup logs separate Python import time.
_MODULE_IMPORT_STARTED_AT = time.perf_counter()

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.audit import router as audit_router
from app.auth import router as auth_router
from app.datasets import router as datasets_router
from app.errors import register_error_handlers
from app.events import router as events_router
from app.expiry import run_expiry_loop
from app.requests import router as requests_router

logger = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    stop_event = asyncio.Event()
    ready_event = asyncio.Event()
    application.state.stop_event = stop_event
    application.state.db_ready = ready_event
    application.state.startup_error = None
    loop = asyncio.get_running_loop()
    bootstrap_task: asyncio.Task[None] | None = None

    async def bootstrap_database() -> None:
        started_at = time.perf_counter()
        try:
            # Import seed module inside the background task so Uvicorn binds immediately.
            from app.seed import main as initialize_database

            await asyncio.to_thread(initialize_database)
            logger.info(
                "[startup] background database initialization complete in %.2fs",
                time.perf_counter() - started_at,
            )
        except Exception as exc:
            application.state.startup_error = exc
            logger.exception(
                "[startup] background database initialization failed after %.2fs",
                time.perf_counter() - started_at,
            )
        finally:
            ready_event.set()

        if application.state.startup_error is None and not stop_event.is_set():
            await run_expiry_loop(stop_event)

    def start_bootstrap() -> None:
        nonlocal bootstrap_task
        bootstrap_task = loop.create_task(bootstrap_database())

    # Schedule after startup completes so Uvicorn opens the port before any heavy work.
    bootstrap_handle = loop.call_later(0.2, start_bootstrap)
    logger.info("[startup] background database initialization scheduled")
    try:
        yield
    finally:
        bootstrap_handle.cancel()
        stop_event.set()
        if bootstrap_task is not None:
            await bootstrap_task


app = FastAPI(title="AccessGate", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=500)


@app.middleware("http")
async def wait_for_database_ready(request: Request, call_next):
    ready_event = getattr(request.app.state, "db_ready", None)
    if (
        ready_event is not None
        and request.url.path.startswith("/api/")
        and request.url.path != "/api/health"
    ):
        await ready_event.wait()
    return await call_next(request)


register_error_handlers(app)
app.include_router(auth_router)
app.include_router(datasets_router)
app.include_router(requests_router)
app.include_router(audit_router)
app.include_router(events_router)
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


@app.get("/api/health")
@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


if STATIC_DIR.is_dir():
    app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def serve_frontend(path: str) -> FileResponse:
    if path == "api" or path.startswith("api/"):
        raise HTTPException(status_code=404, detail="Not found")

    index_file = STATIC_DIR / "index.html"
    if not index_file.is_file():
        raise HTTPException(status_code=404, detail="Frontend build not found")
    return FileResponse(index_file)


logger.info(
    "[startup] application module imported in %.3fs",
    time.perf_counter() - _MODULE_IMPORT_STARTED_AT,
)
