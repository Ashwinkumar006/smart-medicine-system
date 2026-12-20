/* Smart Medicine System single-page PWA client (vanilla JS, offline-first shell). */
const state = {
  token: localStorage.getItem("sm_token") || "",
  user: JSON.parse(localStorage.getItem("sm_user") || "null"),
  labels: {},
  rules: {},
  industry: null,
  activeTab: "dashboard",
  timer: null,
  uploading: false,
  monitoringES: null,
  live: {
    stream: null, timer: null, running: false, kind: null, batchId: null,
    votes: [], votedDate: null, votedConfidence: 0, votedEvidence: "",
    committed: false, committing: false, epoch: 0, streamId: 0,
    lastResult: null, commitResult: null,
  },
};

const localIsoDate = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

function setSubmitting(form, busy, busyText = "Uploading...") {
  const btn = form.querySelector('button[type="submit"]');
  if (!btn) return;
  if (busy) {
    btn.dataset.label = btn.textContent;
    btn.textContent = busyText;
    btn.disabled = true;
  } else {
    btn.disabled = false;
    btn.textContent = btn.dataset.label || btn.textContent;
  }
}

const $ = (sel, root = document) => root.querySelector(sel);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const riskClass = (r) => "risk risk-" + String(r || "").replace(/\s+/g, "-");
const role = () => state.user?.role || "viewer";
const canWrite = () => ["admin", "store_manager"].includes(role());
const isAdmin = () => role() === "admin";
const evidenceUrl = (p) => "/" + p + (p.includes("?") ? "&" : "?") + "token=" + encodeURIComponent(state.token);

function toast(msg, isError = false) {
  const el = $("#toast");
  el.textContent = msg;
  el.className = "toast" + (isError ? " error" : "");
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.add("hidden"), 3200);
}

async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (state.token) headers["Authorization"] = "Token " + state.token;
  let body = options.body;
  if (body && !(body instanceof FormData) && typeof body !== "string") {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }
  const resp = await fetch(path, { ...options, headers, body });
  const text = await resp.text();
  let data = {};
  try { data = text ? JSON.parse(text) : {}; } catch { data = { raw: text }; }
  if (resp.status === 401) {
    logoutLocal();
    throw new Error("Session expired. Login again.");
  }
  if (!resp.ok) throw new Error(data.detail || data.raw || `HTTP ${resp.status}`);
  return data;
}

function logoutLocal() {
  stopLive();
  state.token = "";
  state.user = null;
  localStorage.removeItem("sm_token");
  localStorage.removeItem("sm_user");
  $("#app").classList.add("hidden");
  $("#login-screen").classList.remove("hidden");
}

// ---------------------------------------------------------------------------
// Boot / auth
// ---------------------------------------------------------------------------
$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  $("#login-error").textContent = "";
  try {
    const data = await api("/api/auth/login/", {
      method: "POST",
      body: { username: fd.get("username"), password: fd.get("password") },
    });
    state.token = data.token;
    state.user = data.user;
    state.labels = data.labels || {};
    state.rules = data.rules || {};
    localStorage.setItem("sm_token", data.token);
    localStorage.setItem("sm_user", JSON.stringify(data.user));
    enterApp();
  } catch (err) {
    $("#login-error").textContent = err.message;
  }
});

$("#logout-btn").addEventListener("click", async () => {
  try { await api("/api/auth/logout/", { method: "POST" }); } catch {}
  logoutLocal();
});

async function boot() {
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
  window.addEventListener("online", updateOnline);
  window.addEventListener("offline", updateOnline);
  updateOnline();
  if (!state.token) return;
  try {
    const me = await api("/api/auth/me/");
    state.user = me.user;
    state.labels = me.labels || {};
    state.rules = me.rules || {};
    state.industry = me.industry;
    enterApp();
  } catch (err) {
    logoutLocal();
  }
}

function updateOnline() {
  $("#offline-badge").classList.toggle("hidden", navigator.onLine);
  if (navigator.onLine && state.token && canWrite()) {
    api("/api/offline-sync/", { method: "POST", body: { flushed: 0, pending: 0 } }).catch(() => {});
  }
}

function enterApp() {
  $("#login-screen").classList.add("hidden");
  $("#app").classList.remove("hidden");
  $("#role-badge").textContent = state.user?.role || "";
  // Hide navigation that the role cannot use. Server API still enforces 403.
  document.querySelectorAll(".nav-btn").forEach((b) => {
    const t = b.dataset.tab;
    if ((t === "retrain" || t === "industry") && !isAdmin()) b.classList.add("hidden");
    else b.classList.remove("hidden");
  });
  const ind = state.industry?.name || localStorage.getItem("sm_industry") || "Pharma";
  $("#industry-badge").textContent = ind;
  $("#brand-title").textContent = `Smart ${state.labels.asset || "Asset"} System`;
  showTab(state.activeTab);
  if (state.timer) clearInterval(state.timer);
  state.timer = setInterval(() => {
    if (state.uploading || !navigator.onLine) return;
    if (state.activeTab === "dashboard" || state.activeTab === "alerts") renderTab(state.activeTab);
  }, 5000);
}

document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    showTab(btn.dataset.tab);
    $("#sidebar").classList.remove("open");
  });
});
$("#menu-btn").addEventListener("click", () => $("#sidebar").classList.toggle("open"));

