const STEPS = ["Correlate", "Build JMX", "Commit", "Trigger", "Run", "Analyse", "Email"];

let presetsCache = {};
let demoHar1Blob = null;
let demoHar2Blob = null;
let activeRunId = null;

async function apiJson(url, options = {}) {
  const resp = await fetch(url, options);
  const text = await resp.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { detail: text };
  }
  if (!resp.ok) {
    const msg = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    throw new Error(msg || `HTTP ${resp.status}`);
  }
  return data;
}

// Navigation tabs
document.querySelectorAll("#navTabs .tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#navTabs .tab-btn").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById(`tab-${btn.dataset.tab}`).classList.add("active");
    if (btn.dataset.tab === "history") loadHistory();
    if (btn.dataset.tab === "baselines") loadBaselines();
    if (btn.dataset.tab === "settings") loadSettings();
  });
});

// Sub-tabs for reports
document.querySelectorAll(".sub-tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".sub-tab-btn").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    const isCorr = btn.dataset.sub === "corr";
    document.getElementById("corrReportPre").classList.toggle("hidden", !isCorr);
    document.getElementById("stdReportPre").classList.toggle("hidden", isCorr);
  });
});

async function checkHealth() {
  const pill = document.getElementById("healthPill");
  try {
    const h = await apiJson("/health");
    pill.textContent = `API: ${h.status} | DB: ${h.database} | AI: ${h.ai_provider}`;
    pill.className = "health-pill ok";
  } catch (err) {
    pill.textContent = `API offline: ${err.message}`;
    pill.className = "health-pill bad";
  }
}

function syncWorkloadYaml() {
  const preset = document.getElementById("presetSelect").value;
  const mode = document.getElementById("wlMode").value;
  const stopVal = Number(document.getElementById("wlStopVal").value || 60);
  const users = Number(document.getElementById("wlUsers").value || 5);
  const ramp = Number(document.getElementById("wlRampup").value || 5);
  const think = Number(document.getElementById("wlThinkMs").value || 500);
  const yamlText = [
    `preset: ${preset}`,
    `users: ${users}`,
    `ramp_up_sec: ${ramp}`,
    `${mode}: ${stopVal}`,
    `think_time_ms: ${think}`,
    `pacing_ms: 0`,
    `target_tps: 0.0`,
  ].join("\n");
  document.getElementById("workloadYaml").value = yamlText;
}

async function loadPresets() {
  try {
    presetsCache = await apiJson("/api/v1/workloads/presets");
    applyPreset("smoke");
  } catch (err) {
    console.warn("Could not load presets:", err);
  }
}

function applyPreset(name) {
  const item = presetsCache[name];
  if (!item) {
    syncWorkloadYaml();
    return;
  }
  const c = item.config;
  document.getElementById("wlUsers").value = c.users ?? 5;
  document.getElementById("wlRampup").value = c.ramp_up_sec ?? 10;
  if (c.duration_sec) {
    document.getElementById("wlMode").value = "duration_sec";
    document.getElementById("wlStopVal").value = c.duration_sec;
  } else {
    document.getElementById("wlMode").value = "iterations";
    document.getElementById("wlStopVal").value = c.iterations ?? 1;
  }
  document.getElementById("wlThinkMs").value = c.think_time_ms ?? 500;
  document.getElementById("workloadYaml").value = item.yaml;
}

document.getElementById("presetSelect").addEventListener("change", (e) => applyPreset(e.target.value));
["wlUsers", "wlRampup", "wlMode", "wlStopVal", "wlThinkMs"].forEach((id) => {
  document.getElementById(id).addEventListener("change", syncWorkloadYaml);
});

document.getElementById("validateWorkloadBtn").addEventListener("click", async () => {
  const msg = document.getElementById("workloadValidationMsg");
  try {
    const resp = await fetch("/api/v1/workloads/validate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ yaml_text: document.getElementById("workloadYaml").value }),
    });
    const data = await resp.json();
    if (resp.ok && data.valid) {
      msg.className = "alert alert-ok";
      msg.textContent = "workload.yaml is valid.";
    } else {
      const errs = data.detail?.errors || ["Invalid workload.yaml"];
      msg.className = "alert alert-bad";
      msg.textContent = errs.join("; ");
    }
  } catch (err) {
    msg.className = "alert alert-bad";
    msg.textContent = err.message;
  }
});

