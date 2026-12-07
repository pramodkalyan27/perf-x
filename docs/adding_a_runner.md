# Adding a New Load Test Runner

PTLC Pipeline abstracts execution backends behind `api/runners/base.py:TestRunner`.

## 1. Implement `TestRunner`
Create a new module under `api/runners/` (for example `api/runners/k6_runner.py`):

```python
from api.runners.base import RunnerContext, RunnerStatusResult, RunnerTriggerResult, TestRunner

class CustomRunner(TestRunner):
    @property
    def runner_type(self) -> str:
        return "custom"

    def is_configured(self) -> bool:
        return True

    def trigger(self, context: RunnerContext) -> RunnerTriggerResult:
        # Submit context.jmx_xml, context.workload_yaml, context.csv_content
        return RunnerTriggerResult(runner_type=self.runner_type, external_run_id="123")

    def get_status(self, external_run_id: str) -> RunnerStatusResult:
        return RunnerStatusResult(external_run_id=external_run_id, status="completed")
```

## 2. Register in `api/runners/registry.py`
Add your runner key to the `runners` dictionary inside `get_runner()`.

## 3. Expose in Settings / UI
Expose any new environment variables in `api/config.py` and `.env.example` (never store raw secrets in SQLite), and add the runner key to the Streamlit New Run selector in `ui/pages/1_New_Run.py`.
