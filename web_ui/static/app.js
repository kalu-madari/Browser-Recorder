/**
 * Browser Recorder local Web UI controller.
 * Strict XSS policy: zero HTML string sinks; all dynamic values use textContent.
 * Zero redaction: full unredacted headers, cookies, tokens, and bodies shown verbatim.
 */

import { RequestInspector } from "/static/inspector.js";
import {
  NetworkTableView,
  SecondaryStreamView,
  SettingsView,
} from "/static/views.js";

const MAX_ROWS = 2000;

const state = {
  snapshot: null,
  transactions: new Map(),
  txnOrder: [],
  evictedCount: 0,
  selectedSeq: null,
  activeView: "network",
  netFilter: "all",
  netQuery: "",
  eventSource: null,
  timerInterval: null,
  timerBaseElapsed: 0,
  timerBaseMono: 0,
  toastTimer: null,
  hasConnectedOnce: false,
  settingsLoaded: false,
};

function el(id) {
  return document.getElementById(id);
}

function formatBytes(bytes) {
  const n = Number(bytes || 0);
  if (!Number.isFinite(n) || n <= 0) return "0 B";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

function formatTimer(totalSec) {
  const sec = Math.max(0, Math.floor(Number(totalSec) || 0));
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

function showToast(message, kind = "info") {
  const toast = el("status-toast");
  if (!toast) return;
  toast.textContent = message;
  toast.classList.remove("is-error", "is-success");
  if (kind === "error") toast.classList.add("is-error");
  if (kind === "success") toast.classList.add("is-success");
  toast.hidden = false;
  if (state.toastTimer) window.clearTimeout(state.toastTimer);
  state.toastTimer = window.setTimeout(() => {
    toast.hidden = true;
  }, 5000);
}

function setAuthError(message) {
  const overlay = el("auth-error-overlay");
  const text = el("auth-error-text");
  if (text) text.textContent = message;
  if (overlay) overlay.hidden = false;
}

async function apiJson(path, options = {}) {
  const headers = Object.assign({}, options.headers || {});
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  const resp = await fetch(path, {
    credentials: "same-origin",
    method: options.method || "GET",
    headers,
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
  });
  const text = await resp.text();
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch (_err) {
      data = { raw: text };
    }
  }
  return { ok: resp.ok, status: resp.status, data };
}

function applyTheme(theme) {
  const resolved = theme === "dark" ? "dark" : "light";
  document.documentElement.setAttribute("data-theme", resolved);
  try {
    window.localStorage.setItem("br_theme", resolved);
  } catch (_err) {
    // Ignore storage quota / privacy mode errors.
  }
  const lightBtn = el("theme-light-btn");
  const darkBtn = el("theme-dark-btn");
  if (lightBtn) {
    lightBtn.classList.toggle("is-active", resolved === "light");
    lightBtn.setAttribute("aria-pressed", String(resolved === "light"));
  }
  if (darkBtn) {
    darkBtn.classList.toggle("is-active", resolved === "dark");
    darkBtn.setAttribute("aria-pressed", String(resolved === "dark"));
  }
}

const inspector = new RequestInspector(el("inspector-root"), {
  apiJson,
  showToast,
  formatBytes,
});

const networkView = new NetworkTableView({
  tbody: el("net-tbody"),
  emptyState: el("net-empty"),
  evictionBadge: el("net-eviction-badge"),
  formatBytes,
  onSelect: (seq) => {
    state.selectedSeq = seq;
    const txn = state.transactions.get(seq) || null;
    inspector.selectTransaction(txn);
  },
});

const streamsView = new SecondaryStreamView(el("view-streams"), {
  title: "Streams",
  tabs: [
    { key: "websocket", label: "WebSocket" },
    { key: "sse", label: "SSE" },
    { key: "workers", label: "Workers" },
    { key: "messaging", label: "Messaging" },
    { key: "webrtc", label: "WebRTC" },
  ],
  mode: "table",
  apiJson,
});

const storageView = new SecondaryStreamView(el("view-storage"), {
  title: "Storage",
  tabs: [
    { key: "cookies", label: "Cookies" },
    { key: "web_storage", label: "Web Storage" },
    { key: "indexeddb", label: "IndexedDB" },
    { key: "cache_storage", label: "Cache Storage" },
  ],
  mode: "table",
  apiJson,
});

const consoleView = new SecondaryStreamView(el("view-console"), {
  title: "Console & Dialogs",
  tabs: [
    { key: "console", label: "Console / Errors" },
    { key: "dialogs", label: "Dialogs" },
  ],
  mode: "table",
  apiJson,
});

const mediaView = new SecondaryStreamView(el("view-media"), {
  title: "Media & Timing",
  tabs: [
    { key: "screenshots", label: "Screenshots", mode: "media" },
    { key: "screencast", label: "Screencast", mode: "media" },
    { key: "timing", label: "Timing / Web Vitals", mode: "table" },
  ],
  mode: "media",
  apiJson,
});

const settingsView = new SettingsView(el("view-settings"), {
  apiJson,
  showToast,
  onSettingsUpdated: (newSettings) => {
    if (state.snapshot && newSettings && newSettings.browser_mode) {
      state.snapshot.browser_mode = newSettings.browser_mode;
      renderState();
    }
  },
});

function upsertTransaction(txn) {
  if (!txn || typeof txn.sequence !== "number") return;
  const seq = txn.sequence;
  const existed = state.transactions.has(seq);
  state.transactions.set(seq, txn);
  if (!existed) {
    state.txnOrder.push(seq);
    while (state.txnOrder.length > MAX_ROWS) {
      const oldest = state.txnOrder.shift();
      if (oldest !== undefined) {
        state.transactions.delete(oldest);
      }
    }
  }
  if (state.selectedSeq === seq) {
    inspector.updateTransaction(txn);
  }
}

function setRailBadge(id, value) {
  const node = el(id);
  if (!node) return;
  const count = Number(value || 0);
  node.textContent = String(count);
  node.classList.toggle("is-nonzero", count > 0);
}

function renderStats(stats) {
  if (!stats) return;
  const req = Number(stats.requests || 0);
  const failed = Number(stats.failed || 0);
  const wsSse = Number(stats.ws_sse || 0);
  const consoleCount = Number(stats.console || 0);
  const storageCount = Number(stats.storage || 0);
  const dedupSaved = Number(stats.dedup_bytes_saved || 0);
  const dedupHits = Number(stats.dedup_hits || 0);
  if (typeof stats.evicted_count === "number") {
    state.evictedCount = stats.evicted_count;
  }

  el("kpi-requests").textContent = String(req);
  el("kpi-failed").textContent = String(failed);
  el("kpi-ws-sse").textContent = String(wsSse);
  el("kpi-console").textContent = String(consoleCount);
  el("kpi-storage").textContent = String(storageCount);
  el("kpi-dedup").textContent =
    dedupHits > 0
      ? `${formatBytes(dedupSaved)} (${dedupHits})`
      : formatBytes(dedupSaved);

  el("kpi-chip-failed").classList.toggle("has-errors", failed > 0);
  el("kpi-chip-dedup").classList.toggle("has-savings", dedupSaved > 0 || dedupHits > 0);

  setRailBadge("rail-badge-network", req);
  setRailBadge("rail-badge-streams", wsSse);
  setRailBadge("rail-badge-storage", storageCount);
  setRailBadge("rail-badge-console", consoleCount);
}

function renderCounters(counters, screencastCount) {
  if (!counters) return;
  const mediaTotal =
    Number(counters.screenshots || 0) +
    Number(screencastCount || 0) +
    Number(counters.timing || 0);
  setRailBadge("rail-badge-media", mediaTotal);
  const wsSseTotal =
    Number(counters.sse || 0) +
    Number(counters.workers || 0) +
    Number(counters.messaging || 0) +
    Number(counters.webrtc || 0);
  if (state.snapshot && state.snapshot.stats) {
    renderStats(state.snapshot.stats);
  } else if (wsSseTotal > 0) {
    setRailBadge("rail-badge-streams", wsSseTotal);
  }
}

function syncTimer(snapshot) {
  const timerEl = el("record-timer");
  if (!snapshot || !snapshot.recording) {
    if (state.timerInterval) {
      window.clearInterval(state.timerInterval);
      state.timerInterval = null;
    }
    if (timerEl) {
      timerEl.hidden = true;
      timerEl.textContent = "00:00";
    }
    return;
  }
  state.timerBaseElapsed = Number(snapshot.recording_elapsed_sec || 0);
  state.timerBaseMono = performance.now();
  if (timerEl) {
    timerEl.hidden = false;
    timerEl.textContent = formatTimer(state.timerBaseElapsed);
  }
  if (!state.timerInterval) {
    state.timerInterval = window.setInterval(() => {
      const delta = (performance.now() - state.timerBaseMono) / 1000;
      const t = el("record-timer");
      if (t) t.textContent = formatTimer(state.timerBaseElapsed + delta);
    }, 500);
  }
}

function renderOnboarding(snapshot) {
  const banner = el("onboarding-banner");
  if (!banner || !snapshot) return;
  const bState = snapshot.browser_state;
  const show =
    bState === "WAITING_FOR_CHROME_DEBUG" || bState === "CONNECTING_CHROME";
  banner.hidden = !show;
  if (!show) return;
  const info = snapshot.onboarding || {};
  el("onboarding-title").textContent =
    info.title ||
    (bState === "CONNECTING_CHROME"
      ? "Connecting to Main Chrome..."
      : "Chrome Remote Debugging Required");
  el("onboarding-text").textContent =
    info.message ||
    "Open chrome://inspect/#remote-debugging in Chrome, enable remote debugging, and click Allow on the prompt.";
}

function renderState() {
  const snap = state.snapshot;
  if (!snap) return;

  const modeSelect = el("mode-select");
  if (modeSelect && snap.browser_mode) {
    modeSelect.value = snap.browser_mode;
    modeSelect.disabled = Boolean(snap.recording || snap.stopping || snap.resetting);
  }

  const folderPath = snap.capture_dir || snap.last_capture_dir || snap.output_dir || "captures";
  const folderParts = String(folderPath).split(/[\\/]/).filter(Boolean);
  el("folder-pill-label").textContent = folderParts[folderParts.length - 1] || folderPath;
  el("folder-pill").title = `Open folder: ${folderPath}`;

  el("btn-launch").disabled = !snap.can_launch;
  el("btn-new").disabled = !snap.can_new;
  el("btn-export-har").disabled = !snap.can_export_har;

  const recBtn = el("btn-record");
  const recLabel = el("record-label");
  if (snap.recording) {
    recBtn.classList.remove("btn-record-idle", "btn-primary");
    recBtn.classList.add("btn-recording");
    recBtn.disabled = !snap.can_stop;
    recLabel.textContent = "Stop";
  } else {
    recBtn.classList.remove("btn-recording", "btn-primary");
    recBtn.classList.add("btn-record-idle");
    recBtn.disabled = !snap.can_start;
    recLabel.textContent = "Start";
  }

  el("footer-state").textContent = `${snap.browser_state || "IDLE"} / ${snap.capture_state || "IDLE"}`;

  syncTimer(snap);
  renderOnboarding(snap);
  renderStats(snap.stats);
  renderCounters(snap.counters, snap.screencast_count);
  settingsView.setEditable(Boolean(snap.can_edit_settings));

  if (snap.last_error) {
    showToast(String(snap.last_error), "error");
  }
}

function renderNetwork() {
  networkView.render(
    state.txnOrder.map((seq) => state.transactions.get(seq)).filter(Boolean),
    {
      filterKind: state.netFilter,
      query: state.netQuery,
      selectedSeq: state.selectedSeq,
      evictedCount: state.evictedCount,
    }
  );
}

function switchView(viewName) {
  state.activeView = viewName;
  const views = ["network", "streams", "storage", "console", "media", "settings"];
  for (const name of views) {
    const panel = el(`view-${name}`);
    if (panel) panel.hidden = name !== viewName;
  }
  document.querySelectorAll(".rail-btn[data-view]").forEach((btn) => {
    btn.classList.toggle("is-active", btn.dataset.view === viewName);
  });

  if (viewName === "streams") streamsView.loadActive();
  if (viewName === "storage") storageView.loadActive();
  if (viewName === "console") consoleView.loadActive();
  if (viewName === "media") mediaView.loadActive();
  if (viewName === "settings") {
    settingsView.load().then(() => {
      state.settingsLoaded = true;
      if (state.snapshot) settingsView.setEditable(Boolean(state.snapshot.can_edit_settings));
    });
  }
}

function setNetFilter(filterKind) {
  state.netFilter = filterKind;
  document.querySelectorAll("[data-net-filter]").forEach((btn) => {
    btn.classList.toggle("is-active", btn.dataset.netFilter === filterKind);
  });
  renderNetwork();
}

async function hydrateAll() {
  const [stateRes, txnsRes] = await Promise.all([
    apiJson("/api/state"),
    apiJson("/api/transactions?limit=2000"),
  ]);
  if (!stateRes.ok) {
    if (stateRes.status === 401) {
      setAuthError("Authentication cookie missing or expired. Re-open using the launch URL.");
    }
    return false;
  }
  state.snapshot = stateRes.data;
  renderState();

  if (txnsRes.ok && txnsRes.data && Array.isArray(txnsRes.data.items)) {
    state.transactions.clear();
    state.txnOrder = [];
    state.evictedCount = Number(txnsRes.data.evicted_count || 0);
    for (const item of txnsRes.data.items) {
      upsertTransaction(item);
    }
    renderNetwork();
  }
  return true;
}

function connectEventSource() {
  if (state.eventSource) {
    state.eventSource.close();
    state.eventSource = null;
  }
  const es = new EventSource("/api/events");
  state.eventSource = es;

  es.onopen = () => {
    if (state.hasConnectedOnce) {
      hydrateAll();
    }
    state.hasConnectedOnce = true;
  };

  const parseEvent = (ev) => {
    try {
      return JSON.parse(ev.data || "{}");
    } catch (_err) {
      return null;
    }
  };

  es.addEventListener("state", (ev) => {
    const data = parseEvent(ev);
    if (!data) return;
    state.snapshot = data;
    renderState();
  });

  es.addEventListener("txn", (ev) => {
    const data = parseEvent(ev);
    if (!data) return;
    upsertTransaction(data);
    renderNetwork();
  });

  es.addEventListener("txn_finalized", (ev) => {
    const data = parseEvent(ev);
    if (!data) return;
    upsertTransaction(data);
    renderNetwork();
  });

  es.addEventListener("stats", (ev) => {
    const data = parseEvent(ev);
    if (!data) return;
    if (state.snapshot) state.snapshot.stats = data;
    renderStats(data);
  });

  es.addEventListener("counters", (ev) => {
    const data = parseEvent(ev);
    if (!data) return;
    if (state.snapshot) {
      state.snapshot.counters = data.counters;
      state.snapshot.screencast_count = data.screencast_count;
    }
    renderCounters(data.counters, data.screencast_count);
  });

  es.addEventListener("resync", () => {
    hydrateAll();
  });

  es.addEventListener("har_done", (ev) => {
    const data = parseEvent(ev);
    const out = data && data.output_path ? data.output_path : "HAR file";
    showToast(`HAR exported to ${out}`, "success");
    hydrateAll();
  });

  es.addEventListener("har_error", (ev) => {
    const data = parseEvent(ev);
    showToast(`HAR export failed: ${(data && data.error) || "unknown error"}`, "error");
    hydrateAll();
  });
}

function wireControls() {
  el("theme-light-btn").addEventListener("click", () => applyTheme("light"));
  el("theme-dark-btn").addEventListener("click", () => applyTheme("dark"));

  document.querySelectorAll(".rail-btn[data-view]").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });

  document.querySelectorAll("[data-net-filter]").forEach((btn) => {
    btn.addEventListener("click", () => setNetFilter(btn.dataset.netFilter));
  });

  el("net-search").addEventListener("input", (ev) => {
    state.netQuery = ev.target.value || "";
    renderNetwork();
  });

  document.querySelectorAll(".kpi-chip[data-kpi]").forEach((chip) => {
    chip.addEventListener("click", () => {
      const kpi = chip.dataset.kpi;
      if (kpi === "failed") {
        switchView("network");
        setNetFilter("errors");
      } else if (kpi === "requests") {
        switchView("network");
        setNetFilter("all");
      } else if (kpi === "ws_sse") {
        switchView("streams");
      } else if (kpi === "console") {
        switchView("console");
      } else if (kpi === "storage") {
        switchView("storage");
      } else if (kpi === "dedup") {
        switchView("settings");
      }
    });
  });

  el("btn-launch").addEventListener("click", async () => {
    const mode = el("mode-select").value;
    const res = await apiJson("/api/session/launch", {
      method: "POST",
      body: { browser_mode: mode },
    });
    if (!res.ok) {
      showToast((res.data && res.data.error) || "Launch failed", "error");
      return;
    }
    state.snapshot = res.data.state;
    renderState();
  });

  el("btn-record").addEventListener("click", async () => {
    const isRecording = Boolean(state.snapshot && state.snapshot.recording);
    const endpoint = isRecording ? "/api/session/stop" : "/api/session/start";
    const res = await apiJson(endpoint, { method: "POST", body: {} });
    if (!res.ok) {
      showToast((res.data && res.data.error) || "Action failed", "error");
      return;
    }
    state.snapshot = res.data.state;
    renderState();
  });

  el("btn-new").addEventListener("click", async () => {
    const res = await apiJson("/api/session/new", { method: "POST", body: {} });
    if (!res.ok) {
      showToast((res.data && res.data.error) || "New session failed", "error");
      return;
    }
    state.transactions.clear();
    state.txnOrder = [];
    state.selectedSeq = null;
    state.evictedCount = 0;
    inspector.selectTransaction(null);
    state.snapshot = res.data.state;
    renderState();
    renderNetwork();
  });

  el("folder-pill").addEventListener("click", async () => {
    const res = await apiJson("/api/session/open-folder", {
      method: "POST",
      body: {},
    });
    if (!res.ok) {
      showToast((res.data && res.data.error) || "Unable to open folder", "error");
    }
  });

  el("btn-export-har").addEventListener("click", async () => {
    const res = await apiJson("/api/session/export-har", {
      method: "POST",
      body: {},
    });
    if (!res.ok) {
      showToast((res.data && res.data.error) || "HAR export failed", "error");
      return;
    }
    showToast(`Exporting HAR to ${res.data.output_path}...`, "info");
  });

  el("btn-copy-inspect").addEventListener("click", async () => {
    const text = "chrome://inspect/#remote-debugging";
    try {
      await navigator.clipboard.writeText(text);
      showToast(`Copied ${text}`, "success");
    } catch (_err) {
      showToast(text, "info");
    }
  });

  el("btn-cancel-onboarding").addEventListener("click", async () => {
    const res = await apiJson("/api/session/new", { method: "POST", body: {} });
    if (res.ok && res.data && res.data.state) {
      state.snapshot = res.data.state;
      renderState();
    }
  });

  el("btn-quit").addEventListener("click", async () => {
    await apiJson("/api/shutdown", { method: "POST", body: {} });
    showToast("Server shutting down...", "info");
  });
}

async function bootstrapAuth() {
  const rawHash = window.location.hash || "";
  let token = "";
  if (rawHash.startsWith("#")) {
    const params = new URLSearchParams(rawHash.slice(1));
    token = params.get("token") || "";
  }
  if (token) {
    // Strip fragment immediately before awaiting network round-trip.
    window.history.replaceState(null, "", "/");
    const authRes = await apiJson("/api/auth", {
      method: "POST",
      body: { token },
    });
    if (!authRes.ok) {
      setAuthError("Invalid launch authentication token.");
      return false;
    }
  }
  return true;
}

async function init() {
  const initialTheme = document.documentElement.getAttribute("data-theme") || "light";
  applyTheme(initialTheme);
  wireControls();
  const authed = await bootstrapAuth();
  if (!authed) return;
  const hydrated = await hydrateAll();
  if (!hydrated) return;
  connectEventSource();
}

init();
