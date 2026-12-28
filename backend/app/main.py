"""Fathom's backend: the FastAPI application.

    uvicorn app.main:app --reload --port 8000
"""

import logging
import secrets
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.config import get_settings
from app.database import Base, engine
from app.routers.evaluations import router as eval_router
from app.routers.graph import router as graph_router
from app.routers.ingest import router as ingest_router
from app.routers.overview import router as overview_router
from app.routers.rewind import replay_router
from app.routers.rewind import router as rewind_router

logger = logging.getLogger("fathom")
settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Create missing tables on startup and close the connections at the end."""
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.create_all)
    if not settings.FATHOM_API_KEY:
        logger.warning("FATHOM_API_KEY is not set: anyone who can reach this server can read traces and re-run agents")
    yield
    await engine.dispose()


async def require_key(request: Request, call_next):
    """Refuse API requests without the access key, if one is configured."""
    key = settings.FATHOM_API_KEY
    if key and request.url.path.startswith("/api/") and request.url.path != "/api/v1/health":
        sent = request.headers.get("authorization", "")
        if not secrets.compare_digest(sent.encode(), f"Bearer {key}".encode()):
            return JSONResponse({"detail": "This server needs an access key."}, status_code=401)
    return await call_next(request)


def create_app(ui_dir: str | None = settings.UI_DIR) -> FastAPI:
    app = FastAPI(
        title="Fathom",
        description="Records AI agent runs and proves which step made them fail.",
        version="0.3.0",
        lifespan=lifespan,
    )
    app.middleware("http")(require_key)
    # Added after the key check, so it runs first and answers a browser's preflight, which carries no key.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    for router in (ingest_router, eval_router, graph_router, rewind_router, replay_router, overview_router):
        app.include_router(router)

    @app.get("/api/v1/health", tags=["Health"])
    async def api_health():
        return {"status": "ok"}

    if ui_dir:
        app.mount("/", StaticFiles(directory=ui_dir, html=True))
    else:

        @app.get("/", tags=["Health"])
        async def root():
            return {"status": "healthy", "service": "Fathom", "version": app.version}

    return app


app = create_app()
