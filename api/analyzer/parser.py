"""Parse JMeter statistics.json and JTL CSV outputs into standardized transaction metrics."""

import csv
import io
import math
from typing import Any

from pydantic import BaseModel


class ParsedTransactionMetric(BaseModel):
    """Normalized metrics for a single transaction (or Total)."""

    transaction_name: str
    samples: int
    avg_ms: float
    min_ms: float
    max_ms: float
    p90_ms: float
    p95_ms: float
    p99_ms: float
    tps: float
    error_pct: float
    error_count: int


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    rank = (pct / 100.0) * (len(sorted_vals) - 1)
    low = int(math.floor(rank))
    high = int(math.ceil(rank))
    if low == high:
        return sorted_vals[low]
    weight = rank - low
    return sorted_vals[low] * (1.0 - weight) + sorted_vals[high] * weight


def parse_statistics_json(stats_data: dict[str, Any]) -> list[ParsedTransactionMetric]:
    """Parse JMeter HTML dashboard statistics.json into ParsedTransactionMetric list."""
    metrics: list[ParsedTransactionMetric] = []
    for label, row in stats_data.items():
        if not isinstance(row, dict):
            continue
        samples = int(row.get("sampleCount", 0))
        error_count = int(row.get("errorCount", 0))
        error_pct = float(
            row.get("errorPct", (error_count / samples * 100.0) if samples else 0.0)
        )
        metrics.append(
            ParsedTransactionMetric(
                transaction_name=str(label),
                samples=samples,
                avg_ms=round(float(row.get("meanResTime", 0.0)), 2),
                min_ms=round(float(row.get("minResTime", 0.0)), 2),
                max_ms=round(float(row.get("maxResTime", 0.0)), 2),
                p90_ms=round(float(row.get("pct1ResTime", 0.0)), 2),
                p95_ms=round(float(row.get("pct2ResTime", 0.0)), 2),
                p99_ms=round(float(row.get("pct3ResTime", 0.0)), 2),
                tps=round(float(row.get("throughput", 0.0)), 3),
                error_pct=round(error_pct, 2),
                error_count=error_count,
            )
        )
    return metrics


def parse_jtl_csv(jtl_text: str) -> list[ParsedTransactionMetric]:
    """Parse JMeter CSV JTL output and compute per-transaction + Total metrics."""
    if not jtl_text or not jtl_text.strip():
        return []

    reader = csv.DictReader(io.StringIO(jtl_text.strip()))
    grouped: dict[str, list[tuple[int, float, bool]]] = {}
    all_rows: list[tuple[int, float, bool]] = []

    for row in reader:
        label = (row.get("label") or "").strip()
        if not label:
            continue
        ts = int(float(row.get("timeStamp") or 0))
        elapsed = float(row.get("elapsed") or 0.0)
        success = str(row.get("success", "true")).strip().lower() == "true"
        entry = (ts, elapsed, success)
        grouped.setdefault(label, []).append(entry)
        all_rows.append(entry)

    if not grouped:
        return []

    def _aggregate(name: str, entries: list[tuple[int, float, bool]]) -> ParsedTransactionMetric:
        latencies = sorted(e[1] for e in entries)
        timestamps = [e[0] for e in entries]
        samples = len(entries)
        err_count = sum(1 for e in entries if not e[2])
        min_ts, max_ts = min(timestamps), max(timestamps)
        duration_sec = max((max_ts - min_ts) / 1000.0, 1.0)
        # Include average sample duration if single-timestamp burst
        if max_ts == min_ts and latencies:
            duration_sec = max(sum(latencies) / 1000.0, 1.0)
        return ParsedTransactionMetric(
            transaction_name=name,
            samples=samples,
            avg_ms=round(sum(latencies) / samples, 2),
            min_ms=round(min(latencies), 2),
            max_ms=round(max(latencies), 2),
            p90_ms=round(_percentile(latencies, 90.0), 2),
            p95_ms=round(_percentile(latencies, 95.0), 2),
            p99_ms=round(_percentile(latencies, 99.0), 2),
            tps=round(samples / duration_sec, 3),
            error_pct=round((err_count / samples) * 100.0, 2),
            error_count=err_count,
        )

    results = [_aggregate(name, entries) for name, entries in grouped.items()]
    if "Total" not in grouped:
        results.append(_aggregate("Total", all_rows))
    return results
