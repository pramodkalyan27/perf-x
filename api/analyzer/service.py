"""End-to-end run analysis service: parse, persist metrics, compare baseline, AI, email."""

import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from api.ai.provider import get_llm_provider
from api.analyzer.ai_summary import generate_verified_ai_summary
from api.analyzer.comparator import ComparisonSummary, compare_run_metrics
from api.analyzer.emailer import render_html_report, send_report_email
from api.analyzer.parser import ParsedTransactionMetric, parse_jtl_csv, parse_statistics_json
from api.config import Settings, get_settings
from api.models import ComparisonResult, Run, TransactionMetric
from api.storage import get_artifact_store, save_run_artifact
from api.workload.models import WorkloadConfig

logger = logging.getLogger(__name__)


def _resolve_baseline_run(db: Session, current_run: Run) -> Run | None:
    if current_run.baseline_mode == "pinned":
        if current_run.baseline_run_id:
            pinned = db.query(Run).filter(Run.id == current_run.baseline_run_id).first()
            if pinned and pinned.metrics:
                return pinned
        pinned_latest = (
            db.query(Run)
            .filter(Run.is_baseline.is_(True), Run.id != current_run.id)
            .order_by(Run.created_at.desc())
            .first()
        )
        if pinned_latest and pinned_latest.metrics:
            return pinned_latest

    # Default / fallback: last successful run excluding current run
    return (
        db.query(Run)
        .filter(Run.status == "completed", Run.id != current_run.id)
        .order_by(Run.completed_at.desc(), Run.created_at.desc())
        .first()
    )


def _orm_metrics_to_parsed(rows: list[TransactionMetric]) -> list[ParsedTransactionMetric]:
    return [
        ParsedTransactionMetric(
            transaction_name=r.transaction_name,
            samples=r.samples,
            avg_ms=r.avg_ms,
            min_ms=r.min_ms,
            max_ms=r.max_ms,
            p90_ms=r.p90_ms,
            p95_ms=r.p95_ms,
            p99_ms=r.p99_ms,
            tps=r.tps,
            error_pct=r.error_pct,
            error_count=r.error_count,
        )
        for r in rows
    ]


def analyze_and_report_run(
    db: Session,
    run: Run,
    statistics_json: dict[str, Any] | None = None,
    jtl_text: str | None = None,
    send_email: bool = True,
    dashboard_attachment: tuple[str, bytes] | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Parse results, store metrics, compare vs baseline, run AI summary, and send email."""
    cfg = settings or get_settings()
    store = get_artifact_store(cfg)

    if statistics_json:
        parsed_metrics = parse_statistics_json(statistics_json)
    elif jtl_text:
        parsed_metrics = parse_jtl_csv(jtl_text)
    else:
        raise ValueError("Either statistics_json or jtl_text must be provided for analysis.")

    if not parsed_metrics:
        raise ValueError("No transaction metrics could be parsed from the supplied results.")

    # Clear prior metrics/comparisons if re-analyzing
    db.query(TransactionMetric).filter(TransactionMetric.run_id == run.id).delete()
    db.query(ComparisonResult).filter(ComparisonResult.run_id == run.id).delete()

    for m in parsed_metrics:
        db.add(
            TransactionMetric(
                run_id=run.id,
                transaction_name=m.transaction_name,
                samples=m.samples,
                avg_ms=m.avg_ms,
                min_ms=m.min_ms,
                max_ms=m.max_ms,
                p90_ms=m.p90_ms,
                p95_ms=m.p95_ms,
                p99_ms=m.p99_ms,
                tps=m.tps,
                error_pct=m.error_pct,
                error_count=m.error_count,
            )
        )

    baseline_run = _resolve_baseline_run(db, run)
    baseline_metrics = _orm_metrics_to_parsed(baseline_run.metrics) if baseline_run else None
    workload_cfg = WorkloadConfig.model_validate(run.workload_json) if run.workload_json else None

    summary: ComparisonSummary = compare_run_metrics(
        current_metrics=parsed_metrics,
        baseline_metrics=baseline_metrics,
        workload=workload_cfg,
        regression_threshold_pct=cfg.regression_p95_threshold_pct,
        baseline_run_key=baseline_run.run_key if baseline_run else None,
    )

    for item in summary.items:
        db.add(
            ComparisonResult(
                run_id=run.id,
                baseline_run_id=baseline_run.id if baseline_run else None,
                transaction_name=item.transaction_name,
                p95_change_pct=item.p95_change_pct,
                avg_change_pct=item.avg_change_pct,
                tps_change_pct=item.tps_change_pct,
                error_pct_diff=item.error_pct_diff,
                status=item.status,
                sla_passed=item.sla_passed,
                sla_breach_reason=item.sla_breach_reason,
            )
        )

    ai_summary_text: str | None = None
    ai_rejected = False
    if cfg.ai_report_summary:
        llm = get_llm_provider(cfg)
        ai_summary_text, ai_rejected = generate_verified_ai_summary(llm, summary)

    html_report = render_html_report(
        run_key=run.run_key,
        runner_type=run.runner_type,
        workload=run.workload_json or {},
        summary=summary,
        ai_summary=ai_summary_text,
        workflow_url=run.github_workflow_url,
        artifact_links=run.artifact_urls_json or {},
    )
    save_run_artifact(
        run,
        "html_report",
        "report_email.html",
        html_report.encode("utf-8"),
        store,
        cfg,
    )

    email_sent = False
    recipients = run.email_recipients_json or []
    if send_email and recipients:
        sla_label = "PASS" if summary.overall_sla_passed else "FAIL"
        subject = f"[PTLC] {run.run_key} | SLA: {sla_label} | Status: {summary.overall_status}"
        att_name, att_bytes = dashboard_attachment if dashboard_attachment else (None, None)
        try:
            email_sent = send_report_email(
                recipients=recipients,
                subject=subject,
                html_body=html_report,
                attachment_name=att_name,
                attachment_bytes=att_bytes,
                settings=cfg,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Email delivery failed for run %s: %s", run.run_key, exc)

    run.baseline_run_id = baseline_run.id if baseline_run else run.baseline_run_id
    run.sla_passed = summary.overall_sla_passed
    run.ai_summary = ai_summary_text
    run.email_sent = email_sent
    run.status = "completed"
    run.completed_at = datetime.now(UTC)
    db.commit()
    db.refresh(run)

    return {
        "run_id": run.id,
        "run_key": run.run_key,
        "status": run.status,
        "sla_passed": run.sla_passed,
        "overall_comparison_status": summary.overall_status,
        "baseline_run_key": summary.baseline_run_key,
        "ai_summary": ai_summary_text,
        "ai_rejected": ai_rejected,
        "email_sent": email_sent,
        "summary": summary.model_dump(mode="json"),
        "html_report": html_report,
    }
