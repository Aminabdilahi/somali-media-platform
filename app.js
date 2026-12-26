// SnapCast Remote: free, static live screen sharing with consent-based remote control.
// Screen video and control packets travel peer-to-peer over WebRTC (PeerJS handles the introduction).
// Control of a computer only happens through SnapCast USB Manager on that computer, after its owner
// approves in SnapCast; this page just carries the helper's requests to it.

import { Agent, AgentError, DEFAULT_PORT, isSupportedKey } from "./agent.js";

const PREFIX = "snapcast-rc-";
const ICE = [{ urls: "stun:stun.l.google.com:19302" }, { urls: "stun:stun1.l.google.com:19302" }];
const BUTTONS = ["left", "middle", "right"];
const $ = (id) => document.getElementById(id);

// The signalling server can be overridden only when the page itself runs on this computer (development).
function peerOptions() {
  const opts = { config: { iceServers: ICE }, debug: 1 };
  const signal = new URLSearchParams(location.search).get("signal");
  if (signal && ["localhost", "127.0.0.1"].includes(location.hostname)) {
    const u = new URL(signal);
    Object.assign(opts, { host: u.hostname, port: Number(u.port) || (u.protocol === "https:" ? 443 : 80), path: u.pathname, secure: u.protocol === "https:" });
  }
  return opts;
}

const S = {
  role: null, code: "", name: "", guestName: "", peer: null, conn: null, call: null, stream: null, ended: false,
  agent: null, agentTimer: null, control: "off", controlInput: false, controlNote: "", hostAgent: false,
  calls: [], manage: {}, tab: "system", filter: "",
};

// ------------------------------------------------------------------------------ helpers
function el(tag, props = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (v === true) n.setAttribute(k, "");
    else if (v !== false && v != null) n.setAttribute(k, v);
  }
  for (const c of kids.flat()) if (c != null && c !== false) n.append(c instanceof Node ? c : String(c));
  return n;
}
function log(message) {
  $("log").prepend(el("li", {}, `${new Date().toLocaleTimeString()} · ${message}`));
  while ($("log").children.length > 15) $("log").lastChild.remove();
}
function showError(message) { $("error").textContent = message || ""; $("error").hidden = !message; }
function setStatus(message) { $("status").textContent = message; }
function send(packet) {
  if (S.conn?.open) { S.conn.send(packet); return true; }
  return false;
}
function newCode() {
  const alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
  return [...crypto.getRandomValues(new Uint8Array(10))].map((b) => alphabet[b % alphabet.length]).join("");
}
const SITE = `${location.origin}${location.pathname}`;
const inviteUrl = () => `${SITE}?join=${S.code}`;
const inApp = () => !!window.Capacitor?.isNativePlatform?.();

function toast(message) {
  const t = $("toast");
  t.textContent = message; t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { t.hidden = true; }, 2500);
}
function qrDataUrl(text) {
  if (!window.qrcode) return "";
  const q = window.qrcode(0, "M");
  q.addData(text);
  q.make();
  return q.createDataURL(5, 2);
}
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); toast("Link-ga waa la koobiyeeyay ✓"); }
  catch { window.prompt("Koobi link-gan:", text); }
}
// Android app: the system share sheet (WhatsApp, SMS…); browsers: Web Share; otherwise copy.
async function shareLink(url, title, text) {
  try {
    const share = window.Capacitor?.Plugins?.Share;
    if (inApp() && share) { await share.share({ title, text, url, dialogTitle: title }); return; }
    if (navigator.share) { await navigator.share({ title, text, url }); return; }
  } catch (e) {
    if (e?.name === "AbortError" || /cancel/i.test(String(e?.message || e))) return;
  }
  await copyText(url);
}

function showSession() { $("start").hidden = true; $("session").hidden = false; render(); }
const controlActive = () => S.role === "guest" && S.control === "active" && S.controlInput && !S.ended;

