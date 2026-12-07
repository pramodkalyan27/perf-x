"""Health check endpoint."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from api.config import get_settings
from api.db import get_db
from api.models import Base

router = APIRouter(tags=["health"])


@router.get("/health")
def health_check(db: Annotated[Session, Depends(get_db)]) -> dict:
    """Verify database connectivity, ensure schema exists, and report readiness."""
    db_ok = True
    db_error: str | None = None
    try:
        db.execute(text("SELECT 1"))
        Base.metadata.create_all(bind=db.get_bind())
    except Exception as exc:  # noqa: BLE001
        db_ok = False
        db_error = type(exc).__name__
    settings = get_settings()
    payload = {
        "status": "ok" if db_ok else "degraded",
        "database": "ok" if db_ok else "error",
        "storage_backend": settings.storage_backend,
        "ai_provider": settings.ai_provider,
    }
    if db_error:
        payload["database_error"] = db_error
    return payload