async function loadDemoFlow(flow) {
  const status1 = document.getElementById("har1Status");
  const status2 = document.getElementById("har2Status");
  try {
    const data = await apiJson(`/api/v1/samples/${flow}`);
    demoHar1Blob = new File([data.har1], `${flow}_har1.json`, { type: "application/json" });
    demoHar2Blob = new File([data.har2], `${flow}_har2.json`, { type: "application/json" });
    status1.textContent = `Loaded synthetic sample: ${flow}_har1.json`;
    status2.textContent = `Loaded synthetic sample: ${flow}_har2.json`;
  } catch (err) {
    alert(`Failed to load sample HARs: ${err.message}`);
  }
}

document.getElementById("loadDemoShopBtn").addEventListener("click", () => loadDemoFlow("demo_shop"));
document.getElementById("loadPortalBtn").addEventListener("click", () => loadDemoFlow("portal"));
document.getElementById("har1Input").addEventListener("change", (e) => {
  demoHar1Blob = null;
  document.getElementById("har1Status").textContent = e.target.files[0]?.name || "No file selected";
});
document.getElementById("har2Input").addEventListener("change", (e) => {
  demoHar2Blob = null;
  document.getElementById("har2Status").textContent = e.target.files[0]?.name || "No file selected";
});

function renderTracker(status, emailSent) {
  let doneCount = 0;
  if (status === "jmx_ready") doneCount = 2;
  else if (status === "committed") doneCount = 3;
  else if (status === "triggered") doneCount = 4;
  else if (status === "running") doneCount = 5;
  else if (status === "analyzing") doneCount = 6;
  else if (status === "completed") doneCount = emailSent ? 7 : 6;

  const el = document.getElementById("pipelineTracker");
  el.innerHTML = STEPS.map((label, idx) => {
    let cls = "step";
    let icon = "○";
    if (status === "failed" && idx === doneCount) {
      cls += " fail";
      icon = "✖";
    } else if (idx < doneCount) {
      cls += " done";
      icon = "✓";
    } else if (idx === doneCount && status !== "cancelled") {
      cls += " active";
      icon = "▶";
    }
    return `<div class="${cls}">${icon} ${label}</div>`;
  }).join("");
}

document.getElementById("prepareRunBtn").addEventListener("click", async () => {
  const f1 = document.getElementById("har1Input").files[0] || demoHar1Blob;
  const f2 = document.getElementById("har2Input").files[0] || demoHar2Blob;
  const msg = document.getElementById("prepareStatusMsg");
  if (!f1 || !f2) {
    msg.textContent = "Please select HAR 1 and HAR 2 (or click Load Demo Shop HARs).";
    return;
  }

  msg.textContent = "Correlating HARs and building JMX...";
  const form = new FormData();
  form.append("har1", f1);
  form.append("har2", f2);
  form.append("workload_preset", document.getElementById("presetSelect").value);
  form.append("workload_yaml", document.getElementById("workloadYaml").value);
  form.append("overrides_yaml", document.getElementById("overridesYaml").value);
  form.append("grouping_yaml", document.getElementById("groupingYaml").value);
  form.append("runner_type", document.getElementById("runnerSelect").value);
  form.append("baseline_mode", document.getElementById("baselineModeSelect").value);
  form.append("email_recipients", document.getElementById("emailRecipients").value);

  try {
    const res = await apiJson("/api/v1/runs/prepare", { method: "POST", body: form });
    activeRunId = res.run_id;
    msg.textContent = `Prepared ${res.run_key}`;

    document.getElementById("reviewCard").classList.remove("hidden");
    document.getElementById("reviewTitle").textContent = `Run ${res.run_key} — Progress & Review`;
    document.getElementById("downloadJmxLink").href = `/api/v1/runs/${activeRunId}/jmx`;
    document.getElementById("corrReportPre").textContent = res.correlation_markdown;
    document.getElementById("stdReportPre").textContent = res.standardisation_markdown;

    const uncorr = res.correlation_report?.uncorrelated_values || [];
    const uncorrEl = document.getElementById("uncorrelatedAlert");
    if (uncorr.length > 0) {
      uncorrEl.classList.remove("hidden");
      uncorrEl.textContent = `${uncorr.length} dynamic value(s) flagged as "uncorrelated, needs review". Check the Correlation Report.`;
    } else {
      uncorrEl.classList.add("hidden");
    }
    document.getElementById("triggerResultAlert").classList.add("hidden");
    renderTracker(res.status, false);
  } catch (err) {
    msg.textContent = `Error: ${err.message}`;
  }
});

