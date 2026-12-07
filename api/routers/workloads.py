"""Workload preset and validation endpoints."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from api.workload.models import (
    PRESET_DEFINITIONS,
    WorkloadConfig,
    WorkloadValidationError,
    parse_workload_yaml,
)

router = APIRouter(prefix="/api/v1/workloads", tags=["workloads"])


class WorkloadYamlInput(BaseModel):
    """Request payload containing raw workload.yaml text."""

    yaml_text: str


@router.get("/presets")
def list_presets() -> dict[str, dict]:
    """Return built-in workload presets and their JMeter property mappings."""
    return {
        preset.value: {
            "config": cfg.model_dump(mode="json", exclude_none=True),
            "jmeter_properties": cfg.to_jmeter_properties(),
            "yaml": cfg.to_yaml(),
        }
        for preset, cfg in PRESET_DEFINITIONS.items()
    }


@router.post("/validate")
def validate_workload(payload: WorkloadYamlInput) -> dict:
    """Validate workload.yaml and return structured config or clear errors."""
    try:
        cfg: WorkloadConfig = parse_workload_yaml(payload.yaml_text)
    except WorkloadValidationError as exc:
        raise HTTPException(status_code=422, detail={"errors": exc.errors}) from exc
    return {
        "valid": True,
        "config": cfg.model_dump(mode="json", exclude_none=True),
        "jmeter_properties": cfg.to_jmeter_properties(),
    }