function showTab(tab) {
  stopLive();
  if (state.monitoringES) { try { if (state.monitoringES._staleTimer) clearInterval(state.monitoringES._staleTimer); state.monitoringES.close(); } catch {} state.monitoringES = null; }
  state.activeTab = tab;
  document.querySelectorAll(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  document.querySelectorAll(".tab").forEach((s) => s.classList.toggle("active", s.id === "tab-" + tab));
  renderTab(tab);
}

function renderTab(tab) {
  const map = {
    dashboard: renderDashboard, consignments: renderConsignments, batches: renderBatches,
    quality: renderQuality, expiry: renderExpiry, temperature: renderTemperature,
    livequality: renderLiveQuality, liveexpiry: renderLiveExpiry,
    alerts: renderAlerts, retrain: renderRetrain, reports: renderReports,
    audit: renderAudit, industry: renderIndustry, monitoring: renderMonitoring,
  };
  if (map[tab]) map[tab]().catch((err) => {
    if (state.uploading) return;
    if (tab === "dashboard") {
      const cached = localStorage.getItem("sm_dashboard");
      if (cached && !navigator.onLine) {
        renderDashboardData(JSON.parse(cached));
        toast("Offline: showing cached dashboard", true);
        return;
      }
    }
    $(`#tab-${tab}`).innerHTML = `<h2>${esc(tab)}</h2><div class="card error">${esc(err.message)}</div>`;
  });
}

// ---------------------------------------------------------------------------
// Dashboard
// ---------------------------------------------------------------------------
async function renderDashboard() {
  const data = await api("/api/dashboard/");
  localStorage.setItem("sm_dashboard", JSON.stringify(data));
  if (data.labels) state.labels = data.labels;
  if (data.rules) state.rules = data.rules;
  renderDashboardData(data);
}

function renderDashboardData(d) {
  const c = d.counts || {};
  const labels = d.labels || state.labels;
  const maxRisk = Math.max(1, ...Object.values(d.risk_distribution || {}));
  const riskBars = Object.entries(d.risk_distribution || {}).map(([k, v]) => `
    <div class="bar-row"><span class="bar-label">${esc(k)}</span>
      <div class="bar-track"><div class="bar-fill" style="width:${Math.round((v / maxRisk) * 100)}%"></div></div>
      <strong>${v}</strong></div>`).join("");
  const upcoming = (d.upcoming_batches || []).map((b) => `
    <tr><td>${esc(b.asset)}</td><td>${esc(b.batch_no)}</td><td>${esc(b.expiry_date)}</td>
    <td>${esc(b.days_left)}</td><td>${esc(b.quantity)}</td><td>${esc(b.storage || "-")}</td>
    <td><span class="${riskClass(b.risk)}">${esc(b.risk)}</span></td></tr>`).join("");
  const alerts = (d.recent_alerts || []).map((a) => `
    <tr><td>${esc(a.alert_type_display || a.alert_type)}</td><td>${esc(a.message)}</td>
    <td><span class="${riskClass(a.status)}">${esc(a.status)}</span></td><td>${esc(a.severity)}</td></tr>`).join("");
  $("#tab-dashboard").innerHTML = `
    <h2>Real-time Dashboard</h2>
    <p class="muted">Auto-refresh every 5s · Last update: ${esc(d.generated_at || "")}</p>
    <div class="grid">
      <div class="card stat"><div class="label">${esc(labels.asset || "Assets")}</div><div class="value">${c.assets ?? 0}</div></div>
      <div class="card stat"><div class="label">${esc(labels.batch || "Batches")}</div><div class="value">${c.batches ?? 0}</div></div>
      <div class="card stat"><div class="label">Total Units</div><div class="value">${c.total_units ?? 0}</div></div>
      <div class="card stat"><div class="label">Open Alerts</div><div class="value" style="color:var(--bad)">${c.open_alerts ?? 0}</div></div>
      <div class="card stat"><div class="label">${esc(labels.storage_unit || "Storage Units")}</div><div class="value">${c.storage_units ?? 0}</div></div>
      <div class="card stat"><div class="label">Quality Checks</div><div class="value">${c.quality_checks ?? 0}</div></div>
    </div>
    <div class="two-col">
      <div class="card panel"><h3>Risk Distribution</h3>${riskBars || '<p class="muted">No batches</p>'}</div>
      <div class="card panel"><h3>Active Models</h3>
        ${(d.active_models || []).map((m) => `<p><strong>${esc(m.kind)}</strong>: ${esc(m.name)} (${esc(m.version)}) — accuracy ${esc(m.metrics?.accuracy ?? "n/a")}</p>`).join("") || '<p class="muted">Using default OpenCV heuristic / threshold rules</p>'}
      </div>
    </div>
    <div class="card panel"><h3>Upcoming ${esc(labels.batch || "Batches")} by ${esc(labels.expiry || "Expiry")}</h3>
      <div class="table-wrap"><table><thead><tr><th>${esc(labels.asset || "Asset")}</th><th>${esc(labels.batch || "Batch")}</th>
      <th>${esc(labels.expiry || "Expiry")}</th><th>Days Left</th><th>Qty</th><th>${esc(labels.storage_unit || "Storage")}</th><th>Risk</th></tr></thead>
      <tbody>${upcoming || '<tr><td colspan="7" class="muted">No data</td></tr>'}</tbody></table></div>
    </div>
    <div class="card panel"><h3>Recent Alerts</h3>
      <div class="table-wrap"><table><thead><tr><th>Type</th><th>Message</th><th>Status</th><th>Severity</th></tr></thead>
      <tbody>${alerts || '<tr><td colspan="4" class="muted">No alerts</td></tr>'}</tbody></table></div>
    </div>`;
}

// ---------------------------------------------------------------------------
// Consignments
// ---------------------------------------------------------------------------
async function renderConsignments() {
  const [units, assets, consignments] = await Promise.all([
    api("/api/storage-units/"), api("/api/assets/"), api("/api/consignments/"),
  ]);
  const now = new Date();
  const inOneYear = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 365);
  const defaultMfg = localIsoDate(now);
  const defaultExpiry = "";
  const unitOpts = units.map((u) => `<option value="${u.id}">${esc(u.name)} (${u.code})</option>`).join("");
  const assetOpts = assets.map((a) => `<option value="${a.id}">${esc(a.name)} [${esc(a.code)}]</option>`).join("");
  const rows = consignments.map((c) => `
    <tr><td>${esc(c.consignment_no)}</td><td>${esc(c.supplier)}</td><td>${esc(c.invoice_no)}</td>
    <td>${esc(c.status)}</td><td>${esc(c.batch_count)}</td>
    <td>${canWrite() ? `<button class="small btn" onclick="allocateConsignment(${c.id})">Allocate all →</button>` : "<span class=\"muted\">Read-only</span>"}</td></tr>`).join("");
  $("#tab-consignments").innerHTML = `
    <h2>${esc(state.labels.consignment || "Consignments")} — Receive → Batch Split → Storage Allocation</h2>
    ${canWrite() ? `<div class="card">
      <h3>Receive new ${esc(state.labels.consignment || "Consignment")}</h3>
      <form id="receive-form" class="inline">
        <label>Supplier *<input name="supplier" required placeholder="e.g. MedSupply Distributors" /></label>
        <label>Invoice No<input name="invoice_no" placeholder="e.g. INV-9003" /></label>
        <label>Or new asset name<input name="asset_name" placeholder="e.g. Dolo 650" /></label>
        <label>Or pick asset<select name="asset_id"><option value="">--</option>${assetOpts}</select></label>
        <label>Batch No *<input name="batch_no" required placeholder="e.g. 1620" /></label>
        <label>Quantity<input name="quantity" type="number" min="1" value="100" /></label>
        <label>Mfg Date<input name="mfg_date" type="date" value="${defaultMfg}" /></label>
        <label>Expiry Date *<input name="expiry_date" type="date" required value="${defaultExpiry}" /></label>
        <label>Allocate to<select name="storage_unit_id"><option value="">-- later --</option>${unitOpts}</select></label>
        <button class="primary" type="submit">Receive</button>
      </form>
      <div id="receive-result" class="result-box hidden"></div>
    </div>` : '<p class="muted">Viewer role: write actions are disabled.</p>'}
    <div class="card panel"><h3>Existing ${esc(state.labels.consignment || "Consignments")}</h3>
      <div class="table-wrap"><table><thead><tr><th>No</th><th>Supplier</th><th>Invoice</th><th>Status</th><th>Batches</th><th>Action</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="6" class="muted">No consignments</td></tr>'}</tbody></table></div>
    </div>`;
  if ($("#receive-form")) $("#receive-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = e.target;
    if (state.uploading) return;
    const fd = new FormData(form);
    const mfgDate = fd.get("mfg_date") || "";
    const expiryDate = fd.get("expiry_date") || "";
    const box = $("#receive-result");
    if (mfgDate && expiryDate && expiryDate <= mfgDate) {
      const msg = "Expiry date must be after manufacturing date.";
      box.classList.remove("hidden");
      box.innerHTML = `<span class="error">${esc(msg)}</span>`;
      toast(msg, true);
      return;
    }
    const batch = {
      batch_no: fd.get("batch_no"), quantity: Number(fd.get("quantity") || 0),
      mfg_date: mfgDate || null, expiry_date: expiryDate,
      purchase_cost: 0, storage_unit_id: fd.get("storage_unit_id") || null,
    };
    if (fd.get("asset_id")) batch.asset_id = Number(fd.get("asset_id"));
    else batch.asset_name = fd.get("asset_name") || "Unnamed Asset";
    state.uploading = true;
    setSubmitting(form, true, "Receiving...");
    try {
      const res = await api("/api/consignments/receive/", {
        method: "POST",
        body: { supplier: fd.get("supplier"), invoice_no: fd.get("invoice_no"), batches: [batch] },
      });
      box.classList.add("hidden");
      toast("Consignment received: " + res.consignment.consignment_no);
      renderConsignments();
    } catch (err) {
      box.classList.remove("hidden");
      box.innerHTML = `<span class="error">${esc(err.message)}</span>`;
      toast(err.message, true);
    } finally { state.uploading = false; setSubmitting(form, false); }
  });
}

async function allocateConsignment(id) {
  const units = await api("/api/storage-units/");
  const choice = window.prompt("Allocate all batches to storage unit id:\n" + units.map((u) => `${u.id}: ${u.name}`).join("\n"), units[0]?.id || "");
  if (!choice) return;
  try {
    await api(`/api/consignments/${id}/allocate/`, { method: "POST", body: { storage_unit_id: Number(choice) } });
    toast("Allocated");
    renderConsignments();
  } catch (err) { toast(err.message, true); }
}

