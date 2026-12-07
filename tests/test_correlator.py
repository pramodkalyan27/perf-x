"""Unit tests for Phase 1 HAR parsing, alignment, correlation, overrides, AI fallback, and reports."""

import json
from pathlib import Path

from api.ai.provider import LLMProvider
from api.correlator.aligner import align_requests
from api.correlator.engine import correlate_hars, load_overrides_yaml
from api.correlator.har_parser import normalize_url_path, parse_har_data
from api.correlator.models import ExtractorType, FilterConfig, SourceLocation
from api.correlator.report import render_correlation_json, render_correlation_markdown

SAMPLE_DIR = Path(__file__).resolve().parent.parent / "sample_data"


def _load_sample(name: str) -> dict:
    return json.loads((SAMPLE_DIR / name).read_text(encoding="utf-8"))


class _StubLLMProvider(LLMProvider):
    def __init__(self, reply: str, enabled: bool = True) -> None:
        self._reply = reply
        self._enabled = enabled

    @property
    def is_enabled(self) -> bool:
        return self._enabled

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        return self._reply


def test_har_parser_filters_static_and_tracking():
    har1 = _load_sample("demo_shop_har1.json")
    parsed = parse_har_data(har1)

    # 9 total entries: 1 css, 1 png, 1 google-analytics filtered out -> 6 remaining
    assert parsed.total_entries == 9
    assert parsed.filtered_out_count == 3
    assert len(parsed.requests) == 6
    urls = [r.url for r in parsed.requests]
    assert all("google-analytics.com" not in u for u in urls)
    assert all(not u.endswith((".css", ".png")) for u in urls)


def test_har_parser_include_domains_filter():
    har1 = _load_sample("demo_shop_har1.json")
    cfg = FilterConfig(include_domains=["other.example.org"])
    parsed = parse_har_data(har1, filter_config=cfg)
    assert len(parsed.requests) == 0


def test_normalize_and_align_requests():
    assert normalize_url_path("/api/carts/884411") == "/api/carts/{id}"
    assert (
        normalize_url_path("/api/orders/550e8400-e29b-41d4-a716-446655440000/items")
        == "/api/orders/{id}/items"
    )

    har1 = parse_har_data(_load_sample("demo_shop_har1.json"))
    har2 = parse_har_data(_load_sample("demo_shop_har2.json"))
    aligned = align_requests(har1.requests, har2.requests)
    assert len(aligned) == 6
    assert aligned[4].req1.path == "/api/carts/884411"
    assert aligned[4].req2.path == "/api/carts/995522"


def test_correlate_demo_shop_oauth_json_html_path_and_uncorrelated():
    har1 = _load_sample("demo_shop_har1.json")
    har2 = _load_sample("demo_shop_har2.json")

    report = correlate_hars(har1, har2)

    assert report.aligned_request_count == 6
    # OAuth 2.0 detected with access_token, refresh_token, expires_in
    assert report.oauth_flow.detected is True
    assert report.oauth_flow.grant_type == "password"
    assert set(report.oauth_flow.extracted_variables) == {
        "access_token",
        "refresh_token",
        "expires_in",
    }

    vars_by_name = {r.variable_name: r for r in report.rules}
    assert "csrf_token" in vars_by_name
    assert vars_by_name["csrf_token"].source_request_index == 0
    assert vars_by_name["csrf_token"].extractor_type in (
        ExtractorType.BOUNDARY,
        ExtractorType.REGEX,
    )

    assert "access_token" in vars_by_name
    assert vars_by_name["access_token"].is_oauth is True
    assert vars_by_name["access_token"].extractor_type == ExtractorType.JSON
    assert vars_by_name["access_token"].expression == "$.access_token"
    assert len(vars_by_name["access_token"].usages) >= 4

    # Cart ID from POST /api/carts response used in path (/api/carts/{id}) and JSON body (/api/orders)
    cart_rules = [r for r in report.rules if r.expression == "$.cart.id"]
    assert len(cart_rules) == 1
    assert cart_rules[0].extractor_type == ExtractorType.JSON
    usage_locs = {(u.request_index, u.location) for u in cart_rules[0].usages}
    assert (4, "path") in usage_locs
    assert (5, "json_body") in usage_locs

    # Substituted requests check
    sub_token_req = report.substituted_requests[1]
    assert sub_token_req.is_oauth_token_request is True
    assert sub_token_req.form_params["csrf_token"] == "${csrf_token}"

    sub_cart_get = report.substituted_requests[4]
    assert "${" in sub_cart_get.path

    sub_order = report.substituted_requests[5]
    assert sub_order.json_body["cartId"] != "884411"
    assert sub_order.json_body["cartId"].startswith("${")

    # Uncorrelated clientTraceId must be flagged instead of failing silently
    assert len(report.uncorrelated_values) == 1
    uncorr = report.uncorrelated_values[0]
    assert uncorr.field_name == "$.clientTraceId"
    assert uncorr.reason == "uncorrelated, needs review"