async function refreshActiveRun() {
  if (!activeRunId) return;
  const detail = await apiJson(`/api/v1/runs/${activeRunId}`);
  renderTracker(detail.status, detail.email_sent);
  const alertEl = document.getElementById("triggerResultAlert");
  if (detail.github_workflow_url) {
    alertEl.className = "alert alert-ok";
    alertEl.innerHTML = `Status: <strong>${detail.status}</strong> | Execution URL: <a href="${detail.github_workflow_url}" target="_blank" rel="noopener">${detail.github_workflow_url}</a>`;
  }
}

document.getElementById("confirmTriggerBtn").addEventListener("click", async () => {
  if (!activeRunId) return;
  const alertEl = document.getElementById("triggerResultAlert");
  try {
    const res = await apiJson(`/api/v1/runs/${activeRunId}/trigger`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ runner_type: document.getElementById("runnerSelect").value }),
    });
    alertEl.className = "alert alert-ok";
    alertEl.textContent = res.message || `Triggered (${res.status})`;
    await refreshActiveRun();
  } catch (err) {
    alertEl.className = "alert alert-bad";
    alertEl.textContent = `Trigger error: ${err.message}`;
  }
});

document.getElementById("cancelRunBtn").addEventListener("click", async () => {
  if (!activeRunId) return;
  const res = await apiJson(`/api/v1/runs/${activeRunId}/cancel`, { method: "POST" });
  renderTracker(res.status, false);
  const alertEl = document.getElementById("triggerResultAlert");
  alertEl.className = "alert alert-warn";
  alertEl.textContent = "Run cancelled.";
});

document.getElementById("refreshRunBtn").addEventListener("click", refreshActiveRun);

