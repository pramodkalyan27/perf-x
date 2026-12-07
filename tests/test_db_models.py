"""Tests for database initialization and ORM models."""

from sqlalchemy.orm import sessionmaker

from api.db import create_db_engine
from api.models import Base, ComparisonResult, Run, RunArtifact, TransactionMetric


def test_sqlite_schema_creation_and_relationships(tmp_path):
    db_file = tmp_path / "test_ptlc.db"
    engine = create_db_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)

    with Session() as session:
        run = Run(run_key="2026-12-02_run-001", status="completed", runner_type="jmeter_gha")
        run.metrics.append(
            TransactionMetric(
                transaction_name="T01_Login",
                samples=100,
                avg_ms=42.5,
                min_ms=10.0,
                max_ms=120.0,
                p90_ms=80.0,
                p95_ms=95.0,
                p99_ms=110.0,
                tps=12.4,
                error_pct=0.0,
                error_count=0,
            )
        )
        run.comparisons.append(
            ComparisonResult(
                transaction_name="T01_Login",
                status="Same",
                sla_passed=True,
            )
        )
        run.artifacts.append(
            RunArtifact(artifact_type="jmx", storage_uri="file:///tmp/test.jmx")
        )
        session.add(run)
        session.commit()

        loaded = session.query(Run).filter_by(run_key="2026-12-02_run-001").one()
        assert len(loaded.metrics) == 1
        assert len(loaded.comparisons) == 1
        assert len(loaded.artifacts) == 1
    engine.dispose()
