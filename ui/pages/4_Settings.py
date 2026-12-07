"""Settings page: displays non-secret configuration and environment reference status."""

import streamlit as st

try:
    from ui.api_client import PTLCClient
except ModuleNotFoundError:
    from api_client import PTLCClient

st.set_page_config(page_title="Settings — PTLC Pipeline", layout="wide")
st.title("Pipeline Settings (Environment-Backed)")
st.caption("All credentials are managed through environment variables / Key Vault and are never displayed in plain text.")

client = PTLCClient()
try:
    cfg = client.get_settings()
except Exception as exc:  # noqa: BLE001
    st.error(f"Failed to load settings from API: {exc}")
    st.stop()

c1, c2 = st.columns(2)
with c1:
    st.subheader("GitHub Actions")
    gh = cfg["github"]
    st.write(f"- **Repository**: `{gh['repo']}`")
    st.write(f"- **Branch**: `{gh['branch']}`")
    st.write(f"- **Token (`{gh['token_env_var']}`)**: {'Configured' if gh['token_configured'] else 'Not Set'}")

    st.subheader("Pluggable Runners")
    runners = cfg["runners"]
    st.write(f"- **JMeter GitHub Actions**: {'Ready' if runners['jmeter_gha_configured'] else 'Needs GITHUB_TOKEN & GITHUB_REPO'}")
    st.write(f"- **BlazeMeter (`{runners['blazemeter_key_env_var']}`)**: {'Configured' if runners['blazemeter_configured'] else 'Not Configured'}")

with c2:
    st.subheader("SMTP Email")
    smtp = cfg["smtp"]
    st.write(f"- **Host / Port**: `{smtp['host']}:{smtp['port']}` (TLS={smtp['use_tls']})")
    st.write(f"- **User Configured**: `{smtp['user_configured']}`")
    st.write(f"- **Password (`{smtp['password_env_var']}`)**: {'Configured' if smtp['password_configured'] else 'Not Set'}")

    st.subheader("AI & Analysis Thresholds")
    ai = cfg["ai"]
    st.write(f"- **AI Provider**: `{ai['provider']}`")
    st.write(f"- **AI Correlation Fallback**: `{ai['correlation_fallback']}`")
    st.write(f"- **AI Report Summary**: `{ai['report_summary']}`")
    st.write(f"- **p95 Regression Threshold**: `{cfg['regression_p95_threshold_pct']}%`")
