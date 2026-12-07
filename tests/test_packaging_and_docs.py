"""Tests for Phase 7 structured logging, Docker Compose, infra scripts, and docs."""

import json
import logging
from io import StringIO
from pathlib import Path

import yaml

from api.logging_config import JsonFormatter, configure_logging

ROOT_DIR = Path(__file__).resolve().parent.parent


def test_required_repo_directories_and_files_exist():
    expected_paths = [
        "api/Dockerfile",
        "ui/Dockerfile",
        "jmeter/Dockerfile",
        "jmeter/run_jmeter.sh",
        "docker-compose.yml",
        ".env.example",
        "README.md",
        "docs/architecture_and_correlator.md",
        "docs/jmx_standards.md",
        "docs/adding_a_runner.md",
        "docs/sample_email_report.html",
        "infra/setup_ubuntu.sh",
        "infra/nginx.conf",
        "infra/ptlc.service",
        "infra/cron_baseline.sh",
        "infra/crontab.example",
        "infra/azure/main.bicep",
        "infra/azure/azure_deploy.sh",
        "infra/azure/azure_teardown.sh",
        ".github/workflows/ci.yml",
        ".github/workflows/run-load-test.yml",
        "sample_data/demo_shop_har1.json",
        "sample_data/demo_shop_har2.json",
        "sample_data/portal_har1.json",
        "sample_data/portal_har2.json",
        "sample_data/workload.yaml",
        "sample_data/correlation_overrides.yaml",
    ]
    for rel in expected_paths:
        assert (ROOT_DIR / rel).exists(), f"Missing expected file: {rel}"


def test_docker_compose_yaml_is_valid():
    compose = yaml.safe_load((ROOT_DIR / "docker-compose.yml").read_text(encoding="utf-8"))
    assert "services" in compose
    assert {"api", "ui", "jmeter"}.issubset(compose["services"].keys())


def test_structured_json_logging():
    formatter = JsonFormatter()
    record = logging.LogRecord(
        name="ptlc.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="hello structured log",
        args=(),
        exc_info=None,
    )
    record.run_id = "run-123"
    parsed = json.loads(formatter.format(record))
    assert parsed["level"] == "INFO"
    assert parsed["message"] == "hello structured log"
    assert parsed["run_id"] == "run-123"

    buf = StringIO()
    configure_logging("DEBUG")
    assert logging.getLogger().level == logging.DEBUG
    _ = buf
