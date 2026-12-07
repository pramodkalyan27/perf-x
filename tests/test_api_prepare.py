"""Integration tests for FastAPI health, workload validation, and /runs/prepare endpoints."""

from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from api.config import Settings
from api.db import create_db_engine, get_db
from api.main import create_app
from api.models import Base

SAMPLE_DIR = Path(__file__).resolve().parent.parent / "sample_data"


def _make_test_client(tmp_path: Path):
    db_path = tmp_path / "api_test.db"
    test_engine = create_db_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(bind=test_engine)
    TestSession = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)

    def _override_get_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    test_settings = Settings(
        database_url=f"sqlite:///{db_path}",
        local_artifact_dir=str(tmp_path / "artifacts"),
    )

    app = create_app()
    app.dependency_overrides[get_db] = _override_get_db
    return TestClient(app), test_settings, test_engine


def test_health_and_workload_endpoints(tmp_path):
    client, test_settings, engine = _make_test_client(tmp_path)
    with patch("api.routers.health.get_settings", return_value=test_settings):
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"

        presets_resp = client.get("/api/v1/workloads/presets")
        assert presets_resp.status_code == 200
        assert set(presets_resp.json().keys()) == {"smoke", "load", "stress", "soak"}

        bad_wl = client.post("/api/v1/workloads/validate", json={"yaml_text": "users: -5\n"})
        assert bad_wl.status_code == 422
        assert "errors" in bad_wl.json()["detail"]

        good_wl = client.post(
            "/api/v1/workloads/validate",
            json={"yaml_text": (SAMPLE_DIR / "workload.yaml").read_text(encoding="utf-8")},
        )
        assert good_wl.status_code == 200
        assert good_wl.json()["valid"] is True
    engine.dispose()


def test_prepare_run_and_download_jmx(tmp_path):
    client, test_settings, engine = _make_test_client(tmp_path)
    with (
        patch("api.routers.runs.get_settings", return_value=test_settings),
        patch("api.storage.get_settings", return_value=test_settings),
    ):
        har1_bytes = (SAMPLE_DIR / "demo_shop_har1.json").read_bytes()
        har2_bytes = (SAMPLE_DIR / "demo_shop_har2.json").read_bytes()
        resp = client.post(
            "/api/v1/runs/prepare",
            files={
                "har1": ("har1.json", har1_bytes, "application/json"),
                "har2": ("har2.json", har2_bytes, "application/json"),
            },
            data={
                "workload_preset": "load",
                "email_recipients": "perf@example.org",
            },
        )
        assert resp.status_code == 200, resp.text
        payload = resp.json()
        assert payload["status"] == "jmx_ready"
        assert payload["standardisation_report"]["sampler_count"] == 6
        run_id = payload["run_id"]

        jmx_resp = client.get(f"/api/v1/runs/{run_id}/jmx")
        assert jmx_resp.status_code == 200
        assert "<jmeterTestPlan" in jmx_resp.text

        list_resp = client.get("/api/v1/runs")
        assert list_resp.status_code == 200
        assert len(list_resp.json()) == 1

        detail_resp = client.get(f"/api/v1/runs/{run_id}")
        assert detail_resp.status_code == 200
        assert detail_resp.json()["run_key"] == payload["run_key"]
    engine.dispose()
