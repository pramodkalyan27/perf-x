"""Run preparation, JMX download, and run inspection endpoints."""

import json
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from api.ai.provider import get_llm_provider
from api.analyzer.service import analyze_and_report_run
from api.config import get_settings
from api.correlator.engine import correlate_hars, load_overrides_yaml
from api.correlator.report import render_correlation_json, render_correlation_markdown
from api.db import get_db
from api.jmx_builder.builder import build_jmx_from_correlation
from api.jmx_builder.grouping import load_transaction_mappings_yaml
from api.jmx_builder.models import JmxBuildConfig
from api.jmx_builder.report import render_standardisation_json, render_standardisation_markdown
from api.jmx_builder.validator import validate_jmx_xml
from api.models import Run
from api.runners.base import RunnerContext
from api.runners.registry import get_runner
from api.storage import get_artifact_store, read_run_artifact_bytes, save_run_artifact
from api.workload.models import (
    WorkloadPreset,
    WorkloadValidationError,
    get_workload_preset,
    parse_workload_yaml,
)

router = APIRouter(prefix="/api/v1/runs", tags=["runs"])


def _generate_run_key(db: Session) -> str:
    date_prefix = datetime.now(UTC).strftime("%Y-%m-%d")
    existing = db.query(Run).filter(Run.run_key.like(f"{date_prefix}_run-%")).count()
    return f"{date_prefix}_run-{existing + 1:03d}"


@router.post("/prepare")
async def prepare_run(
    har1: Annotated[UploadFile, File(...)],
    har2: Annotated[UploadFile, File(...)],
    db: Annotated[Session, Depends(get_db)],
    workload_preset: Annotated[str, Form()] = "smoke",
    workload_yaml: Annotated[str, Form()] = "",
    overrides_yaml: Annotated[str, Form()] = "",
    grouping_yaml: Annotated[str, Form()] = "",
    runner_type: Annotated[str, Form()] = "jmeter_gha",
    baseline_mode: Annotated[str, Form()] = "last_successful",
    baseline_run_id: Annotated[str | None, Form()] = None,
    email_recipients: Annotated[str, Form()] = "",
) -> dict:
    """Parse two HARs, correlate dynamic values, build standardised JMX, and stage artifacts."""
    settings = get_settings()
    store = get_artifact_store(settings)

    try:
        har1_raw = await har1.read()
        har2_raw = await har2.read()
        har1_data = json.loads(har1_raw.decode("utf-8"))
        har2_data = json.loads(har2_raw.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"Invalid HAR JSON upload: {exc}") from exc

    # Resolve workload config
    try:
        if workload_yaml.strip():
            workload_cfg = parse_workload_yaml(workload_yaml)
        else:
            workload_cfg = get_workload_preset(WorkloadPreset(workload_preset))
    except (WorkloadValidationError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=f"Invalid workload configuration: {exc}") from exc

    overrides = load_overrides_yaml(overrides_yaml) if overrides_yaml.strip() else None
    mappings = load_transaction_mappings_yaml(grouping_yaml) if grouping_yaml.strip() else []

    llm = get_llm_provider(settings)
    corr_report = correlate_hars(
        har1_data,
        har2_data,
        overrides=overrides,
        llm_provider=llm,
        ai_fallback_enabled=settings.ai_correlation_fallback,
    )

    jmx_cfg = JmxBuildConfig(
        default_users=workload_cfg.users,
        default_rampup_sec=workload_cfg.ramp_up_sec,
        default_duration_sec=workload_cfg.duration_sec or 60,
        default_loops=-1 if workload_cfg.duration_sec else (workload_cfg.iterations or 1),
        default_scheduler=workload_cfg.duration_sec is not None,
        default_think_time_ms=workload_cfg.think_time_ms,
        default_pacing_ms=workload_cfg.pacing_ms,
        pacing_target_tps=workload_cfg.target_tps,
        transaction_mappings=mappings,
    )
    jmx_result = build_jmx_from_correlation(corr_report, config=jmx_cfg)
    validation = validate_jmx_xml(jmx_result.jmx_xml)
    if not validation.valid:
        raise HTTPException(
            status_code=500,
            detail=f"Generated JMX failed internal validation: {validation.errors}",
        )

    run_key = _generate_run_key(db)
    recipients = [r.strip() for r in email_recipients.split(",") if r.strip()]

    run = Run(
        run_key=run_key,
        status="jmx_ready",
        runner_type=runner_type,
        workload_preset=workload_cfg.preset.value,
        workload_json=workload_cfg.model_dump(mode="json", exclude_none=True),
        correlation_report_json=corr_report.model_dump(mode="json"),
        standardisation_report_json=jmx_result.report.model_dump(mode="json"),
        jmx_path=f"runs/{run_key}/test_plan.jmx",
        baseline_mode=baseline_mode,
        baseline_run_id=baseline_run_id,
        email_recipients_json=recipients,
    )
    db.add(run)
    db.flush()

    corr_md = render_correlation_markdown(corr_report)
    corr_json = render_correlation_json(corr_report)
    std_md = render_standardisation_markdown(jmx_result.report)
    std_json = render_standardisation_json(jmx_result.report)

    artifact_payloads: dict[str, tuple[str, bytes]] = {
        "har1": ("har1.json", har1_raw),
        "har2": ("har2.json", har2_raw),
        "jmx": ("test_plan.jmx", jmx_result.jmx_xml.encode("utf-8")),
        "workload_yaml": ("workload.yaml", workload_cfg.to_yaml().encode("utf-8")),
        "correlation_json": ("correlation_report.json", corr_json.encode("utf-8")),
        "correlation_md": ("correlation_report.md", corr_md.encode("utf-8")),
        "standardisation_json": ("standardisation_report.json", std_json.encode("utf-8")),
        "standardisation_md": ("standardisation_report.md", std_md.encode("utf-8")),
    }
    if jmx_result.csv_content:
        artifact_payloads["csv"] = ("testdata.csv", jmx_result.csv_content.encode("utf-8"))

    for art_type, (fname, data) in artifact_payloads.items():
        save_run_artifact(run, art_type, fname, data, store, settings)

    db.commit()
    db.refresh(run)

    return {
        "run_id": run.id,
        "run_key": run.run_key,
        "status": run.status,
        "correlation_report": corr_report.model_dump(mode="json"),
        "correlation_markdown": corr_md,
        "standardisation_report": jmx_result.report.model_dump(mode="json"),
        "standardisation_markdown": std_md,
        "workload": run.workload_json,
        "jmx_download_url": f"/api/v1/runs/{run.id}/jmx",
    }