// -------------------------------------------------------------------------------- host
async function startHost() {
  showError("");
  if (!navigator.mediaDevices?.getDisplayMedia) {
    showError("Browser-kan ama qalabkan ma wadaagi karo shaashadda. Isticmaal Chrome, Edge ama Firefox oo kombiyuutar ah.");
    return;
  }
  let media;
  try {
    media = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: false });
  } catch {
    showError("Wadaagista shaashadda lama oggolaan ama waa la joojiyay.");
    return;
  }
  S.role = "host"; S.stream = media; S.ended = false;
  $("video").srcObject = media;
  media.getVideoTracks()[0].addEventListener("ended", () => endSession("Wadaagista shaashadda waa la joojiyay."));
  openHostPeer();
  showSession();
  const restored = await Agent.restore();
  if (restored && !S.agent) { S.agent = restored; startAgentPolling(); log("SnapCast ee kombiyuutarkan waa ku xiran yahay."); render(); }
}

function openHostPeer() {
  S.code = newCode();
  const peer = new window.Peer(PREFIX + S.code, peerOptions());
  S.peer = peer;
  setStatus("Waa la diyaarinayaa…");
  peer.on("open", () => {
    $("code").textContent = S.code;
    $("inviteLink").textContent = inviteUrl();
    $("inviteQr").src = qrDataUrl(inviteUrl());
    setStatus("Sugaya caawiyaha. Link-ga u dir qofka aad aaminsan tahay oo keliya.");
    log("Fadhiga waa la abuuray.");
    render();
  });
  peer.on("connection", acceptGuest);
  // The introduction server dropped: try again a few times, slowly. Connected helpers are not affected.
  let retries = 0;
  peer.on("open", () => { retries = 0; });
  peer.on("disconnected", () => {
    if (S.ended || peer.destroyed) return;
    if (++retries > 5) { showError("Server-ka isku xira labada dhinac lama gaari karo. Hubi internet-ka, kadibna bilow mar kale."); return; }
    setTimeout(() => { if (!S.ended && !peer.destroyed && peer.disconnected) peer.reconnect(); }, 2000 * retries);
  });
  peer.on("error", (e) => {
    if (e.type === "unavailable-id") { peer.destroy(); openHostPeer(); return; }
    if (e.type === "peer-unavailable") return;
    showError(`Xiriirka: ${e.message}`);
  });
}

function acceptGuest(conn) {
  if (S.ended) { conn.close(); return; }
  if (S.conn?.open) {   // one helper per session
    conn.on("open", () => { conn.send({ type: "busy" }); setTimeout(() => conn.close(), 400); });
    return;
  }
  const name = String(conn.metadata?.name || "Caawiye").replace(/[\u0000-\u001f]/g, "").slice(0, 60) || "Caawiye";
  S.conn = conn; S.guestName = name;
  conn.on("open", () => {
    log(`${name} wuu ku biiray, hadda wuu arkaa shaashaddaada.`);
    setStatus(`${name} ayaa ku xiran oo arka shaashaddaada.`);
    S.call = S.peer.call(conn.peer, S.stream);
    send({ type: "agent-status", connected: !!S.agent });
  });
  conn.on("data", relayToAgent);
  conn.on("close", () => {
    if (S.conn !== conn) return;
    S.conn = null; S.call?.close(); S.call = null;
    S.agent?.endSession().catch(() => undefined);
    setControl("off", false, "");
    if (!S.ended) { log(`${name} wuu baxay.`); setStatus("Sugaya caawiyaha."); }
  });
}

let inputChain = Promise.resolve();
async function relayToAgent(packet) {
  if (!packet || typeof packet !== "object") return;
  if (packet.type === "hello") { send({ type: "agent-status", connected: !!S.agent }); return; }
  const agent = S.agent;
  if (!agent) {
    send({ type: "agent-error", id: packet.id, message: "Qofka kombiyuutarka weli kuma xirin SnapCast USB Manager." });
    return;
  }
  try {
    if (packet.type === "control-request") {
      await agent.requestSession(S.guestName);
      log(`${S.guestName} wuxuu codsaday inuu maamulo kombiyuutarkan. Kaga jawaab SnapCast.`);
    } else if (packet.type === "control-end") {
      await agent.endSession();
    } else if (packet.type === "input" && Array.isArray(packet.events)) {
      // Keep input in order: each batch goes after the previous one is answered.
      inputChain = inputChain.then(() => agent.input(packet.events)).catch((e) => {
        if (!(e instanceof AgentError && e.status === 403)) send({ type: "agent-error", message: e.message });
      });
    } else if (packet.type === "service" && typeof packet.id === "string" && typeof packet.action === "string") {
      await agent.service(packet.id, packet.action, packet.params && typeof packet.params === "object" ? packet.params : {});
    }
  } catch (e) {
    send({ type: "agent-error", id: packet.id, message: e.message });
  }
}

