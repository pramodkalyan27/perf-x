"""SQLAlchemy ORM models for PTLC Pipeline."""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, LargeBinary, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import JSON


def _utc_now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Base declarative class."""


class Run(Base):
    """Represents one end-to-end performance test lifecycle run."""

    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    run_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(32), default="draft", index=True)
    runner_type: Mapped[str] = mapped_column(String(32), default="jmeter_gha")
    workload_preset: Mapped[str] = mapped_column(String(32), default="smoke")
    workload_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    correlation_report_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    standardisation_report_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    jmx_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    github_repo: Mapped[str | None] = mapped_column(String(256), nullable=True)
    github_branch: Mapped[str | None] = mapped_column(String(128), nullable=True)
    github_folder: Mapped[str | None] = mapped_column(String(256), nullable=True)
    github_workflow_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    github_workflow_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    external_run_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    artifact_urls_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    baseline_mode: Mapped[str] = mapped_column(String(32), default="last_successful")
    baseline_run_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("runs.id"), nullable=True
    )
    is_baseline: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    baseline_label: Mapped[str | None] = mapped_column(String(128), nullable=True)

    email_recipients_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    email_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    sla_passed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    ai_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    metrics: Mapped[list["TransactionMetric"]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )
    comparisons: Mapped[list["ComparisonResult"]] = relationship(
        back_populates="run",
        foreign_keys="ComparisonResult.run_id",
        cascade="all, delete-orphan",
    )
    artifacts: Mapped[list["RunArtifact"]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )


class TransactionMetric(Base):
    """Per-transaction aggregated performance metrics."""

    __tablename__ = "transaction_metrics"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(36), ForeignKey("runs.id"), index=True)
    transaction_name: Mapped[str] = mapped_column(String(256), index=True)
    samples: Mapped[int] = mapped_column(Integer)
    avg_ms: Mapped[float] = mapped_column(Float)
    min_ms: Mapped[float] = mapped_column(Float)
    max_ms: Mapped[float] = mapped_column(Float)
    p90_ms: Mapped[float] = mapped_column(Float)
    p95_ms: Mapped[float] = mapped_column(Float)
    p99_ms: Mapped[float] = mapped_column(Float)
    tps: Mapped[float] = mapped_column(Float)
    error_pct: Mapped[float] = mapped_column(Float)
    error_count: Mapped[int] = mapped_column(Integer, default=0)

    run: Mapped[Run] = relationship(back_populates="metrics")


class ComparisonResult(Base):
    """Comparison delta against baseline and SLA outcome for one transaction."""

    __tablename__ = "comparison_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(36), ForeignKey("runs.id"), index=True)
    baseline_run_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("runs.id"), nullable=True
    )
    transaction_name: Mapped[str] = mapped_column(String(256))
    p95_change_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    avg_change_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    tps_change_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    error_pct_diff: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(32))
    sla_passed: Mapped[bool] = mapped_column(Boolean, default=True)
    sla_breach_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    run: Mapped[Run] = relationship(back_populates="comparisons", foreign_keys=[run_id])


class RunArtifact(Base):
    """Tracks stored artifacts (local or cloud URI) associated with a run."""

    __tablename__ = "run_artifacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(36), ForeignKey("runs.id"), index=True)
    artifact_type: Mapped[str] = mapped_column(String(64))
    storage_uri: Mapped[str] = mapped_column(String(1024))
    content_bytes: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)

    run: Mapped[Run] = relationship(back_populates="artifacts")