// ---------------------------------------------------------------------------
// Batches & storage
// ---------------------------------------------------------------------------
async function renderBatches() {
  const [batches, units] = await Promise.all([api("/api/batches/"), api("/api/storage-units/")]);
  const unitOpts = units.map((u) => `<option value="${u.id}">${esc(u.name)} (${u.code})</option>`).join("");
  const rows = batches.map((b) => `
    <tr>
      <td><strong>${esc(b.asset_name)}</strong><br><span class="muted">${esc(b.asset_code)}</span></td>
      <td>${esc(b.batch_no)}</td><td>${esc(b.quantity)} ${esc(b.unit)}</td>
      <td>${esc(b.expiry_date)}<br><span class="muted">${esc(b.days_until_expiry)} days</span></td>
      <td>${esc(b.quality_status)}</td>
      <td><span class="${riskClass(b.risk_status)}">${esc(b.risk_status)}</span></td>
      <td>
        ${canWrite() ? `<select id="alloc-${b.id}">${unitOpts}</select>
        <button class="small btn" onclick="allocateBatch(${b.id})">Allocate</button>
        <button class="small secondary" onclick="splitBatch(${b.id})">Split</button>
        <button class="small secondary" onclick="recomputeRisk(${b.id})">Recompute risk</button>` : '<span class="muted">Read-only</span>'}
      </td>
    </tr>`).join("");
  $("#tab-batches").innerHTML = `
    <h2>${esc(state.labels.batch || "Batches")} &amp; ${esc(state.labels.storage_unit || "Storage")} Allocation</h2>
    <div class="card"><div class="table-wrap"><table>
      <thead><tr><th>${esc(state.labels.asset || "Asset")}</th><th>${esc(state.labels.batch || "Batch")}</th><th>Qty</th>
      <th>${esc(state.labels.expiry || "Expiry")}</th><th>Quality</th><th>Risk</th><th>Actions</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="7" class="muted">No batches</td></tr>'}</tbody></table></div></div>`;
}

async function allocateBatch(id) {
  try {
    await api(`/api/batches/${id}/allocate/`, { method: "POST", body: { storage_unit_id: Number($(`#alloc-${id}`).value) } });
    toast("Storage allocated");
    renderBatches();
  } catch (err) { toast(err.message, true); }
}
async function splitBatch(id) {
  const qty = window.prompt("Split quantity into a new child batch:");
  if (!qty) return;
  try {
    await api(`/api/batches/${id}/split/`, { method: "POST", body: { quantity: Number(qty) } });
    toast("Batch split created");
    renderBatches();
  } catch (err) { toast(err.message, true); }
}
async function recomputeRisk(id) {
  try {
    const res = await api(`/api/batches/${id}/risk/`, { method: "POST" });
    toast("Risk: " + res.risk.status);
    renderBatches();
  } catch (err) { toast(err.message, true); }
}

async function batchOptions() {
  const batches = await api("/api/batches/");
  return batches.map((b) => `<option value="${b.id}">${esc(b.asset_name)} — Batch ${esc(b.batch_no)} (exp ${esc(b.expiry_date)}, ${esc(b.risk_status)})</option>`).join("");
}

// ---------------------------------------------------------------------------
// Quality CV + Expiry OCR
// ---------------------------------------------------------------------------
async function renderQuality() {
  const [opts, checks] = await Promise.all([batchOptions(), api("/api/quality-checks/?check_type=quality")]);
  const rows = checks.slice(0, 15).map((c) => `<tr><td>${esc(c.batch_label)}</td><td>${esc(c.status)}</td>
    <td>${esc(c.confidence)}</td><td><span class="${riskClass(c.risk)}">${esc(c.risk)}</span></td>
    <td>${esc(c.created_at)}</td></tr>`).join("");
  $("#tab-quality").innerHTML = `
    <h2>Quality CV Defect Detection (Pill / Strip)</h2>
    ${canWrite() ? `<div class="card">
      <form id="quality-form" class="inline">
        <label>${esc(state.labels.batch || "Batch")}<select name="batch_id" required>${opts}</select></label>
        <label>Category<select name="category"><option value="pill">pill</option><option value="strip">strip</option>
          <option value="capsule">capsule</option><option value="blister">blister</option></select></label>
        <label>Image<input type="file" name="file" accept="image/*" required /></label>
        <button class="primary" type="submit">Run CV Quality Check</button>
      </form>
      <div id="quality-result" class="result-box hidden"></div>
    </div>` : '<p class="muted">Viewer role: CV write actions are disabled.</p>'}
    <div class="card panel"><h3>Recent Quality Checks</h3>
      <div class="table-wrap"><table><thead><tr><th>Batch</th><th>Status</th><th>Confidence</th><th>Risk</th><th>Time</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="6" class="muted">No checks yet</td></tr>'}</tbody></table></div></div>`;
  if ($("#quality-form")) $("#quality-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = e.target;
    if (state.uploading) return;
    const fd = new FormData(form);
    const batchId = fd.get("batch_id");
    const upload = new FormData();
    upload.append("file", fd.get("file"));
    upload.append("category", fd.get("category"));
    state.uploading = true;
    setSubmitting(form, true, "Uploading...");
    try {
      const res = await api(`/api/batches/${batchId}/quality-check/`, { method: "POST", body: upload });
      const f = res.fixed_response;
      const box = $("#quality-result");
      box.classList.remove("hidden");
      box.innerHTML = `<strong>Fixed API JSON</strong>
        <p>Status: ${esc(f.status)} · Confidence: ${esc(f.confidence)} · Risk: <span class="${riskClass(res.risk.status)}">${esc(res.risk.status)}</span></p>
        <p>Expiry: ${esc(f.expiry_date || "none")} · Source: ${esc(f.source_repo || "")}</p>
        ${f.evidence_image ? `<img src="${esc(evidenceUrl(f.evidence_image))}" alt="evidence" />` : ""}
        <p>Alerts created: ${esc((res.alerts_created || []).join(", ") || "none")}</p>`;
      toast("Quality check saved: " + f.status);
      renderTab("quality");
    } catch (err) { toast(err.message, true); }
    finally { state.uploading = false; setSubmitting(form, false); }
  });
}

async function renderExpiry() {
  const [opts, checks] = await Promise.all([batchOptions(), api("/api/quality-checks/?check_type=expiry")]);
  const rows = checks.slice(0, 15).map((c) => `<tr><td>${esc(c.batch_label)}</td><td>${esc(c.status)}</td>
    <td>${esc(c.extracted_expiry || "-")}</td><td>${esc(c.confidence)}</td>
    <td><span class="${riskClass(c.risk)}">${esc(c.risk)}</span></td></tr>`).join("");
  $("#tab-expiry").innerHTML = `
    <h2>Expiry OCR / CV Extraction</h2>
    ${canWrite() ? `<div class="card">
      <form id="expiry-form" class="inline">
        <label>${esc(state.labels.batch || "Batch")}<select name="batch_id" required>${opts}</select></label>
        <label>Label Image<input type="file" name="file" accept="image/*" required /></label>
        <button class="primary" type="submit">Scan Expiry Date</button>
      </form>
      <div id="expiry-result" class="result-box hidden"></div>
    </div>` : '<p class="muted">Viewer role: expiry write actions are disabled.</p>'}
    <div class="card panel"><h3>Recent Expiry Scans</h3>
      <div class="table-wrap"><table><thead><tr><th>Batch</th><th>Status</th><th>Extracted Expiry</th><th>Confidence</th><th>Risk</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="6" class="muted">No scans yet</td></tr>'}</tbody></table></div></div>`;
  if ($("#expiry-form")) $("#expiry-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = e.target;
    if (state.uploading) return;
    const fd = new FormData(form);
    const batchId = fd.get("batch_id");
    const upload = new FormData();
    upload.append("file", fd.get("file"));
    state.uploading = true;
    setSubmitting(form, true, "Scanning...");
    try {
      const res = await api(`/api/batches/${batchId}/expiry-scan/`, { method: "POST", body: upload });
      const f = res.fixed_response;
      const box = $("#expiry-result");
      box.classList.remove("hidden");
      box.innerHTML = `<strong>Fixed API JSON</strong>
        <p>Status: ${esc(f.status)} · Confidence: ${esc(f.confidence)} · Expiry: ${esc(f.expiry_date || "none")} · Risk: <span class="${riskClass(res.risk.status)}">${esc(res.risk.status)}</span></p>
        <p>Source: ${esc(f.source_repo || "")}</p>
        ${f.evidence_image ? `<img src="${esc(evidenceUrl(f.evidence_image))}" alt="evidence" />` : ""}
        <p>Batch expiry now: ${esc(res.batch.expiry_date)} · Alerts created: ${esc((res.alerts_created || []).join(", ") || "none")}</p>`;
      toast("Expiry scan saved");
      renderTab("expiry");
    } catch (err) { toast(err.message, true); }
    finally { state.uploading = false; setSubmitting(form, false); }
  });
}