function startAgentPolling() {
  stopAgentPolling();
  let after = 0, failures = 0, busy = false;
  const poll = async () => {
    const agent = S.agent;
    if (!agent || busy) return;
    busy = true;
    try {
      const { events } = await agent.events(after);
      failures = 0;
      for (const event of events) {
        after = Math.max(after, event.seq);
        applyControlEvent(event);
        if (event.type === "session-approved") log(event.control ? "Waad oggolaatay maamulka fog." : "Waad oggolaatay adeegyada (mouse/keyboard laguma heli karo nidaamkan).");
        if (event.type === "session-denied") log("Waad diiday codsiga.");
        if (event.type === "session-ended") log("Maamulka fog waa dhammaaday.");
        send({ type: "agent-event", event });
      }
    } catch (e) {
      if (++failures >= 3 && S.agent === agent) {
        disconnectAgent(false);
        showError(e instanceof AgentError && e.status === 503
          ? "Remote support waa laga damiyay SnapCast."
          : "Xiriirkii SnapCast ee kombiyuutarkan waa go'ay. Mar kale ku xir.");
      }
    } finally {
      busy = false;
    }
  };
  poll();
  S.agentTimer = setInterval(poll, 700);
}
function stopAgentPolling() { clearInterval(S.agentTimer); S.agentTimer = null; }

async function pairAgent() {
  showError("");
  $("btnPair").disabled = true;
  try {
    S.agent = await Agent.pair($("agentCode").value, Number($("agentPort").value) || DEFAULT_PORT);
    $("agentCode").value = "";
    startAgentPolling();
    send({ type: "agent-status", connected: true });
    log("SnapCast ee kombiyuutarkan waa ku xirmay.");
  } catch (e) {
    showError(e.message);
  } finally {
    $("btnPair").disabled = false;
    render();
  }
}

function disconnectAgent(endIt = true) {
  const agent = S.agent;
  if (!agent) return;
  if (endIt) agent.endSession().catch(() => undefined);
  agent.forget();
  S.agent = null;
  stopAgentPolling();
  setControl("off", false, "");
  send({ type: "agent-status", connected: false });
}

// ------------------------------------------------------------------------------- guest
function joinSession() {
  const code = $("joinCode").value.trim().toUpperCase().replace(/[^A-Z0-9]/g, "");
  const name = $("joinName").value.trim().slice(0, 60);
  if (!code) { showError("Geli code-ka martiqaadka."); return; }
  if (!name) { showError("Geli magacaaga si qofka kombiyuutarka u ogaado cidda ku biirtay."); return; }
  showError("");
  S.role = "guest"; S.code = code; S.name = name; S.ended = false;
  $("code").textContent = code;
  showSession();
  setStatus("Waa la xirayaa…");
  const peer = new window.Peer(peerOptions());
  S.peer = peer;
  peer.on("open", () => {
    const conn = peer.connect(PREFIX + code, { metadata: { name }, serialization: "json", reliable: true });
    S.conn = conn;
    conn.on("open", () => { setStatus("Waa lagu xiray. Shaashadda ayaa imaanaysa…"); log("Waxaad ku biirtay fadhiga."); conn.send({ type: "hello" }); });
    conn.on("data", receiveFromHost);
    conn.on("close", () => { if (!S.ended) endSession("Fadhiga waa la xiray."); });
  });
  peer.on("call", (call) => {
    S.call = call;
    call.answer();
    call.on("stream", (stream) => {
      const v = $("video");
      v.srcObject = stream;
      v.play().catch(() => undefined);
      setStatus("Waxaad aragtaa shaashadda qofka kale.");
      render();
    });
  });
  peer.on("error", (e) => {
    if (e.type === "peer-unavailable") {
      showError("Fadhigan lama helin ama waa dhammaaday. Hubi code-ka ama weydii link cusub.");
      endSession("Fadhiga lama helin.");
    } else {
      showError(`Xiriirka: ${e.message}`);
    }
  });
}

