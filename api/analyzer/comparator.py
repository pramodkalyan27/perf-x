"""Compare current run metrics against a baseline and evaluate workload SLAs."""

from pydantic import BaseModel, Field

from api.analyzer.parser import ParsedTransactionMetric
from api.workload.models import WorkloadConfig


class TransactionComparison(BaseModel):
    """Comparison row for a single transaction."""

    transaction_name: str
    current: ParsedTransactionMetric
    baseline: ParsedTransactionMetric | None = None
    p95_change_pct: float | None = None
    avg_change_pct: float | None = None
    tps_change_pct: float | None = None
    error_pct_diff: float | None = None
    status: str  # Improved | Same | Regressed | New
    sla_passed: bool = True
    sla_breach_reason: str | None = None


class ComparisonSummary(BaseModel):
    """Full comparison and SLA summary for a run."""

    baseline_run_key: str | None = None
    overall_sla_passed: bool
    overall_status: str  # Improved | Same | Regressed | BaselineMissing
    items: list[TransactionComparison] = Field(default_factory=list)
    top_slowest: list[ParsedTransactionMetric] = Field(default_factory=list)
    error_transactions: list[ParsedTransactionMetric] = Field(default_factory=list)


def _pct_change(current: float, baseline: float) -> float | None:
    if baseline == 0.0:
        return None if current == 0.0 else 100.0
    return round(((current - baseline) / baseline) * 100.0, 2)


def compare_run_metrics(
    current_metrics: list[ParsedTransactionMetric],
    baseline_metrics: list[ParsedTransactionMetric] | None,
    workload: WorkloadConfig | None = None,
    regression_threshold_pct: float = 10.0,
    baseline_run_key: str | None = None,
) -> ComparisonSummary:
    """Compare current metrics against baseline and evaluate per-transaction SLAs."""
    base_map = {m.transaction_name: m for m in (baseline_metrics or [])}
    items: list[TransactionComparison] = []
    overall_sla_passed = True
    any_regressed = False
    any_improved = False

    for cur in current_metrics:
        base = base_map.get(cur.transaction_name)
        p95_chg = _pct_change(cur.p95_ms, base.p95_ms) if base else None
        avg_chg = _pct_change(cur.avg_ms, base.avg_ms) if base else None
        tps_chg = _pct_change(cur.tps, base.tps) if base else None
        err_diff = round(cur.error_pct - base.error_pct, 2) if base else None

        if base is None:
            status = "New"
        elif p95_chg is not None and p95_chg > regression_threshold_pct:
            status = "Regressed"
            if cur.transaction_name != "Total":
                any_regressed = True
        elif p95_chg is not None and p95_chg < -regression_threshold_pct:
            status = "Improved"
            if cur.transaction_name != "Total":
                any_improved = True
        else:
            status = "Same"

        sla_ok = True
        breach_reasons: list[str] = []
        if workload and cur.transaction_name != "Total":
            sla = workload.get_sla_for(cur.transaction_name)
            if cur.p95_ms > sla.p95_ms:
                breach_reasons.append(f"p95 {cur.p95_ms:.1f}ms > {sla.p95_ms:.1f}ms")
            if sla.p90_ms is not None and cur.p90_ms > sla.p90_ms:
                breach_reasons.append(f"p90 {cur.p90_ms:.1f}ms > {sla.p90_ms:.1f}ms")
            if cur.error_pct > sla.max_error_pct:
                breach_reasons.append(f"error% {cur.error_pct:.2f}% > {sla.max_error_pct:.2f}%")
            if breach_reasons:
                sla_ok = False
                overall_sla_passed = False

        items.append(
            TransactionComparison(
                transaction_name=cur.transaction_name,
                current=cur,
                baseline=base,
                p95_change_pct=p95_chg,
                avg_change_pct=avg_chg,
                tps_change_pct=tps_chg,
                error_pct_diff=err_diff,
                status=status,
                sla_passed=sla_ok,
                sla_breach_reason="; ".join(breach_reasons) if breach_reasons else None,
            )
        )

    non_total = [m for m in current_metrics if m.transaction_name != "Total"]
    top_slowest = sorted(non_total, key=lambda m: m.p95_ms, reverse=True)[:5]
    error_tx = [m for m in non_total if m.error_count > 0 or m.error_pct > 0]

    if not baseline_metrics:
        overall_status = "BaselineMissing"
    elif any_regressed:
        overall_status = "Regressed"
    elif any_improved:
        overall_status = "Improved"
    else:
        overall_status = "Same"

    return ComparisonSummary(
        baseline_run_key=baseline_run_key,
        overall_sla_passed=overall_sla_passed,
        overall_status=overall_status,
        items=items,
        top_slowest=top_slowest,
        error_transactions=error_tx,
    )
