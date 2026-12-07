"""Tests for Vercel entrypoint, Postgres URL normalization, DB artifact storage, and Web UI."""

import json
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from api.config import Settings
from api.db import create_db_engine, get_db, normalize_database_url
from api.index import app as vercel_app
from api.models import Base
from api.storage import uses_database_storage

ROOT_DIR = Path(__file__).resolve().parent.parent
SAMPLE_DIR = ROOT_DIR / "sample_data"


def test_vercel_config_and_static_ui_assets():
    cfg = json.loads((ROOT_DIR / "vercel.json").read_text(encoding="utf-8"))
    assert any(b["src"] == "api/index.py" for b in cfg["builds"])
    assert (ROOT_DIR / "public/index.html").exists()
    assert (ROOT_DIR / "public/app.js").exists()
    assert (ROOT_DIR / "public/styles.css").exists()
    assert "psycopg[binary]" in (ROOT_DIR / "requirements.txt").read_text(encoding="utf-8")
    assert vercel_app is not None


def test_normalize_database_url_and_vercel_flags():
    assert (
        normalize_database_url("postgres://u:p@host:5432/db")
        == "postgresql+psycopg://u:p@host:5432/db"
    )
    assert (
        normalize_database_url("postgresql://u:p@host:5432/db")
        == "postgresql+psycopg://u:p@host:5432/db"
    )
    with patch.dict("os.environ", {"VERCEL": "1"}):
        assert normalize_database_url("sqlite:///./data/ptlc.db") == "sqlite:////tmp/ptlc.db"
        assert uses_database_storage(Settings(storage_backend="local")) is True


def test_database_artifact_store_and_web_ui_routes(tmp_path):
    db_path = tmp_path / "vercel_db_store.db"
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
        storage_backend="database",
    )
    vercel_app.dependency_overrides[get_db] = _override_db
    client = TestClient(vercel_app)

    try:
        with (
            patch("api.routers.runs.get_settings", return_value=test_settings),
            patch("api.storage.get_settings", return_value=test_settings),
        ):
            # Web UI served at /
            root_resp = client.get("/")
            assert root_resp.status_code == 200
            assert "PTLC Pipeline" in root_resp.text

            # Sample HARs endpoint
            sample_resp = client.get("/api/v1/samples/demo_shop")
            assert sample_resp.status_code == 200
            assert "har1" in sample_resp.json()

            # Prepare + JMX download + Analyze stored entirely in DB (no disk files)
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

            jmx = client.get(f"/api/v1/runs/{run_id}/jmx")
            assert jmx.status_code == 200
            assert "<jmeterTestPlan" in jmx.text

            an = client.post(
                f"/api/v1/runs/{run_id}/analyze",
                json={
                    "statistics_json": {
                        "T01_Portal_Landing": {
                            "sampleCount": 5,
                            "errorCount": 0,
                            "meanResTime": 80,
                            "minResTime": 40,
                            "maxResTime": 120,
                            "pct1ResTime": 100,
                            "pct2ResTime": 110,
                            "pct3ResTime": 118,
                            "throughput": 2.5,
                        }
                    },
                    "send_email": False,
                },
            )
            assert an.status_code == 200
            assert an.json()["status"] == "completed"
    finally:
        vercel_app.dependency_overrides.clear()
        test_engine.dispose()