// ---------------------------------------------------------------------------
// Live camera: Quality + Expiry
// ---------------------------------------------------------------------------
function stopLive() {
  const l = state.live;
  l.epoch += 1;
  if (l.timer) { clearTimeout(l.timer); l.timer = null; }
  const wasKind = l.kind;
  l.running = false;
  l.kind = null;
  l.committed = false;
  l.committing = false;
  l.votes = [];
  l.votedDate = null;
  l.votedConfidence = 0;
  l.votedEvidence = "";
  l.lastResult = null;
  l.commitResult = null;
  if (l.stream) {
    try { l.stream.getTracks().forEach((t) => t.stop()); } catch {}
    l.stream = null;
  }
  document.querySelectorAll(".live-video").forEach((v) => { try { v.srcObject = null; } catch {} });
  if (wasKind === "quality") {
    const overlay = $("#live-quality-overlay");
    if (overlay) { overlay.className = "live-overlay"; overlay.textContent = "Camera not started"; }
    const startBtn = $("#live-quality-start");
    const stopBtn = $("#live-quality-stop");
    if (startBtn) startBtn.classList.remove("hidden");
    if (stopBtn) stopBtn.classList.add("hidden");
    const statusEl = $("#live-quality-status");
    if (statusEl) { statusEl.className = "muted"; statusEl.textContent = "Camera idle. Frames are sent every 1000 ms to the real CV service; results are not simulated."; }
  } else if (wasKind === "expiry") {
    const overlay = $("#live-expiry-overlay");
    if (overlay) { overlay.className = "live-overlay"; overlay.textContent = "Camera not started"; }
    const startBtn = $("#live-expiry-start");
    const stopBtn = $("#live-expiry-stop");
    if (startBtn) startBtn.classList.remove("hidden");
    if (stopBtn) stopBtn.classList.add("hidden");
    const commitBtn = $("#live-expiry-commit");
    if (commitBtn) { commitBtn.disabled = true; commitBtn.textContent = "Commit Voted Expiry"; commitBtn.classList.remove("hidden"); }
    const nextBtn = $("#live-expiry-scan-next");
    if (nextBtn) nextBtn.classList.add("hidden");
    const statusEl = $("#live-expiry-status");
    if (statusEl) { statusEl.className = "muted"; statusEl.textContent = "Camera idle. Frames are sent every 2000 ms. 3-frame voting; no simulated reads."; }
    const box = $("#live-expiry-commit-result");
    if (box) { box.classList.add("hidden"); box.innerHTML = ""; }
  }
}

async function renderLiveQuality() {
  const batches = await api("/api/batches/");
  const current = batches.some((b) => b.id === state.live.batchId) ? state.live.batchId : (batches[0]?.id || null);
  state.live.batchId = current;
  const opts = batches.map((b) => `<option value="${b.id}" ${b.id === current ? "selected" : ""}>${esc(b.asset_name)} — Batch ${esc(b.batch_no)} (exp ${esc(b.expiry_date)})</option>`).join("");
  const writable = canWrite();
  $("#tab-livequality").innerHTML = `
    <h2>Live Quality — Browser Camera (1000 ms frames)</h2>
    ${writable ? `<div class="card">
      <div class="live-controls">
        <label>${esc(state.labels.batch || "Batch")}<select id="live-quality-batch">${opts || '<option value="">No batches</option>'}</select></label>
        <button class="primary" id="live-quality-start" onclick="startLiveQuality()">Start Camera</button>
        <button class="secondary hidden" id="live-quality-stop" onclick="stopLive()">Stop Camera</button>
      </div>
      <p class="muted" id="live-quality-status">Camera idle. Frames are sent every 1000 ms to the real CV service; results are not simulated.</p>
      <div class="live-wrap">
        <video id="live-quality-video" class="live-video" autoplay playsinline muted></video>
        <div id="live-quality-overlay" class="live-overlay">Camera not started</div>
      </div>
      <div id="live-quality-log" class="result-box hidden"></div>
    </div>` : '<p class="muted">Viewer role: read-only. Live camera analysis and defect logging are disabled.</p>'}
  `;
  const sel = $("#live-quality-batch");
  if (sel) sel.addEventListener("change", () => { state.live.batchId = sel.value ? Number(sel.value) : null; });
}

async function renderLiveExpiry() {
  const batches = await api("/api/batches/");
  const current = batches.some((b) => b.id === state.live.batchId) ? state.live.batchId : (batches[0]?.id || null);
  state.live.batchId = current;
  const opts = batches.map((b) => `<option value="${b.id}" ${b.id === current ? "selected" : ""}>${esc(b.asset_name)} — Batch ${esc(b.batch_no)} (exp ${esc(b.expiry_date)})</option>`).join("");
  const writable = canWrite();
  $("#tab-liveexpiry").innerHTML = `
    <h2>Live Expiry — Browser Camera (2000 ms OCR frames, 3-frame voting)</h2>
    ${writable ? `<div class="card">
      <div class="live-controls">
        <label>${esc(state.labels.batch || "Batch")}<select id="live-expiry-batch">${opts || '<option value="">No batches</option>'}</select></label>
        <button class="primary" id="live-expiry-start" onclick="startLiveExpiry()">Start Camera</button>
        <button class="secondary hidden" id="live-expiry-stop" onclick="stopLive()">Stop Camera</button>
        <button class="primary" id="live-expiry-commit" disabled onclick="commitLiveExpiry()">Commit Voted Expiry</button>
        <button class="primary hidden" id="live-expiry-scan-next" onclick="scanNextLiveExpiry()">Scan Next Medicine</button>
      </div>
      <p class="muted" id="live-expiry-status">Camera idle. Frames are sent every 2000 ms. 3-frame voting; no simulated reads.</p>
      <div class="live-wrap">
        <video id="live-expiry-video" class="live-video" autoplay playsinline muted></video>
        <div id="live-expiry-overlay" class="live-overlay">Camera not started</div>
      </div>
      <div id="live-expiry-commit-result" class="result-box hidden"></div>
    </div>` : '<p class="muted">Viewer role: read-only. Live camera analysis and expiry commit are disabled.</p>'}
  `;
  const sel = $("#live-expiry-batch");
  if (sel) sel.addEventListener("change", () => {
    state.live.batchId = sel.value ? Number(sel.value) : null;
    state.live.votes = [];
    state.live.votedDate = null;
    const btn = $("#live-expiry-commit");
    if (btn) { btn.disabled = true; btn.textContent = "Commit Voted Expiry"; }
  });
}

function startLiveQuality() { startLive("quality"); }
function startLiveExpiry() { startLive("expiry"); }

