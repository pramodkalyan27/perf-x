"""Tests for Phase 6 UI HTTP client, Streamlit page compilation, and API separation."""

import ast
from pathlib import Path
from unittest.mock import MagicMock, patch

from ui.api_client import PTLCClient, get_api_base_url

UI_DIR = Path(__file__).resolve().parent.parent / "ui"


def test_ui_files_compile_and_do_not_import_api():
    py_files = list(UI_DIR.rglob("*.py"))
    assert len(py_files) == 7  # __init__, api_client, app, 4 pages

    for path in py_files:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        compile(tree, str(path), "exec")
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name != "api" and not alias.name.startswith("api."), (
                        f"{path} imports {alias.name}"
                    )
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module != "api" and not node.module.startswith("api."), (
                    f"{path} imports {node.module}"
                )


def test_ptlc_client_methods_and_base_url():
    with patch.dict("os.environ", {"API_BASE_URL": "http://api.local:9000/"}):
        assert get_api_base_url() == "http://api.local:9000"

    client = PTLCClient(base_url="http://localhost:8000")

    mock_http = MagicMock()
    mock_http.__enter__.return_value = mock_http

    ok_resp = MagicMock()
    ok_resp.status_code = 200
    ok_resp.json.return_value = {"status": "ok"}
    ok_resp.content = b"<jmeterTestPlan/>"
    mock_http.get.return_value = ok_resp
    mock_http.post.return_value = ok_resp

    with patch("ui.api_client.httpx.Client", return_value=mock_http):
        assert client.health()["status"] == "ok"
        assert client.get_presets()["status"] == "ok"
        assert client.validate_workload("users: 5")["status"] == "ok"
        assert client.prepare_run(b"{}", "h1.json", b"{}", "h2.json", "smoke")["status"] == "ok"
        assert client.download_jmx("id1") == b"<jmeterTestPlan/>"
        assert client.trigger_run("id1", runner_type="jmeter_gha")["status"] == "ok"
        assert client.cancel_run("id1")["status"] == "ok"
        assert client.analyze_run("id1", statistics_json={})["status"] == "ok"
        assert client.list_runs()["status"] == "ok"
        assert client.get_run("id1")["status"] == "ok"
        assert client.get_run_report("id1")["status"] == "ok"
        assert client.list_baselines()["status"] == "ok"
        assert client.pin_baseline("id1", label="v1")["status"] == "ok"
        assert client.get_settings()["status"] == "ok"

        # 422 validation error handling
        bad_resp = MagicMock()
        bad_resp.status_code = 422
        bad_resp.json.return_value = {"detail": {"errors": ["users must be >= 1"]}}
        mock_http.post.return_value = bad_resp
        val_err = client.validate_workload("users: 0")
        assert val_err["valid"] is False
        assert val_err["errors"] == ["users must be >= 1"]
