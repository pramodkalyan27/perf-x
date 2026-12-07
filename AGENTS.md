# PTLC Pipeline — Agent Workspace Instructions

This repository contains **PTLC Pipeline** (Performance Test Lifecycle Automation).
In a new session, read the handoff files in `context/` before making major changes:
- `context/00_PROJECT_CONTEXT.md` — architecture, directory map, database schema, API routes, and local dev commands.
- `context/01_BUILD_STATUS_AND_NEXT_STEPS.md` — completed phases (1–7), test baseline, constraints, and future extension backlog.
- `context/02_INTERVIEW_GUIDE.md` — detailed end-to-end explanation and interview Q&A.

## Non-Negotiable Architectural Invariants
1. **Strict API / UI Separation**: `ui/` communicates with `api/` solely over HTTP (`ui/api_client.py`). Never import `api.*` inside `ui/`.
2. **No Raw Secrets in DB or Responses**: Credentials (`GITHUB_TOKEN`, `SMTP_PASSWORD`, `BLAZEMETER_API_SECRET`, LLM keys, `PTLC_WEBHOOK_TOKEN`) live only in environment variables / Key Vault. `/api/v1/settings` must only return boolean configured flags and env-var names.
3. **Programmatic AI Verification**:
   - Correlation AI fallback (`api/correlator/engine.py`) must verify candidate extractors against both HAR 1 and HAR 2 before accepting.
   - Report AI summary (`api/analyzer/ai_summary.py`) must verify every numeric token against computed metrics and reject unverified figures.
   - Everything must work offline with `AI_PROVIDER=none`.
4. **JMeter Standards**: Generated JMX files (`api/jmx_builder/builder.py`) must pass `validate_jmx_xml()` (valid `<hashTree>` pairing, no GUI listeners, no random timers, think time strictly between Transaction Controllers, property-driven Thread Group).
5. **Stateless & Container-Friendly**: Persist state in SQLAlchemy (`DATABASE_URL`) and artifacts in `ArtifactStore` (`api/storage.py`), never in-memory singletons.

## Local Verification Commands (Windows PowerShell)
- Lint: `.venv\Scripts\ruff.exe check .`
- Test + Coverage: `.venv\Scripts\pytest.exe --cov=api --cov=ui --cov-report=term-missing`
- Run API: `.venv\Scripts\uvicorn.exe api.main:app --reload --port 8000`
- Run UI: `.venv\Scripts\streamlit.exe run ui/app.py --server.port 8501`