function receiveFromHost(packet) {
  if (!packet || typeof packet !== "object") return;
  if (packet.type === "busy") { showError("Fadhigan caawiye kale ayaa ku jira."); endSession("Fadhigu waa mashquul."); return; }
  if (packet.type === "agent-status") {
    S.hostAgent = !!packet.connected;
    if (!packet.connected) setControl("off", false, "");
    render();
    return;
  }
  if (packet.type === "agent-error") {
    if (packet.id) updateCall(packet.id, { status: "failed", message: String(packet.message) });
    else {
      showError(String(packet.message || "Codsigu wuu fashilmay."));
      if (S.control === "requested") setControl("off", false, "");
    }
    return;
  }
  if (packet.type !== "agent-event" || !packet.event) return;
  const event = packet.event;
  S.hostAgent = true;
  applyControlEvent(event);
  if (event.type === "session-approved") log("Qofka kombiyuutarka wuu oggolaaday codsigaaga.");
  if (event.type === "session-denied") log("Qofka kombiyuutarka wuu diiday codsigaaga.");
  if (event.type === "service-pending") updateCall(event.id, { status: "pending" });
  if (event.type === "service-progress") updateCall(event.id, { progress: String(event.message || "") });
  if (event.type === "service-result") receiveResult(event);
  render();
}

function applyControlEvent(event) {
  if (event.type === "session-requested") setControl("requested", false, "");
  if (event.type === "session-approved") {
    setControl("active", !!event.control, event.control ? ""
      : `Mouse iyo keyboard laguma maamuli karo kombiyuutarkaas (${event.control_error || ""}). Adeegyada hoose way shaqeeyaan.`);
  }
  if (event.type === "session-denied") setControl("denied", false, "Codsiga waa la diiday.");
  if (event.type === "session-ended") setControl("off", false, "Maamulka fog waa dhammaaday.");
}

function setControl(state, input, note) {
  const wasActive = controlActive();
  S.control = state; S.controlInput = input; S.controlNote = note;
  if (wasActive && !controlActive()) releaseAll();
  render();
}

function requestControl() {
  showError("");
  if (!send({ type: "control-request" })) { showError("Xiriirku weli ma furna."); return; }
  setControl("requested", false, "");
  log("Codsiga maamulka waa la diray. Qofka kombiyuutarka wuxuu kaga jawaabayaa SnapCast.");
}
function stopControl() { send({ type: "control-end" }); setControl("off", false, ""); }

function callService(action, label, params = {}) {
  const id = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
  if (!send({ type: "service", id, action, params })) { showError("Xiriirku weli ma furna."); return; }
  S.calls = [{ id, action, label, status: "sent" }, ...S.calls].slice(0, 30);
  render();
}
function updateCall(id, patch) { S.calls = S.calls.map((c) => (c.id === id ? { ...c, ...patch } : c)); render(); }

function receiveResult(event) {
  const call = S.calls.find((c) => c.id === event.id);
  const ok = !!event.ok;
  updateCall(event.id, { status: ok ? "done" : "failed", message: String(event.message || (ok ? "" : "Wuu fashilmay.")) });
  if (!ok || !call) return;
  const data = event.data || {};
  if (call.action === "system.info") S.manage.system = data;
  if (call.action === "apps.list") S.manage.apps = data.apps || [];
  if (call.action === "catalog.list") S.manage.catalog = data.apps || [];
  if (call.action === "updates.check") { S.manage.updates = data.updates || []; S.manage.updateErrors = data.errors || []; }
  if (["apps.install", "apps.uninstall", "updates.apply"].includes(call.action)) {
    callService("apps.list", "Cusboonaysii liiska barnaamijyada");
    if (S.manage.updates) callService("updates.check", "Hubi cusboonaysiinta");
  }
}

// ---------------------------------------------------------------- end / restart
function endSession(reason) {
  if (S.ended) return;
  if (S.role === "guest") send({ type: "control-end" });
  if (S.role === "host") { S.agent?.endSession().catch(() => undefined); stopAgentPolling(); }
  S.ended = true;
  setControl("off", false, "");
  setTimeout(() => { S.call?.close(); S.conn?.close(); S.peer?.destroy(); }, 150);
  S.stream?.getTracks().forEach((t) => t.stop());
  $("video").srcObject = null;
  setStatus(reason || "Fadhiga waa dhammaaday.");
  log(reason || "Fadhiga waa dhammaaday.");
  render();
}