async function startLive(kind) {
  if (!canWrite()) { toast("Viewer role is read-only", true); return; }
  stopLive();
  const l = state.live;
  const video = document.getElementById(kind === "quality" ? "live-quality-video" : "live-expiry-video");
  const statusEl = document.getElementById(kind === "quality" ? "live-quality-status" : "live-expiry-status");
  const overlay = document.getElementById(kind === "quality" ? "live-quality-overlay" : "live-expiry-overlay");
  if (!video) return;
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    if (statusEl) { statusEl.className = "error"; statusEl.textContent = "Camera API not available in this browser."; }
    return;
  }
  l.kind = kind;
  const startEpoch = l.epoch;
  try {
    if (statusEl) { statusEl.className = "muted"; statusEl.textContent = "Requesting camera permission..."; }
    const stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 } },
      audio: false,
    });
    if (l.kind !== kind || l.epoch !== startEpoch) { stream.getTracks().forEach((t) => t.stop()); return; }
    l.stream = stream;
    l.batchId = l.batchId || Number(document.getElementById(kind === "quality" ? "live-quality-batch" : "live-expiry-batch")?.value) || null;
    l.votes = [];
    l.votedDate = null;
    l.votedConfidence = 0;
    l.votedEvidence = "";
    l.committed = false;
    l.committing = false;
    l.commitResult = null;
    l.lastResult = null;
    l.streamId += 1;
    video.srcObject = stream;
    await video.play().catch(() => {});
    l.running = true;
    const startBtn = document.getElementById(kind === "quality" ? "live-quality-start" : "live-expiry-start");
    const stopBtn = document.getElementById(kind === "quality" ? "live-quality-stop" : "live-expiry-stop");
    if (startBtn) startBtn.classList.add("hidden");
    if (stopBtn) stopBtn.classList.remove("hidden");
    if (overlay) { overlay.className = "live-overlay"; overlay.textContent = "Analyzing live frame..."; }
    if (statusEl) { statusEl.className = "muted"; statusEl.textContent = `Camera live — analyzing every ${kind === "quality" ? 1000 : 2000} ms`; }
    if (kind === "expiry") {
      const nextBtn = $("#live-expiry-scan-next");
      if (nextBtn) nextBtn.classList.add("hidden");
      const commitBtn = $("#live-expiry-commit");
      if (commitBtn) { commitBtn.classList.remove("hidden"); commitBtn.disabled = true; commitBtn.textContent = "Commit Voted Expiry"; }
      const box = $("#live-expiry-commit-result");
      if (box) { box.classList.add("hidden"); box.innerHTML = ""; }
    }
    liveLoop(kind);
  } catch (err) {
    if (overlay) { overlay.className = "live-overlay review"; overlay.innerHTML = `<div class="live-status">CAMERA ERROR</div><div>${esc(err.message)}</div>`; }
    if (statusEl) { statusEl.className = "error"; statusEl.textContent = "Camera error: " + err.message; }
    toast("Camera unavailable: " + err.message, true);
  }
}

async function liveLoop(kind) {
  const l = state.live;
  if (!l.running || l.kind !== kind || l.committed) return;
  const loopEpoch = l.epoch;
  const streamId = l.streamId;
  const route = kind === "quality" ? "/api/live/quality/" : "/api/live/expiry/";
  const interval = kind === "quality" ? 1000 : 2000;
  const loopStart = performance.now();
  const stillActive = () => l.running && l.kind === kind && l.epoch === loopEpoch && l.streamId === streamId && !l.committed;
  try {
    const video = document.getElementById(kind === "quality" ? "live-quality-video" : "live-expiry-video");
    if (!video) throw new Error("Camera view not found");
    if (!video.videoWidth || !video.videoHeight) throw new Error("No camera frame available yet");
    if (!l.batchId) throw new Error("Select a batch first");
    const canvas = document.createElement("canvas");
    const scale = Math.min(1, 960 / video.videoWidth);
    canvas.width = Math.max(1, Math.round(video.videoWidth * scale));
    canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
    canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise((resolve, reject) => {
      canvas.toBlob((b) => (b ? resolve(b) : reject(new Error("Frame capture failed"))), "image/jpeg", 0.85);
    });
    if (!stillActive()) return;
    const fd = new FormData();
    fd.append("file", new File([blob], "live_frame.jpg", { type: "image/jpeg" }));
    fd.append("batch_id", String(l.batchId));
    fd.append("stream_id", String(streamId));
    const t0 = performance.now();
    const res = await api(route, { method: "POST", body: fd });
    if (!stillActive()) return;
    res.roundtrip_ms = Math.round(performance.now() - t0);
    if (kind === "quality") renderLiveQualityResult(res);
    else renderLiveExpiryResult(res);
  } catch (err) {
    if (stillActive()) {
      const statusEl = document.getElementById(kind === "quality" ? "live-quality-status" : "live-expiry-status");
      if (statusEl) { statusEl.className = "error"; statusEl.textContent = "Live error: " + err.message; }
      const overlay = document.getElementById(kind === "quality" ? "live-quality-overlay" : "live-expiry-overlay");
      if (overlay) { overlay.className = "live-overlay review"; overlay.innerHTML = `<div class="live-status">ERROR</div><div>${esc(err.message)}</div>`; }
    }
  } finally {
    if (stillActive()) {
      const elapsed = performance.now() - loopStart;
      l.timer = setTimeout(() => liveLoop(kind), Math.max(0, interval - elapsed));
    }
  }
}

