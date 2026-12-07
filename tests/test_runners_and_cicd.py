"""Unit and integration tests for Phase 4 GitHub runner, BlazeMeter runner, SLA gate, and workflows."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import yaml
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from api.config import Settings
from api.db import create_db_engine, get_db
from api.main import create_app
from api.models import Base
from api.runners.base import RunnerContext
from api.runners.blazemeter import BlazeMeterRunner
from api.runners.github_client import JMeterGitHubRunner
from api.runners.registry import get_runner
from api.runners.sla_gate import main as sla_gate_main

ROOT_DIR = Path(__file__).resolve().parent.parent
SAMPLE_DIR = ROOT_DIR / "sample_data"


def test_workflow_yaml_files_are_valid():
    load_wf = yaml.safe_load((ROOT_DIR / ".github/workflows/run-load-test.yml").read_text())
    assert "workflow_dispatch" in load_wf[True] if True in load_wf else "workflow_dispatch" in load_wf["on"]

    ci_wf = yaml.safe_load((ROOT_DIR / ".github/workflows/ci.yml").read_text())
    assert "jobs" in ci_wf
    assert "lint-and-test" in ci_wf["jobs"]
    assert "docker-build" in ci_wf["jobs"]


def test_github_runner_commits_and_triggers_workflow():
    settings = Settings(github_token="ghp_test", github_repo="org/perf-repo", github_branch="main")
    runner = JMeterGitHubRunner(settings)
    assert runner.is_configured() is True

    mock_gh = MagicMock()
    mock_repo = mock_gh.get_repo.return_value
    mock_ref = mock_repo.get_git_ref.return_value
    mock_ref.object.sha = "abc123"
    mock_repo.create_git_commit.return_value.sha = "def456"
    mock_wf = mock_repo.get_workflow.return_value
    mock_wf.create_dispatch.return_value = True

    with patch("api.runners.github_client.Github", return_value=mock_gh):
        ctx = RunnerContext(
            run_id="run-uuid-1",
            run_key="2026-12-02_run-001",
            jmx_xml="<jmeterTestPlan/>",
            csv_content="username,password\na,b\n",
            workload_yaml="users: 5\nduration_sec: 60\n",
            workload_preset="smoke",
            correlation_json="{}",
            correlation_md="# Report",
            standardisation_json="{}",
            callback_url="https://ptlc.example.org/api/v1/runs/run-uuid-1/callback",
        )
        res = runner.trigger(ctx)

    assert res.commit_sha == "def456"
    assert res.github_folder == "runs/2026-12-02_run-001"
    assert "run-load-test.yml" in (res.workflow_url or "")
    mock_repo.create_git_tree.assert_called_once()
    mock_wf.create_dispatch.assert_called_once()
    dispatch_inputs = mock_wf.create_dispatch.call_args.kwargs["inputs"]
    assert dispatch_inputs["jmx_path"] == "runs/2026-12-02_run-001/test_plan.jmx"
    assert dispatch_inputs["workload_preset"] == "smoke"


def test_blazemeter_runner_trigger_and_status():
    settings = Settings(blazemeter_api_key="bm_key", blazemeter_api_secret="bm_sec")
    runner = BlazeMeterRunner(settings)
    assert runner.is_configured() is True
    assert isinstance(get_runner("blazemeter", settings), BlazeMeterRunner)

    mock_client = MagicMock()
    mock_client.__enter__.return_value = mock_client
    post_create = MagicMock()
    post_create.json.return_value = {"result": {"id": 1001}}
    post_files = MagicMock()
    post_start = MagicMock()
    post_start.json.return_value = {"result": {"id": 9999}}
    mock_client.post.side_effect = [post_create, post_files, post_start]

    get_status_resp = MagicMock()
    get_status_resp.json.return_value = {"result": {"status": "ENDED"}}
    mock_client.get.return_value = get_status_resp

    with patch("api.runners.blazemeter.httpx.Client", return_value=mock_client):
        res = runner.trigger(
            RunnerContext(
                run_id="r1",
                run_key="2026-12-02_run-001",
                jmx_xml="<jmeterTestPlan/>",
                workload_yaml="users: 5\nduration_sec: 60\n",
                workload_preset="smoke",
            )
        )
        assert res.external_run_id == "9999"
        status = runner.get_status("9999")
        assert status.status == "completed"


def test_sla_gate_cli_pass_and_breach(tmp_path):
    wl_path = SAMPLE_DIR / "workload.yaml"
    assert sla_gate_main(["props", "--workload", str(wl_path)]) == 0

    good_stats = tmp_path / "good_stats.json"
    good_stats.write_text(
        '{"T01_Login": {"pct1ResTime": 500, "pct2ResTime": 900, "errorPct": 0.0}}',
        encoding="utf-8",
    )
    assert sla_gate_main(["gate", "--workload", str(wl_path), "--stats", str(good_stats)]) == 0

    bad_stats = tmp_path / "bad_stats.json"
    bad_stats.write_text(
        '{"T01_Login": {"pct1ResTime": 900, "pct2ResTime": 1800, "errorPct": 2.0}}',
        encoding="utf-8",
    )
    assert sla_gate_main(["gate", "--workload", str(wl_path), "--stats", str(bad_stats)]) == 1


def test_api_trigger_cancel_and_callback_flow(tmp_path):
    db_path = tmp_path / "phase4.db"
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
        github_token="ghp_test",
        github_repo="org/perf-repo",
        ptlc_webhook_token="secret-tok",
    )
    app = create_app()
    app.dependency_overrides[get_db] = _override_db
    client = TestClient(app)

    with (
        patch("api.routers.runs.get_settings", return_value=test_settings),
        patch("api.storage.get_settings", return_value=test_settings),
    ):
        prep = client.post(
            "/api/v1/runs/prepare",
            files={
                "har1": ("har1.json", (SAMPLE_DIR / "portal_har1.json").read_bytes()),
                "har2": ("har2.json", (SAMPLE_DIR / "portal_har2.json").read_bytes()),
            },
            data={"workload_preset": "smoke"},
        )
        assert prep.status_code == 200
        run_id = prep.json()["run_id"]

        fake_runner = MagicMock()
        fake_runner.is_configured.return_value = True
        fake_runner.trigger.return_value.runner_type = "jmeter_gha"
        fake_runner.trigger.return_value.github_folder = "runs/2026-12-02_run-001"
        fake_runner.trigger.return_value.workflow_url = "https://github.com/org/perf-repo/actions"
        fake_runner.trigger.return_value.external_run_id = None
        fake_runner.trigger.return_value.commit_sha = "sha1"
        fake_runner.trigger.return_value.message = "ok"

        with patch("api.routers.runs.get_runner", return_value=fake_runner):
            trig = client.post(f"/api/v1/runs/{run_id}/trigger")
            assert trig.status_code == 200
            assert trig.json()["status"] == "triggered"

        # Unauthorized callback rejected
        unauth = client.post(
            f"/api/v1/runs/{run_id}/callback",
            json={"statistics_json": {}},
            headers={"X-PTLC-Webhook-Token": "wrong"},
        )
        assert unauth.status_code == 401

        # Authorized callback stores results
        ok_cb = client.post(
            f"/api/v1/runs/{run_id}/callback",
            json={
                "github_workflow_run_id": "555",
                "statistics_json": {"Total": {"sampleCount": 4}},
                "sla_passed": True,
            },
            headers={"X-PTLC-Webhook-Token": "secret-tok"},
        )
        assert ok_cb.status_code == 200
        assert ok_cb.json()["status"] == "completed"

        # Cancel flow on a second prepared run
        prep2 = client.post(
            "/api/v1/runs/prepare",
            files={
                "har1": ("har1.json", (SAMPLE_DIR / "portal_har1.json").read_bytes()),
                "har2": ("har2.json", (SAMPLE_DIR / "portal_har2.json").read_bytes()),
            },
        )
        run2_id = prep2.json()["run_id"]
        assert client.post(f"/api/v1/runs/{run2_id}/cancel").json()["status"] == "cancelled"
        assert client.post(f"/api/v1/runs/{run2_id}/trigger").status_code == 409

    test_engine.dispose()
