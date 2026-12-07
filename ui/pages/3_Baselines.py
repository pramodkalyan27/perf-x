"""Baselines page: view pinned baselines and pin completed runs."""

import pandas as pd
import streamlit as st

try:
    from ui.api_client import PTLCClient
except ModuleNotFoundError:
    from api_client import PTLCClient

st.set_page_config(page_title="Baselines — PTLC Pipeline", layout="wide")
st.title("Baselines Management")

client = PTLCClient()
try:
    data = client.list_baselines()
except Exception as exc:  # noqa: BLE001
    st.error(f"Failed to load baselines: {exc}")
    st.stop()

st.subheader("Active Pinned Baseline")
pinned = data.get("pinned", [])
if not pinned:
    st.info("No baseline pinned yet. Completed runs will fall back to 'last successful run'.")
else:
    st.dataframe(pd.DataFrame(pinned), use_container_width=True, hide_index=True)

st.subheader("Completed Runs Available to Pin")
completed = data.get("completed_runs", [])
if not completed:
    st.info("No completed runs available yet.")
else:
    st.dataframe(pd.DataFrame(completed), use_container_width=True, hide_index=True)
    options = {f"{r['run_key']} (SLA={r['sla_passed']})": r["run_id"] for r in completed}
    chosen_key = st.selectbox("Select Run to Pin as Baseline", options=list(options.keys()))
    label = st.text_input("Baseline Label (optional)", placeholder="e.g. Release 1.2 Baseline")
    if st.button("Set Selected Run as New Baseline", type="primary"):
        res = client.pin_baseline(options[chosen_key], label=label or None)
        st.success(f"Pinned `{res['run_key']}` as '{res['baseline_label']}'.")
        st.rerun()
