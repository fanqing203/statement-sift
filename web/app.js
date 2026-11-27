/* Statement Sift frontend. Vanilla JS, no dependencies.
   Keys stay in tab memory unless the user opts into localStorage.
   The AI flag walkthrough runs as a server-side job that survives refresh. */
"use strict";

const $ = (id) => document.getElementById(id);

const state = {
  datasetId: null, name: null, report: null, table: null,
  fieldLabels: {}, ratios: null, dupont: null, trends: null,
  flags: null, crosscheck: null, evidence: null, record: null,
  flagExplanations: {},
  sourceEncoding: null, // how the last uploaded file was decoded (utf-8 | gbk)
  usage: { calls: 0, prompt: 0, completion: 0 },
  jobTimer: null,
  pendingJobId: null, // job id from POST /api/ai/flags, claimed even if it is
                      // already "done" on the first GET /api/jobs (mock mode)
};

/* ------------------------------------------------------------------ utils */
function toast(message, hint, isError) {
  const box = document.createElement("div");
  box.className = "toast" + (isError ? " error" : "");
  box.textContent = message;
  if (hint) {
    const small = document.createElement("span");
    small.className = "toast-hint";
    small.textContent = hint;
    box.appendChild(small);
  }
  $("toasts").appendChild(box);
  setTimeout(() => box.remove(), 6500);
}

function banner(message, kind) {
  const el = $("banner");
  if (!message) { el.hidden = true; return; }
  el.hidden = false;
  el.className = "banner" + (kind === "info" ? " info" : "");
  el.textContent = message;
}

