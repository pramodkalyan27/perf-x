"""Factory registry for pluggable TestRunner implementations."""

from api.config import Settings, get_settings
from api.runners.base import TestRunner
from api.runners.blazemeter import BlazeMeterRunner
from api.runners.github_client import JMeterGitHubRunner


def get_runner(runner_type: str, settings: Settings | None = None) -> TestRunner:
    """Instantiate a TestRunner by name."""
    cfg = settings or get_settings()
    runners: dict[str, TestRunner] = {
        "jmeter_gha": JMeterGitHubRunner(cfg),
        "blazemeter": BlazeMeterRunner(cfg),
    }
    if runner_type not in runners:
        raise ValueError(f"Unsupported runner_type '{runner_type}'. Available: {list(runners)}")
    return runners[runner_type]
