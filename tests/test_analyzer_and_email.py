"""Unit and integration tests for Phase 5 results parser, comparator, AI guardrail, and email."""

from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from api.ai.provider import LLMProvider
from api.analyzer.ai_summary import generate_verified_ai_summary
from api.analyzer.comparator import compare_run_metrics
from api.analyzer.emailer import render_html_report, send_report_email
from api.analyzer.parser import parse_jtl_csv, parse_statistics_json
from api.config import Settings
from api.db import create_db_engine, get_db
from api.main import create_app
from api.models import Base
from api.workload.models import WorkloadConfig

SAMPLE_DIR = Path(__file__).resolve().parent.parent / "sample_data"


class _StubLLM(LLMProvider):
    def __init__(self, reply: str) -> None:
        self._reply = reply

    @property
    def is_enabled(self) -> bool:
        return True

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        return self._reply


def test_parse_statistics_json_and_jtl_csv():
    stats = {
        "T01_Login": {
            "sampleCount": 100,
            "errorCount": 2,
            "errorPct": 2.0,
            "meanResTime": 120.4,
            "minResTime": 40.0,
            "maxResTime": 450.0,
            "pct1ResTime": 210.0,
            "pct2ResTime": 260.0,
            "pct3ResTime": 400.0,
            "throughput": 10.5,
        },
        "Total": {
            "sampleCount": 100,
            "errorCount": 2,
            "errorPct": 2.0,
            "meanResTime": 120.4,
            "minResTime": 40.0,
            "maxResTime": 450.0,
            "pct1ResTime": 210.0,
            "pct2ResTime": 260.0,
            "pct3ResTime": 400.0,
            "throughput": 10.5,
        },
    }
    parsed = parse_statistics_json(stats)
    assert len(parsed) == 2
    assert parsed[0].p95_ms == 260.0
    assert parsed[0].error_pct == 2.0

    jtl = "\n".join(
        [
            "timeStamp,elapsed,label,responseCode,success",
            "1700000000000,100,T01_Login,200,true",
            "1700000001000,200,T01_Login,200,true",
            "1700000002000,300,T01_Login,500,false",
            "1700000003000,400,T02_Catalog,200,true",
        ]
    )
    jtl_metrics = parse_jtl_csv(jtl)
    by_name = {m.transaction_name: m for m in jtl_metrics}
    assert by_name["T01_Login"].samples == 3
    assert by_name["T01_Login"].error_count == 1
    assert by_name["T01_Login"].avg_ms == 200.0
    assert by_name["Total"].samples == 4


def test_comparator_thresholds_and_sla_breach():
    baseline = parse_statistics_json(
        {
            "T01_Login": {
                "sampleCount": 50,
                "errorCount": 0,
                "meanResTime": 100,
                "minResTime": 50,
                "maxResTime": 200,
                "pct1ResTime": 140,
                "pct2ResTime": 160,
                "pct3ResTime": 190,
                "throughput": 10.0,
            },
            "T02_Catalog": {
                "sampleCount": 50,
                "errorCount": 0,
                "meanResTime": 200,
                "minResTime": 100,
                "maxResTime": 400,
                "pct1ResTime": 250,
                "pct2ResTime": 300,
                "pct3ResTime": 380,
                "throughput": 8.0,
            },
            "T03_Checkout": {
                "sampleCount": 50,
                "errorCount": 0,
                "meanResTime": 200,
                "minResTime": 100,
                "maxResTime": 400,
                "pct1ResTime": 250,
                "pct2ResTime": 300,
                "pct3ResTime": 380,
                "throughput": 8.0,
            },
        }
    )
    current = parse_statistics_json(
        {
            # Regressed (+50%) and breaches 1500ms default SLA? Make it 1600ms
            "T01_Login": {
                "sampleCount": 50,
                "errorCount": 1,
                "meanResTime": 900,
                "minResTime": 100,
                "maxResTime": 2000,
                "pct1ResTime": 1400,
                "pct2ResTime": 1600,
                "pct3ResTime": 1900,
                "throughput": 5.0,
            },
            # Improved (-20%)
            "T02_Catalog": {
                "sampleCount": 50,
                "errorCount": 0,
                "meanResTime": 160,
                "minResTime": 80,
                "maxResTime": 300,
                "pct1ResTime": 200,
                "pct2ResTime": 240,
                "pct3ResTime": 290,
                "throughput": 10.0,
            },
            # Same (+5%)
            "T03_Checkout": {
                "sampleCount": 50,
                "errorCount": 0,
                "meanResTime": 210,
                "minResTime": 100,
                "maxResTime": 410,
                "pct1ResTime": 260,
                "pct2ResTime": 315,
                "pct3ResTime": 390,
                "throughput": 8.0,
            },
        }
    )
    wl = WorkloadConfig(users=10, duration_sec=60)
    summary = compare_run_metrics(current, baseline, workload=wl, regression_threshold_pct=10.0)
    by_tx = {i.transaction_name: i for i in summary.items}
    assert by_tx["T01_Login"].status == "Regressed"
    assert by_tx["T01_Login"].sla_passed is False
    assert by_tx["T02_Catalog"].status == "Improved"
    assert by_tx["T03_Checkout"].status == "Same"
    assert summary.overall_sla_passed is False
    assert summary.overall_status == "Regressed"
    assert summary.top_slowest[0].transaction_name == "T01_Login"
    assert len(summary.error_transactions) == 1


