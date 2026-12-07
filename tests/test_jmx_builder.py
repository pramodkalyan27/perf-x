"""Unit tests for Phase 2 standardised JMX builder, CSV parameteriser, and validator."""

import csv
import io
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from api.correlator.engine import correlate_hars
from api.jmx_builder.builder import build_jmx_from_correlation
from api.jmx_builder.grouping import load_transaction_mappings_yaml
from api.jmx_builder.models import JmxBuildConfig
from api.jmx_builder.report import render_standardisation_json, render_standardisation_markdown
from api.jmx_builder.validator import run_jmeter_dry_run, validate_jmx_xml

SAMPLE_DIR = Path(__file__).resolve().parent.parent / "sample_data"


def _load_sample(name: str) -> dict:
    return json.loads((SAMPLE_DIR / name).read_text(encoding="utf-8"))


def test_build_and_validate_demo_shop_jmx():
    corr = correlate_hars(_load_sample("demo_shop_har1.json"), _load_sample("demo_shop_har2.json"))
    cfg = JmxBuildConfig(
        enable_content_assertions=True,
        pacing_target_tps=5.0,
    )
    res = build_jmx_from_correlation(corr, config=cfg)

    validation = validate_jmx_xml(res.jmx_xml)
    assert validation.valid is True, f"Validation errors: {validation.errors}"
    assert len(validation.transaction_names) == 3
    assert validation.transaction_names == [
        "T01_Login",
        "T02_Catalog",
        "T03_Cart_Checkout",
    ]
    assert len(validation.sampler_names) == 6
    assert validation.sampler_names[0].startswith("001_")
    assert validation.sampler_names[5].startswith("006_")

    root = ET.fromstring(res.jmx_xml)
    # Check UDV properties
    udv_text = ET.tostring(root.find(".//Arguments"), encoding="unicode")
    assert "${__P(host,demo-shop.example.org)}" in udv_text
    assert "${__P(think_time_ms,1000)}" in udv_text

    # Check ThreadGroup properties
    tg_text = ET.tostring(root.find(".//ThreadGroup"), encoding="unicode")
    assert "${__P(users,10)}" in tg_text
    assert "${__P(rampup,10)}" in tg_text
    assert "${__P(duration,60)}" in tg_text
    assert "${__P(loops,1)}" in tg_text

    # Check CacheManager & CookieManager & SimpleDataWriter
    assert root.find(".//CacheManager") is not None
    assert root.find(".//CookieManager") is not None
    assert root.find(".//ResultCollector[@guiclass='SimpleDataWriter']") is not None

    # Check Extractors with NotFound defaults
    json_exts = root.findall(".//JSONPostProcessor")
    assert len(json_exts) >= 4
    defaults = [e.find("./stringProp[@name='JSONPostProcessor.defaultValues']").text for e in json_exts]
    assert all(d.endswith("_NotFound") for d in defaults)

    # Check ConstantTimer & ConstantThroughputTimer between transactions (2 pauses for 3 tx)
    assert len(root.findall(".//TestAction")) == 2
    assert len(root.findall(".//ConstantTimer")) == 2
    assert len(root.findall(".//ConstantThroughputTimer")) == 2

    # Check ResponseAssertions (6 status + content assertions)
    assertions = root.findall(".//ResponseAssertion")
    assert len(assertions) >= 7

    # Check CSV Data Set Config and generated CSV content
    csv_node = root.find(".//CSVDataSet")
    assert csv_node is not None
    var_names = csv_node.find("./stringProp[@name='variableNames']").text
    assert "username" in var_names
    assert "password" in var_names
    rows = list(csv.reader(io.StringIO(res.csv_content)))
    assert rows[0] == ["username", "password"]
    assert rows[1] == ["alice@example.org", "DemoPass1!"]

    # Check Standardisation Report JSON & Markdown
    rep_json = json.loads(render_standardisation_json(res.report))
    assert rep_json["sampler_count"] == 6
    assert rep_json["transaction_count"] == 3
    rep_md = render_standardisation_markdown(res.report)
    assert "# JMX Standardisation Report" in rep_md
    assert "## Parameterised Credentials" in rep_md


def test_build_portal_jmx_strips_cookie_headers_and_supports_yaml_grouping():
    corr = correlate_hars(_load_sample("portal_har1.json"), _load_sample("portal_har2.json"))
    mappings = load_transaction_mappings_yaml(
        """
transactions:
  - transaction_name: Portal_Auth
    url_pattern: "(/$|/auth)"
  - transaction_name: Dashboard_And_Profile
    request_indices: [2, 3]
"""
    )
    cfg = JmxBuildConfig(
        include_cache_manager=False,
        transaction_mappings=mappings,
    )
    res = build_jmx_from_correlation(corr, config=cfg)

    validation = validate_jmx_xml(res.jmx_xml)
    assert validation.valid is True, validation.errors
    assert validation.transaction_names == ["T01_Portal_Auth", "T02_Dashboard_And_Profile"]

    root = ET.fromstring(res.jmx_xml)
    assert root.find(".//CacheManager") is None
    # Verify no Cookie header was emitted inside any HeaderManager
    for hdr_ep in root.findall(".//HeaderManager//elementProp[@elementType='Header']"):
        hname = hdr_ep.find("./stringProp[@name='Header.name']").text
        assert hname.lower() != "cookie"

    # Verify RegexExtractor for Set-Cookie and URL redirect ticket
    regex_exts = root.findall(".//RegexExtractor")
    assert len(regex_exts) == 3
    assert any("Removed transport/duplicate Cookie header" in c.detail for c in res.report.removed)


def test_validator_rejects_broken_jmx():
    bad_xml = "<jmeterTestPlan><hashTree><TestPlan/></hashTree></jmeterTestPlan>"
    val = validate_jmx_xml(bad_xml)
    assert val.valid is False
    assert any("odd number" in err for err in val.errors)

    not_xml = "<broken"
    assert validate_jmx_xml(not_xml).valid is False


def test_dry_run_skips_when_no_runtime_and_runs_when_docker_present():
    corr = correlate_hars(_load_sample("portal_har1.json"), _load_sample("portal_har2.json"))
    res = build_jmx_from_correlation(corr)

    with patch("api.jmx_builder.validator.shutil.which", return_value=None):
        skipped = run_jmeter_dry_run(res.jmx_xml, res.csv_content)
        assert skipped.status == "skipped_no_runtime"

    with (
        patch(
            "api.jmx_builder.validator.shutil.which",
            side_effect=lambda name: "/usr/bin/docker" if name == "docker" else None,
        ),
        patch("api.jmx_builder.validator.subprocess.run") as mock_run,
    ):
        mock_run.return_value.returncode = 0
        mock_run.return_value.stdout = "summary = 4 in 00:00:01"
        mock_run.return_value.stderr = ""
        passed = run_jmeter_dry_run(res.jmx_xml, res.csv_content, target_host="httpbin.org")
        assert passed.status == "passed"
        assert passed.runtime_used == "docker"
        assert "-Jhost=httpbin.org" in mock_run.call_args[0][0]
