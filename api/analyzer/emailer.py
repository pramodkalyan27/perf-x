"""HTML report renderer and SMTP email delivery."""

import smtplib
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from api.analyzer.comparator import ComparisonSummary
from api.config import Settings, get_settings

_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"


def render_html_report(
    run_key: str,
    runner_type: str,
    workload: dict[str, Any],
    summary: ComparisonSummary,
    ai_summary: str | None = None,
    workflow_url: str | None = None,
    artifact_links: dict[str, str] | None = None,
) -> str:
    """Render the HTML performance test comparison report."""
    env = Environment(
        loader=FileSystemLoader(str(_TEMPLATES_DIR)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    template = env.get_template("report_email.html")
    return template.render(
        run_key=run_key,
        runner_type=runner_type,
        workload=workload or {},
        summary=summary,
        ai_summary=ai_summary,
        workflow_url=workflow_url,
        artifact_links=artifact_links or {},
    )


def send_report_email(
    recipients: list[str],
    subject: str,
    html_body: str,
    attachment_name: str | None = None,
    attachment_bytes: bytes | None = None,
    settings: Settings | None = None,
) -> bool:
    """Send HTML email via configured SMTP server (supports Gmail App Password)."""
    if not recipients:
        return False
    cfg = settings or get_settings()
    if not cfg.smtp_host or not cfg.smtp_user or not cfg.smtp_password:
        return False

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = cfg.smtp_from or cfg.smtp_user
    msg["To"] = ", ".join(recipients)
    msg.set_content("Your email client does not support HTML. Please view the HTML report.")
    msg.add_alternative(html_body, subtype="html")

    if attachment_name and attachment_bytes:
        maintype, subtype = (
            ("application", "zip") if attachment_name.endswith(".zip") else ("text", "html")
        )
        msg.add_attachment(
            attachment_bytes, maintype=maintype, subtype=subtype, filename=attachment_name
        )

    with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=30) as server:
        if cfg.smtp_use_tls:
            server.starttls()
        server.login(cfg.smtp_user, cfg.smtp_password)
        server.send_message(msg)
    return True