function renderLiveQualityResult(res) {
  const overlay = $("#live-quality-overlay");
  if (!overlay) return;
  const label = res.label || (res.status === "pass" ? "PASS" : res.defect_detected ? "DEFECT" : "REVIEW");
  const conf = (Number(res.confidence || 0) * 100).toFixed(1);
  overlay.className = "live-overlay " + String(label).toLowerCase();
  overlay.innerHTML = `<div class="live-status">${esc(label)}</div>
    <div>Confidence: <strong>${esc(conf)}%</strong></div>
    <div>Latency: <strong>${esc(res.latency_ms)} ms</strong> (roundtrip ${esc(res.roundtrip_ms)} ms)</div>
    <div>Risk: ${esc(res.risk)}</div>
    <div>${res.defect_detected ? `Defect: ${esc(res.defect_type || "defect")}` : "No defect detected"}</div>
    ${res.logged ? `<div class="live-alert">Defect auto-logged (check #${esc(res.quality_check_id)})</div>` : ""}
    ${(res.alerts_created || []).length ? `<div class="live-alert">Alerts created: ${esc((res.alerts_created || []).join(", "))}</div>` : ""}`;
  const statusEl = $("#live-quality-status");
  if (statusEl) { statusEl.className = "muted"; statusEl.textContent = `Live: ${label} · ${conf}% · ${res.latency_ms} ms · batch #${res.batch_id}`; }
  if (res.logged) {
    const log = $("#live-quality-log");
    if (log) {
      log.classList.remove("hidden");
      log.innerHTML = `<strong>Defect auto-logged</strong> · check #${esc(res.quality_check_id)} · ${esc(res.defect_type || "defect")} · batch #${esc(res.batch_id)} · confidence ${esc(conf)}%`;
    }
    toast("Defect auto-logged for batch #" + res.batch_id, true);
  }
}

function renderLiveExpiryResult(res) {
  const l = state.live;
  if (l.committed) return;
  l.lastResult = res;
  l.votes.push({
    date: res.expiry_date || null,
    confidence: Number(res.confidence || 0),
    evidence_image: res.evidence_image || "",
    risk: res.risk || "",
  });
  if (l.votes.length > 3) l.votes.shift();
  const counts = {};
  l.votes.forEach((v) => { if (v.date) counts[v.date] = (counts[v.date] || 0) + 1; });
  let voted = null;
  let count = 0;
  if (l.votes.length === 3) {
    Object.entries(counts).forEach(([d, c]) => { if (c >= 2 && c > count) { voted = d; count = c; } });
  }
  l.votedDate = voted;
  if (voted) {
    const matching = l.votes.filter((v) => v.date === voted);
    l.votedConfidence = matching.reduce((a, b) => a + b.confidence, 0) / matching.length;
    l.votedEvidence = (matching[matching.length - 1] || {}).evidence_image || "";
  } else {
    l.votedConfidence = 0;
    l.votedEvidence = "";
  }
  const overlay = $("#live-expiry-overlay");
  if (overlay) {
    const risk = String(res.risk || "");
    const cls = risk.includes("Expired") ? "defect" : (risk.includes("Critical") || risk.includes("Expiring") || risk.includes("Review")) ? "review" : res.expiry_date ? "pass" : "review";
    overlay.className = "live-overlay " + cls;
    const daysText = (res.days_until_expiry === null || res.days_until_expiry === undefined) ? "n/a" : `${res.days_until_expiry} day(s)`;
    const voteText = l.votes.length < 3
      ? `Collecting frames ${l.votes.length}/3`
      : (voted ? `3-frame vote: ${voted} (${count}/3)` : "No majority in last 3 frames");
    overlay.innerHTML = `<div class="live-status">${res.expiry_date ? esc(res.expiry_date) : "NO DATE"}</div>
      <div>Days left: <strong>${esc(daysText)}</strong></div>
      <div>Risk: <strong>${esc(res.risk)}</strong></div>
      <div>Confidence: <strong>${(Number(res.confidence || 0) * 100).toFixed(1)}%</strong> · Latency: <strong>${esc(res.latency_ms)} ms</strong></div>
      <div>${esc(voteText)}</div>`;
  }
  const statusEl = $("#live-expiry-status");
  if (statusEl) { statusEl.className = "muted"; statusEl.textContent = `Live OCR: ${res.expiry_date || "no date"} · votes ${l.votes.length}/3 · ${res.latency_ms} ms`; }
  const commitBtn = $("#live-expiry-commit");
  if (commitBtn) {
    commitBtn.disabled = !(l.votedDate && canWrite());
    commitBtn.textContent = l.votedDate ? `Commit ${l.votedDate}` : "Commit Voted Expiry";
  }
}

async function commitLiveExpiry() {
  if (!canWrite()) { toast("Viewer role is read-only", true); return; }
  const l = state.live;
  if (l.committed || l.committing) return;
  if (!l.batchId || !l.votedDate) { toast("Need a 3-frame majority vote first", true); return; }
  const btn = $("#live-expiry-commit");
  l.committing = true;
  if (btn) { btn.disabled = true; btn.textContent = "Committing..."; }
  const commitToken = `b${l.batchId}-${l.votedDate}-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  const votesSnapshot = l.votes.map((v) => v.date || "none");
  try {
    const res = await api("/api/live/expiry/commit/", {
      method: "POST",
      body: {
        batch_id: l.batchId,
        expiry_date: l.votedDate,
        confidence: l.votedConfidence,
        evidence_image: l.votedEvidence,
        votes: votesSnapshot,
        commit_token: commitToken,
      },
    });
    // Freeze the camera loop before any further rendering: no more frames,
    // no more votes. Keep votes and the final overlay visible.
    l.committed = true;
    l.committing = false;
    l.running = false;
    l.epoch += 1;
    if (l.timer) { clearTimeout(l.timer); l.timer = null; }
    l.commitResult = res;
    renderLiveExpiryCommitted(res);
  } catch (err) {
    l.committing = false;
    toast(err.message, true);
    if (btn) { btn.disabled = !(l.votedDate && canWrite()); btn.textContent = l.votedDate ? `Commit ${l.votedDate}` : "Commit Voted Expiry"; }
  }
}

function renderLiveExpiryCommitted(res) {
  const l = state.live;
  const alerts = res.alerts || [];
  const riskStatus = (res.risk && res.risk.status) || res.batch?.risk_status || "";
  const expiryDate = res.batch?.expiry_date || l.votedDate;
  const days = res.days_until_expiry ?? res.batch?.days_until_expiry ?? res.risk?.days_to_expiry;
  const daysText = (days === null || days === undefined) ? "n/a" : `${days} day(s)`;
  const conf = (Number(l.votedConfidence || 0) * 100).toFixed(1);
  const voteCount = l.votes.filter((v) => v.date === l.votedDate).length;
  const voteText = l.votes.length === 3 ? `3-frame vote: ${l.votedDate} (${voteCount}/3)` : `${voteCount}/${l.votes.length}`;
  const createdIds = new Set(res.alerts_created || []);
  const alertText = alerts.length
    ? (alerts.some((a) => createdIds.has(a.id)) ? "Alert created in app: " : "Alert in app (no duplicate): ")
      + alerts.map((a) => `#${a.id} ${a.alert_type}`).join(", ")
    : (res.already_committed ? "Already committed earlier — no duplicate alert" : "No alert needed — check Alerts tab");
  const overlay = $("#live-expiry-overlay");
  if (overlay) {
    const risk = String(riskStatus || "");
    const cls = risk.includes("Expired") ? "defect" : (risk.includes("Critical") || risk.includes("Expiring") || risk.includes("Review")) ? "review" : "pass";
    overlay.className = "live-overlay " + cls;
    overlay.innerHTML = `<div class="live-status">${expiryDate ? esc(expiryDate) : "NO DATE"}</div>
      <div>Days left: <strong>${esc(daysText)}</strong></div>
      <div>Risk: <strong>${esc(riskStatus)}</strong></div>
      <div>Confidence: <strong>${esc(conf)}%</strong></div>
      <div>${esc(voteText)}</div>
      <div class="live-alert">Batch #${esc(res.batch?.id)} saved · expiry now ${esc(expiryDate)}</div>
      <div class="live-alert">${esc(alertText)}</div>
      <div>Camera loop stopped. Use Scan Next Medicine or Stop Camera.</div>`;
  }
  const box = $("#live-expiry-commit-result");
  if (box) {
    box.classList.remove("hidden");
    box.innerHTML = `<strong>Committed to batch #${esc(res.batch.id)}</strong>
      <div>Expiry now: ${esc(expiryDate)} · Days left: ${esc(daysText)} · Risk: <span class="${riskClass(riskStatus)}">${esc(riskStatus)}</span></div>
      <div>${esc(alertText)}</div>`;
  }
  const statusEl = $("#live-expiry-status");
  if (statusEl) { statusEl.className = "muted"; statusEl.textContent = `Committed: batch #${res.batch?.id} expiry ${expiryDate} · ${voteText} · camera loop stopped`; }
  const btn = $("#live-expiry-commit");
  if (btn) { btn.disabled = true; btn.classList.add("hidden"); }
  const nextBtn = $("#live-expiry-scan-next");
  if (nextBtn) nextBtn.classList.remove("hidden");
  const stopBtn = $("#live-expiry-stop");
  if (stopBtn) stopBtn.classList.remove("hidden");
  toast(alerts.length ? `Expiry committed. Alert(s): ${alerts.map((a) => a.alert_type).join(", ")}` : "Expiry committed");
}

function scanNextLiveExpiry() {
  if (!canWrite()) { toast("Viewer role is read-only", true); return; }
  // Fresh vote state and a new stream id; restart the expiry camera loop.
  state.live.votes = [];
  state.live.votedDate = null;
  state.live.votedConfidence = 0;
  state.live.votedEvidence = "";
  state.live.committed = false;
  state.live.committing = false;
  state.live.commitResult = null;
  startLiveExpiry();
}

// ---------------------------------------------------------------------------
// Temperature
// ---------------------------------------------------------------------------
async function renderTemperature() {
  const [units, readings] = await Promise.all([api("/api/storage-units/"), api("/api/sensors/")]);
  const unitOpts = units.map((u) => `<option value="${u.id}">${esc(u.name)} (${u.code}) — limits ${u.temp_min}..${u.temp_max}°C</option>`).join("");
  const rows = readings.slice(0, 20).map((r) => `<tr><td>${esc(r.storage_unit_name)}</td><td>${esc(r.value)} ${esc(r.unit)}</td>
    <td>${r.anomaly ? '<span class="risk risk-Expired">ANOMALY</span>' : '<span class="risk risk-Normal">Normal</span>'}</td>
    <td>${esc(r.risk)}</td><td>${esc(r.source)}</td><td>${esc(r.timestamp)}</td></tr>`).join("");
  $("#tab-temperature").innerHTML = `
    <h2>Temperature Anomaly Monitoring</h2>
    ${canWrite() ? `<div class="card">
      <form id="temp-form" class="inline">
        <label>${esc(state.labels.storage_unit || "Storage Unit")}<select name="storage_unit_id" required>${unitOpts}</select></label>
        <label>Temperature<input name="value" type="number" step="0.1" required placeholder="10.5" /></label>
        <label>Unit<select name="unit"><option value="C">°C</option><option value="F">°F</option></select></label>
        <button class="primary" type="submit">Record &amp; Check</button>
      </form>
      <div id="temp-result" class="result-box hidden"></div>
    </div>` : '<p class="muted">Viewer role: hardware calibration/record actions are disabled.</p>'}
    <div class="card panel"><h3>Recent Sensor Readings</h3>
      <div class="table-wrap"><table><thead><tr><th>${esc(state.labels.storage_unit || "Storage")}</th><th>Value</th><th>Flag</th><th>Risk</th><th>Source</th><th>Time</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="6" class="muted">No readings yet</td></tr>'}</tbody></table></div></div>`;
  if ($("#temp-form")) $("#temp-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const payload = {
      storage_unit_id: Number(fd.get("storage_unit_id")),
      value: Number(fd.get("value")), unit: fd.get("unit"),
    };
    try {
      const res = await api("/api/sensors/reading/", { method: "POST", body: payload });
      const box = $("#temp-result");
      box.classList.remove("hidden");
      box.innerHTML = `<pre>${esc(JSON.stringify(res.service_response, null, 2))}</pre>
        <p>Alerts created: ${esc((res.alerts_created || []).join(", ") || "none")}</p>`;
      toast(res.service_response.anomaly ? "Temperature anomaly detected!" : "Reading normal");
      renderTab("temperature");
    } catch (err) { toast(err.message, true); }
  });
}

