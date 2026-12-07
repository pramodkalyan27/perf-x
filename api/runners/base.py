"""Abstract TestRunner interface and shared runner models."""

from abc import ABC, abstractmethod

from pydantic import BaseModel, Field


class RunnerContext(BaseModel):
    """Inputs supplied when triggering a load test run."""

    run_id: str
    run_key: str
    jmx_xml: str
    csv_content: str = ""
    workload_yaml: str
    workload_preset: str
    correlation_json: str = ""
    correlation_md: str = ""
    standardisation_json: str = ""
    github_repo: str | None = None
    github_branch: str | None = None
    callback_url: str | None = None


class RunnerTriggerResult(BaseModel):
    """Metadata returned by a runner after triggering execution."""

    runner_type: str
    external_run_id: str | None = None
    workflow_url: str | None = None
    github_folder: str | None = None
    commit_sha: str | None = None
    message: str = ""
    extra: dict = Field(default_factory=dict)


class RunnerStatusResult(BaseModel):
    """Status snapshot queried from an external runner."""

    external_run_id: str
    status: str  # "queued" | "running" | "completed" | "failed"
    detail: str = ""


class TestRunner(ABC):
    """Interface that all load test execution backends must implement."""

    @property
    @abstractmethod
    def runner_type(self) -> str:
        """Unique identifier for this runner (e.g. 'jmeter_gha', 'blazemeter')."""

    @abstractmethod
    def is_configured(self) -> bool:
        """Return True when required credentials/settings are present."""

    @abstractmethod
    def trigger(self, context: RunnerContext) -> RunnerTriggerResult:
        """Stage artifacts and start load test execution."""

    @abstractmethod
    def get_status(self, external_run_id: str) -> RunnerStatusResult:
        """Check current execution status."""
