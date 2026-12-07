"""Optional BlazeMeter REST API v4 runner."""

import httpx

from api.config import Settings, get_settings
from api.runners.base import (
    RunnerContext,
    RunnerStatusResult,
    RunnerTriggerResult,
    TestRunner,
)


class BlazeMeterRunner(TestRunner):
    """Triggers JMeter load tests on BlazeMeter when API credentials are configured."""

    BASE_URL = "https://a.blazemeter.com/api/v4"

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    @property
    def runner_type(self) -> str:
        return "blazemeter"

    def is_configured(self) -> bool:
        return bool(self.settings.blazemeter_api_key and self.settings.blazemeter_api_secret)

    def _auth(self) -> tuple[str, str]:
        if not self.is_configured():
            raise ValueError(
                "BLAZEMETER_API_KEY and BLAZEMETER_API_SECRET must be set for BlazeMeterRunner."
            )
        return (self.settings.blazemeter_api_key, self.settings.blazemeter_api_secret)

    def trigger(self, context: RunnerContext) -> RunnerTriggerResult:
        auth = self._auth()
        with httpx.Client(base_url=self.BASE_URL, auth=auth, timeout=30.0) as client:
            create_payload: dict = {
                "name": f"ptlc-{context.run_key}",
                "configuration": {"type": "taurus", "filename": "test_plan.jmx"},
            }
            if self.settings.blazemeter_project_id:
                create_payload["projectId"] = int(self.settings.blazemeter_project_id)

            test_resp = client.post("/tests", json=create_payload)
            test_resp.raise_for_status()
            test_id = test_resp.json()["result"]["id"]

            files_to_upload = [
                ("file", ("test_plan.jmx", context.jmx_xml.encode("utf-8"), "application/xml"))
            ]
            if context.csv_content:
                files_to_upload.append(
                    ("file", ("testdata.csv", context.csv_content.encode("utf-8"), "text/csv"))
                )
            up_resp = client.post(f"/tests/{test_id}/files", files=files_to_upload)
            up_resp.raise_for_status()

            start_resp = client.post(f"/tests/{test_id}/start")
            start_resp.raise_for_status()
            master_id = str(start_resp.json()["result"]["id"])

        return RunnerTriggerResult(
            runner_type=self.runner_type,
            external_run_id=master_id,
            workflow_url=f"https://a.blazemeter.com/app/#/masters/{master_id}",
            message=f"Started BlazeMeter master {master_id} for test {test_id}",
            extra={"test_id": test_id},
        )

    def get_status(self, external_run_id: str) -> RunnerStatusResult:
        auth = self._auth()
        with httpx.Client(base_url=self.BASE_URL, auth=auth, timeout=20.0) as client:
            resp = client.get(f"/masters/{external_run_id}/status")
            resp.raise_for_status()
            raw_status = str(resp.json().get("result", {}).get("status", "UNKNOWN")).upper()
        if raw_status in {"ENDED", "ABORTED"}:
            mapped = "completed" if raw_status == "ENDED" else "failed"
        elif raw_status in {"DATA_RECEIVED", "TAURUS_IMAGE_READY", "INITIATING", "PENDING"}:
            mapped = "queued"
        else:
            mapped = "running"
        return RunnerStatusResult(
            external_run_id=external_run_id,
            status=mapped,
            detail=f"BlazeMeter status={raw_status}",
        )