def test_correlate_portal_cookies_redirect_and_headers():
    har1 = _load_sample("portal_har1.json")
    har2 = _load_sample("portal_har2.json")

    report = correlate_hars(har1, har2)
    assert report.aligned_request_count == 4
    assert report.uncorrelated_values == []

    # Check Set-Cookie session_id, Redirect ticket, and Header X-Page-Nonce
    expressions = {r.variable_name: r for r in report.rules}
    assert any(
        r.source_location == SourceLocation.HEADERS and "Set-Cookie" in r.expression
        for r in expressions.values()
    )
    assert any(
        r.source_location == SourceLocation.URL and "ticket" in r.expression
        for r in expressions.values()
    )
    assert any(
        r.source_location == SourceLocation.HEADERS and "Nonce" in r.expression
        for r in expressions.values()
    )

    # Verify substituted cookies and query params
    assert report.substituted_requests[2].query_params["ticket"][0].startswith("${")
    assert report.substituted_requests[3].cookies["session_id"].startswith("${")


def test_manual_overrides_ignore_and_extra_rules():
    har1 = _load_sample("demo_shop_har1.json")
    har2 = _load_sample("demo_shop_har2.json")
    overrides = load_overrides_yaml(
        """
ignore_fields:
  - clientTraceId
extra_rules:
  - variable_name: custom_order_ref
    source_url_pattern: "/api/carts$"
    source_location: body
    extractor_type: json
    expression: "$.cart.id"
"""
    )

    report = correlate_hars(har1, har2, overrides=overrides)
    assert report.uncorrelated_values == []
    assert any(r.variable_name == "custom_order_ref" for r in report.rules)


def test_ai_fallback_verifies_candidate_and_rejects_hallucinations():
    har1 = _load_sample("demo_shop_har1.json")
    har2 = _load_sample("demo_shop_har2.json")

    # 1. Hallucinated AI suggestion -> must be rejected
    bad_llm = _StubLLMProvider(
        json.dumps(
            {
                "source_request_index": 0,
                "source_location": "body",
                "extractor_type": "json",
                "expression": "$.nonexistent.trace",
            }
        )
    )
    report_bad = correlate_hars(har1, har2, llm_provider=bad_llm, ai_fallback_enabled=True)
    assert len(report_bad.uncorrelated_values) == 1

    # 2. Valid AI suggestion against modified HAR where response contains trace
    har1_mod = json.loads(json.dumps(har1))
    har2_mod = json.loads(json.dumps(har2))
    # Inject a hidden attribute only extractable by regex if needed, or verify valid match
    har1_mod["log"]["entries"][5]["response"]["content"]["text"] = (
        '{"items":[{"sku":"sku-101"}],"meta":"trace-sess1-999"}'
    )
    har2_mod["log"]["entries"][3]["response"]["content"]["text"] = (
        '{"items":[{"sku":"sku-101"}],"meta":"trace-sess2-888"}'
    )
    # Without AI it's already JSON-correlated; test AI explicitly when JSON extraction is valid
    good_llm = _StubLLMProvider(
        json.dumps(
            {
                "source_request_index": 2,
                "source_location": "body",
                "extractor_type": "json",
                "expression": "$.meta",
            }
        )
    )
    report_good = correlate_hars(
        har1_mod, har2_mod, llm_provider=good_llm, ai_fallback_enabled=True
    )
    assert report_good.uncorrelated_values == []


def test_correlation_reports_json_and_markdown():
    har1 = _load_sample("demo_shop_har1.json")
    har2 = _load_sample("demo_shop_har2.json")
    report = correlate_hars(har1, har2)

    json_text = render_correlation_json(report)
    parsed = json.loads(json_text)
    assert parsed["aligned_request_count"] == 6
    assert len(parsed["uncorrelated_values"]) == 1

    md_text = render_correlation_markdown(report)
    assert "# Correlation Report" in md_text
    assert "## OAuth 2.0 Reusable Token Section" in md_text
    assert "## Uncorrelated Values (Needs Review)" in md_text
    assert "uncorrelated, needs review" in md_text