@router.get("")
def list_runs(db: Annotated[Session, Depends(get_db)], limit: int = 50) -> list[dict]:
    """List recent performance test runs."""
    runs = db.query(Run).order_by(Run.created_at.desc()).limit(limit).all()
    return [
        {
            "run_id": r.id,
            "run_key": r.run_key,
            "status": r.status,
            "runner_type": r.runner_type,
            "workload_preset": r.workload_preset,
            "is_baseline": r.is_baseline,
            "sla_passed": r.sla_passed,
            "github_workflow_url": r.github_workflow_url,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "completed_at": r.completed_at.isoformat() if r.completed_at else None,
        }
        for r in runs
    ]


@router.get("/{run_id}")
def get_run(run_id: str, db: Annotated[Session, Depends(get_db)]) -> dict:
    """Return detailed information for a single run."""
    run = db.query(Run).filter(Run.id == run_id).first()
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    return {
        "run_id": run.id,
        "run_key": run.run_key,
        "status": run.status,
        "runner_type": run.runner_type,
        "workload_preset": run.workload_preset,
        "workload": run.workload_json,
        "correlation_report": run.correlation_report_json,
        "standardisation_report": run.standardisation_report_json,
        "github_folder": run.github_folder,
        "github_workflow_url": run.github_workflow_url,
        "external_run_id": run.external_run_id,
        "artifact_urls": run.artifact_urls_json,
        "baseline_mode": run.baseline_mode,
        "baseline_run_id": run.baseline_run_id,
        "is_baseline": run.is_baseline,
        "sla_passed": run.sla_passed,
        "ai_summary": run.ai_summary,
        "email_sent": run.email_sent,
        "error_message": run.error_message,
        "artifacts": [
            {"type": a.artifact_type, "storage_uri": a.storage_uri} for a in run.artifacts
        ],
    }


