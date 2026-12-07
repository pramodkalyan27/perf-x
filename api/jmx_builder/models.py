"""Pydantic models for JMX generation options, transaction grouping, and standardisation report."""

from typing import Literal

from pydantic import BaseModel, Field


class TransactionMappingRule(BaseModel):
    """Maps matching requests into a named business transaction."""

    transaction_name: str
    url_pattern: str | None = None
    request_indices: list[int] = Field(default_factory=list)


class JmxBuildConfig(BaseModel):
    """Configuration options controlling JMX standardisation and generation."""

    test_plan_name: str = "PTLC_Standardised_Test_Plan"
    include_cache_manager: bool = True
    clear_cookies_each_iteration: bool = True
    enable_content_assertions: bool = False
    default_users: int = 10
    default_rampup_sec: int = 10
    default_duration_sec: int = 60
    default_loops: int = 1
    default_scheduler: bool = False
    default_think_time_ms: int = 1000
    default_pacing_ms: int = 0
    pacing_target_tps: float = 0.0
    csv_filename: str = "testdata.csv"
    jtl_filename: str = "results.jtl"
    grouping_strategy: Literal["auto", "har_page", "yaml"] = "auto"
    transaction_mappings: list[TransactionMappingRule] = Field(default_factory=list)


class StandardisationChange(BaseModel):
    """Single item recorded in the JMX standardisation report."""

    category: Literal["renamed", "removed", "added", "parameterised"]
    component: str
    detail: str


class StandardisationReport(BaseModel):
    """Summary of everything renamed, removed, added, or parameterised in the JMX."""

    test_plan_name: str
    transaction_count: int
    sampler_count: int
    extractor_count: int
    assertion_count: int
    csv_columns: list[str] = Field(default_factory=list)
    renamed: list[StandardisationChange] = Field(default_factory=list)
    removed: list[StandardisationChange] = Field(default_factory=list)
    added: list[StandardisationChange] = Field(default_factory=list)
    parameterised: list[StandardisationChange] = Field(default_factory=list)


class JmxBuildResult(BaseModel):
    """Generated JMX XML, sample CSV data, and standardisation report."""

    jmx_xml: str
    csv_content: str
    report: StandardisationReport
