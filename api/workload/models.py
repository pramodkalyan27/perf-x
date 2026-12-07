"""Pydantic workload model, presets (smoke/load/stress/soak), and YAML validation."""

from enum import StrEnum

import yaml
from pydantic import BaseModel, Field, ValidationError, model_validator


class WorkloadPreset(StrEnum):
    """Supported built-in workload presets."""

    SMOKE = "smoke"
    LOAD = "load"
    STRESS = "stress"
    SOAK = "soak"
    CUSTOM = "custom"


class TransactionSLA(BaseModel):
    """Per-transaction SLA thresholds."""

    p90_ms: float | None = Field(default=None, gt=0)
    p95_ms: float = Field(default=1500.0, gt=0)
    max_error_pct: float = Field(default=1.0, ge=0.0, le=100.0)


class ScenarioWeight(BaseModel):
    """Per-scenario or per-transaction traffic share weight."""

    name: str = Field(min_length=1)
    weight_pct: float = Field(gt=0.0, le=100.0)


class WorkloadConfig(BaseModel):
    """Full workload.yaml definition consumed by JMeter and performance gates."""

    preset: WorkloadPreset = WorkloadPreset.SMOKE
    users: int = Field(default=5, ge=1, le=50000)
    ramp_up_sec: int = Field(default=10, ge=0, le=86400)
    duration_sec: int | None = Field(default=60, ge=1, le=604800)
    iterations: int | None = Field(default=None, ge=1, le=1000000)
    think_time_ms: int = Field(default=1000, ge=0, le=300000)
    pacing_ms: int = Field(default=0, ge=0, le=300000)
    target_tps: float = Field(default=0.0, ge=0.0, le=100000.0)
    target_host: str | None = None
    target_protocol: str | None = None
    target_port: int | None = Field(default=None, ge=1, le=65535)
    scenario_weights: list[ScenarioWeight] = Field(default_factory=list)
    default_sla: TransactionSLA = Field(default_factory=TransactionSLA)
    slas: dict[str, TransactionSLA] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_execution_and_weights(self) -> "WorkloadConfig":
        if self.duration_sec is None and self.iterations is None:
            raise ValueError("Either 'duration_sec' or 'iterations' must be specified.")
        if self.scenario_weights:
            total = sum(w.weight_pct for w in self.scenario_weights)
            if abs(total - 100.0) > 0.5:
                raise ValueError(
                    f"Scenario weights must sum to 100% (currently {total:.2f}%)."
                )
        return self

    def to_jmeter_properties(self) -> dict[str, str]:
        """Map workload parameters to JMeter -J property key/value pairs."""
        use_scheduler = self.duration_sec is not None
        loops = "-1" if use_scheduler else str(self.iterations or 1)
        props: dict[str, str] = {
            "users": str(self.users),
            "rampup": str(self.ramp_up_sec),
            "duration": str(self.duration_sec or 60),
            "loops": loops,
            "scheduler": "true" if use_scheduler else "false",
            "think_time_ms": str(self.think_time_ms),
            "pacing_ms": str(self.pacing_ms),
        }
        if self.target_tps > 0:
            props["target_cpm"] = f"{self.target_tps * 60.0:.2f}"
        elif self.pacing_ms > 0:
            props["target_cpm"] = f"{60000.0 / self.pacing_ms:.2f}"
        if self.target_host:
            props["host"] = self.target_host
        if self.target_protocol:
            props["protocol"] = self.target_protocol
        if self.target_port:
            props["port"] = str(self.target_port)
        return props

    def to_yaml(self) -> str:
        """Serialize workload configuration to YAML."""
        data = self.model_dump(mode="json", exclude_none=True)
        return yaml.safe_dump(data, sort_keys=False)

    def get_sla_for(self, transaction_name: str) -> TransactionSLA:
        """Return transaction-specific SLA or fall back to default_sla."""
        return self.slas.get(transaction_name, self.default_sla)


PRESET_DEFINITIONS: dict[WorkloadPreset, WorkloadConfig] = {
    WorkloadPreset.SMOKE: WorkloadConfig(
        preset=WorkloadPreset.SMOKE,
        users=2,
        ramp_up_sec=5,
        duration_sec=None,
        iterations=1,
        think_time_ms=500,
        pacing_ms=0,
        default_sla=TransactionSLA(p90_ms=1200.0, p95_ms=1500.0, max_error_pct=0.0),
    ),
    WorkloadPreset.LOAD: WorkloadConfig(
        preset=WorkloadPreset.LOAD,
        users=25,
        ramp_up_sec=30,
        duration_sec=300,
        iterations=None,
        think_time_ms=1000,
        pacing_ms=0,
        default_sla=TransactionSLA(p90_ms=1000.0, p95_ms=1500.0, max_error_pct=1.0),
    ),
    WorkloadPreset.STRESS: WorkloadConfig(
        preset=WorkloadPreset.STRESS,
        users=100,
        ramp_up_sec=60,
        duration_sec=300,
        iterations=None,
        think_time_ms=500,
        pacing_ms=0,
        default_sla=TransactionSLA(p90_ms=2000.0, p95_ms=3000.0, max_error_pct=2.5),
    ),
    WorkloadPreset.SOAK: WorkloadConfig(
        preset=WorkloadPreset.SOAK,
        users=20,
        ramp_up_sec=60,
        duration_sec=3600,
        iterations=None,
        think_time_ms=1500,
        pacing_ms=2000,
        default_sla=TransactionSLA(p90_ms=1000.0, p95_ms=1500.0, max_error_pct=0.5),
    ),
}


def get_workload_preset(preset: WorkloadPreset | str) -> WorkloadConfig:
    """Return a copy of the named workload preset."""
    key = WorkloadPreset(preset)
    if key == WorkloadPreset.CUSTOM:
        return WorkloadConfig(preset=WorkloadPreset.CUSTOM)
    return PRESET_DEFINITIONS[key].model_copy(deep=True)


class WorkloadValidationError(ValueError):
    """Raised with human-readable field errors when workload.yaml is invalid."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("; ".join(errors))


def parse_workload_yaml(yaml_text: str | bytes) -> WorkloadConfig:
    """Parse and validate workload.yaml, raising WorkloadValidationError with clear details."""
    try:
        raw = yaml.safe_load(yaml_text)
    except yaml.YAMLError as exc:
        raise WorkloadValidationError([f"Invalid YAML syntax: {exc}"]) from exc

    if not isinstance(raw, dict):
        raise WorkloadValidationError(["workload.yaml must contain a YAML mapping/object."])

    try:
        return WorkloadConfig.model_validate(raw)
    except ValidationError as exc:
        messages = []
        for err in exc.errors():
            loc = ".".join(str(part) for part in err["loc"]) or "workload"
            messages.append(f"{loc}: {err['msg']}")
        raise WorkloadValidationError(messages) from exc