// ---------------------------------------------------------------------------
// Real-time monitoring (SSE)
// ---------------------------------------------------------------------------
function renderMonitoring() {
  const token = state.token;
  const url = "/api/monitoring/stream/?token=" + encodeURIComponent(token);
  $("#tab-monitoring").innerHTML = `
    <h2>Real-time Monitoring (SSE)</h2>
    <div class="card"><span id="mon-stale" class="badge">Live</span> <span class="muted" id="mon-last">waiting for data…</span></div>
    <div class="card panel"><h3>Temperature (live)</h3><div id="mon-temp" class="muted">Unavailable</div></div>
    <div class="card panel"><h3>Inventory (live)</h3><div id="mon-inv" class="muted">Unavailable</div></div>
    <div class="card panel"><h3>Expiry Countdown (live)</h3><div id="mon-exp" class="muted">Unavailable</div></div>
    <div class="card panel"><h3>Alerts (live)</h3><div id="mon-alerts" class="muted">Unavailable</div></div>`;
  let lastEvent = Date.now();
  const staleEl = $("#mon-stale");
  const staleTimer = setInterval(() => {
    if (Date.now() - lastEvent > 15000) {
      staleEl.textContent = "Stale (>15s)";
      staleEl.className = "badge offline";
    }
  }, 1000);
  let es;
  try {
    es = new EventSource(url);
    state.monitoringES = es;
  } catch (e) {
    toast("EventSource not supported", true);
    clearInterval(staleTimer);
    return;
  }
  es.addEventListener("snapshot", (ev) => {
    lastEvent = Date.now();
    staleEl.textContent = "Live";
    staleEl.className = "badge";
    $("#mon-last").textContent = "last update " + new Date().toLocaleTimeString();
    let data;
    try { data = JSON.parse(ev.data); } catch { return; }
    // Temperature
    const temps = data.temperature || [];
    $("#mon-temp").innerHTML = temps.length ? `<table class="table"><thead><tr><th>Unit</th><th>Value</th><th>Flag</th><th>Time</th></tr></thead><tbody>` +
      temps.map((t) => `<tr><td>${esc(t.name||t.storage_unit)}</td><td>${t.value===null?"Unavailable":esc(t.value)+" "+esc(t.unit)}</td>`+
        `<td>${t.value===null?"Unavailable":(t.anomaly?'ANOMALY':'Normal')}</td><td>${t.timestamp?esc(t.timestamp):"Unavailable"}</td></tr>`).join("") + `</tbody></table>` : "Unavailable";
    // Inventory
    const inv = data.inventory || [];
    $("#mon-inv").innerHTML = inv.length ? `<table class="table"><thead><tr><th>Unit</th><th>Used</th><th>Capacity</th><th>Free</th></tr></thead><tbody>` +
      inv.map((i) => `<tr><td>${esc(i.name||i.storage_unit)}</td><td>${esc(i.used)}</td><td>${esc(i.capacity)}</td><td>${esc(i.free)}</td></tr>`).join("") + `</tbody></table>` : "Unavailable";
    // Expiry countdown
    const exp = data.expiry || [];
    $("#mon-exp").innerHTML = exp.length ? `<table class="table"><thead><tr><th>Batch</th><th>Expiry</th><th>Days left</th><th>Risk</th></tr></thead><tbody>` +
      exp.map((b) => `<tr><td>${esc(b.asset)} ${esc(b.batch_no)}</td><td>${b.expiry_date?esc(b.expiry_date):"Unavailable"}</td>`+
        `<td>${b.days_left===null?"Unavailable":esc(b.days_left)}</td><td>${esc(b.risk||"Unavailable")}</td></tr>`).join("") + `</tbody></table>` : "Unavailable";
    // Alerts
    const als = data.alerts || [];
    $("#mon-alerts").innerHTML = als.length ? `<table class="table"><thead><tr><th>ID</th><th>Type</th><th>Severity</th><th>Status</th><th>Message</th></tr></thead><tbody>` +
      als.map((a) => `<tr><td>#${a.id}</td><td>${esc(a.alert_type)}</td><td>${esc(a.severity)}</td><td>${esc(a.status)}</td><td>${esc(a.message)}</td></tr>`).join("") + `</tbody></table>` : "No alerts";
  });
  es.addEventListener("error", () => {
    staleEl.textContent = "Unavailable";
    staleEl.className = "badge offline";
    $("#mon-last").textContent = "stream error";
  });
  // cleanup hook
  const origStop = window.stopLive;
  // store timer on es for cleanup
  es._staleTimer = staleTimer;
}

// ---------------------------------------------------------------------------
// Alerts
// ---------------------------------------------------------------------------
async function renderAlerts() {
  const alerts = await api("/api/alerts/");
  const rows = alerts.map((a) => `
    <tr><td>#${a.id}</td><td>${esc(a.alert_type_display || a.alert_type)}</td><td>${esc(a.batch_label || "-")}</td>
    <td>${esc(a.message)}</td><td>${esc(a.severity)}</td>
    <td><span class="${riskClass(a.status)}">${esc(a.status)}</span></td>
    <td>${esc((a.channels || []).join(", "))}</td><td>${a.notified_email ? "Yes" : "No"}</td><td>${a.notified_slack ? "Yes" : "No"}</td><td>${a.notified_discord ? "Yes" : "No"}</td>
    <td>${esc(a.acknowledged_by_name || "-")}</td>
    <td>
      ${canWrite() && (a.status === "open" || a.status === "escalated") ? `<button class="small btn" onclick="ackAlert(${a.id})">Acknowledge</button>` : ""}
      ${canWrite() && a.status !== "escalated" ? `<button class="small secondary" onclick="escAlert(${a.id})">Escalate</button>` : ""}
    </td></tr>`).join("");
  $("#tab-alerts").innerHTML = `
    <h2>Alert Automation (LangGraph) — 30-day, 7-day, Expired, Quality, Temperature, Acknowledge, Escalation</h2>
    <div class="card">${canWrite() ? '<button class="primary" onclick="runAlerts()">Run Alert Automation Now</button>' : '<span class="muted">Viewer role: alert actions are disabled.</span>'}
      <span class="muted" style="margin-left:10px">Channels: dashboard + email (+ Slack/Discord if configured)</span></div>
    <div class="card panel"><div class="table-wrap"><table>
      <thead><tr><th>ID</th><th>Type</th><th>${esc(state.labels.batch || "Batch")}</th><th>Message</th><th>Severity</th>
      <th>Status</th><th>Channels</th><th>Email</th><th>Slack</th><th>Discord</th><th>Ack By</th><th>Actions</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="12" class="muted">No alerts</td></tr>'}</tbody></table></div></div>`;
}
async function runAlerts() {
  try { const r = await api("/api/alerts/run/", { method: "POST" }); toast(`Created ${r.result.created.length} alert(s)`); renderAlerts(); }
  catch (err) { toast(err.message, true); }
}
async function ackAlert(id) {
  try { await api(`/api/alerts/${id}/acknowledge/`, { method: "POST" }); toast("Alert acknowledged"); renderAlerts(); }
  catch (err) { toast(err.message, true); }
}
async function escAlert(id) {
  try { await api(`/api/alerts/${id}/escalate/`, { method: "POST" }); toast("Alert escalated"); renderAlerts(); }
  catch (err) { toast(err.message, true); }
}

