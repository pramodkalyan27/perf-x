"""New Run page: upload HARs, configure workload, review JMX/reports, and trigger execution."""

import json

import streamlit as st
import yaml

try:
    from ui.api_client import PTLCClient
except ModuleNotFoundError:
    from api_client import PTLCClient

st.set_page_config(page_title="New Run — PTLC Pipeline", layout="wide")
st.title("New Performance Test Run")

client = PTLCClient()

PIPELINE_STEPS = ["Correlate", "Build JMX", "Commit", "Trigger", "Run", "Analyse", "Email"]


def _render_tracker(status: str, email_sent: bool) -> None:
    completed_count = 0
    if status == "jmx_ready":
        completed_count = 2
    elif status in {"committed"}:
        completed_count = 3
    elif status == "triggered":
        completed_count = 4
    elif status == "running":
        completed_count = 5
    elif status == "analyzing":
        completed_count = 6
    elif status == "completed":
        completed_count = 7 if email_sent else 6

    cols = st.columns(len(PIPELINE_STEPS))
    for idx, (col, label) in enumerate(zip(cols, PIPELINE_STEPS, strict=True)):
        if status == "failed" and idx == completed_count:
            col.error(f"✖ {label}")
        elif status == "cancelled":
            col.warning(f"⊘ {label}")
        elif idx < completed_count:
            col.success(f"✓ {label}")
        elif idx == completed_count:
            col.info(f"▶ {label}")
        else:
            col.caption(f"○ {label}")


try:
    presets = client.get_presets()
    baselines_data = client.list_baselines()
except Exception as exc:  # noqa: BLE001
    st.error(f"API unreachable at `{client.base_url}`: {exc}")
    st.stop()

with st.expander("1. Upload HAR Sessions & Optional Mappings", expanded=True):
    c1, c2 = st.columns(2)
    har1_file = c1.file_uploader("HAR File 1 (Session A)", type=["har", "json"])
    har2_file = c2.file_uploader("HAR File 2 (Session B)", type=["har", "json"])

    m1, m2 = st.columns(2)
    grouping_yaml = m1.text_area(
        "Transaction Grouping Mapping (optional YAML)",
        height=120,
        placeholder="transactions:\n  - transaction_name: Login\n    url_pattern: '/login|/oauth/token'",
    )
    overrides_yaml = m2.text_area(
        "Correlation Overrides (optional YAML)",
        height=120,
        placeholder="ignore_fields:\n  - clientTraceId\nextra_rules: []",
    )

with st.expander("2. Workload Model", expanded=True):
    preset_choice = st.selectbox("Workload Preset", options=["smoke", "load", "stress", "soak", "custom"])
    base_cfg = presets.get(preset_choice, presets["smoke"])["config"] if preset_choice != "custom" else {
        "preset": "custom",
        "users": 10,
        "ramp_up_sec": 10,
        "duration_sec": 60,
        "think_time_ms": 1000,
        "pacing_ms": 0,
        "target_tps": 0.0,
    }

    w1, w2, w3, w4, w5 = st.columns(5)
    users = w1.number_input("Users", min_value=1, max_value=50000, value=int(base_cfg.get("users", 5)))
    ramp_up = w2.number_input("Ramp-up (s)", min_value=0, max_value=86400, value=int(base_cfg.get("ramp_up_sec", 10)))
    mode = w3.selectbox("Stop Condition", options=["duration_sec", "iterations"])
    stop_val = w4.number_input(
        "Duration (s) / Iterations",
        min_value=1,
        max_value=604800,
        value=int(base_cfg.get("duration_sec") or base_cfg.get("iterations") or 60),
    )
    think_ms = w5.number_input("Think Time (ms)", min_value=0, max_value=300000, value=int(base_cfg.get("think_time_ms", 1000)))

    edited_workload = {
        "preset": preset_choice,
        "users": int(users),
        "ramp_up_sec": int(ramp_up),
        "duration_sec": int(stop_val) if mode == "duration_sec" else None,
        "iterations": int(stop_val) if mode == "iterations" else None,
        "think_time_ms": int(think_ms),
        "pacing_ms": int(base_cfg.get("pacing_ms", 0)),
        "target_tps": float(base_cfg.get("target_tps", 0.0)),
    }
    edited_workload = {k: v for k, v in edited_workload.items() if v is not None}
    workload_yaml = st.text_area(
        "workload.yaml (editable)",
        value=yaml.safe_dump(edited_workload, sort_keys=False),
        height=160,
    )
    if st.button("Validate workload.yaml"):
        val_res = client.validate_workload(workload_yaml)
        if val_res.get("valid"):
            st.success("workload.yaml is valid.")
        else:
            st.error("Validation errors: " + "; ".join(val_res.get("errors", [])))