// ---------------------------------------------------- control surface (helper side)
const surface = $("surface");
const held = new Set();
let queue = [];
let pendingMove = null;

setInterval(() => {
  if (!controlActive()) return;
  const batch = queue.splice(0);
  if (pendingMove) { batch.push(pendingMove); pendingMove = null; }
  if (batch.length) send({ type: "input", events: batch.slice(0, 200) });
}, 33);

function queueEvent(event) {
  if (pendingMove) { queue.push(pendingMove); pendingMove = null; }
  queue.push(event);
}
function releaseAll() {
  const release = [...held].map((k) => (k.startsWith("btn:") ? { t: "button", b: k.slice(4), down: false } : { t: "key", code: k, down: false }));
  held.clear(); queue = []; pendingMove = null;
  if (release.length) send({ type: "input", events: release });
}
// Pointer position as a fraction of the shared screen, ignoring the bars around the picture.
function position(clientX, clientY) {
  const v = $("video");
  if (!v.videoWidth) return null;
  const r = v.getBoundingClientRect();
  const scale = Math.min(r.width / v.videoWidth, r.height / v.videoHeight);
  const w = v.videoWidth * scale, h = v.videoHeight * scale;
  const x = (clientX - (r.left + (r.width - w) / 2)) / w;
  const y = (clientY - (r.top + (r.height - h) / 2)) / h;
  return x < 0 || x > 1 || y < 0 || y > 1 ? null : { x, y };
}

surface.addEventListener("pointermove", (e) => {
  if (!controlActive()) return;
  const p = position(e.clientX, e.clientY);
  if (p) pendingMove = { t: "move", ...p };
});
surface.addEventListener("pointerdown", (e) => {
  if (!controlActive()) return;
  surface.focus();
  const p = position(e.clientX, e.clientY), b = BUTTONS[e.button];
  if (!p || !b) return;
  e.preventDefault();
  surface.setPointerCapture?.(e.pointerId);
  pendingMove = null;
  queueEvent({ t: "move", ...p });
  queueEvent({ t: "button", b, down: true });
  held.add(`btn:${b}`);
});
surface.addEventListener("pointerup", (e) => {
  const b = BUTTONS[e.button];
  if (!controlActive() || !b || !held.has(`btn:${b}`)) return;
  e.preventDefault();
  const p = position(e.clientX, e.clientY);
  if (p) queueEvent({ t: "move", ...p });
  queueEvent({ t: "button", b, down: false });
  held.delete(`btn:${b}`);
});
surface.addEventListener("contextmenu", (e) => { if (controlActive()) e.preventDefault(); });
let carryX = 0, carryY = 0;
surface.addEventListener("wheel", (e) => {
  if (!controlActive()) return;
  e.preventDefault();
  const unit = e.deltaMode === 1 ? 1 / 3 : e.deltaMode === 2 ? 3 : 1 / 100;   // lines / pages / pixels → notches
  carryX += e.deltaX * unit; carryY += e.deltaY * unit;
  const dx = Math.trunc(carryX), dy = Math.trunc(carryY);
  if (!dx && !dy) return;
  carryX -= dx; carryY -= dy;
  queueEvent({ t: "wheel", dx: Math.max(-20, Math.min(20, dx)), dy: Math.max(-20, Math.min(20, dy)) });
}, { passive: false });
surface.addEventListener("keydown", (e) => {
  if (!controlActive() || !isSupportedKey(e.code)) return;
  e.preventDefault();
  if (e.repeat && !held.has(e.code)) return;
  held.add(e.code);
  queueEvent({ t: "key", code: e.code, down: true });
});
surface.addEventListener("keyup", (e) => {
  if (!controlActive() || !held.has(e.code)) return;
  e.preventDefault();
  held.delete(e.code);
  queueEvent({ t: "key", code: e.code, down: false });
});
window.addEventListener("blur", () => { if (controlActive()) releaseAll(); });

function sendTyped() {
  const text = $("typed").value.slice(0, 2000);
  if (!text || !controlActive()) return;
  queueEvent({ t: "text", text });
  $("typed").value = "";
}

