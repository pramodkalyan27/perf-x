# PTLC Pipeline

**PTLC Pipeline** automates the end-to-end Performance Test Lifecycle using free and open-source tools: upload two HAR 1.2 recordings of the same user journey, automatically correlate dynamic tokens and build a standardised Apache JMeter 5.6.x test plan, commit and trigger load tests via GitHub Actions (or BlazeMeter), compare results against baselines with SLA gates, and email an HTML report.

---

## Architecture

```mermaid
flowchart LR
    UI["Streamlit UI (ui/)"] -->|REST / JSON| API["FastAPI Backend (api/)"]
    API --> DB[("SQLite / PostgreSQL")]
    API --> Store["Artifact Store (Local / Azure Blob)"]
    API --> Correlator["HAR Correlator & JMX Builder"]
    API -->|PyGithub / REST| GH["GitHub Repo & Actions"]
    API -->|Optional REST| BM["BlazeMeter API v4"]
    GH -->|Docker Run| JMeter["JMeter 5.6.x Container (jmeter/)"]
    JMeter -->|Load| SUT["Target System (SUT)"]
    GH -->|Callback + Artifacts| API
    API -->|SMTP STARTTLS| Email["HTML Email Report"]
```

---

## Repository Structure

```text
.
├── api/                    # FastAPI app, HAR correlator, JMX builder, workload, runners, analyzer
├── ui/                     # Decoupled Streamlit UI (New Run, Runs History, Baselines, Settings)
├── jmeter/                 # Apache JMeter 5.6.3 Dockerfile & headless execution script
├── infra/                  # Ubuntu VM (nginx/systemd/cron) & Azure free-tier Bicep/CLI scripts
├── .github/workflows/      # run-load-test.yml (workflow_dispatch + SLA gate) & ci.yml
├── sample_data/            # Synthetic HAR pairs, correlation_overrides.yaml, workload.yaml
├── docs/                   # Design notes & sample HTML email report
├── tests/                  # Pytest unit & integration test suite
├── docker-compose.yml
├── pyproject.toml
└── .env.example
```

---

## Quickstart (Local)

### 1. Using Python (`uv`)
```bash
cp .env.example .env
uv venv
uv pip install -e ".[dev]"

# Terminal 1: Start FastAPI backend
uvicorn api.main:app --host 0.0.0.0 --port 8000

# Terminal 2: Start Streamlit UI
streamlit run ui/app.py --server.port 8501
```

### 2. Using Docker Compose
```bash
cp .env.example .env
docker compose up --build -d
# API: http://localhost:8000/health
# UI:  http://localhost:8501
```

---

## Demo Walkthrough

1. Open the Streamlit UI at `http://localhost:8501` and navigate to **New Run**.
2. Upload the synthetic HAR pair `sample_data/demo_shop_har1.json` and `sample_data/demo_shop_har2.json`.
3. Choose a workload preset (`smoke`, `load`, `stress`, `soak`) or customize `workload.yaml`, select baseline mode (`last_successful` or `pinned`), enter recipient email(s), and click **Prepare & Review**.
4. Inspect the **Correlation Report** (OAuth 2.0 `access_token`, HTML `csrf_token`, JSON `cartId`, and any `uncorrelated, needs review` items) and the **Standardisation Report**, or download the generated `.jmx`.
5. Click **Confirm & Trigger**:
   - The backend commits `test_plan.jmx`, `testdata.csv`, `workload.yaml`, and reports to `runs/<run_key>/` in your GitHub repository and dispatches `.github/workflows/run-load-test.yml`.
   - GitHub Actions runs JMeter 5.6.3 in Docker, builds the JMeter HTML dashboard, uploads artifacts, posts metrics back to `/api/v1/runs/{run_id}/callback`, and enforces the SLA gate.
6. View results in **Runs History**, pin baselines in **Baselines**, and inspect delivered HTML reports.

### UI Screen Overview
```text
+-------------------------------------------------------------------------+
| ⚡ PTLC Pipeline — New Run                                              |
| [1. Upload HAR 1 & HAR 2] [2. Workload Model] [3. Runner & Recipients]  |
|                                                                         |
| Progress: [✓ Correlate] [✓ Build JMX] [▶ Commit] [○ Trigger] [○ Run]... |
| Tabs: (Correlation Report) (Standardisation Report)                     |
| Actions: [Download JMX] [Confirm & Trigger] [Cancel Run]                |
+-------------------------------------------------------------------------+
```

---

## Sample Email Report

A full rendered sample HTML email report is available at [`docs/sample_email_report.html`](docs/sample_email_report.html).

| Transaction | Samples | Avg (ms) | p95 (ms) | Baseline p95 | p95 Δ% | Status | SLA |
| :--- | ---: | ---: | ---: | ---: | ---: | :--- | :--- |
| `T01_Login` | 50 | 112.4 | 185.0 | 180.0 | +2.8% | Same | PASS |
| `T02_Catalog` | 50 | 95.2 | 150.0 | 210.0 | -28.6% | Improved | PASS |
| `T03_Cart_Checkout` | 50 | 410.0 | 690.0 | 510.0 | +35.3% | Regressed | PASS |

---

## Deployment

- **Vercel (Web UI + Serverless FastAPI + Free Postgres)**:
  1. Push this repository (`Perf-X`) to GitHub.
  2. Import the repository in Vercel (`vercel.json` serves `public/` as the Web UI and `api/index.py` as FastAPI).
  3. Add `DATABASE_URL` (e.g. free Neon or Supabase Postgres connection string) and `STORAGE_BACKEND=database` in Vercel Environment Variables. Every `git push` auto-deploys both UI and API.
- **Ubuntu VM (Docker + Nginx + Let's Encrypt + systemd)**:
  ```bash
  sudo ./infra/setup_ubuntu.sh ptlc.example.org admin@example.org
  ```
- **Azure Free-Tier (B1s VM + Blob Storage + Key Vault + App Insights + Budget Alert)**:
  ```bash
  ./infra/azure/azure_deploy.sh ptlc-rg eastus ~/.ssh/id_rsa.pub alerts@example.org
  # Teardown:
  ./infra/azure/azure_teardown.sh ptlc-rg
  ```

---

## Design Documentation & Testing
- [Architecture & Correlation Algorithm](docs/architecture_and_correlator.md)
- [JMX Standardisation Rules](docs/jmx_standards.md)
- [Adding a New Load Test Runner](docs/adding_a_runner.md)

Run linting and tests:
```bash
ruff check .
pytest --cov=api --cov=ui --cov-report=term-missing
```