with st.expander("3. Runner, Baseline & Notifications", expanded=True):
    r1, r2, r3 = st.columns(3)
    runner_type = r1.selectbox("Execution Runner", options=["jmeter_gha", "blazemeter"])
    baseline_mode = r2.selectbox("Baseline Mode", options=["last_successful", "pinned"])
    pinned_list = baselines_data.get("pinned", [])
    baseline_run_id = None
    if baseline_mode == "pinned" and pinned_list:
        opts = {f"{b['run_key']} ({b.get('baseline_label') or ''})": b["run_id"] for b in pinned_list}
        chosen = r2.selectbox("Pinned Baseline", options=list(opts.keys()))
        baseline_run_id = opts[chosen]
    email_recipients = r3.text_input("Email Recipients (comma-separated)", placeholder="perf@example.org")

if st.button("Prepare & Review", type="primary", disabled=not (har1_file and har2_file)):
    with st.spinner("Correlating HARs and building standardised JMX..."):
        prep = client.prepare_run(
            har1_bytes=har1_file.getvalue(),
            har1_name=har1_file.name,
            har2_bytes=har2_file.getvalue(),
            har2_name=har2_file.name,
            workload_preset=preset_choice,
            workload_yaml=workload_yaml,
            overrides_yaml=overrides_yaml,
            grouping_yaml=grouping_yaml,
            runner_type=runner_type,
            baseline_mode=baseline_mode,
            baseline_run_id=baseline_run_id,
            email_recipients=email_recipients,
        )
        st.session_state["active_prepared_run"] = prep

# Review & Trigger Stage
prep_run = st.session_state.get("active_prepared_run")
if prep_run:
    run_id = prep_run["run_id"]
    run_detail = client.get_run(run_id)
    st.divider()
    st.subheader(f"Run `{prep_run['run_key']}` — Progress & Review")
    _render_tracker(run_detail["status"], run_detail.get("email_sent", False))

    uncorr = prep_run["correlation_report"].get("uncorrelated_values", [])
    if uncorr:
        st.warning(
            f"{len(uncorr)} value(s) marked 'uncorrelated, needs review'. "
            "Inspect the Correlation Report below before triggering."
        )

    tab_corr, tab_std = st.tabs(["Correlation Report", "Standardisation Report"])
    with tab_corr:
        st.markdown(prep_run["correlation_markdown"])
    with tab_std:
        st.markdown(prep_run["standardisation_markdown"])

    jmx_bytes = client.download_jmx(run_id)
    b1, b2, b3, b4 = st.columns(4)
    b1.download_button(
        "Download JMX",
        data=jmx_bytes,
        file_name=f"{prep_run['run_key']}.jmx",
        mime="application/xml",
    )

    if run_detail["status"] == "jmx_ready":
        if b2.button("Confirm & Trigger", type="primary"):
            try:
                trig = client.trigger_run(run_id, runner_type=runner_type)
                st.success(trig["message"])
                st.rerun()
            except Exception as exc:  # noqa: BLE001
                st.error(f"Trigger failed: {exc}")
        if b3.button("Cancel Run"):
            client.cancel_run(run_id)
            st.warning("Run cancelled.")
            st.rerun()

    if b4.button("Refresh Status"):
        st.rerun()

    if run_detail.get("github_workflow_url"):
        st.info(f"Execution URL: {run_detail['github_workflow_url']}")

    with st.expander("Upload JMeter Results Manually (Optional / Local Run)"):
        res_file = st.file_uploader("Upload statistics.json or results.jtl", type=["json", "jtl", "csv"])
        if res_file and st.button("Analyse Uploaded Results"):
            raw_text = res_file.getvalue().decode("utf-8")
            if res_file.name.endswith(".json"):
                analysis = client.analyze_run(run_id, statistics_json=json.loads(raw_text))
            else:
                analysis = client.analyze_run(run_id, jtl_text=raw_text)
            st.success(f"Analysis completed! SLA passed: {analysis['sla_passed']}")
            st.rerun()
