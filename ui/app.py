"""Streamlit entrypoint for PTLC Pipeline."""

import streamlit as st

try:
    from ui.api_client import PTLCClient
except ModuleNotFoundError:
    from api_client import PTLCClient

st.set_page_config(
    page_title="PTLC Pipeline",
    page_icon="⚡",
    layout="wide",
)

st.title("PTLC Pipeline — Automated Performance Test Lifecycle")
st.markdown(
    """
Automate your end-to-end performance testing workflow:
1. **New Run**: Upload two HAR 1.2 files, correlate dynamic values, generate a standardised JMeter JMX, review reports, and trigger execution.
2. **Runs History**: Track active/past runs, inspect GitHub Actions links, metrics, and HTML reports.
3. **Baselines**: View and pin baseline runs for regression gating.
4. **Settings**: Inspect environment-backed integration status (GitHub, SMTP, BlazeMeter, AI).
"""
)

client = PTLCClient()
try:
    health = client.health()
    st.success(
        f"Backend API connected (`{client.base_url}`) | DB: `{health['database']}` | "
        f"Storage: `{health['storage_backend']}` | AI: `{health['ai_provider']}`"
    )
except Exception as exc:  # noqa: BLE001
    st.error(f"Could not reach PTLC API at `{client.base_url}`: {exc}")
