# PTLC Pipeline — Agent Handoff & Technical Context

Use this document to immediately regain full context in a new Antigravity session.

---

## 1. Project Summary
**PTLC Pipeline** automates the end-to-end Performance Test Lifecycle using free and open-source tools:
1. Upload two HAR 1.2 recordings of the same user flow captured in separate sessions.
2. Parse, filter static/tracking noise, align requests, diff dynamic values, locate earliest prior response sources, extract OAuth 2.0 flows, and produce Correlation Reports (`JSON` + `Markdown`).
3. Build a standardised, ready-to-run Apache JMeter 5.6.3 `.jmx` test plan + `testdata.csv` + Standardisation Reports (`JSON` + `Markdown`).
4. Model workload (`smoke`, `load`, `stress`, `soak`, `custom`) in `workload.yaml` with per-transaction SLAs.
5. Stage/commit artifacts to GitHub (`runs/<run_key>/`) and trigger `.github/workflows/run-load-test.yml` (or BlazeMeter via pluggable `TestRunner`).
6. Receive results via authenticated webhook (`/api/v1/runs/{run_id}/callback`) or manual upload (`/analyze`), parse `statistics.json` or JTL CSV, compare against `last_successful` or `pinned` baseline, enforce SLAs, optionally generate a numerically verified AI summary, and email an HTML report via SMTP.

---

## 2. Repository Map

| Path | Responsibility |
| :--- | :--- |
| `api/main.py` | FastAPI app factory (`create_app`), lifespan DB init + JSON logging |
| `api/config.py` | `Settings` (`pydantic-settings` reading `.env`) |
| `api/db.py`, `api/models.py` | SQLAlchemy 2.0 engine + `Run`, `TransactionMetric`, `ComparisonResult`, `RunArtifact` |
| `api/storage.py` | `ArtifactStore` protocol + `LocalArtifactStore` (file URIs, Azure Blob ready) |
| `api/logging_config.py` | Structured JSON logger (`JsonFormatter`) |
| `api/ai/provider.py` | `LLMProvider` ABC + `NoOpProvider`, `GeminiProvider`, `GroqProvider`, `OllamaProvider` |
| `api/correlator/har_parser.py` | HAR 1.2 parser, domain/extension/resource-type filter, `normalize_url_path` |
| `api/correlator/aligner.py` | `SequenceMatcher` alignment across HAR 1 and HAR 2 |
| `api/correlator/extractor_utils.py` | Evaluates & verifies `JSONPostProcessor`, `RegexExtractor`, `BoundaryExtractor` |
| `api/correlator/engine.py` | Diffing, earliest-response lookup, OAuth 2.0 detection, YAML overrides, AI fallback, `${var}` substitution |
| `api/correlator/report.py` | Correlation JSON and Markdown report renderers |
| `api/jmx_builder/grouping.py` | Transaction grouping (`T01_...`) via YAML mapping, HAR `page_title`, or auto boundary |
| `api/jmx_builder/builder.py` | JMeter 5.6.3 XML builder, CSV credential parameterization, common/per-sampler header hygiene |
| `api/jmx_builder/validator.py` | `validate_jmx_xml` + `run_jmeter_dry_run` (local `jmeter` or Docker `ptlc-jmeter:5.6.3`) |
| `api/jmx_builder/report.py` | Standardisation JSON and Markdown report renderers |
| `api/workload/models.py` | `WorkloadConfig`, `TransactionSLA`, `PRESET_DEFINITIONS`, `parse_workload_yaml`, `to_jmeter_properties` |
| `api/runners/base.py`, `registry.py` | `TestRunner` ABC (`trigger`, `get_status`, `is_configured`) + factory |
| `api/runners/github_client.py` | `GitHubRepoClient` (atomic Git tree commit + `workflow_dispatch`) & `JMeterGitHubRunner` |
| `api/runners/blazemeter.py` | `BlazeMeterRunner` (BlazeMeter REST API v4) |
| `api/runners/sla_gate.py` | CLI (`props` and `gate`) used by GitHub Actions to inject `-J` flags and fail on SLA breach |
| `api/analyzer/parser.py` | Parses JMeter `statistics.json` and JTL CSV into `ParsedTransactionMetric` |
| `api/analyzer/comparator.py` | Baseline delta comparison (`Improved`/`Same`/`Regressed`/`New`), top 5 slowest, SLA checks |
| `api/analyzer/ai_summary.py` | LLM summary + `verify_summary_numbers` numeric hallucination guardrail |
| `api/analyzer/emailer.py`, `templates/report_email.html` | Jinja2 HTML email renderer & `smtplib` STARTTLS sender |
| `api/analyzer/service.py` | End-to-end `analyze_and_report_run` orchestrator |
| `api/routers/health.py` | `GET /health` |
| `api/routers/workloads.py` | `GET /api/v1/workloads/presets`, `POST /api/v1/workloads/validate` |
| `api/routers/runs.py` | `prepare`, `list`, `get`, `jmx`, `trigger`, `cancel`, `callback`, `analyze`, `report` |
| `api/routers/baselines.py` | `GET /api/v1/baselines`, `POST /api/v1/runs/{id}/baseline`, `GET /api/v1/settings` |
| `ui/api_client.py` | HTTP-only `PTLCClient` decoupled from `api/` |
| `ui/app.py`, `ui/pages/*.py` | Streamlit UI (`1_New_Run.py`, `2_Runs_History.py`, `3_Baselines.py`, `4_Settings.py`) |
| `jmeter/Dockerfile`, `run_jmeter.sh` | Eclipse Temurin 17 + Apache JMeter 5.6.3 container |
| `.github/workflows/` | `run-load-test.yml` (`workflow_dispatch` + SLA gate) & `ci.yml` (`ruff`, `pytest`, Docker builds) |
| `infra/` | Ubuntu setup (`setup_ubuntu.sh`, `nginx.conf`, `ptlc.service`, `cron_baseline.sh`) + Azure Bicep/CLI |
| `sample_data/` | Two synthetic HAR pairs (`demo_shop_*`, `portal_*`), `workload.yaml`, `correlation_overrides.yaml` |
| `docs/` | `architecture_and_correlator.md`, `jmx_standards.md`, `adding_a_runner.md`, `sample_email_report.html` |
| `tests/` | 9 pytest modules (36 tests total) |