// ------------------------------------------------------------------------------ render
const gb = (b) => (typeof b === "number" && b > 0 ? `${(b / 1024 ** 3).toFixed(1)} GB` : "—");
const TABS = { system: "Nidaamka", apps: "Barnaamijyada", catalog: "Rakib", updates: "Cusboonaysiin" };
const LOADERS = {
  system: ["system.info", "Akhri macluumaadka nidaamka"],
  apps: ["apps.list", "Liiska barnaamijyada"],
  catalog: ["catalog.list", "Soo qaad liiska rakibidda"],
  updates: ["updates.check", "Hubi cusboonaysiinta"],
};
const DATA_KEY = { system: "system", apps: "apps", catalog: "catalog", updates: "updates" };
const STATUS = { sent: "la diray", running: "waa socdaa…", pending: "sugaya oggolaanshaha qofka kombiyuutarka", done: "waa la dhammeeyay", failed: "wuu fashilmay" };

function render() {
  const host = S.role === "host", guest = S.role === "guest", live = !S.ended;
  $("roleLabel").textContent = host ? "CODE-KA FADHIGA · adiga ayaa wadaagaya" : "CODE-KA FADHIGA · waxaad tahay caawiye";
  $("inviteCard").hidden = !(host && live && S.peer?.open && !S.conn?.open);
  $("btnEnd").textContent = live ? (host ? "Dhammee fadhiga" : "Ka bax") : "Bilow mar kale";
  $("btnEnd").className = live ? "danger" : "primary";

  $("hostAgentCard").hidden = !(host && live);
  $("agentOff").hidden = !!S.agent;
  $("agentOn").hidden = !S.agent;
  $("hostControlStatus").textContent = {
    requested: "Caawiyaha ayaa codsanaya maamul. Kaga jawaab SnapCast.",
    active: S.controlInput ? `${S.guestName || "Caawiyaha"} ayaa hadda maamulaya kombiyuutarkan.` : "Caawiyuhu wuxuu isticmaali karaa adeegyada (mouse/keyboard ma jiro).",
    denied: "Waad diiday codsiga caawiyaha.",
  }[S.control] || "Qofna ma maamulayo kombiyuutarkan.";

  const v = $("video");
  $("videoEmpty").hidden = !!v.srcObject;
  $("videoTitle").textContent = host ? "Shaashaddayda (sida caawiyuhu u arko)"
    : S.control === "requested" ? "Sugaya oggolaanshaha qofka kombiyuutarka…"
      : controlActive() ? "Adiga ayaa maamulaya: guji shaashadda, kadib isticmaal mouse-ka iyo keyboard-ka"
        : S.control === "active" ? "Maamul waa la oggolaaday (adeegyada oo keliya)" : "Shaashadda qofka kale";
  const canAsk = guest && live && S.conn?.open;
  $("btnRequest").hidden = !(canAsk && !["requested", "active"].includes(S.control));
  $("btnRequest").disabled = !S.hostAgent;
  $("btnRequest").title = S.hostAgent ? "" : "Qofka kombiyuutarka weli kuma xirin SnapCast";
  $("btnStopCtrl").hidden = !(canAsk && ["requested", "active"].includes(S.control));
  surface.classList.toggle("active", controlActive());
  surface.tabIndex = controlActive() ? 0 : -1;
  $("typeBox").hidden = !controlActive();
  const note = guest && live ? (S.controlNote || (!S.hostAgent && S.conn?.open
    ? "Qofka kombiyuutarka weli kuma xirin SnapCast USB Manager, sidaa darteed waad daawan kartaa laakiin ma maamuli kartid." : "")) : "";
  $("controlNote").textContent = note;
  $("controlNote").hidden = !note;

  $("manageCard").hidden = !guest;
  if (guest) renderManage();
}