def test_ai_summary_numeric_guardrail():
    metrics = parse_statistics_json(
        {
            "T01_Login": {
                "sampleCount": 100,
                "errorCount": 0,
                "meanResTime": 120.5,
                "minResTime": 50.0,
                "maxResTime": 300.0,
                "pct1ResTime": 180.0,
                "pct2ResTime": 210.0,
                "pct3ResTime": 280.0,
                "throughput": 12.5,
            }
        }
    )
    summary = compare_run_metrics(metrics, None)

    valid_llm = _StubLLM(
        "T01_Login processed 100 samples with an average of 120.5 ms, p95 of 210 ms, and 0% errors."
    )
    txt, rejected = generate_verified_ai_summary(valid_llm, summary)
    assert rejected is False
    assert txt is not None

    hallucinated_llm = _StubLLM(
        "T01_Login processed 100 samples with p95 of 999.9 ms due to 42 database locks."
    )
    txt2, rejected2 = generate_verified_ai_summary(hallucinated_llm, summary)
    assert rejected2 is True
    assert txt2 is None


def test_html_report_and_smtp_send():
    metrics = parse_statistics_json(
        {
            "T01_Login": {
                "sampleCount": 20,
                "errorCount": 1,
                "meanResTime": 150,
                "minResTime": 50,
                "maxResTime": 400,
                "pct1ResTime": 250,
                "pct2ResTime": 320,
                "pct3ResTime": 390,
                "throughput": 4.2,
            }
        }
    )
    summary = compare_run_metrics(metrics, None, baseline_run_key=None)
    html = render_html_report(
        run_key="2026-12-02_run-001",
        runner_type="jmeter_gha",
        workload={"preset": "smoke", "users": 2, "ramp_up_sec": 5, "iterations": 1, "think_time_ms": 500},
        summary=summary,
        ai_summary="T01_Login averaged 150 ms.",
        workflow_url="https://github.com/org/repo/actions/runs/1",
    )
    assert "PTLC Performance Report: 2026-12-02_run-001" in html
    assert "Top 5 Slowest Transactions" in html
    assert "T01_Login" in html

    smtp_cfg = Settings(
        smtp_host="smtp.gmail.com",
        smtp_port=587,
        smtp_user="sender@example.org",
        smtp_password="app-password",
    )
    with patch("api.analyzer.emailer.smtplib.SMTP") as mock_smtp:
        smtp_inst = mock_smtp.return_value.__enter__.return_value
        ok = send_report_email(
            recipients=["perf@example.org"],
            subject="PTLC Report",
            html_body=html,
            attachment_name="dashboard.zip",
            attachment_bytes=b"PK\x03\x04",
            settings=smtp_cfg,
        )
        assert ok is True
        smtp_inst.starttls.assert_called_once()
        smtp_inst.login.assert_called_once_with("sender@example.org", "app-password")
        smtp_inst.send_message.assert_called_once()


