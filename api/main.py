"""FastAPI application entrypoint for PTLC Pipeline."""

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from api.config import get_settings
from api.db import engine
from api.logging_config import configure_logging
from api.models import Base
from api.routers import baselines, health, runs, workloads

logger = logging.getLogger(__name__)


def ensure_tables() -> None:
    """Create database tables if needed without crashing app startup on DB errors."""
    try:
        Base.metadata.create_all(bind=engine)
    except Exception as exc:  # noqa: BLE001
        logger.error("Database schema initialization failed: %s", type(exc).__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    configure_logging(settings.log_level)
    ensure_tables()
    yield


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    if os.getenv("VERCEL") == "1":
        ensure_tables()

    app = FastAPI(
        title="PTLC Pipeline API",
        version="0.1.0",
        description="Automated Performance Test Lifecycle API",
        lifespan=lifespan,
    )
    app.include_router(health.router)
    app.include_router(workloads.router)
    app.include_router(runs.router)
    app.include_router(baselines.router)

    public_dir = Path(__file__).resolve().parent.parent / "public"
    if public_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(public_dir), html=True), name="web-ui")

    return app


app = create_app()
