"""Render correlation reports in JSON and Markdown formats."""

from api.correlator.models import CorrelationReport


def render_correlation_json(report: CorrelationReport) -> str:
    """Serialize CorrelationReport to formatted JSON."""
    return report.model_dump_json(indent=2)


def render_correlation_markdown(report: CorrelationReport) -> str:
    """Render a human-readable Markdown correlation report."""
    lines: list[str] = [
        "# Correlation Report",
        "",
        "## Summary",
        f"- **HAR 1 Entries**: {report.har1_total_entries} (filtered out: {report.har1_filtered_out})",
        f"- **HAR 2 Entries**: {report.har2_total_entries} (filtered out: {report.har2_filtered_out})",
        f"- **Aligned Requests**: {report.aligned_request_count}",
        f"- **Correlated Rules**: {len(report.rules)}",
        f"- **Uncorrelated Values**: {len(report.uncorrelated_values)}",
        "",
    ]

    if report.oauth_flow.detected:
        lines.extend(
            [
                "## OAuth 2.0 Reusable Token Section",
                f"- **Token Endpoint**: `{report.oauth_flow.token_request_name}` (`{report.oauth_flow.token_url}`)",
                f"- **Grant Type**: `{report.oauth_flow.grant_type or 'unknown'}`",
                f"- **Extracted Variables**: {', '.join(f'`{v}`' for v in report.oauth_flow.extracted_variables)}",
                "",
            ]
        )

    lines.append("## Correlated Variables")
    if not report.rules:
        lines.append("_No dynamic variables correlated._")
    else:
        lines.extend(
            [
                "| Variable | Source Request | Extractor | Expression / Boundaries | Used By Requests |",
                "| :--- | :--- | :--- | :--- | :--- |",
            ]
        )
        for rule in report.rules:
            expr_display = (
                f"LB=`{rule.left_boundary}` RB=`{rule.right_boundary}`"
                if rule.extractor_type.value == "boundary"
                else f"`{rule.expression}`"
            )
            usages_display = (
                ", ".join(
                    f"[{u.request_index}] {u.request_name} ({u.location}:{u.field_name})"
                    for u in rule.usages
                )
                or "_Reusable / OAuth_"
            )
            oauth_tag = " *(OAuth)*" if rule.is_oauth else ""
            ai_tag = " *(AI-verified)*" if rule.ai_assisted else ""
            lines.append(
                f"| `${{{rule.variable_name}}}`{oauth_tag}{ai_tag} | "
                f"[{rule.source_request_index}] {rule.source_request_name} ({rule.source_location.value}) | "
                f"`{rule.extractor_type.value}` | {expr_display} | {usages_display} |"
            )
    lines.append("")

    lines.append("## Uncorrelated Values (Needs Review)")
    if not report.uncorrelated_values:
        lines.append("_None — all detected dynamic values were resolved._")
    else:
        lines.extend(
            [
                "| Request | Location | Field | HAR 1 Value | HAR 2 Value | Status |",
                "| :--- | :--- | :--- | :--- | :--- | :--- |",
            ]
        )
        for item in report.uncorrelated_values:
            lines.append(
                f"| [{item.request_index}] {item.request_name} | {item.location} | "
                f"`{item.field_name}` | `{item.value_har1}` | `{item.value_har2}` | {item.reason} |"
            )
    lines.append("")

    if report.warnings:
        lines.append("## Warnings")
        for w in report.warnings:
            lines.append(f"- {w}")
        lines.append("")

    return "\n".join(lines)
