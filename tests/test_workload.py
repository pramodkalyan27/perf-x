"""Tests for Phase 3 workload.yaml schema, presets, JMeter property mapping, and errors."""

from pathlib import Path

import pytest

from api.workload.models import (
    WorkloadPreset,
    WorkloadValidationError,
    get_workload_preset,
    parse_workload_yaml,
)

SAMPLE_DIR = Path(__file__).resolve().parent.parent / "sample_data"


def test_presets_and_jmeter_property_mapping():
    smoke = get_workload_preset(WorkloadPreset.SMOKE)
    assert smoke.users == 2
    assert smoke.iterations == 1
    assert smoke.to_jmeter_properties()["scheduler"] == "false"
    assert smoke.to_jmeter_properties()["loops"] == "1"

    load = get_workload_preset("load")
    assert load.users == 25
    assert load.duration_sec == 300
    props = load.to_jmeter_properties()
    assert props["scheduler"] == "true"
    assert props["loops"] == "-1"
    assert props["users"] == "25"
    assert props["duration"] == "300"

    stress = get_workload_preset("stress")
    assert stress.users == 100

    soak = get_workload_preset("soak")
    assert soak.duration_sec == 3600
    assert "target_cpm" in soak.to_jmeter_properties()


def test_parse_sample_workload_yaml():
    cfg = parse_workload_yaml((SAMPLE_DIR / "workload.yaml").read_text(encoding="utf-8"))
    assert cfg.preset == WorkloadPreset.LOAD
    assert cfg.users == 25
    assert len(cfg.scenario_weights) == 3
    assert cfg.get_sla_for("T01_Login").p95_ms == 1200.0
    assert cfg.get_sla_for("T02_Catalog").p95_ms == 1500.0  # falls back to default_sla


def test_workload_validation_errors_are_clear():
    # Missing both duration_sec and iterations
    with pytest.raises(WorkloadValidationError) as exc_info:
        parse_workload_yaml("preset: custom\nusers: 10\nduration_sec: null\niterations: null\n")
    assert any("duration_sec" in err for err in exc_info.value.errors)

    # Weights not summing to 100
    with pytest.raises(WorkloadValidationError) as exc_info2:
        parse_workload_yaml(
            "users: 10\nduration_sec: 60\nscenario_weights:\n"
            "  - name: A\n    weight_pct: 40\n  - name: B\n    weight_pct: 40\n"
        )
    assert any("100%" in err for err in exc_info2.value.errors)

    # Invalid users count
    with pytest.raises(WorkloadValidationError) as exc_info3:
        parse_workload_yaml("users: 0\nduration_sec: 60\n")
    assert any("users" in err for err in exc_info3.value.errors)