function renderManage() {
  const enabled = S.control === "active" && !S.ended;
  const busy = (action) => S.calls.some((c) => c.action === action && ["sent", "running"].includes(c.status));
  $("tabs").replaceChildren(...Object.entries(TABS).map(([key, label]) => el("button", {
    class: `outline ${S.tab === key ? "on" : ""}`, disabled: !enabled,
    onclick: () => {
      S.tab = key; S.filter = "";
      if (!S.manage[DATA_KEY[key]]) callService(...LOADERS[key]);
      render();
    },
  }, label)));

  const body = [];
  const m = S.manage;
  const match = (name) => String(name).toLowerCase().includes(S.filter.trim().toLowerCase());
  const refresh = (key, text = "Cusboonaysii") => el("div", { class: "row end" },
    el("button", { class: "outline small-btn", disabled: !enabled || busy(LOADERS[key][0]), onclick: () => callService(...LOADERS[key]) }, text));
  const empty = (has, text) => el("p", { class: "small muted" }, enabled ? (has ? text : "Waa la soo qaadayaa…") : "Waxay furmaysaa marka maamulka la oggolaado.");

  if (S.tab !== "system") {
    const input = el("input", { placeholder: "Ku raadi magac", value: S.filter });
    input.addEventListener("input", () => { S.filter = input.value; renderManageList(); });
    body.push(input);
  }
  if (S.tab === "system") {
    body.push(refresh("system"));
    const s = m.system;
    if (!s) body.push(empty(false, ""));
    else {
      const rows = [
        ["Nidaamka", `${s.os_name ?? ""} ${s.os_version ?? ""} (${s.arch ?? ""})`],
        ["Magaca", s.hostname ?? "—"],
        ["Processor", `${s.cpu_model ?? "—"} · ${s.cpu_cores ?? "?"} cores`],
        ["Xusuusta (RAM)", `${gb(s.ram_available_bytes)} bannaan, wadar ${gb(s.ram_total_bytes)}`],
        ["Disk", `${gb(s.host_storage_free)} bannaan, wadar ${gb(s.host_storage_total)}`],
        ["Internet", s.network_online ? "Waa ku xiran yahay" : "Ma xirna"],
        ["Administrator", s.is_admin ? "Haa" : "Maya"],
        ["Package managers", Array.isArray(s.package_managers) && s.package_managers.length ? s.package_managers.join(", ") : "Lama helin"],
      ];
      body.push(el("dl", { class: "sys" }, rows.flatMap(([k, val]) => [el("dt", {}, k), el("dd", {}, String(val))])));
    }
  }
  if (S.tab === "apps") body.push(refresh("apps"));
  if (S.tab === "updates") body.push(refresh("updates", "Hubi mar kale"));
  body.push(el("div", { id: "manageList" }));
  $("manageBody").replaceChildren(...body);
  renderManageList();

  $("callsBox").replaceChildren(...(S.calls.length ? [
    el("p", { class: "small muted strong calls-title" }, "Codsiyada"),
    el("ul", { class: "calls" }, S.calls.slice(0, 8).map((c) => el("li", {},
      el("b", {}, c.label), " · ",
      el("span", { class: c.status === "done" ? "ok" : c.status === "failed" ? "bad" : "" }, STATUS[c.status]),
      (c.message || c.progress) ? el("p", {}, c.message || c.progress) : null))),
  ] : []));

  function renderManageList() {
    const box = $("manageList");
    if (!box) return;
    const item = (name, detail, ...buttons) => el("li", { class: "item" },
      el("div", {}, el("div", { class: "name", title: name }, name), detail ? el("div", { class: "detail" }, detail) : null),
      el("div", { class: "row" }, ...buttons));
    let rows = null;
    if (S.tab === "apps") {
      rows = m.apps && m.apps.filter((a) => match(a.name)).slice(0, 200).map((a) => item(a.name,
        [a.version, a.source, a.update ? `update ${a.update}` : ""].filter(Boolean).join(" · "),
        el("button", { class: "outline", disabled: !enabled, onclick: () => callService("backup.create", `Kaydi ${a.name}`, { key: a.key }) }, "Kaydi"),
        el("button", { class: "danger-outline", disabled: !enabled || !a.can_uninstall, title: a.can_uninstall ? "" : "Ma laha uninstaller la taageero",
          onclick: () => callService("apps.uninstall", `Saar ${a.name}`, { key: a.key }) }, "Saar")));
      box.replaceChildren(rows?.length ? el("ul", { class: "list" }, rows) : empty(!!m.apps, "Barnaamij lama helin."));
    }
    if (S.tab === "catalog") {
      rows = m.catalog && m.catalog.filter((a) => match(a.name)).slice(0, 200).map((a) => item(a.name, a.category || "",
        ...(a.methods?.length ? a.methods.slice(0, 3).map((mt) => el("button", { class: "outline", disabled: !enabled,
          onclick: () => callService("apps.install", `Rakib ${a.name} (${mt.label})`, { catalog_id: a.id, source: mt.source }) }, `Rakib · ${mt.label}`))
          : [el("span", { class: "small muted" }, "Halkan lagama heli karo")])));
      box.replaceChildren(rows?.length ? el("ul", { class: "list" }, rows) : empty(!!m.catalog, "Liisku waa madhan yahay."));
    }
    if (S.tab === "updates") {
      rows = m.updates && m.updates.filter((u) => match(u.name)).map((u) => item(u.name,
        `${u.current || "?"} → ${u.available || "?"}${u.source ? ` · ${u.source}` : ""}`,
        el("button", { class: "outline", disabled: !enabled, onclick: () => callService("updates.apply", `Cusboonaysii ${u.name}`, { key: u.key }) }, "Cusboonaysii")));
      const errors = (m.updateErrors || []).map((e) => el("p", { class: "small warn" }, String(e)));
      box.replaceChildren(rows?.length ? el("ul", { class: "list" }, rows) : empty(!!m.updates, "Wax walba waa cusub yihiin."), ...errors);
    }
  }
}

