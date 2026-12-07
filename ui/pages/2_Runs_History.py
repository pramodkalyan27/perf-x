"""Runs History page: inspect past runs, workflow links, metrics, and HTML reports."""

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

try:
    from ui.api_client import PTLCClient
except ModuleNotFoundError:
    from api_client import PTLCClient

st.set_page_config(page_title="Runs History — PTLC Pipeline", layout="wide")
st.title("Runs History")

client = PTLCClient()
try:
    runs = client.list_runs()
except Exception as exc:  # noqa: BLE001
    st.error(f"Failed to load runs from API: {exc}")
    st.stop()

if not runs:
    st.info("No runs recorded yet. Start one on the New Run page.")
    st.stop()

df = pd.DataFrame(runs)
st.dataframe(df, use_container_width=True, hide_index=True)

selected_label = st.selectbox(
    "Inspect Run",
    options=[f"{r['run_key']} ({r['status']})" for r in runs],
)
selected_idx = [f"{r['run_key']} ({r['status']})" for r in runs].index(selected_label)
selected = runs[selected_idx]
run_id = selected["run_id"]

detail = client.get_run(run_id)
c1, c2, c3, c4 = st.columns(4)
c1.metric("Status", detail["status"])
c2.metric("Runner", detail["runner_type"])
c3.metric("Preset", detail["workload_preset"])
c4.metric("SLA Passed", str(detail["sla_passed"]))

if detail.get("github_workflow_url"):
    st.markdown(f"**Workflow / Execution Link:** [{detail['github_workflow_url']}]({detail['github_workflow_url']})")

try:
    jmx_bytes = client.download_jmx(run_id)
    st.download_button(
        "Download JMX",
        data=jmx_bytes,
        file_name=f"{detail['run_key']}.jmx",
        mime="application/xml",
    )
except Exception:  # noqa: BLE001
    pass

report = client.get_run_report(run_id)
if report.get("metrics"):
    st.subheader("Transaction Metrics")
    st.dataframe(pd.DataFrame(report["metrics"]), use_container_width=True, hide_index=True)

if report.get("comparisons"):
    st.subheader("Baseline Comparison")
    st.dataframe(pd.DataFrame(report["comparisons"]), use_container_width=True, hide_index=True)

if report.get("html_report"):
    st.subheader("HTML Report Preview")
    components.html(report["html_report"], height=650, scrolling=True)