@router.get("/{run_id}/jmx")
def download_jmx(run_id: str, db: Annotated[Session, Depends(get_db)]) -> Response:
    """Download the generated standardised JMX file for a run."""
    run = db.query(Run).filter(Run.id == run_id).first()
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    content = read_run_artifact_bytes(run, "jmx", get_artifact_store())
    if content is None:
        raise HTTPException(status_code=404, detail="JMX artifact not found")
    return Response(
        content=content,
        media_type="application/xml",
        headers={"Content-Disposition": f'attachment; filename="{run.run_key}.jmx"'},
    )


class TriggerRunRequest(BaseModel):
    """Optional overrides when confirming and triggering a prepared run."""

    runner_type: str | None = None
    github_repo: str | None = None
    github_branch: str | None = None
    callback_url: str | None = None


class RunCallbackPayload(BaseModel):
    """Callback sent by GitHub Actions after headless JMeter finishes."""

    github_workflow_run_id: str | None = None
    github_workflow_url: str | None = None
    artifact_urls: dict | None = None
    statistics_json: dict | None = None
    jtl_text: str | None = None
    sla_passed: bool | None = None
    error_message: str | None = None


def _read_artifact_text(run: Run, artifact_type: str, store) -> str:
    data = read_run_artifact_bytes(run, artifact_type, store)
    return data.decode("utf-8") if data is not None else ""


@router.post("/{run_id}/trigger")
def trigger_run(
    run_id: str,
    db: Annotated[Session, Depends(get_db)],
    payload: TriggerRunRequest | None = None,
) -> dict:
    """Commit artifacts to GitHub (or BlazeMeter) and trigger load test execution."""
    settings = get_settings()
    store = get_artifact_store(settings)
    run = db.query(Run).filter(Run.id == run_id).first()
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    if run.status == "cancelled":
        raise HTTPException(status_code=409, detail="Run has been cancelled")

    req_data = payload or TriggerRunRequest()
    runner_name = req_data.runner_type or run.runner_type
    try:
        runner = get_runner(runner_name, settings=settings)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not runner.is_configured():
        raise HTTPException(
            status_code=400,
            detail=f"Runner '{runner_name}' is not configured. Check environment variables.",
        )

    context = RunnerContext(
        run_id=run.id,
        run_key=run.run_key,
        jmx_xml=_read_artifact_text(run, "jmx", store),
        csv_content=_read_artifact_text(run, "csv", store),
        workload_yaml=_read_artifact_text(run, "workload_yaml", store),
        workload_preset=run.workload_preset,
        correlation_json=_read_artifact_text(run, "correlation_json", store),
        correlation_md=_read_artifact_text(run, "correlation_md", store),
        standardisation_json=_read_artifact_text(run, "standardisation_json", store),
        github_repo=req_data.github_repo or settings.github_repo,
        github_branch=req_data.github_branch or settings.github_branch,
        callback_url=req_data.callback_url
        or f"{settings.api_base_url.rstrip('/')}/api/v1/runs/{run.id}/callback",
    )

    try:
        result = runner.trigger(context)
    except Exception as exc:  # noqa: BLE001
        run.status = "failed"
        run.error_message = str(exc)
        db.commit()
        raise HTTPException(status_code=502, detail=f"Runner trigger failed: {exc}") from exc

    run.runner_type = result.runner_type
    run.status = "triggered"
    run.github_repo = context.github_repo
    run.github_branch = context.github_branch
    run.github_folder = result.github_folder
    run.github_workflow_url = result.workflow_url
    run.external_run_id = result.external_run_id
    db.commit()
    db.refresh(run)

    return {
        "run_id": run.id,
        "run_key": run.run_key,
        "status": run.status,
        "runner_type": run.runner_type,
        "github_folder": run.github_folder,
        "workflow_url": run.github_workflow_url,
        "external_run_id": run.external_run_id,
        "commit_sha": result.commit_sha,
        "message": result.message,
    }


@router.post("/{run_id}/cancel")
def cancel_run(run_id: str, db: Annotated[Session, Depends(get_db)]) -> dict:
    """Cancel a staged run before execution."""
    run = db.query(Run).filter(Run.id == run_id).first()
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    run.status = "cancelled"
    db.commit()
    return {"run_id": run.id, "status": run.status}


