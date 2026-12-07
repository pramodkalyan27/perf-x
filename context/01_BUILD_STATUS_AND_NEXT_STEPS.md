# PTLC Pipeline — Build Status, Constraints & Next Steps

## 1. Completed Phases (Verified)
All 7 planned phases have been implemented and verified:
- **Phase 1**: HAR 1.2 parsing/filtering, SequenceMatcher alignment, multi-surface diffing, earliest-response lookup (JSON/Regex/Boundary), OAuth 2.0 reusable token extraction, YAML overrides, uncorrelated flagging, verified AI fallback, JSON/Markdown reports.
- **Phase 2**: Standardised JMeter 5.6.3 JMX XML builder, transaction controllers (`T01_...`, `parent=true`, `includeTimers=false`), continuous sampler numbering (`001_...`), inter-transaction `ConstantTimer`/`ConstantThroughputTimer`, Cookie/empty header removal, status + content assertions, `SimpleDataWriter`, CSV Data Set Config + `testdata.csv`, XML validator, `jmeter/Dockerfile`.
- **Phase 3**: `WorkloadConfig` Pydantic schema, `smoke`/`load`/`stress`/`soak` presets, `workload.yaml` parser with field-level errors, `-J` JMeter property mapping, FastAPI `/health`, `/workloads/*`, `/runs/prepare`, `/runs/{id}/jmx`.
- **Phase 4**: Pluggable `TestRunner` interface, `JMeterGitHubRunner` (atomic Git tree commit + `workflow_dispatch`), `BlazeMeterRunner`, `api/runners/sla_gate.py`, `.github/workflows/run-load-test.yml` + `ci.yml`, `/trigger`, `/cancel`, `/callback`.
- **Phase 5**: `statistics.json` & JTL CSV parser, baseline resolver (`last_successful` vs `pinned`), threshold comparator (`Improved`/`Same`/`Regressed`/`New`), SLA breach checks, numeric-verified AI summary, Jinja2 HTML email report + SMTP STARTTLS sender, `/analyze`, `/report`, `/baselines`, `/settings`.
- **Phase 6**: Decoupled Streamlit UI (`ui/api_client.py`, `app.py`, `1_New_Run.py` with review step & 7-step tracker, `2_Runs_History.py`, `3_Baselines.py`, `4_Settings.py`).
- **Phase 7**: `api/Dockerfile`, `ui/Dockerfile`, `docker-compose.yml`, Ubuntu setup + Nginx HTTPS + systemd + cron scripts (`infra/`), Azure free-tier Bicep + deploy + budget alert + teardown (`infra/azure/`), `README.md`, `docs/sample_email_report.html`.

## 2. Verified Baseline (Latest Run)
- `ruff check .`: **0 errors**
- `pytest --cov=api --cov=ui --cov-report=term-missing`: **36/36 tests passing**, **88% total coverage** across `api/` and `ui/`.

## 3. Known Gaps & Intentional v1 Boundaries
1. **No Live Docker/JMeter on Local Windows Host**: Live container build and JMeter dry-run execution are unexecuted locally (validated via XML invariant checks, YAML validation, and mocked subprocess tests; wired for Ubuntu/GitHub Actions).
2. **Azure Blob Storage Implementation**: `ArtifactStore` (`api/storage.py`) currently implements `LocalArtifactStore` with `STORAGE_BACKEND` config hooks; an `AzureBlobArtifactStore` class using `azure-storage-blob` can be plugged into `get_artifact_store()` when deploying to Azure Blob Storage.
3. **Single-Tenant Auth**: v1 assumes internal network/VPN or Nginx basic auth; no JWT/OAuth user login on the PTLC UI/API itself yet.
4. **PostgreSQL Driver**: `DATABASE_URL` supports PostgreSQL syntax, and models use standard portable SQLAlchemy types; add `psycopg[binary]` to `pyproject.toml` when switching from SQLite to Postgres.

## 4. High-Value Future Enhancements (Ideas for Next Sessions)
If continuing this project in a future session, good next tasks include:
- **React Frontend (`frontend/`)**: Replace Streamlit while keeping `api/` untouched (all REST contracts are already clean).
- **Azure Blob Storage Backend**: Implement `AzureBlobArtifactStore` in `api/storage.py` behind `STORAGE_BACKEND=azure_blob`.
- **Kubernetes / Helm Chart**: Add stateless `Deployment` + `Service` + `Ingress` + `PersistentVolumeClaim` (or Blob storage) manifests (`infra/k8s/`).
- **GitHub Status Polling Background Worker**: Periodically poll triggered GitHub Actions / BlazeMeter runs if a firewall blocks inbound `/callback` webhooks.
- **Slack / Microsoft Teams Webhook Notifier**: Add alongside `api/analyzer/emailer.py`.
- **Playwright HAR Capture Helper**: Auto-record HAR 1 and HAR 2 from a Playwright script inside CI before feeding into `/runs/prepare`.
