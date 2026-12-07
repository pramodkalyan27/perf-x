"""HTTP client decoupling the Streamlit UI from the FastAPI backend."""

import os
from typing import Any

import httpx


def get_api_base_url() -> str:
    """Resolve API base URL from environment variable."""
    return os.getenv("API_BASE_URL", "http://localhost:8000").rstrip("/")


class PTLCClient:
    """Thin REST client communicating exclusively with the PTLC FastAPI backend."""

    def __init__(self, base_url: str | None = None, timeout: float = 60.0) -> None:
        self.base_url = (base_url or get_api_base_url()).rstrip("/")
        self.timeout = timeout

    def health(self) -> dict[str, Any]:
        with httpx.Client(base_url=self.base_url, timeout=10.0) as client:
            resp = client.get("/health")
            resp.raise_for_status()
            return resp.json()

    def get_presets(self) -> dict[str, Any]:
        with httpx.Client(base_url=self.base_url, timeout=15.0) as client:
            resp = client.get("/api/v1/workloads/presets")
            resp.raise_for_status()
            return resp.json()

    def validate_workload(self, yaml_text: str) -> dict[str, Any]:
        with httpx.Client(base_url=self.base_url, timeout=15.0) as client:
            resp = client.post("/api/v1/workloads/validate", json={"yaml_text": yaml_text})
            if resp.status_code == 422:
                return {"valid": False, "errors": resp.json().get("detail", {}).get("errors", [])}
            resp.raise_for_status()
            return resp.json()

    def prepare_run(
        self,
        har1_bytes: bytes,
        har1_name: str,
        har2_bytes: bytes,
        har2_name: str,
        workload_preset: str,
        workload_yaml: str = "",
        overrides_yaml: str = "",
        grouping_yaml: str = "",
        runner_type: str = "jmeter_gha",
        baseline_mode: str = "last_successful",
        baseline_run_id: str | None = None,
        email_recipients: str = "",
    ) -> dict[str, Any]:
        data: dict[str, str] = {
            "workload_preset": workload_preset,
            "workload_yaml": workload_yaml,
            "overrides_yaml": overrides_yaml,
            "grouping_yaml": grouping_yaml,
            "runner_type": runner_type,
            "baseline_mode": baseline_mode,
            "email_recipients": email_recipients,
        }
        if baseline_run_id:
            data["baseline_run_id"] = baseline_run_id

        files = {
            "har1": (har1_name, har1_bytes, "application/json"),
            "har2": (har2_name, har2_bytes, "application/json"),
        }
        with httpx.Client(base_url=self.base_url, timeout=self.timeout) as client:
            resp = client.post("/api/v1/runs/prepare", files=files, data=data)
            resp.raise_for_status()
            return resp.json()

    def download_jmx(self, run_id: str) -> bytes:
        with httpx.Client(base_url=self.base_url, timeout=20.0) as client:
            resp = client.get(f"/api/v1/runs/{run_id}/jmx")
            resp.raise_for_status()
            return resp.content

    def trigger_run(
        self,
        run_id: str,
        runner_type: str | None = None,
        github_repo: str | None = None,
        github_branch: str | None = None,
    ) -> dict[str, Any]:
        payload = {
            k: v
            for k, v in {
                "runner_type": runner_type,
                "github_repo": github_repo,
                "github_branch": github_branch,
            }.items()
            if v
        }
        with httpx.Client(base_url=self.base_url, timeout=self.timeout) as client:
            resp = client.post(f"/api/v1/runs/{run_id}/trigger", json=payload)
            resp.raise_for_status()
            return resp.json()

    def cancel_run(self, run_id: str) -> dict[str, Any]:
        with httpx.Client(base_url=self.base_url, timeout=15.0) as client:
            resp = client.post(f"/api/v1/runs/{run_id}/cancel")
            resp.raise_for_status()
            return resp.json()

    def analyze_run(
        self,
        run_id: str,
        statistics_json: dict[str, Any] | None = None,
        jtl_text: str | None = None,
        send_email: bool = True,
    ) -> dict[str, Any]:
        with httpx.Client(base_url=self.base_url, timeout=self.timeout) as client:
            resp = client.post(
                f"/api/v1/runs/{run_id}/analyze",
                json={
                    "statistics_json": statistics_json,
                    "jtl_text": jtl_text,
                    "send_email": send_email,
                },
            )
            resp.raise_for_status()
            return resp.json()

    def list_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        with httpx.Client(base_url=self.base_url, timeout=15.0) as client:
            resp = client.get("/api/v1/runs", params={"limit": limit})
            resp.raise_for_status()
            return resp.json()

    def get_run(self, run_id: str) -> dict[str, Any]:
        with httpx.Client(base_url=self.base_url, timeout=15.0) as client:
            resp = client.get(f"/api/v1/runs/{run_id}")
            resp.raise_for_status()
            return resp.json()

    def get_run_report(self, run_id: str) -> dict[str, Any]:
        with httpx.Client(base_url=self.base_url, timeout=15.0) as client:
            resp = client.get(f"/api/v1/runs/{run_id}/report")
            resp.raise_for_status()
            return resp.json()

    def list_baselines(self) -> dict[str, Any]:
        with httpx.Client(base_url=self.base_url, timeout=15.0) as client:
            resp = client.get("/api/v1/baselines")
            resp.raise_for_status()
            return resp.json()

    def pin_baseline(self, run_id: str, label: str | None = None) -> dict[str, Any]:
        with httpx.Client(base_url=self.base_url, timeout=15.0) as client:
            resp = client.post(f"/api/v1/runs/{run_id}/baseline", json={"label": label})
            resp.raise_for_status()
            return resp.json()

    def get_settings(self) -> dict[str, Any]:
        with httpx.Client(base_url=self.base_url, timeout=15.0) as client:
            resp = client.get("/api/v1/settings")
            resp.raise_for_status()
            return resp.json()
