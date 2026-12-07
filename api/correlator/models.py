"""Pydantic models for HAR parsing, correlation rules, overrides, and reports."""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class ExtractorType(StrEnum):
    """Supported JMeter post-processor extractor types."""

    JSON = "json"
    REGEX = "regex"
    BOUNDARY = "boundary"


class SourceLocation(StrEnum):
    """Where in an HTTP response an extractor reads from."""

    BODY = "body"
    HEADERS = "headers"
    URL = "url"


class FilterConfig(BaseModel):
    """Configurable filtering for static assets and tracking domains."""

    exclude_extensions: list[str] = Field(
        default_factory=lambda: [
            ".png",
            ".jpg",
            ".jpeg",
            ".gif",
            ".svg",
            ".ico",
            ".webp",
            ".avif",
            ".woff",
            ".woff2",
            ".ttf",
            ".eot",
            ".otf",
            ".css",
            ".scss",
            ".js",
            ".mjs",
            ".map",
            ".mp4",
            ".webm",
            ".mp3",
            ".wav",
        ]
    )
    exclude_domains: list[str] = Field(
        default_factory=lambda: [
            "google-analytics.com",
            "www.google-analytics.com",
            "googletagmanager.com",
            "www.googletagmanager.com",
            "doubleclick.net",
            "connect.facebook.net",
            "analytics.google.com",
            "segment.io",
            "api.segment.io",
            "mixpanel.com",
            "api.mixpanel.com",
            "hotjar.com",
            "static.hotjar.com",
            "sentry.io",
            "js-agent.newrelic.com",
            "bam.nr-data.net",
        ]
    )
    include_domains: list[str] = Field(default_factory=list)
    keep_resource_types: list[str] = Field(
        default_factory=lambda: ["document", "xhr", "fetch", "other"]
    )


class ParsedHeader(BaseModel):
    """Single HTTP header name-value pair."""

    name: str
    value: str


class ParsedCookie(BaseModel):
    """Single HTTP cookie name-value pair."""

    name: str
    value: str


class ParsedRequest(BaseModel):
    """Normalized HTTP request/response entry extracted from a HAR 1.2 log."""

    index: int
    method: str
    url: str
    scheme: str
    host: str
    port: int | None = None
    path: str
    normalized_path: str
    query_params: dict[str, list[str]] = Field(default_factory=dict)
    headers: list[ParsedHeader] = Field(default_factory=list)
    cookies: dict[str, str] = Field(default_factory=dict)
    body_text: str = ""
    body_mime_type: str = ""
    form_params: dict[str, str] = Field(default_factory=dict)
    json_body: Any = None
    page_ref: str | None = None
    page_title: str | None = None
    resource_type: str = "other"
    started_date_time: str = ""

    # Response details
    response_status: int = 200
    response_headers: list[ParsedHeader] = Field(default_factory=list)
    response_cookies: dict[str, str] = Field(default_factory=dict)
    response_body: str = ""
    response_mime_type: str = ""
    redirect_url: str = ""


class ParsedHarResult(BaseModel):
    """Result of parsing and filtering a single HAR file."""

    requests: list[ParsedRequest]
    total_entries: int
    filtered_out_count: int
    filtered_reasons: dict[str, int] = Field(default_factory=dict)


class AlignedPair(BaseModel):
    """An aligned request pair across HAR 1 and HAR 2."""

    aligned_index: int
    req1: ParsedRequest
    req2: ParsedRequest


class TargetUsage(BaseModel):
    """Describes where a correlated variable replaces a dynamic value."""

    request_index: int
    request_name: str
    location: str  # path | query | header | cookie | form_body | json_body
    field_name: str
    sample_value_har1: str
    sample_value_har2: str


class CorrelationRule(BaseModel):
    """A single verified dynamic value correlation rule."""

    variable_name: str
    source_request_index: int
    source_request_name: str
    source_location: SourceLocation
    extractor_type: ExtractorType
    expression: str
    left_boundary: str | None = None
    right_boundary: str | None = None
    template: str = "$1$"
    match_number: int = 1
    default_value: str = ""
    is_oauth: bool = False
    ai_assisted: bool = False
    usages: list[TargetUsage] = Field(default_factory=list)

    def model_post_init(self, __context: Any) -> None:
        if not self.default_value:
            self.default_value = f"{self.variable_name}_NotFound"


class UncorrelatedValue(BaseModel):
    """A dynamic value observed in diffs with no verified prior response source."""

    request_index: int
    request_name: str
    location: str
    field_name: str
    value_har1: str
    value_har2: str
    reason: str = "uncorrelated, needs review"


class OAuthFlowSection(BaseModel):
    """Detected OAuth 2.0 token acquisition flow."""

    detected: bool = False
    token_request_index: int | None = None
    token_request_name: str | None = None
    token_url: str | None = None
    grant_type: str | None = None
    extracted_variables: list[str] = Field(default_factory=list)


class ManualExtraRule(BaseModel):
    """User-defined correlation rule from YAML overrides."""

    variable_name: str
    source_request_index: int | None = None
    source_url_pattern: str | None = None
    source_location: SourceLocation = SourceLocation.BODY
    extractor_type: ExtractorType = ExtractorType.REGEX
    expression: str
    left_boundary: str | None = None
    right_boundary: str | None = None
    match_number: int = 1
    default_value: str | None = None
    target_field: str | None = None


class ManualOverrideConfig(BaseModel):
    """YAML override configuration for extra rules and ignored values/fields."""

    ignore_values: list[str] = Field(default_factory=list)
    ignore_fields: list[str] = Field(default_factory=list)
    extra_rules: list[ManualExtraRule] = Field(default_factory=list)


class SubstitutedRequest(BaseModel):
    """Aligned request from HAR 1 with correlated values replaced by ${var}."""

    index: int
    name: str
    method: str
    url: str
    scheme: str
    host: str
    port: int | None = None
    path: str
    query_params: dict[str, list[str]] = Field(default_factory=dict)
    headers: list[ParsedHeader] = Field(default_factory=list)
    cookies: dict[str, str] = Field(default_factory=dict)
    body_text: str = ""
    body_mime_type: str = ""
    form_params: dict[str, str] = Field(default_factory=dict)
    json_body: Any = None
    page_ref: str | None = None
    page_title: str | None = None
    response_status: int = 200
    response_body: str = ""
    response_mime_type: str = ""
    is_oauth_token_request: bool = False


class CorrelationReport(BaseModel):
    """Complete output of Phase 1 correlation analysis."""

    har1_total_entries: int
    har2_total_entries: int
    har1_filtered_out: int
    har2_filtered_out: int
    aligned_request_count: int
    rules: list[CorrelationRule] = Field(default_factory=list)
    oauth_flow: OAuthFlowSection = Field(default_factory=OAuthFlowSection)
    uncorrelated_values: list[UncorrelatedValue] = Field(default_factory=list)
    substituted_requests: list[SubstitutedRequest] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