// ---------------------------------------------------------------------------
// Retraining loop (Admin)
// ---------------------------------------------------------------------------
async function renderRetrain() {
  if (!isAdmin()) {
    $("#tab-retrain").innerHTML = "<h2>Retraining</h2><div class=\"card error\">Admin role required</div>";
    return;
  }
  const [datasets, models] = await Promise.all([api("/api/datasets/"), api("/api/models/")]);
  const dsRows = datasets.map((d) => `<tr><td>${d.id}</td><td>${esc(d.name)}</td><td>${esc(d.kind)}</td>
    <td>${esc(d.version)}</td><td>${esc(d.rows)}</td><td>${esc(d.status)}</td>
    <td>${esc(d.checksum.slice(0, 12))}</td>
    <td><button class="small btn" onclick="trainDataset(${d.id})">Train</button></td></tr>`).join("");
  const mvRows = models.map((m) => `<tr><td>${m.id}</td><td>${esc(m.kind)}</td><td>${esc(m.name)}</td>
    <td>${esc(m.version)}</td><td>${esc(m.algorithm)}</td><td>${esc(m.status)}${m.is_active ? " ★" : ""}</td>
    <td><code>${esc(JSON.stringify(m.metrics))}</code></td>
    <td><button class="small secondary" onclick="runModel(${m.id})">Run algo</button>
        <button class="small btn" onclick="activateModel(${m.id})">Activate</button></td></tr>`).join("");
  $("#tab-retrain").innerHTML = `
    <h2>Admin Retraining Loop — Upload → Dataset Version → Train → Run → Activate</h2>
    <div class="card">
      <h3>1. Upload new dataset</h3>
      <form id="dataset-form" class="inline">
        <label>Name<input name="name" required placeholder="pill-defect-batch1" /></label>
        <label>Kind<select name="kind"><option value="quality">quality (ZIP: good/ & defect/ images or labels.csv)</option>
          <option value="temperature">temperature (CSV: timestamp,value)</option></select></label>
        <label>File<input type="file" name="file" required /></label>
        <button class="primary" type="submit">Upload Dataset</button>
      </form>
    </div>
    <div class="card panel"><h3>2. Dataset Versions</h3>
      <div class="table-wrap"><table><thead><tr><th>ID</th><th>Name</th><th>Kind</th><th>Version</th><th>Rows</th><th>Status</th><th>SHA256</th><th>Step 3</th></tr></thead>
      <tbody>${dsRows || '<tr><td colspan="8" class="muted">No datasets uploaded</td></tr>'}</tbody></table></div></div>
    <div class="card panel"><h3>4–5. Model Versions</h3>
      <div class="table-wrap"><table><thead><tr><th>ID</th><th>Kind</th><th>Name</th><th>Version</th><th>Algorithm</th><th>Status</th><th>Metrics</th><th>Actions</th></tr></thead>
      <tbody>${mvRows || '<tr><td colspan="8" class="muted">No models trained yet</td></tr>'}</tbody></table></div></div>`;
  $("#dataset-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try { await api("/api/retrain/datasets/", { method: "POST", body: fd }); toast("Dataset uploaded"); renderRetrain(); }
    catch (err) { toast(err.message, true); }
  });
}
async function trainDataset(id) {
  try { const r = await api(`/api/retrain/datasets/${id}/train/`, { method: "POST" }); toast("Trained " + r.model.name); renderRetrain(); }
  catch (err) { toast(err.message, true); }
}
async function runModel(id) {
  try { const r = await api(`/api/models/${id}/run/`, { method: "POST" }); toast("Evaluated: " + JSON.stringify(r.model.metrics.evaluation)); renderRetrain(); }
  catch (err) { toast(err.message, true); }
}
async function activateModel(id) {
  try { const r = await api(`/api/models/${id}/activate/`, { method: "POST" }); toast("Activated " + r.model.name); renderRetrain(); }
  catch (err) { toast(err.message, true); }
}

// ---------------------------------------------------------------------------
// Reports + replenishment
// ---------------------------------------------------------------------------
async function renderReports() {
  const rep = await api("/api/replenishment/");
  const rows = rep.items.map((r) => `<tr><td>${esc(r.sku_id)}</td><td>${esc(r.product_name)}</td>
    <td>${esc(r.current_stock)}</td><td>${esc(r.reorder_point)}</td><td>${esc(r.safety_stock)}</td>
    <td>${esc(r.optimal_order_qty)}</td><td>${esc(r.estimated_cost)}</td>
    <td><span class="${riskClass(r.priority === "CRITICAL" ? "Expired" : r.priority === "HIGH" ? "Critical" : "Normal")}">${esc(r.priority)}</span></td>
    <td>${esc(r.status)}</td></tr>`).join("");
  $("#tab-reports").innerHTML = `
    <h2>Reports (PDF / CSV) &amp; Inventory Replenishment</h2>
    <div class="card">
      <button class="btn" onclick="downloadReport('/api/reports/expiry/?output=pdf','expiry_report.pdf')">Expiry Report PDF</button>
      <button class="secondary" onclick="downloadReport('/api/reports/expiry/?output=csv','expiry_report.csv')">Expiry Report CSV</button>
      <button class="btn" onclick="downloadReport('/api/reports/inventory/?output=pdf','inventory_report.pdf')">Inventory Report PDF</button>
      <button class="secondary" onclick="downloadReport('/api/reports/inventory/?output=csv','inventory_report.csv')">Inventory Report CSV</button>
      <span class="muted" style="margin-left:8px">Source: ${esc(rep.source)}</span>
    </div>
    <div class="card panel"><h3>Replenishment Recommendations</h3>
      <div class="table-wrap"><table><thead><tr><th>SKU</th><th>Product</th><th>Stock</th><th>Reorder Point</th>
      <th>Safety Stock</th><th>Order Qty</th><th>Est. Cost</th><th>Priority</th><th>Status</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="9" class="muted">No recommendations</td></tr>'}</tbody></table></div></div>`;
}
async function downloadReport(url, filename) {
  try {
    const resp = await fetch(url, { headers: { Authorization: "Token " + state.token } });
    if (!resp.ok) throw new Error("Download failed: " + resp.status);
    const blob = await resp.blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
  } catch (err) { toast(err.message, true); }
}

// ---------------------------------------------------------------------------
// Audit + Industry
// ---------------------------------------------------------------------------
async function renderAudit() {
  const logs = await api("/api/audit-logs/");
  const rows = logs.slice(0, 100).map((l) => `<tr><td>${esc(l.timestamp)}</td><td>${esc(l.username || "system")}</td>
    <td>${esc(l.action)}</td><td>${esc(l.model_name)}</td><td>${esc(l.object_id)}</td>
    <td>${esc(l.object_repr)}</td><td>${esc(l.details)}</td></tr>`).join("");
  $("#tab-audit").innerHTML = `<h2>Centralized Audit Log</h2>
    <div class="card"><div class="table-wrap"><table><thead><tr><th>Time</th><th>User</th><th>Action</th><th>Model</th>
    <th>ID</th><th>Object</th><th>Details</th></tr></thead><tbody>${rows || '<tr><td colspan="7" class="muted">No audit entries</td></tr>'}</tbody></table></div></div>`;
}

async function renderIndustry() {
  if (!isAdmin()) {
    $("#tab-industry").innerHTML = "<h2>Industry Config</h2><div class=\"card error\">Admin role required</div>";
    return;
  }
  const list = await api("/api/industries/");
  const rows = list.map((i) => `<tr><td><strong>${esc(i.name)}</strong>${i.is_active ? ' <span class="risk risk-Normal">ACTIVE</span>' : ""}</td>
    <td>${esc(i.description)}</td>
    <td><code>${esc(JSON.stringify(i.labels))}</code></td>
    <td><code>${esc(JSON.stringify(i.rules))}</code></td>
    <td><button class="small btn" onclick="activateIndustry(${i.id})">Activate</button></td></tr>`).join("");
  $("#tab-industry").innerHTML = `<h2>Industry Configuration — changes labels &amp; rules, same core code</h2>
    <div class="card"><div class="table-wrap"><table><thead><tr><th>Industry</th><th>Description</th><th>Labels</th><th>Rules</th><th>Action</th></tr></thead>
    <tbody>${rows}</tbody></table></div></div>`;
}
async function activateIndustry(id) {
  try {
    const r = await api(`/api/industries/${id}/activate/`, { method: "POST" });
    state.labels = r.labels;
    state.rules = r.rules;
    state.industry = r.active;
    localStorage.setItem("sm_industry", r.active.name);
    enterApp();
    toast("Industry switched to " + r.active.name);
    renderIndustry();
  } catch (err) { toast(err.message, true); }
}

boot();
