"""Optional AI performance summary with strict programmatic numeric verification."""

import logging
import re

from api.ai.provider import LLMProvider
from api.analyzer.comparator import ComparisonSummary

logger = logging.getLogger(__name__)

_NUM_RE = re.compile(r"\b\d+(?:\.\d+)?\b")


def _build_allowed_numbers(summary: ComparisonSummary) -> set[str]:
    """Collect every valid numeric representation from computed metrics & deltas."""
    raw_values: list[float] = []
    for item in summary.items:
        for m in (item.current, item.baseline):
            if m is None:
                continue
            raw_values.extend(
                [
                    float(m.samples),
                    m.avg_ms,
                    m.min_ms,
                    m.max_ms,
                    m.p90_ms,
                    m.p95_ms,
                    m.p99_ms,
                    m.tps,
                    m.error_pct,
                    float(m.error_count),
                ]
            )
        for delta in (
            item.p95_change_pct,
            item.avg_change_pct,
            item.tps_change_pct,
            item.error_pct_diff,
        ):
            if delta is not None:
                raw_values.append(abs(delta))

    allowed: set[str] = set()
    for val in raw_values:
        allowed.add(str(val))
        if float(val).is_integer():
            allowed.add(str(int(val)))
        for dec in (0, 1, 2, 3):
            formatted = f"{val:.{dec}f}"
            allowed.add(formatted)
            if "." in formatted:
                allowed.add(formatted.rstrip("0").rstrip("."))
    return allowed


def verify_summary_numbers(text: str, summary: ComparisonSummary) -> bool:
    """Return True iff every standalone number in `text` exists in computed metrics."""
    if not text or not text.strip():
        return False

    # Mask known transaction names (e.g. T01_Login) so their IDs don't trigger false positives
    cleaned = text
    for item in summary.items:
        cleaned = cleaned.replace(item.transaction_name, "")

    allowed = _build_allowed_numbers(summary)
    found_numbers = _NUM_RE.findall(cleaned)
    for num in found_numbers:
        normalized = num.lstrip("0") or "0"
        if num not in allowed and normalized not in allowed:
            logger.warning("AI summary rejected: unverified figure '%s' not in metrics", num)
            return False
    return True


def generate_verified_ai_summary(
    llm: LLMProvider,
    summary: ComparisonSummary,
) -> tuple[str | None, bool]:
    """Generate a plain-English summary via LLM and reject if any number is fabricated.

    Returns (summary_or_none, was_rejected).
    """
    if not llm.is_enabled or not summary.items:
        return None, False

    rows = []
    for item in summary.items:
        cur = item.current
        rows.append(
            f"- {item.transaction_name}: samples={cur.samples}, avg={cur.avg_ms}ms, "
            f"p90={cur.p90_ms}ms, p95={cur.p95_ms}ms, p99={cur.p99_ms}ms, "
            f"tps={cur.tps}, error={cur.error_pct}%, status={item.status}, "
            f"p95_change={item.p95_change_pct}%, sla_passed={item.sla_passed}"
        )

    system_prompt = (
        "You are a senior performance engineer. Summarize the test results and likely bottlenecks "
        "in 3-5 concise sentences. CRITICAL RULE: Use ONLY exact numbers from the provided metrics. "
        "Do not invent, estimate, or reference any numbers (not even counts like 'top 3' or years) "
        "that are not explicitly in the data."
    )
    user_prompt = (
        f"Overall status: {summary.overall_status}, SLA passed: {summary.overall_sla_passed}\n"
        f"Metrics:\n" + "\n".join(rows)
    )
    try:
        raw = llm.complete(system_prompt, user_prompt).strip()
    except Exception as exc:  # noqa: BLE001
        logger.warning("AI summary generation failed: %s", exc)
        return None, False

    if not raw:
        return None, False

    if not verify_summary_numbers(raw, summary):
        return None, True
    return raw, False