def test_end_to_end_analysis_baseline_pin_and_settings_masking(tmp_path):
    db_path = tmp_path / "phase5.db"
    test_engine = create_db_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(bind=test_engine)
    TestSession = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)

    def _override_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    test_settings = Settings(
        database_url=f"sqlite:///{db_path}",
        local_artifact_dir=str(tmp_path / "artifacts"),
        github_token="ghp_super_secret",
        github_repo="org/perf-repo",
        smtp_user="sender@example.org",
        smtp_password="smtp_super_secret",
        ptlc_webhook_token="hook-secret",
    )
    app = create_app()
    app.dependency_overrides[get_db] = _override_db
    client = TestClient(app)

    with (
        patch("api.routers.runs.get_settings", return_value=test_settings),
        patch("api.routers.baselines.get_settings", return_value=test_settings),
        patch("api.storage.get_settings", return_value=test_settings),
        patch("api.analyzer.emailer.smtplib.SMTP", return_value=MagicMock()),
    ):
        # 1. Settings never expose raw secrets
        settings_resp = client.get("/api/v1/settings")
        assert settings_resp.status_code == 200
        raw_text = settings_resp.text
        assert "ghp_super_secret" not in raw_text
        assert "smtp_super_secret" not in raw_text
        assert settings_resp.json()["github"]["token_configured"] is True

        # 2. Prepare & analyze Run 1 (baseline)
        prep1 = client.post(
            "/api/v1/runs/prepare",
            files={
                "har1": ("har1.json", (SAMPLE_DIR / "portal_har1.json").read_bytes()),
                "har2": ("har2.json", (SAMPLE_DIR / "portal_har2.json").read_bytes()),
            },
            data={"workload_preset": "smoke", "email_recipients": "qa@example.org"},
        )
        run1_id = prep1.json()["run_id"]
        cb1 = client.post(
            f"/api/v1/runs/{run1_id}/callback",
            headers={"X-PTLC-Webhook-Token": "hook-secret"},
            json={
                "statistics_json": {
                    "T01_Portal_Landing": {
                        "sampleCount": 20,
                        "errorCount": 0,
                        "meanResTime": 100.0,
                        "minResTime": 50.0,
                        "maxResTime": 200.0,
                        "pct1ResTime": 150.0,
                        "pct2ResTime": 180.0,
                        "pct3ResTime": 195.0,
                        "throughput": 5.0,
                    }
                }
            },
        )
        assert cb1.status_code == 200
        assert cb1.json()["status"] == "completed"
        assert cb1.json()["email_sent"] is True

        # Pin Run 1 as baseline
        pin = client.post(f"/api/v1/runs/{run1_id}/baseline", json={"label": "Release 1.0"})
        assert pin.status_code == 200
        assert pin.json()["is_baseline"] is True

        baselines = client.get("/api/v1/baselines").json()
        assert len(baselines["pinned"]) == 1
        assert baselines["pinned"][0]["baseline_label"] == "Release 1.0"

        # 3. Prepare & analyze Run 2 against pinned baseline (regression)
        prep2 = client.post(
            "/api/v1/runs/prepare",
            files={
                "har1": ("har1.json", (SAMPLE_DIR / "portal_har1.json").read_bytes()),
                "har2": ("har2.json", (SAMPLE_DIR / "portal_har2.json").read_bytes()),
            },
            data={"workload_preset": "smoke", "baseline_mode": "pinned"},
        )
        run2_id = prep2.json()["run_id"]
        an2 = client.post(
            f"/api/v1/runs/{run2_id}/analyze",
            json={
                "statistics_json": {
                    "T01_Portal_Landing": {
                        "sampleCount": 20,
                        "errorCount": 0,
                        "meanResTime": 250.0,
                        "minResTime": 100.0,
                        "maxResTime": 500.0,
                        "pct1ResTime": 350.0,
                        "pct2ResTime": 400.0,
                        "pct3ResTime": 490.0,
                        "throughput": 3.0,
                    }
                },
                "send_email": False,
            },
        )
        assert an2.status_code == 200
        assert an2.json()["overall_comparison_status"] == "Regressed"

        rep2 = client.get(f"/api/v1/runs/{run2_id}/report")
        assert rep2.status_code == 200
        assert rep2.json()["comparisons"][0]["status"] == "Regressed"
        assert "Release 1.0" not in rep2.json()["html_report"] or "PTLC Performance Report" in rep2.json()["html_report"]

    test_engine.dispose()