@router.post("/{run_id}/callback")
def run_callback(
    run_id: str,
    payload: RunCallbackPayload,
    db: Annotated[Session, Depends(get_db)],
    x_ptlc_webhook_token: Annotated[str | None, Header()] = None,
) -> dict:
    """Receive execution results from GitHub Actions and store raw metrics artifacts."""
    settings = get_settings()
    if x_ptlc_webhook_token != settings.ptlc_webhook_token:
        raise HTTPException(status_code=401, detail="Invalid webhook token")

    run = db.query(Run).filter(Run.id == run_id).first()
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")

    store = get_artifact_store(settings)
    if payload.github_workflow_run_id:
        run.github_workflow_run_id = payload.github_workflow_run_id
    if payload.github_workflow_url:
        run.github_workflow_url = payload.github_workflow_url
    if payload.artifact_urls:
        run.artifact_urls_json = payload.artifact_urls
    if payload.sla_passed is not None:
        run.sla_passed = payload.sla_passed

    if payload.statistics_json is not None:
        save_run_artifact(
            run,
            "statistics_json",
            "statistics.json",
            json.dumps(payload.statistics_json, indent=2).encode("utf-8"),
            store,
            settings,
        )
    if payload.jtl_text:
        save_run_artifact(
            run, "jtl", "results.jtl", payload.jtl_text.encode("utf-8"), store, settings
        )

    if payload.error_message:
        run.status = "failed"
        run.error_message = payload.error_message
        db.commit()
        return {"run_id": run.id, "status": run.status}

    run.status = "analyzing"
    db.commit()

    if payload.statistics_json or payload.jtl_text:
        analysis = analyze_and_report_run(
            db=db,
            run=run,
            statistics_json=payload.statistics_json,
            jtl_text=payload.jtl_text,
            send_email=True,
            settings=settings,
        )
        return {
            "run_id": run.id,
            "status": run.status,
            "sla_passed": analysis["sla_passed"],
            "email_sent": analysis["email_sent"],
        }

    return {"run_id": run.id, "status": run.status}


class AnalyzeRunRequest(BaseModel):
    """Manual/direct analysis payload accepting statistics.json or raw JTL CSV."""

    statistics_json: dict | None = None
    jtl_text: str | None = None
    send_email: bool = True


@router.post("/{run_id}/analyze")
def analyze_run(
    run_id: str,
    payload: AnalyzeRunRequest,
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    """Analyze supplied JMeter results, compare with baseline, and email HTML report."""
    settings = get_settings()
    run = db.query(Run).filter(Run.id == run_id).first()
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    try:
        return analyze_and_report_run(
            db=db,
            run=run,
            statistics_json=payload.statistics_json,
            jtl_text=payload.jtl_text,
            send_email=payload.send_email,
            settings=settings,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{run_id}/report")
def get_run_report(run_id: str, db: Annotated[Session, Depends(get_db)]) -> dict:
    """Return stored transaction metrics, comparison deltas, AI summary, and HTML report."""
    run = db.query(Run).filter(Run.id == run_id).first()
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")

    html_report = _read_artifact_text(run, "html_report", get_artifact_store())
    return {
        "run_id": run.id,
        "run_key": run.run_key,
        "status": run.status,
        "sla_passed": run.sla_passed,
        "ai_summary": run.ai_summary,
        "email_sent": run.email_sent,
        "metrics": [
            {
                "transaction_name": m.transaction_name,
                "samples": m.samples,
                "avg_ms": m.avg_ms,
                "min_ms": m.min_ms,
                "max_ms": m.max_ms,
                "p90_ms": m.p90_ms,
                "p95_ms": m.p95_ms,
                "p99_ms": m.p99_ms,
                "tps": m.tps,
                "error_pct": m.error_pct,
                "error_count": m.error_count,
            }
            for m in run.metrics
        ],
        "comparisons": [
            {
                "transaction_name": c.transaction_name,
                "p95_change_pct": c.p95_change_pct,
                "avg_change_pct": c.avg_change_pct,
                "tps_change_pct": c.tps_change_pct,
                "error_pct_diff": c.error_pct_diff,
                "status": c.status,
                "sla_passed": c.sla_passed,
                "sla_breach_reason": c.sla_breach_reason,
            }
            for c in run.comparisons
        ],
        "html_report": html_report,
    }