async function api(path, body) {
  let response;
  try {
    response = await fetch(path, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
  } catch (err) {
    throw { code: "network", message: "Cannot reach the local server.",
            hint: "Is `python server.py` still running?" };
  }
  let data = null;
  try { data = await response.json(); } catch (err) { data = {}; }
  if (!response.ok || (data && data.error)) {
    throw (data && data.error) || { code: "http_" + response.status,
      message: "Request failed (" + response.status + ").", hint: "" };
  }
  return data;
}

function esc(text) {
  // Quote-escaping matters: esc() also feeds double-quoted attributes such as
  // title="..." and data-raw="..." (CSV headers are user input).
  return String(text == null ? "" : text)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function fmtNum(value, percent) {
  if (value === null || value === undefined) return "—";
  if (percent) return (value * 100).toFixed(1) + "%";
  if (Math.abs(value) >= 1e6) return Math.round(value).toLocaleString();
  return value.toFixed(2);
}

function decodeBuffer(buf) {
  // Mainland-Windows exports are often GBK/GB18030. Decode as UTF-8 first;
  // only when it produces replacement characters try GBK, and only trust the
  // GBK result if it is clean. Unsupported 'gbk' (old browsers) falls back.
  let text = new TextDecoder('utf-8', { fatal: false }).decode(buf);
  if (!text.includes('�')) return { text, encoding: 'utf-8' };
  try {
    const gbk = new TextDecoder('gbk').decode(buf);
    if (!gbk.includes('�')) return { text: gbk, encoding: 'gbk' };
  } catch (e) { /* browser without gbk support: keep the utf-8 read */ }
  return { text, encoding: 'utf-8' };
}

function download(filename, text, mime) {
  const blob = new Blob([text], { type: mime || "text/plain;charset=utf-8" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 4000);
}

/* -------------------------------------------------------------- provider */
const MODEL_HINTS = {
  mock: "offline template", openai: "default gpt-4o-mini",
  anthropic: "default claude-haiku-4-5", gemini: "default gemini-2.0-flash",
  deepseek: "default deepseek-chat", kimi: "default moonshot-v1-8k",
  glm: "default glm-4-flash", custom: "model name required",
};
let sessionKey = "";

function providerConfig() {
  return {
    provider: $("ai-provider").value,
    api_key: $("ai-key").value.trim(),
    model: $("ai-model").value.trim(),
    base_url: $("ai-baseurl").value.trim(),
  };
}

function saveProviderPrefs() {
  const prefs = {
    provider: $("ai-provider").value, model: $("ai-model").value.trim(),
    base_url: $("ai-baseurl").value.trim(), remember: $("ai-remember").checked,
  };
  localStorage.setItem("ss-provider-prefs", JSON.stringify(prefs));
  if ($("ai-remember").checked) {
    localStorage.setItem("ss-provider-key", $("ai-key").value);
  } else {
    localStorage.removeItem("ss-provider-key");
    sessionKey = $("ai-key").value;
  }
}

function restoreProviderPrefs() {
  try {
    const prefs = JSON.parse(localStorage.getItem("ss-provider-prefs") || "{}");
    if (prefs.provider) $("ai-provider").value = prefs.provider;
    if (prefs.model) $("ai-model").value = prefs.model;
    if (prefs.base_url) $("ai-baseurl").value = prefs.base_url;
    $("ai-remember").checked = !!prefs.remember;
    const savedKey = localStorage.getItem("ss-provider-key");
    if (prefs.remember && savedKey) $("ai-key").value = savedKey;
    else if (sessionKey) $("ai-key").value = sessionKey;
  } catch (err) { /* corrupted prefs: ignore */ }
  onProviderChange();
}

function onProviderChange() {
  const provider = $("ai-provider").value;
  $("ai-baseurl-field").hidden = provider !== "custom";
  $("ai-model-hint").textContent = "(" + (MODEL_HINTS[provider] || "") + ")";
  $("ai-key").disabled = provider === "mock";
  updateAiButtons();
}

function updateAiButtons() {
  const ready = !!state.datasetId;
  const provider = $("ai-provider").value;
  const keyed = provider === "mock" || $("ai-key").value.trim().length > 0;
  $("btn-interpret").disabled = !(ready && keyed);
  $("btn-flag-job").disabled = !(ready && keyed);
}

function addUsage(usage) {
  if (!usage) return;
  state.usage.calls += usage.calls || 1;
  state.usage.prompt += usage.prompt_tokens || 0;
  state.usage.completion += usage.completion_tokens || 0;
  $("usage-line").textContent = state.usage.calls + " calls · " +
    state.usage.prompt.toLocaleString() + " prompt + " +
    state.usage.completion.toLocaleString() + " completion tokens";
}

/* ------------------------------------------------------------------- data */
async function loadFixtures() {
  try {
    const data = await fetch("/api/fixtures").then((r) => r.json());
    const list = $("fixture-list");
    list.innerHTML = "";
    (data.fixtures || []).forEach((fixture) => {
      const btn = document.createElement("button");
      btn.className = "fixture";
      btn.type = "button";
      btn.innerHTML = '<span class="fixture-name">' + esc(fixture.name) +
        '</span><span class="fixture-desc">' + esc(fixture.description) + "</span>";
      btn.addEventListener("click", () => ingest({ fixture: fixture.id }));
      list.appendChild(btn);
    });
  } catch (err) {
    $("fixture-list").innerHTML = '<div class="empty-note">Server unreachable.</div>';
  }
}

async function ingest(payload) {
  banner(null);
  state.sourceEncoding = payload.encoding || null;
  try {
    const data = await api("/api/ingest", payload);
    adoptDataset(data);
    toast("Cleaned " + data.name + " — " + data.table.periods.length +
      " period(s), " + Object.keys(data.clean_report.counts || {}).length +
      " action kind(s) logged.");
  } catch (err) {
    banner(err.message + (err.hint ? " — " + err.hint : ""));
  }
}

function adoptDataset(data) {
  state.datasetId = data.dataset_id;
  state.name = data.name;
  state.report = data.clean_report;
  state.table = data.table;
  state.fieldLabels = data.field_labels || {};
  state.flagExplanations = {};
  state.crosscheck = null;
  state.evidence = null;
  renderCrosschecks(); // clear the previous dataset's tie-out immediately
  renderEvidence();    // and its evidence panel
  (data.flag_explanations || []).forEach((row) => {
    if (row && row.id) state.flagExplanations[row.id] = row.text;
  });
  state.record = null;
  // Never let the previous dataset's AI output sit under the new title.
  $("interpret-preview").hidden = true;
  $("interpret-preview").textContent = data.ai_summary || "";
  if (data.ai_summary) $("interpret-preview").hidden = false;
  $("flags-preview").hidden = true;
  $("flags-preview").textContent = "";
  const chip = $("dataset-chip");
  chip.textContent = data.name.slice(0, 30) + " · " +
    data.table.periods.map((p) => p.label).join("/");
  chip.classList.remove("is-empty");
  renderQuality(data.clean_report, data.synthetic);
  renderMapping(data.clean_report);
  $("btn-record").disabled = false;
  $("btn-dl-md").disabled = true;
  $("btn-dl-html").disabled = true;
  $("record-frame").hidden = true;
  $("record-empty").hidden = false;
  updateAiButtons();
  syncDatasetUrl();
  refreshAnalysis(data.dataset_id);
}

function syncDatasetUrl() {
  const url = new URL(location.href);
  if (state.datasetId) url.searchParams.set("dataset", state.datasetId);
  else url.searchParams.delete("dataset");
  history.replaceState(null, "", url.toString());
}

let analysisGen = 0;
async function refreshAnalysis(datasetId) {
  if (!datasetId) return;
  const gen = ++analysisGen;
  // Second belt: an individual response that lands after the user switched
  // datasets is rejected even if Promise.all has not resolved yet.
  const request = (path) => api(path, { dataset_id: datasetId }).then((data) => {
    if (state.datasetId !== datasetId) {
      throw { code: "stale", message: "Dataset changed mid-request." };
    }
    return data;
  });
  // /api/crosscheck is read-only and therefore GET; the generic api() helper
  // only speaks POST. The tie-out is additive: if it fails, the rest of the
  // ledger still renders and the section says so instead of blanking the page.
  const crosscheckRequest = fetch("/api/crosscheck?dataset_id=" +
    encodeURIComponent(datasetId))
    .then(async (response) => {
      const data = await response.json().catch(() => ({}));
      if (!response.ok || (data && data.error)) {
        throw (data && data.error) || { message: "HTTP " + response.status };
      }
      if (state.datasetId !== datasetId) {
        throw { code: "stale", message: "Dataset changed mid-request." };
      }
      return data;
    })
    .catch((err) => {
      console.error("Cross-check request failed:", err);
      return null;
    });
  // /api/evidence is read-only too. It is additive: a failure leaves the rest
  // of the ledger intact and the panel says it could not load.
  const evidenceRequest = fetch("/api/evidence?dataset_id=" +
    encodeURIComponent(datasetId))
    .then(async (response) => {
      const data = await response.json().catch(() => ({}));
      if (!response.ok || (data && data.error)) {
        throw (data && data.error) || { message: "HTTP " + response.status };
      }
      if (state.datasetId !== datasetId) {
        throw { code: "stale", message: "Dataset changed mid-request." };
      }
      return data;
    })
    .catch((err) => {
      console.error("Evidence request failed:", err);
      return null;
    });
  let ratios, dupont, trends, flags, crosscheck, evidence;
  try {
    [ratios, dupont, trends, flags, crosscheck, evidence] = await Promise.all([
      request("/api/ratios"),
      request("/api/dupont"),
      request("/api/trends"),
      request("/api/flags"),
      crosscheckRequest,
      evidenceRequest,
    ]);
  } catch (err) {
    if (gen !== analysisGen) return; // superseded by a newer dataset — drop it
    console.error("Analysis refresh failed:", err);
    banner("Could not load the analysis: " + err.message +
      (err.hint ? " — " + err.hint : ""));
    return;
  }
  if (gen !== analysisGen || state.datasetId !== datasetId) return;
  state.ratios = ratios;
  state.dupont = dupont;
  state.trends = trends;
  state.flags = flags;
  state.crosscheck = crosscheck;
  state.evidence = evidence;
  renderRatios();
  renderDupont();
  renderTrends();
  renderFlags();
  renderCrosschecks();
  renderEvidence();
}

function renderQuality(report, synthetic) {
  const box = $("quality-report");
  box.hidden = false;
  let html = '<div class="quality-box"><h4>Cleaning report 清洗报告</h4>';
  html += '<p class="quality-line">' + report.periods_kept + " period(s) kept of " +
    report.rows_total + " data rows · " + esc(report.orientation) +
    (report.unit_hint ? " · unit banner <b>" + esc(report.unit_hint) +
      "</b> ×" + report.unit_multiplier : "") + "</p>";
  const counts = report.counts || {};
  if (Object.keys(counts).length) {
    html += '<p class="quality-line">' + Object.entries(counts)
      .map(([k, v]) => '<span class="action-chip">' + esc(k) + "×" + v + "</span>")
      .join("") + "</p>";
  }
  if (state.sourceEncoding === "gbk") {
    html += '<p class="quality-line">已按 GBK 解码（GB18030 兼容）— decoded as ' +
      "GBK because the UTF-8 read produced replacement characters.</p>";
  }
  (report.warnings || []).forEach((w) => {
    html += '<p class="quality-line quality-warn">⚠ ' + esc(w) + "</p>";
  });
  if ((report.unmapped || []).length) {
    html += '<p class="quality-line muted">Unmapped (ignored): ' +
      esc(report.unmapped.slice(0, 8).join(", ")) + "</p>";
  }
  if (synthetic) {
    html += '<p class="quality-line muted">演示用合成数据 — synthetic demo statement.</p>';
  }
  html += "</div>";
  box.innerHTML = html;
}

function renderMapping(report) {
  const panel = $("mapping-panel");
  panel.hidden = false;
  const grid = $("mapping-grid");
  grid.innerHTML = "";
  const options = ['<option value="">(ignore)</option>'].concat(
    Object.entries(state.fieldLabels).map(([key, labels]) =>
      '<option value="' + key + '">' + esc(labels.zh) + " / " +
      esc(labels.en) + "</option>"));
  const entries = Object.entries(report.mapped || {});
  (report.unmapped || []).forEach((raw) => entries.push([raw, ""]));
  entries.forEach(([raw, canon]) => {
    const row = document.createElement("div");
    row.className = "map-row";
    row.innerHTML = '<span class="map-raw" title="' + esc(raw) + '">' +
      esc(raw) + "</span><select data-raw=\"" + esc(raw) + '">' +
      options.join("") + "</select>";
    row.querySelector("select").value = canon;
    grid.appendChild(row);
  });
}

async function applyRemap() {
  const userMap = {};
  document.querySelectorAll("#mapping-grid select").forEach((select) => {
    // Send every row, including "": the backend treats an explicit empty
    // string as "force-unmap". Omitting the key would leave the previous
    // auto-mapping in place, so picking (ignore) would silently do nothing.
    userMap[select.dataset.raw] = select.value;
  });
  try {
    const data = await api("/api/remap", {
      dataset_id: state.datasetId, user_map: userMap,
    });
    adoptDataset(data);
    toast("Re-mapped and re-analyzed.");
  } catch (err) {
    toast(err.message, err.hint, true);
  }
}

/* ------------------------------------------------------------------ ratios */
function renderRatios() {
  const panel = $("ratios-panel");
  $("ratios-empty").hidden = true;
  panel.hidden = false;
  const periods = state.ratios.periods;
  let html = '<p class="legend">Provenance: plain = measured · ' +
    '<span class="cell-estimated">dotted amber</span> = estimated (an input ' +
    "was imputed or averaged) · — = unavailable. Hover a value for its note.</p>";
  const order = ["profitability", "liquidity", "leverage", "efficiency", "cash"];
  order.forEach((family) => {
    const rows = state.ratios.families[family];
    if (!rows || !rows.length) return;
    html += '<div class="family-block"><h3 class="family-title">' +
      family.charAt(0).toUpperCase() + family.slice(1) + "</h3>";
    html += '<div class="table-wrap"><table class="data-table"><tr><th>Ratio</th>';
    periods.forEach((p) => { html += "<th>" + esc(p) + "</th>"; });
    html += "<th>Formula</th></tr>";
    rows.forEach((row) => {
      html += "<tr><td>" + esc(row.label) + "</td>";
      periods.forEach((p) => {
        const cell = row.periods[p] || {};
        const cls = cell.status === "estimated" ? "num cell-estimated" :
          cell.status === "unavailable" ? "num cell-unavailable" : "num";
        html += '<td class="' + cls + '" title="' + esc(cell.note || "") + '">' +
          fmtNum(cell.value, row.percent) + "</td>";
      });
      html += '<td class="formula">' + esc(row.formula) + "</td></tr>";
    });
    html += "</table></div></div>";
  });
  panel.innerHTML = html;
}

/* ------------------------------------------------------------------ dupont */
function renderDupont() {
  const dp = state.dupont;
  if (!dp.available || !dp.periods.length) {
    $("dupont-panel").hidden = true;
    $("dupont-empty").hidden = false;
    return;
  }
  $("dupont-empty").hidden = true;
  $("dupont-panel").hidden = false;
  const latest = dp.periods[dp.periods.length - 1];
  const att = dp.attributions[dp.attributions.length - 1];
  let statsHtml =
    stat("ROE " + latest.period, (latest.three_roe * 100).toFixed(1) + "%",
      latest.three_roe >= 0 ? "pos" : "neg", latest.status) +
    stat("Net margin", (latest.three.net_margin * 100).toFixed(1) + "%", "", "") +
    stat("Asset turnover", latest.three.asset_turnover.toFixed(2) + "×", "", "") +
    stat("Equity multiplier", latest.three.equity_multiplier.toFixed(2) + "×", "", "");
  if (att) {
    statsHtml += stat("Δ ROE " + att.from_period + "→" + att.to_period,
      (att.delta_pp >= 0 ? "+" : "") + att.delta_pp.toFixed(1) + "pp",
      att.delta_pp >= 0 ? "pos" : "neg",
      att.rows ? "top driver: " + att.rows[0].factor : att.note);
  }
  $("dupont-stats").innerHTML = statsHtml;
  drawDupontChart(att);
  let html = "<tr><th>Period</th><th>Net margin</th><th>Asset turnover</th>" +
    "<th>Equity multiplier</th><th>ROE (3-step)</th><th>Tax burden</th>" +
    "<th>Interest burden</th><th>Operating margin</th></tr>";
  dp.periods.forEach((p) => {
    html += "<tr><td>" + p.period + '</td><td class="num">' +
      (p.three.net_margin * 100).toFixed(1) + '%</td><td class="num">' +
      p.three.asset_turnover.toFixed(3) + '</td><td class="num">' +
      p.three.equity_multiplier.toFixed(3) + '</td><td class="num">' +
      (p.three_roe * 100).toFixed(2) + "%</td>";
    if (p.five) {
      html += '<td class="num">' + p.five.tax_burden.toFixed(3) +
        '</td><td class="num">' + p.five.interest_burden.toFixed(3) +
        '</td><td class="num">' + (p.five.operating_margin * 100).toFixed(1) +
        "%</td>";
    } else {
      html += '<td class="num">—</td><td class="num">—</td><td class="num">—</td>';
    }
    html += "</tr>";
  });
  $("dupont-table").innerHTML = html;
  $("dupont-caption").textContent = dp.citation;
}

function drawDupontChart(att) {
  const svg = $("dupont-chart");
  if (!att || !att.rows) {
    svg.innerHTML = '<text x="460" y="130" text-anchor="middle">' +
      (att ? att.note : "one period only — no attribution") + "</text>";
    return;
  }
  const W = 920, H = 260, padL = 190, padR = 90, padT = 30, padB = 20;
  const rows = att.rows;
  const maxAbs = Math.max(...rows.map((r) => Math.abs(r.contribution_pp)), 0.5);
  const barH = Math.min(40, (H - padT - padB) / rows.length - 14);
  const x0 = padL + (W - padL - padR) / 2;
  const scale = (W - padL - padR) / 2 / maxAbs;
  let out = '<line class="axis" x1="' + x0 + '" y1="' + (padT - 8) + '" x2="' +
    x0 + '" y2="' + (H - padB) + '"/>';
  out += '<text x="' + padL + '" y="16" font-size="12">ROE ' +
    att.roe_from_pct.toFixed(1) + "% → " + att.roe_to_pct.toFixed(1) +
    "% (" + (att.delta_pp >= 0 ? "+" : "") + att.delta_pp.toFixed(1) +
    "pp), attributed:</text>";
  rows.forEach((row, i) => {
    const cy = padT + i * ((H - padT - padB) / rows.length) + 8;
    const w = Math.abs(row.contribution_pp) * scale;
    const positive = row.contribution_pp >= 0;
    out += '<text x="' + (padL - 10) + '" y="' + (cy + barH / 2 + 4) +
      '" text-anchor="end" font-size="12.5">' + esc(row.factor) + "</text>";
    out += '<rect x="' + (positive ? x0 : x0 - w).toFixed(1) + '" y="' + cy +
      '" width="' + Math.max(1, w).toFixed(1) + '" height="' + barH +
      '" fill="' + (positive ? "#1E5C4F" : "#B3362B") + '" opacity="0.85"/>';
    out += '<text x="' + (positive ? x0 + w + 6 : x0 - w - 6).toFixed(1) +
      '" y="' + (cy + barH / 2 + 4) + '" text-anchor="' +
      (positive ? "start" : "end") + '" font-size="12" font-weight="600">' +
      (positive ? "+" : "") + row.contribution_pp.toFixed(1) + "pp</text>";
  });
  svg.innerHTML = out;
}

function stat(label, value, cls, sub) {
  return '<div class="stat"><div class="stat-label">' + esc(label) +
    '</div><div class="stat-value ' + (cls || "") + '">' + value +
    '</div><div class="stat-sub">' + esc(sub || "") + "</div></div>";
}

/* ------------------------------------------------------------------ trends */
function renderTrends() {
  const trends = state.trends;
  if (!trends.trends.available) {
    $("trends-panel").hidden = true;
    $("trends-empty").hidden = false;
    $("trends-empty").innerHTML = "<p>Single period — trends and common-size " +
      "need two or more periods.</p>";
    return;
  }
  $("trends-empty").hidden = true;
  $("trends-panel").hidden = false;
  let html = "<tr><th>Line</th>";
  const growthCols = trends.trends.rows[0] ?
    trends.trends.rows[0].growth.map((g) => g.from + "→" + g.to) : [];
  growthCols.forEach((col) => { html += "<th>" + esc(col) + "</th>"; });
  html += "<th>CAGR</th></tr>";
  trends.trends.rows.forEach((row) => {
    html += "<tr><td>" + esc(row.zh) + " " + esc(row.label) + "</td>";
    row.growth.forEach((g) => {
      const cls = g.growth_pct === null ? "num cell-unavailable" :
        g.growth_pct >= 0 ? "num" : "num";
      html += '<td class="' + cls + '">' +
        (g.growth_pct === null ? "—" :
          (g.growth_pct >= 0 ? "+" : "") + g.growth_pct.toFixed(1) + "%") +
        "</td>";
    });
    const cagr = row.cagr;
    html += '<td class="num">' + (cagr && cagr.cagr_pct !== null
      ? cagr.cagr_pct.toFixed(1) + "%" : "—") + "</td></tr>";
  });
  $("trends-table").innerHTML = html;
  renderCommonSize("cs-income", trends.common_size.income_vs_revenue,
                   trends.periods);
  renderCommonSize("cs-balance", trends.common_size.balance_vs_assets,
                   trends.periods);
}

function renderCommonSize(boxId, rows, periods) {
  const box = $(boxId);
  const latest = periods[periods.length - 1];
  let html = '<p class="muted small">% of base, ' + esc(latest) + "</p>";
  (rows || []).slice(0, 10).forEach((row) => {
    const share = row.periods[latest];
    if (share === null || share === undefined) return;
    const width = Math.min(100, Math.abs(share));
    html += '<div class="cs-bar-row"><span class="cs-bar-label" title="' +
      esc(row.zh) + '">' + esc(row.zh) + '</span><span class="cs-bar-track">' +
      '<span class="cs-bar-fill" style="width:' + width.toFixed(1) +
      '%"></span></span><span class="cs-bar-value">' + share.toFixed(1) +
      "%</span></div>";
  });
  box.innerHTML = html || '<p class="muted small">no rows</p>';
}

/* ------------------------------------------------------------- crosscheck
   The section is built here rather than in index.html so the tie-out panel
   slots in right after trends without touching the existing layout. */
function ensureCrosscheckSection() {
  if ($("sec-crosscheck")) return;
  const anchor = $("sec-trends");
  if (!anchor || !anchor.parentNode) return;
  const section = document.createElement("section");
  section.className = "section";
  section.id = "sec-crosscheck";
  section.innerHTML =
    '<div class="section-head"><span class="section-num">XC</span>' +
    "<h2>勾稽校验 Cross-checks</h2></div>" +
    '<p class="section-lede">三表恒等式：资产 = 负债 + 权益、净利润桥、未分配利润' +
    "滚动、现金桥、税费/利息/存货量级。缺数据或涉及恒等式补全的字段只给 " +
    "REVIEW — 绝不把“无法验证”伪装成 PASS 或 FAIL。</p>" +
    '<div id="crosscheck-verdict"></div>' +
    '<details class="card" id="crosscheck-details">' +
    '<summary class="card-title" style="cursor:pointer">校验明细 · 7 项</summary>' +
    '<div id="crosscheck-body"></div></details>';
  anchor.parentNode.insertBefore(section, anchor.nextSibling);
}

function crosscheckBadge(status) {
  const map = {
    pass: ["PASS", "color:var(--ledger);border-color:var(--ledger)"],
    fail: ["FAIL", "color:var(--flag);border-color:var(--flag);" +
      "background:var(--flag-soft)"],
    review: ["REVIEW", "color:var(--imputed);border-color:var(--imputed);" +
      "background:var(--imputed-soft)"],
    skip: ["SKIP", "color:var(--muted);border-color:var(--rule)"],
  };
  const entry = map[status] || map.skip;
  return '<span class="stamp" style="' + entry[1] + ';transform:none">' +
    entry[0] + "</span>";
}

function renderCrosschecks() {
  ensureCrosscheckSection();
  const verdict = $("crosscheck-verdict");
  if (!verdict) return;
  const body = $("crosscheck-body");
  const data = state.crosscheck;
  if (!data) {
    verdict.innerHTML = '<p class="muted small">' +
      (state.datasetId ? "勾稽校验加载中…" : "导入报表后显示勾稽校验结果。") +
      "</p>";
    if (body) body.innerHTML = "";
    return;
  }
  const verdictStyles = {
    attention: ["ATTENTION", "color:var(--flag);border-color:var(--flag);" +
      "background:var(--flag-soft)"],
    insufficient: ["INSUFFICIENT", "color:var(--imputed);" +
      "border-color:var(--imputed);background:var(--imputed-soft)"],
    pass: ["PASS", "color:var(--ledger);border-color:var(--ledger)"],
  };
  const v = verdictStyles[data.verdict] || verdictStyles.insufficient;
  const s = data.summary || {};
  verdict.innerHTML = '<p class="quality-line" style="margin:8px 0">' +
    '<span class="stamp" style="' + v[1] + ';transform:none">' + v[0] +
    "</span> " + esc(data.verdict_reason || "") + "</p>" +
    '<p class="muted small">PASS ' + (s.pass || 0) + " · FAIL " +
    (s.fail || 0) + " · REVIEW " + (s.review || 0) + " · SKIP " +
    (s.skip || 0) + "</p>";
  if (!body) return;
  let html = "<tr><th>Check</th><th>Period</th><th>Status</th>" +
    "<th>Δ</th><th>Relative</th><th>Detail</th></tr>";
  (data.checks || []).forEach((check) => {
    html += "<tr><td>" + esc(check.label) + "</td><td>" + esc(check.period) +
      "</td><td>" + crosscheckBadge(check.status) + '</td><td class="num">' +
      (check.delta === null || check.delta === undefined
        ? "—" : fmtNum(check.delta)) + '</td><td class="num">' +
      (check.relative === null || check.relative === undefined
        ? "—" : (check.relative * 100).toFixed(2) + "%") +
      '</td><td class="formula">' +
      (check.imputed_involved
        ? '<span class="badge" style="color:var(--imputed);' +
          'border-color:var(--imputed)">imputed</span> ' : "") +
      esc(check.detail) + "</td></tr>";
  });
  body.innerHTML = '<div class="table-wrap"><table class="data-table">' +
    html + "</table></div>";
}

/* ---------------------------------------------------------------- evidence
   The verdict panel slots in right after the cross-check section. It renders
   the ranked evidence chain from /api/evidence and can export the Markdown
   report from /api/report. Layout is appended, never reflowed. */
function ensureEvidenceSection() {
  if ($("sec-evidence")) return;
  const anchor = $("sec-crosscheck") || $("sec-trends");
  if (!anchor || !anchor.parentNode) return;
  const section = document.createElement("section");
  section.className = "section";
  section.id = "sec-evidence";
  section.innerHTML =
    '<div class="section-head"><span class="section-num">EV</span>' +
    "<h2>判断依据 Evidence &amp; verdict</h2></div>" +
    '<p class="section-lede">把勾稽层、合理性层、编造特征层的命中项汇总，按证据力' +
    "排序：硬证据（客观对错）先于强线索（统计异常），再先于弱线索（行为痕迹）。" +
    "弱线索单独出现不定论，只作为核查方向。</p>" +
    '<div id="evidence-verdict"></div>' +
    '<div id="evidence-reasons"></div>' +
    '<div class="field-row" style="margin-top:12px">' +
    '<button class="btn btn-primary" id="btn-evidence-report" type="button" ' +
    'disabled>导出判断报告 (.md)</button>' +
    '<span id="evidence-report-status" class="muted small"></span></div>';
  anchor.parentNode.insertBefore(section, anchor.nextSibling);
  $("btn-evidence-report").addEventListener("click", downloadEvidenceReport);
}

function renderEvidence() {
  ensureEvidenceSection();
  const verdict = $("evidence-verdict");
  if (!verdict) return;
  const list = $("evidence-reasons");
  const button = $("btn-evidence-report");
  const data = state.evidence;
  if (button) button.disabled = !(data && state.datasetId);
  if (!data) {
    verdict.innerHTML = '<p class="muted small">' +
      (state.datasetId ? "判断依据加载中…" : "导入报表后显示判断依据。") + "</p>";
    list.innerHTML = "";
    return;
  }
  const styles = {
    attention: ["存疑（需核实）", "var(--flag)", "var(--flag-soft)"],
    insufficient: ["证据不足", "var(--imputed)", "var(--imputed-soft)"],
    pass: ["未发现明显异常", "var(--ledger)", "transparent"],
  };
  const entry = styles[data.verdict] || styles.insufficient;
  const counts = { hard: 0, strong: 0, weak: 0 };
  const reasons = data.reasons || [];
  reasons.forEach((reason) => {
    counts[reason.strength] = (counts[reason.strength] || 0) + 1;
  });
  const level = data.data_level || {};
  const caveat = data.verdict !== "attention" && reasons.length
    ? '<div class="muted small">以下线索未达到单独定论的门槛，只作为核查方向，' +
      "不改变结论。</div>"
    : "";
  verdict.innerHTML =
    '<div style="padding:14px 16px;border:1px solid ' + entry[1] +
    ";background:" + entry[2] + ';margin:8px 0 14px">' +
    '<div style="font-size:24px;font-weight:800;color:' + entry[1] + '">' +
    esc(entry[0]) + "</div>" +
    '<div class="muted small">数据层级 ' + esc(level.level || "—") + " " +
    esc(level.label || "") + " · 命中理由 " + (data.reason_count || 0) +
    " 项（硬证据 " + counts.hard + " · 强线索 " + counts.strong +
    " · 弱线索 " + counts.weak + "）</div>" +
    (level.confidence_ceiling
      ? '<div class="muted small">' + esc(level.confidence_ceiling) + "</div>"
      : "") + caveat +
    "</div>";
  if (!reasons.length) {
    list.innerHTML = '<p class="muted small">没有命中需要核实的理由。' +
      "通过项与无法判定项见导出的报告。</p>";
    return;
  }
  list.innerHTML = reasons.map((reason) => {
    const verify = (reason.verify_what || []).map((item) =>
      "<li>" + esc(item) + "</li>").join("");
    return '<details class="card" style="margin-bottom:10px">' +
      '<summary style="cursor:pointer;font-weight:700">' +
      esc(reason.rank) + " · 【" + esc(reason.strength_label) + "】" +
      esc(reason.title) + "</summary>" +
      '<p style="margin:10px 0 4px"><b>现象</b>：' +
      esc(reason.finding) + "</p>" +
      '<p style="margin:4px 0"><b>为什么可疑</b>：' +
      esc(reason.why_suspicious) + "</p>" +
      '<p style="margin:4px 0 2px"><b>需要核实</b>：</p>' +
      '<ul style="margin:0 0 6px 20px">' + verify + "</ul>" +
      '<p style="margin:4px 0"><b>怎么核实</b>：' +
      esc(reason.how_to_verify) + "</p>" +
      '<p style="margin:4px 0"><b>其他可能解释</b>：' +
      esc(reason.alternative || "—") + "</p></details>";
  }).join("");
}

async function downloadEvidenceReport() {
  if (!state.datasetId) return;
  const button = $("btn-evidence-report");
  const status = $("evidence-report-status");
  button.disabled = true;
  if (status) status.textContent = "生成中…";
  try {
    const response = await fetch("/api/report?dataset_id=" +
      encodeURIComponent(state.datasetId));
    const data = await response.json().catch(() => ({}));
    if (!response.ok || (data && data.error)) {
      throw (data && data.error) || { message: "HTTP " + response.status };
    }
    download("报表合理性判断报告.md", data.markdown,
      "text/markdown;charset=utf-8");
    if (status) status.textContent = "报告已生成。";
  } catch (err) {
    toast("报告生成失败：" + err.message, err.hint || "", true);
    if (status) status.textContent = "";
  } finally {
    button.disabled = !(state.evidence && state.datasetId);
  }
}

/* ------------------------------------------------------------------- flags */
function renderFlags() {
  const data = state.flags;
  if (!data) {
    // A refresh drops the uploaded dataset while its server-side job keeps
    // running; rendering must fail visibly, not by TypeError into a false toast.
    $("flag-cards").innerHTML = "";
    $("flags-panel").hidden = true;
    $("flags-empty").hidden = false;
    $("flags-empty").innerHTML = "<p>数据集已丢失，请重新导入 — dataset not " +
      "loaded. Re-import the statement to see the red-flag screen and any " +
      "attached explanations.</p>";
    return;
  }
  $("flags-empty").hidden = true;
  $("flags-panel").hidden = false;
  const flags = data.flags;
  $("flags-stats").innerHTML =
    stat("Rules evaluated", flags.length, "", "AAII-style + Beneish") +
    stat("Triggered", data.triggered, data.triggered ? "neg" : "pos",
      data.triggered ? "read the cards below" : "all clear") +
    stat("Not evaluable", data.not_evaluable, "",
      "missing inputs downgrade honestly");
  const cards = $("flag-cards");
  cards.innerHTML = "";
  flags.forEach((flag) => {
    const div = document.createElement("div");
    const na = flag.confidence === "not-evaluable";
    div.className = "flag-card " + (na ? "na" : flag.triggered ? "triggered" : "clear");
    const stamp = na ? '<span class="stamp stamp-na">not evaluable</span>' :
      flag.triggered ? '<span class="stamp stamp-flag">flagged</span>' :
        '<span class="stamp stamp-clear">clear</span>';
    let html = '<div class="flag-head"><span class="flag-name">' +
      esc(flag.id.replace(/_/g, " ")) + "</span>" + stamp +
      '<span class="badge">severity ' + esc(flag.severity) + "</span>" +
      '<span class="badge">confidence ' + esc(flag.confidence) + "</span></div>";
    html += '<p class="flag-summary">' + esc(flag.summary) + "</p>";
    html += '<p class="flag-detail">' + esc(flag.rule) + " " + esc(flag.detail) + "</p>";
    const cf = flag.counterfactual || {};
    if (cf.input) {
      html += '<div class="flag-cf"><b>Counterfactual:</b> ' + esc(cf.input) +
        " flips at <b>" + esc(cf.flip_at) + "</b> — " + esc(cf.note || "") + "</div>";
    }
    html += '<p class="flag-cite">' + esc(flag.citation) + "</p>";
    const ai = state.flagExplanations[flag.id];
    if (ai) {
      html += '<div class="flag-ai">' + esc(ai) + "</div>";
    }
    div.innerHTML = html;
    cards.appendChild(div);
  });
}

/* ------------------------------------------------------------------ record */
async function composeRecord() {
  try {
    const data = await api("/api/export/record", { dataset_id: state.datasetId });
    state.record = data;
    $("record-empty").hidden = true;
    const frame = $("record-frame");
    frame.hidden = false;
    frame.srcdoc = data.html;
    $("btn-dl-md").disabled = false;
    $("btn-dl-html").disabled = false;
    toast("Decision record composed — preview below, downloads enabled.");
  } catch (err) {
    toast(err.message, err.hint, true);
  }
}

/* --------------------------------------------------------------- AI panel */
function openDrawer() {
  $("drawer-scrim").hidden = false;
  document.body.classList.add("drawer-open");
  updateAiButtons();
}
function closeDrawer() {
  $("drawer-scrim").hidden = true;
  document.body.classList.remove("drawer-open");
  saveProviderPrefs();
}

async function testKey() {
  const status = $("key-status");
  status.className = "key-status";
  status.textContent = "testing…";
  try {
    const data = await api("/api/provider/validate", { provider_config: providerConfig() });
    if (data.ok) {
      status.className = "key-status ok";
      status.textContent = "✓ " + data.message;
      if (data.usage) addUsage({ calls: 1, prompt_tokens: data.usage.prompt_tokens,
        completion_tokens: data.usage.completion_tokens });
    } else {
      status.className = "key-status err";
      status.textContent = "✗ " + data.message + (data.hint ? " — " + data.hint : "");
    }
  } catch (err) {
    status.className = "key-status err";
    status.textContent = "✗ " + err.message;
  }
}

async function interpret() {
  const button = $("btn-interpret");
  button.disabled = true;
  button.textContent = "Writing…";
  try {
    const data = await api("/api/ai/interpret", {
      dataset_id: state.datasetId, provider_config: providerConfig(),
    });
    $("interpret-preview").hidden = false;
    $("interpret-preview").textContent = data.text;
    if (data.usage) addUsage({ calls: 1, prompt_tokens: data.usage.prompt_tokens,
      completion_tokens: data.usage.completion_tokens });
    toast(data.mode === "mock" ? "Offline template interpretation added." :
      "Interpretation written — it joins the decision record.");
  } catch (err) {
    toast(err.message, err.hint, true);
  } finally {
    button.disabled = false;
    button.textContent = "Write interpretation";
    updateAiButtons();
  }
}

async function startFlagJob() {
  try {
    const data = await api("/api/ai/flags", {
      dataset_id: state.datasetId, provider_config: providerConfig(),
    });
    // Keep the id: mock jobs finish before the first poll, so completion
    // cannot depend on ever observing a running/queued state.
    state.pendingJobId = (data && data.job_id) || null;
    toast("Flag walkthrough started — progress under the masthead.");
    watchJobs();
  } catch (err) {
    toast(err.message, err.hint, true);
  }
}

/* ------------------------------------------------------------------- jobs */
let currentJobId = null;
function watchJobs() {
  if (state.jobTimer) clearInterval(state.jobTimer);
  state.jobTimer = setInterval(pollJobs, 1200);
  pollJobs();
}

function stopJobPolling() {
  if (state.jobTimer) clearInterval(state.jobTimer);
  state.jobTimer = null;
}

async function pollJobs() {
  let data;
  try {
    data = await fetch("/api/jobs").then((r) => r.json());
  } catch (err) { return; }
  const jobs = data.jobs || [];
  const bar = $("jobbar");
  const active = jobs.find((j) => j.status === "running" || j.status === "queued");
  if (active) {
    currentJobId = active.id;
    bar.hidden = false;
    const pct = active.total ? Math.round((active.progress / active.total) * 100) : 5;
    $("jobbar-fill").style.width = pct + "%";
    $("jobbar-label").textContent = "AI explaining flags via " + active.provider_name +
      " — " + active.progress + "/" + (active.total === null ? "?" : active.total) +
      " · " + active.usage.prompt_tokens.toLocaleString() + "+" +
      active.usage.completion_tokens.toLocaleString() + " tokens";
    return;
  }
  // Claim by the id returned from POST /api/ai/flags (or the id observed while
  // running): the job may already be done on the very first poll.
  const last = jobs.find((j) => (state.pendingJobId && j.id === state.pendingJobId) ||
                               (currentJobId && j.id === currentJobId));
  if (!last) {
    bar.hidden = true;
    stopJobPolling();
    currentJobId = null;
    if (state.pendingJobId) {
      state.pendingJobId = null;
      toast("Flag walkthrough job vanished — start it again.", "", true);
    }
    return;
  }
  if (!["done", "error", "cancelled"].includes(last.status)) return;
  currentJobId = null;
  state.pendingJobId = null;
  bar.hidden = true;
  stopJobPolling();
  if (last.status === "done") {
    addUsage({ calls: last.usage.calls, prompt_tokens: last.usage.prompt_tokens,
      completion_tokens: last.usage.completion_tokens });
    if (!state.flags) {
      renderFlags(); // surfaces "数据集已丢失，请重新导入"
      toast("数据集已丢失，请重新导入 — the flag walkthrough finished, but its " +
        "dataset is no longer loaded.",
        "Re-import the statement; the explanations were not attached.", true);
      return;
    }
    if (last.dataset_id && last.dataset_id !== state.datasetId) {
      toast("Flag walkthrough finished for a previous dataset.",
        "Its explanations were not attached to the current one.");
      return;
    }
    let detail;
    try {
      const response = await fetch("/api/jobs/" + last.id);
      if (!response.ok) throw new Error("HTTP " + response.status);
      detail = await response.json();
    } catch (err) {
      console.error("Could not load flag-walkthrough results:", err);
      toast("Flag walkthrough finished, but its results could not be loaded.",
        err.message, true);
      return;
    }
    if (detail.error) {
      console.error("Flag-walkthrough job reported an error:", detail.error);
      toast("Flag walkthrough failed: " + (detail.error.message || last.message),
        detail.error.hint || "", true);
      return;
    }
    const results = detail.results || [];
    results.forEach((row) => {
      state.flagExplanations[row.id] = row.text;
    });
    try {
      if (results.length) {
        renderFlags();
        $("flags-preview").hidden = false;
        $("flags-preview").textContent = results
          .map((r) => "◆ " + r.id + "\n" + r.text).join("\n\n");
      }
    } catch (err) {
      console.error("Could not render flag explanations:", err);
      toast("Flag walkthrough finished, but rendering the explanations failed.",
        err.message, true);
      return;
    }
    toast("Flag walkthrough finished: " + last.message,
      results.length ? "Explanations attached to the flag cards and the record." : "");
  } else if (last.status === "error") {
    toast("Flag walkthrough failed: " + last.message, "", true);
  } else {
    toast("Flag walkthrough cancelled. " + last.message);
  }
}

async function cancelJob() {
  if (!currentJobId) return;
  try { await api("/api/jobs/" + currentJobId + "/cancel", {}); } catch (err) { /* gone */ }
}

/* --------------------------------------------------------------- qa modes */
async function applyQaState(qa) {
  if (qa === "empty") return;
  if (qa === "modal") { openDrawer(); return; }
  if (qa === "error") {
    banner("The provider rejected the API key. — Re-check the key, its permissions, " +
      "and whether it matches the selected provider. (sample error state)");
    const status = $("key-status");
    status.className = "key-status err";
    status.textContent = "✗ invalid_key: the provider rejected the API key.";
    return;
  }
  if (qa === "loading") {
    $("fixture-list").innerHTML = '<div class="skeleton"></div>';
    $("ratios-empty").innerHTML = '<div class="skeleton"></div>';
    $("jobbar").hidden = false;
    $("jobbar-fill").style.width = "40%";
    $("jobbar-label").textContent = "AI explaining flags via kimi — 3/7 · 2,412+806 tokens";
    return;
  }
  if (qa === "loaded" || qa === "complete") {
    await ingest({ fixture: "growth-trap" });
    if (qa === "complete") {
      await composeRecord();
    }
  }
}

/* ------------------------------------------------------- refresh recovery */
async function resumeJobForDataset(datasetId) {
  // A refresh forgets which job was ours; adopt the newest job for this
  // dataset so the progress bar and results come back.
  let data;
  try {
    data = await fetch("/api/jobs").then((r) => r.json());
  } catch (err) {
    console.error("Could not list jobs while restoring the dataset:", err);
    return;
  }
  const jobs = data.jobs || [];
  const running = jobs.find((j) => j.dataset_id === datasetId &&
    (j.status === "running" || j.status === "queued"));
  if (running) {
    currentJobId = running.id;
    state.pendingJobId = running.id;
    return;
  }
  const finished = jobs.find((j) => j.dataset_id === datasetId && j.status === "done");
  if (finished && !Object.keys(state.flagExplanations).length) {
    state.pendingJobId = finished.id; // claim it so explanations render
  }
}

async function restoreDatasetFromUrl() {
  const wanted = new URLSearchParams(location.search).get("dataset");
  if (!wanted) return;
  try {
    const response = await fetch("/api/datasets/" + encodeURIComponent(wanted));
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.error) {
      throw data.error || { code: "http_" + response.status,
        message: "Request failed (" + response.status + ")." };
    }
    adoptDataset(data);
    await resumeJobForDataset(wanted);
  } catch (err) {
    console.error("Could not restore the dataset from the URL:", err);
    banner("数据集已丢失，请重新导入 — " + (err.message ||
      "the dataset in this link is no longer in memory."));
    const url = new URL(location.href);
    url.searchParams.delete("dataset");
    history.replaceState(null, "", url.toString());
  }
}

/* ------------------------------------------------------------------- init */
function bind() {
  ensureCrosscheckSection();
  ensureEvidenceSection();
  $("btn-ai-settings").addEventListener("click", openDrawer);
  $("drawer-close").addEventListener("click", closeDrawer);
  $("drawer-scrim").addEventListener("click", (event) => {
    if (event.target === $("drawer-scrim")) closeDrawer();
  });
  $("ai-provider").addEventListener("change", () => { onProviderChange(); saveProviderPrefs(); });
  $("ai-key").addEventListener("input", updateAiButtons);
  $("ai-key-toggle").addEventListener("click", () => {
    const input = $("ai-key");
    input.type = input.type === "password" ? "text" : "password";
  });
  $("ai-key-clear").addEventListener("click", () => {
    $("ai-key").value = "";
    sessionKey = "";
    localStorage.removeItem("ss-provider-key");
    updateAiButtons();
    toast("Key cleared from this page and this device.");
  });
  $("ai-remember").addEventListener("change", saveProviderPrefs);
  $("ai-model").addEventListener("change", saveProviderPrefs);
  $("ai-baseurl").addEventListener("change", saveProviderPrefs);
  $("btn-test-key").addEventListener("click", testKey);
  $("btn-interpret").addEventListener("click", interpret);
  $("btn-flag-job").addEventListener("click", startFlagJob);

  $("btn-ingest").addEventListener("click", () => {
    const content = $("doc-input").value;
    if (!content.trim()) {
      toast("Paste a statement table or pick a bundled sample.", "", true);
      return;
    }
    ingest({ content, name: $("doc-name").value.trim() || "pasted table" });
  });
  const zone = $("doc-drop");
  const readFile = (file) => {
    const reader = new FileReader();
    reader.onload = () => {
      const decoded = decodeBuffer(reader.result);
      $("doc-drop-label").textContent = file.name + " ✓";
      ingest({ content: decoded.text, name: file.name, encoding: decoded.encoding });
    };
    reader.readAsArrayBuffer(file);
  };
  $("doc-file").addEventListener("change", (event) => {
    if (event.target.files[0]) readFile(event.target.files[0]);
  });
  zone.addEventListener("dragover", (event) => { event.preventDefault(); zone.classList.add("is-over"); });
  zone.addEventListener("dragleave", () => zone.classList.remove("is-over"));
  zone.addEventListener("drop", (event) => {
    event.preventDefault();
    zone.classList.remove("is-over");
    if (event.dataTransfer.files[0]) readFile(event.dataTransfer.files[0]);
  });
  $("btn-remap").addEventListener("click", applyRemap);
  $("btn-record").addEventListener("click", composeRecord);
  $("btn-dl-md").addEventListener("click", () =>
    download("statement-decision-record.md", state.record.markdown, "text/markdown"));
  $("btn-dl-html").addEventListener("click", () =>
    download("statement-decision-record.html", state.record.html, "text/html"));
  $("jobbar-cancel").addEventListener("click", cancelJob);

  const sections = Array.from(document.querySelectorAll(".section"));
  const railItems = Array.from(document.querySelectorAll(".rail-item"));
  window.addEventListener("scroll", () => {
    let activeIndex = 0;
    sections.forEach((section, index) => {
      if (section.getBoundingClientRect().top < 160) activeIndex = index;
    });
    railItems.forEach((item, index) =>
      item.classList.toggle("is-active", index === activeIndex));
  }, { passive: true });
}

async function init() {
  bind();
  restoreProviderPrefs();
  await loadFixtures();
  await restoreDatasetFromUrl(); // P1-12: restore state before re-attaching jobs
  watchJobs(); // re-attach to any AI job that survived a refresh
  const qa = new URLSearchParams(location.search).get("qa");
  if (qa) {
    try { await applyQaState(qa); } catch (err) { /* qa best-effort */ }
  }
}

init();
