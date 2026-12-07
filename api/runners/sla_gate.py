"""Workload property exporter and SLA performance gate for CI/CD workflows."""

import argparse
import json
import sys
from pathlib import Path

from pydantic import BaseModel, Field

from api.workload.models import WorkloadConfig, parse_workload_yaml


class SlaEvaluationItem(BaseModel):
    """SLA pass/fail outcome for a single transaction."""

    transaction_name: str
    passed: bool
    reasons: list[str] = Field(default_factory=list)


class SlaGateResult(BaseModel):
    """Overall SLA gate decision."""

    passed: bool
    items: list[SlaEvaluationItem] = Field(default_factory=list)


def evaluate_statistics_against_workload(
    stats_data: dict,
    workload: WorkloadConfig,
) -> SlaGateResult:
    """Evaluate JMeter statistics.json entries against workload.yaml SLA targets."""
    items: list[SlaEvaluationItem] = []
    overall_passed = True

    for tx_name, row in stats_data.items():
        if not isinstance(row, dict) or tx_name == "Total":
            continue
        sla = workload.get_sla_for(tx_name)
        reasons: list[str] = []

        p95 = float(row.get("pct2ResTime", row.get("p95_ms", 0.0)))
        p90 = float(row.get("pct1ResTime", row.get("p90_ms", 0.0)))
        err_pct = float(row.get("errorPct", row.get("error_pct", 0.0)))

        if p95 > sla.p95_ms:
            reasons.append(f"p95 {p95:.1f}ms > {sla.p95_ms:.1f}ms")
        if sla.p90_ms is not None and p90 > sla.p90_ms:
            reasons.append(f"p90 {p90:.1f}ms > {sla.p90_ms:.1f}ms")
        if err_pct > sla.max_error_pct:
            reasons.append(f"error% {err_pct:.2f}% > {sla.max_error_pct:.2f}%")

        tx_ok = len(reasons) == 0
        if not tx_ok:
            overall_passed = False
        items.append(SlaEvaluationItem(transaction_name=tx_name, passed=tx_ok, reasons=reasons))

    return SlaGateResult(passed=overall_passed, items=items)


def workload_to_cli_flags(workload: WorkloadConfig) -> str:
    """Format JMeter -J flags from a WorkloadConfig."""
    return " ".join(f"-J{k}={v}" for k, v in workload.to_jmeter_properties().items())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PTLC Workload Property & SLA Gate Helper")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_props = sub.add_parser("props", help="Print JMeter -J flags from workload.yaml")
    p_props.add_argument("--workload", required=True)

    p_gate = sub.add_parser("gate", help="Check statistics.json against workload.yaml SLAs")
    p_gate.add_argument("--workload", required=True)
    p_gate.add_argument("--stats", required=True)

    args = parser.parse_args(argv)
    wl = parse_workload_yaml(Path(args.workload).read_text(encoding="utf-8"))

    if args.cmd == "props":
        print(workload_to_cli_flags(wl))
        return 0

    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    result = evaluate_statistics_against_workload(stats, wl)
    print(result.model_dump_json(indent=2))
    return 0 if result.passed else 1


if __name__ == "__main__":
    sys.exit(main())
