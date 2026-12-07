"""Baseline management and non-secret settings inspection endpoints."""

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from api.config import get_settings
from api.db import get_db
from api.models import Run

router = APIRouter(prefix="/api/v1", tags=["baselines", "settings"])


class SetBaselineRequest(BaseModel):
    """Request payload when pinning a run as the baseline."""

    label: str | None = None


@router.get("/baselines")
def list_baselines(db: Annotated[Session, Depends(get_db)]) -> dict:
    """List pinned baseline(s) and recent completed runs eligible for pinning."""
    pinned = (
        db.query(Run)
        .filter(Run.is_baseline.is_(True))
        .order_by(Run.created_at.desc())
        .all()
    )
    completed = (
        db.query(Run)
        .filter(Run.status == "completed")
        .order_by(Run.completed_at.desc(), Run.created_at.desc())
        .limit(25)
        .all()
    )

    def _row(r: Run) -> dict:
        return {
            "run_id": r.id,
            "run_key": r.run_key,
            "baseline_label": r.baseline_label,
            "is_baseline": r.is_baseline,
            "workload_preset": r.workload_preset,
            "sla_passed": r.sla_passed,
            "completed_at": r.completed_at.isoformat() if r.completed_at else None,
        }

    return {
        "pinned": [_row(r) for r in pinned],
        "completed_runs": [_row(r) for r in completed],
    }


@router.post("/runs/{run_id}/baseline")
def pin_run_as_baseline(
    run_id: str,
    db: Annotated[Session, Depends(get_db)],
    payload: SetBaselineRequest | None = None,
) -> dict:
    """Set a completed run as the active pinned baseline."""
    run = db.query(Run).filter(Run.id == run_id).first()
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    if run.status != "completed":
        raise HTTPException(status_code=400, detail="Only completed runs can be pinned as baseline.")

    # Unpin existing baseline(s) so one active pinned baseline is unambiguous
    db.query(Run).filter(Run.is_baseline.is_(True)).update({"is_baseline": False})
    run.is_baseline = True
    run.baseline_label = (payload.label if payload and payload.label else None) or run.run_key
    db.commit()
    return {
        "run_id": run.id,
        "run_key": run.run_key,
        "is_baseline": run.is_baseline,
        "baseline_label": run.baseline_label,
    }


@router.get("/settings")
def get_public_settings() -> dict:
    """Return non-secret configuration and masked env-var status (never raw secrets)."""
    cfg = get_settings()
    return {
        "app_env": cfg.app_env,
        "database_backend": "sqlite" if cfg.database_url.startswith("sqlite") else "postgres",
        "storage_backend": cfg.storage_backend,
        "github": {
            "repo": cfg.github_repo or "(not set)",
            "branch": cfg.github_branch,
            "token_configured": bool(cfg.github_token),
            "token_env_var": "GITHUB_TOKEN",
        },
        "smtp": {
            "host": cfg.smtp_host,
            "port": cfg.smtp_port,
            "use_tls": cfg.smtp_use_tls,
            "user_configured": bool(cfg.smtp_user),
            "password_configured": bool(cfg.smtp_password),
            "password_env_var": "SMTP_PASSWORD",
        },
        "runners": {
            "jmeter_gha_configured": bool(cfg.github_token and cfg.github_repo),
            "blazemeter_configured": bool(cfg.blazemeter_api_key and cfg.blazemeter_api_secret),
            "blazemeter_key_env_var": "BLAZEMETER_API_KEY",
        },
        "ai": {
            "provider": cfg.ai_provider,
            "correlation_fallback": cfg.ai_correlation_fallback,
            "report_summary": cfg.ai_report_summary,
        },
        "regression_p95_threshold_pct": cfg.regression_p95_threshold_pct,
    }


@router.get("/samples/{flow}")
def get_sample_hars(flow: str) -> dict:
    """Return built-in synthetic HAR pairs so users can demo the UI without local HAR files."""
    if flow not in {"demo_shop", "portal"}:
        raise HTTPException(status_code=404, detail="Unknown sample flow. Use 'demo_shop' or 'portal'.")
    sample_dir = Path(__file__).resolve().parent.parent.parent / "sample_data"
    har1_path = sample_dir / f"{flow}_har1.json"
    har2_path = sample_dir / f"{flow}_har2.json"
    if not har1_path.exists() or not har2_path.exists():
        raise HTTPException(status_code=404, detail="Sample HAR files not found.")
    return {
        "flow": flow,
        "har1": har1_path.read_text(encoding="utf-8"),
        "har2": har2_path.read_text(encoding="utf-8"),
    }