// ------------------------------------------------------------------------------ wiring
$("btnHost").addEventListener("click", startHost);
$("btnJoin").addEventListener("click", joinSession);
for (const id of ["joinCode", "joinName"]) $(id).addEventListener("keydown", (e) => { if (e.key === "Enter") joinSession(); });
$("btnPair").addEventListener("click", pairAgent);
$("agentCode").addEventListener("keydown", (e) => { if (e.key === "Enter") pairAgent(); });
$("agentPort").addEventListener("input", () => { $("agentPort").value = $("agentPort").value.replace(/\D/g, ""); });
$("btnUnpair").addEventListener("click", () => { disconnectAgent(true); log("SnapCast waa laga jaray."); render(); });
$("btnRequest").addEventListener("click", requestControl);
$("btnStopCtrl").addEventListener("click", stopControl);
$("btnTyped").addEventListener("click", sendTyped);
$("typed").addEventListener("keydown", (e) => { if (e.key === "Enter") sendTyped(); });
$("btnEnd").addEventListener("click", () => {
  if (S.ended) location.href = location.pathname;
  else endSession(S.role === "host" ? "Waad dhammaysay fadhiga." : "Waad ka baxday fadhiga.");
});
$("btnCopy").addEventListener("click", () => copyText(inviteUrl()));
$("btnShare").addEventListener("click", () => shareLink(inviteUrl(), "SnapCast: ku biir shaashaddayda",
  `Ku biir shaashaddayda SnapCast. Code: ${S.code}`));
for (const id of ["btnShareSite", "btnShareSite2"]) {
  $(id).addEventListener("click", () => shareLink(SITE, "SnapCast", "SnapCast: wadaag shaashaddaada, hel caawimaad fog. Bilaash."));
}
window.addEventListener("beforeunload", () => { if (S.role && !S.ended) endSession(); });

if (!navigator.mediaDevices?.getDisplayMedia) {
  $("noShare").hidden = false;
  $("btnHost").disabled = true;
  document.body.classList.add("no-share");
}
// Inside the Android app the APK download is pointless.
if (inApp()) { $("navApp").hidden = true; $("appSection").hidden = true; $("pcSection").hidden = true; $("usbSection").hidden = true; }
// Put this computer's download first.
if (/Linux/i.test(navigator.userAgent) && !/Android/i.test(navigator.userAgent)) $("dlLinux").after($("dlWin"));
$((/Linux/i.test(navigator.userAgent) && !/Android/i.test(navigator.userAgent)) ? "dlLinux" : "dlWin").classList.add("recommended");
$("siteQr").src = qrDataUrl(SITE);
const invite = new URLSearchParams(location.search).get("join");
if (invite) {
  $("joinCode").value = invite.toUpperCase().replace(/[^A-Z0-9]/g, "");
  $("joinName").focus();
}