document.getElementById("manualAnalyzeBtn").addEventListener("click", async () => {
  if (!activeRunId) return;
  const file = document.getElementById("manualResultsInput").files[0];
  if (!file) {
    alert("Choose a statistics.json or results.jtl file first.");
    return;
  }
  const raw = await file.text();
  const payload = file.name.endsWith(".json")
    ? { statistics_json: JSON.parse(raw), send_email: true }
    : { jtl_text: raw, send_email: true };
  const alertEl = document.getElementById("triggerResultAlert");
  try {
    const res = await apiJson(`/api/v1/runs/${activeRunId}/analyze`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    alertEl.className = "alert alert-ok";
    alertEl.textContent = `Analysis completed! SLA Passed: ${res.sla_passed} | Comparison: ${res.overall_comparison_status}`;
    await refreshActiveRun();
  } catch (err) {
    alertEl.className = "alert alert-bad";
    alertEl.textContent = `Analysis failed: ${err.message}`;
  }
});

// TAB 2: RUNS HISTORY
async function loadHistory() {
  const tbody = document.querySelector("#runsTable tbody");
  tbody.innerHTML = '<tr><td colspan="8" class="muted">Loading...</td></tr>';
  try {
    const runs = await apiJson("/api/v1/runs");
    if (!runs.length) {
      tbody.innerHTML = '<tr><td colspan="8" class="muted">No runs recorded yet.</td></tr>';
      return;
    }
    tbody.innerHTML = runs
      .map(
        (r) => `
      <tr>
        <td><strong>${r.run_key}</strong></td>
        <td><span class="badge b-info">${r.status}</span></td>
        <td>${r.runner_type}</td>
        <td>${r.workload_preset}</td>
        <td>${r.sla_passed === null ? "-" : r.sla_passed ? '<span class="badge b-ok">PASS</span>' : '<span class="badge b-bad">FAIL</span>'}</td>
        <td>${r.is_baseline ? '<span class="badge b-warn">Pinned</span>' : "-"}</td>
        <td class="muted">${(r.created_at || "").slice(0, 19).replace("T", " ")}</td>
        <td><button class="btn btn-secondary btn-sm" onclick="inspectRun('${r.run_id}')">Inspect</button></td>
      </tr>`
      )
      .join("");
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="8" class="muted">Error: ${err.message}</td></tr>`;
  }
}

window.inspectRun = async function (runId) {
  const card = document.getElementById("runDetailCard");
  card.classList.remove("hidden");
  const [detail, report] = await Promise.all([
    apiJson(`/api/v1/runs/${runId}`),
    apiJson(`/api/v1/runs/${runId}/report`),
  ]);

  document.getElementById("detailTitle").textContent = `Run ${detail.run_key}`;
  document.getElementById("detailJmxLink").href = `/api/v1/runs/${runId}/jmx`;
  const wfLink = document.getElementById("detailWfLink");
  if (detail.github_workflow_url) {
    wfLink.href = detail.github_workflow_url;
    wfLink.classList.remove("hidden");
  } else {
    wfLink.classList.add("hidden");
  }

  document.getElementById("detailMeta").innerHTML = `
    <span>Status: <strong>${detail.status}</strong></span>
    <span>Runner: <strong>${detail.runner_type}</strong></span>
    <span>Preset: <strong>${detail.workload_preset}</strong></span>
    <span>SLA Passed: <strong>${detail.sla_passed ?? "-"}</strong></span>
  `;

  const mWrap = document.getElementById("detailMetricsWrap");
  if (report.metrics?.length) {
    mWrap.innerHTML = `<h3>Transaction Metrics</h3><div class="table-wrap"><table>
      <thead><tr><th>Transaction</th><th>Samples</th><th>Avg (ms)</th><th>p90 (ms)</th><th>p95 (ms)</th><th>p99 (ms)</th><th>TPS</th><th>Err %</th></tr></thead>
      <tbody>${report.metrics
        .map(
          (m) => `<tr>
          <td>${m.transaction_name}</td><td>${m.samples}</td><td>${m.avg_ms}</td>
          <td>${m.p90_ms}</td><td>${m.p95_ms}</td><td>${m.p99_ms}</td>
          <td>${m.tps}</td><td>${m.error_pct}%</td></tr>`
        )
        .join("")}</tbody></table></div>`;
  } else {
    mWrap.innerHTML = '<p class="muted">No execution metrics recorded yet.</p>';
  }

  const cWrap = document.getElementById("detailComparisonsWrap");
  if (report.comparisons?.length) {
    cWrap.innerHTML = `<h3>Baseline Comparison</h3><div class="table-wrap"><table>
      <thead><tr><th>Transaction</th><th>p95 Δ%</th><th>Avg Δ%</th><th>Status</th><th>SLA</th></tr></thead>
      <tbody>${report.comparisons
        .map((c) => {
          const stCls =
            c.status === "Improved" ? "b-ok" : c.status === "Regressed" ? "b-bad" : "b-info";
          return `<tr>
            <td>${c.transaction_name}</td>
            <td>${c.p95_change_pct ?? "-"}%</td>
            <td>${c.avg_change_pct ?? "-"}%</td>
            <td><span class="badge ${stCls}">${c.status}</span></td>
            <td>${c.sla_passed ? '<span class="badge b-ok">PASS</span>' : `<span class="badge b-bad">FAIL</span> ${c.sla_breach_reason || ""}`}</td>
          </tr>`;
        })
        .join("")}</tbody></table></div>`;
  } else {
    cWrap.innerHTML = "";
  }

  const htmlWrap = document.getElementById("detailHtmlWrap");
  if (report.html_report) {
    htmlWrap.classList.remove("hidden");
    document.getElementById("reportIframe").srcdoc = report.html_report;
  } else {
    htmlWrap.classList.add("hidden");
  }
};

document.getElementById("refreshHistoryBtn").addEventListener("click", loadHistory);

// TAB 3: BASELINES
async function loadBaselines() {
  const pinnedWrap = document.getElementById("pinnedBaselinesWrap");
  const compWrap = document.getElementById("completedRunsWrap");
  try {
    const data = await apiJson("/api/v1/baselines");
    pinnedWrap.innerHTML = data.pinned?.length
      ? `<table><thead><tr><th>Run Key</th><th>Label</th><th>Preset</th><th>SLA</th></tr></thead><tbody>${data.pinned
          .map(
            (b) =>
              `<tr><td><strong>${b.run_key}</strong></td><td>${b.baseline_label || "-"}</td><td>${b.workload_preset}</td><td>${b.sla_passed}</td></tr>`
          )
          .join("")}</tbody></table>`
      : '<p class="muted">No baseline pinned yet. Runs fall back to last successful run.</p>';

    compWrap.innerHTML = data.completed_runs?.length
      ? `<table><thead><tr><th>Run Key</th><th>Preset</th><th>SLA</th><th>Action</th></tr></thead><tbody>${data.completed_runs
          .map(
            (r) =>
              `<tr><td>${r.run_key}</td><td>${r.workload_preset}</td><td>${r.sla_passed}</td>
               <td><button class="btn btn-primary btn-sm" onclick="pinBaseline('${r.run_id}')">Set as Baseline</button></td></tr>`
          )
          .join("")}</tbody></table>`
      : '<p class="muted">No completed runs available yet.</p>';
  } catch (err) {
    pinnedWrap.innerHTML = `<p class="muted">Error: ${err.message}</p>`;
  }
}

window.pinBaseline = async function (runId) {
  const label = document.getElementById("baselineLabelInput").value.trim() || null;
  await apiJson(`/api/v1/runs/${runId}/baseline`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ label }),
  });
  await loadBaselines();
};

document.getElementById("refreshBaselinesBtn").addEventListener("click", loadBaselines);

// TAB 4: SETTINGS
async function loadSettings() {
  const grid = document.getElementById("settingsGrid");
  try {
    const s = await apiJson("/api/v1/settings");
    grid.innerHTML = `
      <div class="settings-box">
        <h3>GitHub &amp; Runners</h3>
        <ul>
          <li><strong>Repo:</strong> ${s.github.repo} (${s.github.branch})</li>
          <li><strong>${s.github.token_env_var}:</strong> ${s.github.token_configured ? "Configured" : "Not Set"}</li>
          <li><strong>JMeter GHA Ready:</strong> ${s.runners.jmeter_gha_configured}</li>
          <li><strong>BlazeMeter (${s.runners.blazemeter_key_env_var}):</strong> ${s.runners.blazemeter_configured ? "Configured" : "Not Set"}</li>
        </ul>
      </div>
      <div class="settings-box">
        <h3>SMTP, Storage &amp; AI</h3>
        <ul>
          <li><strong>DB Backend:</strong> ${s.database_backend} | <strong>Storage:</strong> ${s.storage_backend}</li>
          <li><strong>SMTP:</strong> ${s.smtp.host}:${s.smtp.port} (Password Set: ${s.smtp.password_configured})</li>
          <li><strong>AI Provider:</strong> ${s.ai.provider} (Fallback=${s.ai.correlation_fallback}, Summary=${s.ai.report_summary})</li>
          <li><strong>Regression Threshold:</strong> ${s.regression_p95_threshold_pct}%</li>
        </ul>
      </div>
    `;
  } catch (err) {
    grid.innerHTML = `<p class="muted">Error loading settings: ${err.message}</p>`;
  }
}

document.getElementById("refreshSettingsBtn").addEventListener("click", loadSettings);

// Initial boot
checkHealth();
loadPresets();
