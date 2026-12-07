/* SPPG CCTV Gateway — self-service frontend (single device, on-device panel). */
"use strict";

const $ = (id) => document.getElementById(id);
const val = (id) => ($(id) ? $(id).value.trim() : "");
const intVal = (id, dflt) => {
  const n = parseInt(val(id), 10);
  return Number.isFinite(n) ? n : dflt;
};

let localSite = null;
let configured = false;
let currentStep = 0;
let ws = null;
let allChannels = [];
let activePublicKey = null; // shown after generate keypair

// --------------------------------------------------------------------------- //
// Helpers
// --------------------------------------------------------------------------- //

async function api(path, opts = {}) {
  // Cache-bust GETs and force no-store so the SPA never serves stale state
  // (e.g. a previously "configured:false" /api/local response).
  const sep = path.includes("?") ? "&" : "?";
  const url = (opts.method || "GET") === "GET" ? path + sep + "_=" + Date.now() : path;
  const res = await fetch(url, {
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).detail || msg; } catch (e) { /* ignore */ }
    throw new Error(msg);
  }
  return res.json();
}

function toast(msg) {
  const t = $("toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.add("hidden"), 8000);
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

function showView(name) {
  $("view-wizard").classList.toggle("hidden", name !== "wizard");
  $("view-dashboard").classList.toggle("hidden", name !== "dashboard");
  $("btnEditConfig").classList.toggle("hidden", !configured || name !== "dashboard");
  if (name !== "dashboard") stopStreams();
}

function badge(status) {
  const cls = ["up", "deployed"].includes(status) ? "up"
    : ["down", "error"].includes(status) ? "down" : "unknown";
  return `<span class="badge ${cls}">${esc(status || "unknown")}</span>`;
}

function fmtTs(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  return isNaN(d) ? "—" : d.toLocaleString();
}

// --------------------------------------------------------------------------- //
// Wizard
// --------------------------------------------------------------------------- //

function resetWizard(prefill) {
  currentStep = 0;
  activePublicKey = null;
  $("wizardTitle").textContent = prefill
    ? "Ubah Konfigurasi Perangkat"
    : "Selamat Datang — Konfigurasi Perangkat";
  // clear
  ["f_nama_lokasi","f_ip_dvr","f_subnet_lan","f_wg_address","f_wg_server_endpoint",
   "f_wg_server_public_key","f_wg_private_key","f_openvpn_config","f_dvr_admin_password"]
    .forEach((id) => $(id).value = "");
  ["f_port_onvif"].forEach((id) => $(id).value = "80");
  ["f_port_rtsp"].forEach((id) => $(id).value = "554");
  ["f_port_sdk"].forEach((id) => $(id).value = "8000");
  ["f_lan_interface"].forEach((id) => $(id).value = "eth0");
  ["f_dvr_admin_username"].forEach((id) => $(id).value = "admin");
  ["f_dvr_brand"].forEach((id) => $(id).value = "hikvision");
  ["f_wg_allowed_ips"].forEach((id) => $(id).value = "0.0.0.0/0");
  ["f_wg_persistent_keepalive"].forEach((id) => $(id).value = "25");
  document.querySelector('input[name="vpn_type"][value="wireguard"]').checked = true;
  document.querySelector('input[name="wg_mode"][value="generate"]').checked = true;
  syncVpnPanel();
  if (prefill && localSite) prefillFromSite(localSite);
  // "Tindakan" (Verify/Reset) hanya tampil saat rekonfigurasi, bukan first-boot.
  $("wizardActions").classList.toggle("hidden", !prefill);
  renderSteps();
}

function prefillFromSite(s) {
  $("f_nama_lokasi").value = s.nama_lokasi || "";
  $("f_ip_dvr").value = s.ip_dvr || "";
  $("f_dvr_brand").value = s.dvr_brand || "hikvision";
  $("f_port_onvif").value = s.port_onvif ?? 80;
  $("f_port_rtsp").value = s.port_rtsp ?? 554;
  $("f_port_sdk").value = s.port_sdk ?? 8000;
  $("f_subnet_lan").value = s.subnet_lan || "";
  $("f_lan_interface").value = s.lan_interface || "eth0";
  $("f_dvr_admin_username").value = "admin";
  const vt = s.vpn_type === "openvpn" ? "openvpn" : "wireguard";
  document.querySelector(`input[name="vpn_type"][value="${vt}"]`).checked = true;
  $("f_wg_address").value = s.wg_address || "";
  $("f_wg_server_endpoint").value = s.wg_server_endpoint || "";
  $("f_wg_server_public_key").value = s.wg_server_public_key || "";
  $("f_wg_allowed_ips").value = s.wg_allowed_ips || "0.0.0.0/0";
  $("f_wg_persistent_keepalive").value = s.wg_persistent_keepalive ?? 25;
  syncVpnPanel();
}

function getWgMode() {
  return document.querySelector('input[name="wg_mode"]:checked').value;
}
function getVpnType() {
  return document.querySelector('input[name="vpn_type"]:checked').value;
}
function syncVpnPanel() {
  const wg = getVpnType() === "wireguard";
  $("wg-panel").classList.toggle("hidden", !wg);
  $("ovpn-panel").classList.toggle("hidden", wg);
  $("wg-paste-row").classList.toggle("hidden", getWgMode() !== "paste");
}

function renderSteps() {
  document.querySelectorAll(".steps li").forEach((li) => {
    const n = parseInt(li.dataset.step, 10);
    li.classList.toggle("active", n === currentStep);
    li.classList.toggle("done", n < currentStep);
  });
  document.querySelectorAll(".step-panel").forEach((p) => p.classList.add("hidden"));
  $(`step-${currentStep}`).classList.remove("hidden");
  $("btnBack").classList.toggle("hidden", currentStep === 0);
  $("btnNext").classList.toggle("hidden", currentStep === 2);
  $("btnDeploy").classList.toggle("hidden", currentStep !== 2);
  if (currentStep === 2) renderReview();
}

function goStep(n) {
  if (n > currentStep && !validateStep(currentStep)) return;
  currentStep = n;
  renderSteps();
}

function validateStep(n) {
  if (n === 0) {
    if (!val("f_ip_dvr")) { toast("IP DVR wajib diisi"); return false; }
  }
  if (n === 1) {
    if (getVpnType() === "wireguard") {
      if (getWgMode() === "paste" && !val("f_wg_private_key")) { toast("Private key WG wajib (mode paste)"); return false; }
    } else if (!val("f_openvpn_config")) {
      toast("Konfigurasi OpenVPN wajib diisi"); return false;
    }
  }
  return true;
}

function collectForm() {
  const secrets = {};
  if (val("f_dvr_admin_username")) secrets.dvr_admin_username = val("f_dvr_admin_username");
  if (val("f_dvr_admin_password")) secrets.dvr_admin_password = val("f_dvr_admin_password");
  const vpnType = getVpnType();
  if (vpnType === "wireguard") {
    if (getWgMode() === "paste" && val("f_wg_private_key")) secrets.wg_private_key = val("f_wg_private_key");
  } else if (val("f_openvpn_config")) {
    secrets.openvpn_config = val("f_openvpn_config");
  }
  return {
    nama_lokasi: val("f_nama_lokasi") || "Lokasi SPPG",
    ip_dvr: val("f_ip_dvr"),
    dvr_brand: val("f_dvr_brand") || "hikvision",
    port_onvif: intVal("f_port_onvif", 80),
    port_rtsp: intVal("f_port_rtsp", 554),
    port_sdk: intVal("f_port_sdk", 8000),
    subnet_lan: val("f_subnet_lan"),
    lan_interface: val("f_lan_interface") || "eth0",
    vpn_type: vpnType,
    wg_address: val("f_wg_address"),
    wg_server_endpoint: val("f_wg_server_endpoint"),
    wg_server_public_key: val("f_wg_server_public_key"),
    wg_allowed_ips: val("f_wg_allowed_ips") || "0.0.0.0/0",
    wg_persistent_keepalive: intVal("f_wg_persistent_keepalive", 25),
    secrets,
  };
}

function redact(s) { return s ? "••••••" : "(kosong)"; }

function renderReview() {
  const p = collectForm();
  const lines = [];
  lines.push("DVR & LOKASI");
  lines.push(`  Lokasi        : ${p.nama_lokasi}`);
  lines.push(`  IP DVR        : ${p.ip_dvr}`);
  lines.push(`  Merek DVR     : ${p.dvr_brand}`);
  lines.push(`  Port          : ONVIF ${p.port_onvif} / RTSP ${p.port_rtsp} / SDK ${p.port_sdk}`);
  lines.push(`  Subnet LAN    : ${p.subnet_lan || "(tidak diisi)"}  (iface ${p.lan_interface})`);
  lines.push(`  Admin DVR     : ${p.secrets.dvr_admin_username || "admin"} / ${redact(p.secrets.dvr_admin_password)}`);
  lines.push("");
  lines.push("VPN");
  lines.push(`  Jenis         : ${p.vpn_type}`);
  if (p.vpn_type === "wireguard") {
    lines.push(`  Keypair       : ${getWgMode() === 'generate' ? 'generate otomatis' : 'paste'}`);
    lines.push(`  Tunnel IP     : ${p.wg_address || "(belum diisi)"}`);
    lines.push(`  Endpoint      : ${p.wg_server_endpoint || "(belum diisi)"}`);
    lines.push(`  Public key pusat: ${p.wg_server_public_key || "(belum diisi)"}`);
    lines.push(`  AllowedIPs    : ${p.wg_allowed_ips}  (keepalive ${p.wg_persistent_keepalive}s)`);
  } else {
    lines.push(`  .ovpn         : ${p.secrets.openvpn_config ? "tersedia" : "(kosong)"}`);
  }
  $("reviewSummary").textContent = lines.join("\n");
  $("reviewKeypair").classList.add("hidden");
}

async function submitWizard() {
  if (!validateStep(currentStep)) return;
  const payload = collectForm();

  // 1) save config
  const site = await api("/api/local/config", { method: "POST", body: JSON.stringify(payload) });

  // 2) generate keypair (wireguard + generate mode)
  if (payload.vpn_type === "wireguard" && getWgMode() === "generate") {
    const r = await api("/api/sites/local/generate-wg-keypair", { method: "POST" });
    activePublicKey = r.public_key;
    const kp = $("reviewKeypair");
    kp.classList.remove("hidden");
    kp.innerHTML = `Public key perangkat (kirim ke BGN):<br>${esc(activePublicKey)}`;
  }

  // 3) deploy
  await api("/api/sites/local/deploy", { method: "POST" });
  toast("Konfigurasi tersimpan & Deploy dimulai…");
  localSite = await api("/api/sites/local");
  configured = true;
  showView("dashboard");
  loadDashboard();
}

// --------------------------------------------------------------------------- //
// Dashboard
// --------------------------------------------------------------------------- //

async function loadDashboard() {
  const info = await api("/api/local");
  localSite = info.site;
  configured = info.configured;
  renderPills(info.site, info.status);
  renderSummary(info.site);
  renderVerifyResults(info.site ? info.site.verify_results || [] : []);
  await loadUrls();
  await loadChannels();
  connectLogWS();
}

function renderPills(site, status) {
  const tunnel = site ? site.status_tunnel : "unknown";
  const dvr = site ? site.status_dvr : "unknown";
  $("statusPills").innerHTML = [
    `<span class="pill ${tunnel === 'up' ? 'ok' : 'bad'}">Tunnel: ${esc(tunnel)}</span>`,
    `<span class="pill ${dvr === 'up' ? 'ok' : 'bad'}">DVR: ${esc(dvr)}</span>`,
    `<span class="pill">Channel: ${allChannels.length || 0}</span>`,
  ].join("");
}

function renderSummary(site) {
  if (!site) { $("siteSummary").innerHTML = "<em>Belum dikonfigurasi.</em>"; return; }
  $("siteSummary").innerHTML = [
    ["Lokasi", site.nama_lokasi],
    ["DVR", site.ip_dvr],
    ["Merek", site.dvr_brand || "hikvision"],
    ["Port", `${site.port_onvif}/${site.port_rtsp}/${site.port_sdk}`],
    ["VPN", `${site.vpn_type} (${site.vpn_interface})`],
    ["Tunnel IP", site.wg_address || "—"],
    ["Endpoint pusat", site.wg_server_endpoint || "—"],
    ["Interface LAN", site.lan_interface],
    ["Subnet LAN", site.subnet_lan || "—"],
    ["Terakhir deploy", fmtTs(site.last_deploy)],
    ["Terakhir verify", fmtTs(site.last_verify)],
  ].map(([k, v]) => `<div class="meta"><div class="k">${esc(k)}</div><div class="v">${esc(v)}</div></div>`).join("");
}

function renderVerifyResults(results) {
  const box = $("verifyResults");
  if (!results || !results.length) { box.innerHTML = "<em>Belum ada verifikasi.</em>"; return; }
  box.innerHTML = results.map((r) => {
    const cls = r.status === "PASS" ? "pass" : r.status === "SKIP" ? "skip" : "fail";
    const mark = r.status === "PASS" ? "✓" : r.status === "SKIP" ? "−" : "✗";
    return `<div class="vitem ${cls}">${mark} ${esc(r.name)}${r.detail ? ` — ${esc(r.detail)}` : ""}</div>`;
  }).join("");
}

async function loadUrls() {
  try {
    const u = await api("/api/sites/local/camera/urls");
    const rows = [];
    if (u.vpn_tunnel_ip) {
      rows.push(["RTSP — via VPN", u.rtsp_vpn]);
      rows.push(["ONVIF — via VPN", u.onvif_vpn]);
    } else {
      rows.push(["RTSP — via VPN", "(isi Tunnel IP di konfigurasi)"]);
    }
    rows.push(["RTSP — LAN langsung", u.rtsp]);
    rows.push(["ONVIF — LAN langsung", u.onvif]);
    $("urlBox").innerHTML = rows.map(([k, v]) =>
      `<div class="row"><span class="k">${esc(k)}</span><span class="v">${esc(v)}</span>` +
      (v.startsWith("(") ? "" : `<button class="small" data-copy="${esc(v)}">Copy</button>`) +
      `</div>`).join("");
    document.querySelectorAll("[data-copy]").forEach((b) =>
      b.addEventListener("click", () => navigator.clipboard.writeText(b.dataset.copy).then(() => toast("Disalin"))));
  } catch (e) {
    $("urlBox").innerHTML = `<em>gagal memuat URL: ${esc(e.message)}</em>`;
  }
}

async function loadChannels() {
  try {
    allChannels = await api("/api/sites/local/camera/channels");
  } catch (e) {
    allChannels = [];
    toast("gagal memuat channel: " + e.message);
  }
  renderPills(localSite, {});
  renderCameraGrid();
}

function streamUrl(ch, sub, fps) {
  return `/api/sites/local/camera/stream.mjpg?ch=${ch}&sub=${sub}&fps=${fps}&t=${Date.now()}`;
}

function snapshotUrl(ch, sub) {
  return `/api/sites/local/camera/snapshot?ch=${ch}&sub=${sub}&t=${Date.now()}`;
}

// Dashboard grid uses lightweight snapshot thumbnails (not live MJPEG) so the
// page stays fast and never exhausts the browser's per-host connection limit.
// Live MJPEG is reserved for fullscreen / TV-wall views.
const THUMB_INTERVAL = 3000;
let thumbTimer = null;

function renderCameraGrid() {
  const filter = $("camFilter").value;
  const channels = allChannels.filter((c) => filter === "all" || c.sub === 0);
  const grid = $("camGrid");
  if (!channels.length) { grid.innerHTML = "<em>Tidak ada channel terdeteksi.</em>"; stopThumbs(); return; }
  grid.innerHTML = channels.map((c) => `
    <div class="cam-tile" data-ch="${esc(c.ch)}" data-sub="${esc(c.sub)}" data-name="${esc(c.name)}">
      <div class="tile-head">
        <span class="nm">${esc(c.id)} — ${esc(c.name)}</span>
        <div class="tile-actions">
          <button class="small" data-rtsp-ch="${esc(c.ch)}" data-rtsp-sub="${esc(c.sub)}">Copy RTSP</button>
          <button class="small" data-fullscreen-ch="${esc(c.ch)}" data-fullscreen-sub="${esc(c.sub)}">⛶</button>
        </div>
      </div>
      <img src="${snapshotUrl(c.ch, c.sub)}" data-ch-img="${esc(c.ch)}" data-sub-img="${esc(c.sub)}" alt="${esc(c.id)}">
    </div>`).join("");

  document.querySelectorAll("[data-rtsp-ch]").forEach((b) =>
    b.addEventListener("click", (e) => { e.stopPropagation(); copyChannelRtsp(b.dataset.rtspCh, b.dataset.rtspSub); }));
  document.querySelectorAll("[data-fullscreen-ch]").forEach((b) =>
    b.addEventListener("click", (e) => { e.stopPropagation(); openFullscreen(b.dataset.fullscreenCh, b.dataset.fullscreenSub); }));
  document.querySelectorAll(".cam-tile").forEach((t) =>
    t.addEventListener("click", () => openFullscreen(t.dataset.ch, t.dataset.sub, t.dataset.name)));
  startThumbs();
}

function refreshThumbs() {
  document.querySelectorAll(".cam-tile img[data-ch-img]").forEach((img) => {
    img.src = snapshotUrl(img.dataset.chImg, img.dataset.subImg);
  });
}

function startThumbs() {
  stopThumbs();
  thumbTimer = setInterval(refreshThumbs, THUMB_INTERVAL);
}

function stopThumbs() {
  if (thumbTimer) { clearInterval(thumbTimer); thumbTimer = null; }
}

// --------------------------------------------------------------------------- //
// Fullscreen single camera + TV wall
// --------------------------------------------------------------------------- //

let fullscreenCh = null;
let fullscreenSub = null;

function findChannel(ch, sub) {
  return allChannels.find((c) => c.ch === Number(ch) && c.sub === Number(sub))
    || { id: `ch${ch}`, name: `Camera ${ch}`, ch: Number(ch), sub: Number(sub) };
}

function openFullscreen(ch, sub, name) {
  const c = findChannel(ch, sub);
  fullscreenCh = c.ch;
  fullscreenSub = c.sub;
  $("camModalTitle").textContent = `${c.id} — ${c.name || name || c.id}`;
  $("camModalImg").src = streamUrl(c.ch, c.sub, 3);
  $("camModal").classList.remove("hidden");
  document.body.style.overflow = "hidden";
}

function closeFullscreen() {
  fullscreenCh = null;
  fullscreenSub = null;
  $("camModalImg").src = "";
  $("camModal").classList.add("hidden");
  document.body.style.overflow = "";
}

function enterTvWall() {
  const channels = allChannels.filter((c) => c.sub === 0);
  if (!channels.length) { toast("Tidak ada channel untuk ditampilkan."); return; }
  // CCTV-style layout: 1 -> 1x1, 2 -> 1x2, 3-4 -> 2x2, 5-9 -> 3x3, 10-16 -> 4x4.
  const n = channels.length;
  const cols = n <= 1 ? 1 : n === 2 ? 2 : n <= 4 ? 2 : n <= 9 ? 3 : 4;
  $("tvWallGrid").style.gridTemplateColumns = `repeat(${cols}, 1fr)`;
  $("tvWallGrid").innerHTML = channels.map((c) => `
    <div class="tv-cell" data-ch="${esc(c.ch)}" data-sub="${esc(c.sub)}">
      <img src="${streamUrl(c.ch, c.sub, 2)}" alt="${esc(c.id)}">
      <span class="tv-label">${esc(c.id)} — ${esc(c.name)}</span>
    </div>`).join("");
  $("tvWall").classList.remove("hidden");
  document.body.style.overflow = "hidden";
}

function exitTvWall() {
  $("tvWallGrid").innerHTML = "";
  $("tvWall").classList.add("hidden");
  document.body.style.overflow = "";
}

async function copyChannelRtsp(ch, sub) {
  try {
    const r = await api(`/api/sites/local/camera/rtsp?ch=${ch}&sub=${sub}`);
    navigator.clipboard.writeText(r.url).then(() => toast(`RTSP ch${ch} disalin`));
  } catch (e) { toast("gagal: " + e.message); }
}

function stopStreams() {
  stopThumbs();
  document.querySelectorAll(".cam-tile img").forEach((img) => { img.src = ""; });
  if (!document.getElementById("camModal").classList.contains("hidden")) closeFullscreen();
  if (!document.getElementById("tvWall").classList.contains("hidden")) exitTvWall();
}

// --------------------------------------------------------------------------- //
// Log / verify live
// --------------------------------------------------------------------------- //

function terminalLine(stream, line) {
  const t = $("terminal");
  const span = document.createElement("span");
  span.className = "tline " + (stream || "out");
  span.textContent = line;
  t.appendChild(span);
  t.scrollTop = t.scrollHeight;
}

function connectLogWS() {
  if (ws) { ws.onclose = null; ws.close(); }
  $("terminal").innerHTML = "";
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws/logs/local`);
  ws.onmessage = (ev) => {
    try {
      const m = JSON.parse(ev.data);
      terminalLine(m.stream, m.line);
      if (m.stream === "ok" && /Verify selesai|Deploy selesai/.test(m.line)) {
        refreshAfterJob();
      }
    } catch (e) { /* ignore */ }
  };
}

async function refreshAfterJob() {
  const info = await api("/api/local");
  localSite = info.site;
  configured = info.configured;
  renderPills(info.site, info.status);
  renderSummary(info.site);
  renderVerifyResults(info.site ? info.site.verify_results || [] : []);
}

// --------------------------------------------------------------------------- //
// Wiring
// --------------------------------------------------------------------------- //

$("btnEditConfig").addEventListener("click", () => { resetWizard(true); showView("wizard"); });
$("btnBack").addEventListener("click", () => goStep(currentStep - 1));
$("btnNext").addEventListener("click", () => goStep(currentStep + 1));
$("btnDeploy").addEventListener("click", submitWizard);

$("btnVerifyWizard").addEventListener("click", async () => {
  await api("/api/sites/local/verify", { method: "POST" });
  toast("Verify dimulai…");
});
$("btnResetWizard").addEventListener("click", async () => {
  const a = confirm("Reset total perangkat? VPN akan dimatikan, file konfigurasi dihapus, dan semua data dikembalikan ke kondisi awal.");
  if (!a) return;
  const b = confirm("Yakin? Tindakan ini TIDAK dapat dibatalkan.");
  if (!b) return;
  await api("/api/local/reset", { method: "POST" });
  toast("Perangkat di-reset.");
  location.reload();
});

document.querySelectorAll('input[name="vpn_type"]').forEach((r) => r.addEventListener("change", syncVpnPanel));
document.querySelectorAll('input[name="wg_mode"]').forEach((r) => r.addEventListener("change", syncVpnPanel));
$("f_openvpn_file").addEventListener("change", (e) => {
  const file = e.target.files[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => { $("f_openvpn_config").value = reader.result; };
  reader.readAsText(file);
});
$("camFilter").addEventListener("change", renderCameraGrid);
$("btnCamRefreshNow").addEventListener("click", refreshThumbs);

$("btnCamModalClose").addEventListener("click", closeFullscreen);
$("btnCamModalCopy").addEventListener("click", () => {
  if (fullscreenCh != null) copyChannelRtsp(fullscreenCh, fullscreenSub);
});
$("camModal").addEventListener("click", (e) => { if (e.target === $("camModal")) closeFullscreen(); });

$("btnTvWall").addEventListener("click", enterTvWall);
$("btnTvWallClose").addEventListener("click", exitTvWall);

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    if (!$("tvWall").classList.contains("hidden")) exitTvWall();
    else if (!$("camModal").classList.contains("hidden")) closeFullscreen();
  }
});

// boot
(async function boot() {
  try {
    const info = await api("/api/local");
    configured = info.configured;
    localSite = info.site;
    if (!configured) {
      resetWizard(false);
      showView("wizard");
    } else {
      showView("dashboard");
      await loadDashboard();
    }
  } catch (e) {
    toast("Gagal memuat: " + e.message);
  }
})();
