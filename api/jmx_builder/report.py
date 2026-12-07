"""Render JMX standardisation reports in JSON and Markdown formats."""

from api.jmx_builder.models import StandardisationReport


def render_standardisation_json(report: StandardisationReport) -> str:
    """Serialize StandardisationReport to formatted JSON."""
    return report.model_dump_json(indent=2)


def render_standardisation_markdown(report: StandardisationReport) -> str:
    """Render human-readable Markdown standardisation report."""
    lines = [
        "# JMX Standardisation Report",
        "",
        "## Summary",
        f"- **Test Plan**: `{report.test_plan_name}`",
        f"- **Transactions**: {report.transaction_count}",
        f"- **HTTP Samplers**: {report.sampler_count}",
        f"- **Extractors Attached**: {report.extractor_count}",
        f"- **Assertions Added**: {report.assertion_count}",
        f"- **CSV Columns**: {', '.join(report.csv_columns) if report.csv_columns else 'None'}",
        "",
    ]

    for title, items in (
        ("Renamed Components", report.renamed),
        ("Removed Components", report.removed),
        ("Added Components", report.added),
        ("Parameterised Credentials", report.parameterised),
    ):
        lines.append(f"## {title}")
        if not items:
            lines.append("_None_")
        else:
            for ch in items:
                lines.append(f"- **{ch.component}**: {ch.detail}")
        lines.append("")

    return "\n".join(lines)