---

## 3. Database Schema (`api/models.py`)
- **`runs`**: `id` (UUID), `run_key` (`YYYY-MM-DD_run-NNN`), `status` (`draft`, `jmx_ready`, `triggered`, `analyzing`, `completed`, `failed`, `cancelled`), `runner_type`, `workload_preset`, `workload_json`, `correlation_report_json`, `standardisation_report_json`, `jmx_path`, `github_repo`, `github_branch`, `github_folder`, `github_workflow_run_id`, `github_workflow_url`, `external_run_id`, `artifact_urls_json`, `baseline_mode` (`last_successful` | `pinned`), `baseline_run_id` (FK), `is_baseline`, `baseline_label`, `email_recipients_json`, `email_sent`, `sla_passed`, `ai_summary`, `error_message`, timestamps.
- **`transaction_metrics`**: `run_id` (FK), `transaction_name`, `samples`, `avg_ms`, `min_ms`, `max_ms`, `p90_ms`, `p95_ms`, `p99_ms`, `tps`, `error_pct`, `error_count`.
- **`comparison_results`**: `run_id` (FK), `baseline_run_id` (FK), `transaction_name`, `p95_change_pct`, `avg_change_pct`, `tps_change_pct`, `error_pct_diff`, `status` (`Improved`/`Same`/`Regressed`/`New`), `sla_passed`, `sla_breach_reason`.
- **`run_artifacts`**: `run_id` (FK), `artifact_type`, `storage_uri`, `created_at`.

---

## 4. Environment & Tooling Notes
- **OS / Python**: Windows 11 host using `uv` with `.venv` (CPython 3.14.3, `pyproject.toml` targets `>=3.11`).
- **Docker / JMeter on Host**: Docker Desktop and local `jmeter` CLI are **not** installed on this Windows host. All JMeter XML validation (`validate_jmx_xml`) runs in pure Python, and `run_jmeter_dry_run` automatically uses `jmeter` or `docker` when available (and runs inside GitHub Actions CI).
- **Commands**:
  - `.venv\Scripts\ruff.exe check .`
  - `.venv\Scripts\pytest.exe --cov=api --cov-report=term-missing`
