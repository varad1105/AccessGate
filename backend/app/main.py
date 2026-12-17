import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException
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
from app.seed import main as initialize_database

@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    initialize_database()
    stop_event = asyncio.Event()
    application.state.stop_event = stop_event
    expiry_task = asyncio.create_task(run_expiry_loop(stop_event))
    try:
        yield
    finally:
        stop_event.set()
        await expiry_task


app = FastAPI(title="AccessGate", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=500)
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
