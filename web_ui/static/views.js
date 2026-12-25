/**
 * XSS-safe view renderers for Network table, Streams, Storage, Console, Media,
 * and 51-field Settings form.
 * Zero HTML string sinks: strictly document.createElement + textContent.
 */

function makeEl(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function methodBadgeClass(method) {
  const m = String(method || "").toUpperCase();
  if (m === "GET" || m === "HEAD") return "method-pill method-get";
  if (m === "POST") return "method-pill method-post";
  if (m === "PUT" || m === "PATCH") return "method-pill method-put";
  if (m === "WSS" || m === "WS") return "method-pill method-ws";
  if (m === "DELETE") return "method-pill method-delete";
  return "method-pill method-other";
}

function statusBadgeClass(status) {
  if (status === null || status === undefined || status === "") return "status-pill status-pending";
  const n = Number(status);
  if (n === 101) return "status-pill status-101";
  if (n >= 500) return "status-pill status-5xx";
  if (n >= 400) return "status-pill status-4xx";
  if (n >= 300) return "status-pill status-3xx";
  if (n >= 200) return "status-pill status-2xx";
  return "status-pill status-pending";
}

function splitUrlParts(rawUrl) {
  const s = String(rawUrl || "");
  try {
    const parsed = new URL(s);
    if (parsed.protocol === "http:" || parsed.protocol === "https:" || parsed.protocol === "ws:" || parsed.protocol === "wss:") {
      return { host: parsed.host, path: `${parsed.pathname}${parsed.search}${parsed.hash}` || "/" };
    }
  } catch (_err) {
    // Non-absolute URL fallback.
  }
  return { host: "", path: s };
}

function matchesFilter(txn, filterKind) {
  const kind = (filterKind || "all").toLowerCase();
  if (kind === "all") return true;
  const rtype = String(txn.resource_type || "").toLowerCase();
  const ctype = String(txn.content_type || "").toLowerCase();
  const url = String(txn.url || "").toLowerCase();
  if (kind === "fetch") return rtype === "xhr" || rtype === "fetch";
  if (kind === "doc") return rtype === "document" || rtype === "doc";
  if (kind === "ws") {
    return (
      rtype === "websocket" ||
      rtype === "eventsource" ||
      url.startsWith("ws://") ||
      url.startsWith("wss://") ||
      ctype.includes("text/event-stream")
    );
  }
  if (kind === "errors") return Boolean(txn.is_error);
  return true;
}

function matchesQuery(txn, query) {
  const q = (query || "").trim().toLowerCase();
  if (!q) return true;
  const hay = [
    txn.url,
    txn.method,
    txn.status,
    txn.content_type,
    txn.resource_type,
    txn.error,
    txn.page_id,
  ]
    .filter((v) => v !== null && v !== undefined)
    .join(" ")
    .toLowerCase();
  return hay.includes(q);
}

export class NetworkTableView {
  constructor({ tbody, emptyState, evictionBadge, formatBytes, onSelect }) {
    this.tbody = tbody;
    this.emptyState = emptyState;
    this.evictionBadge = evictionBadge;
    this.formatBytes = formatBytes;
    this.onSelect = onSelect;
  }

  render(items, { filterKind, query, selectedSeq, evictedCount }) {
    if (this.evictionBadge) {
      if (evictedCount > 0) {
        this.evictionBadge.hidden = false;
        this.evictionBadge.textContent = `${evictedCount} older row(s) evicted (2,000 cap)`;
      } else {
        this.evictionBadge.hidden = true;
      }
    }

    const filtered = items.filter(
      (txn) => matchesFilter(txn, filterKind) && matchesQuery(txn, query)
    );

    const frag = document.createDocumentFragment();
    for (const txn of filtered) {
      const tr = makeEl("tr");
      tr.dataset.seq = String(txn.sequence);
      if (txn.sequence === selectedSeq) tr.classList.add("is-selected");
      if (txn.is_error) tr.classList.add("is-error");

      const methodTd = makeEl("td");
      const rawMethod = String(txn.method || "?").toUpperCase();
      const displayMethod =
        String(txn.url || "").startsWith("wss://") && rawMethod === "GET"
          ? "WSS"
          : String(txn.url || "").startsWith("ws://") && rawMethod === "GET"
            ? "WS"
            : rawMethod;
      methodTd.appendChild(makeEl("span", methodBadgeClass(displayMethod), displayMethod));
      tr.appendChild(methodTd);

      const statusTd = makeEl("td", "cell-status");
      const statusText = txn.status !== null && txn.status !== undefined ? String(txn.status) : (txn.error ? "ERR" : "...");
      statusTd.appendChild(makeEl("span", statusBadgeClass(txn.status), statusText));
      tr.appendChild(statusTd);

      const urlTd = makeEl("td", "mono");
      urlTd.title = txn.url || "";
      const parts = splitUrlParts(txn.url);
      if (parts.host) {
        urlTd.appendChild(makeEl("span", "url-host", parts.host));
      }
      urlTd.appendChild(makeEl("span", "url-path", parts.path));
      tr.appendChild(urlTd);

      const sizeText = txn.body_size !== null && txn.body_size !== undefined ? this.formatBytes(txn.body_size) : "—";
      tr.appendChild(makeEl("td", "mono cell-num", sizeText));

      const timeText = txn.duration_ms !== null && txn.duration_ms !== undefined ? `${txn.duration_ms} ms` : "—";
      tr.appendChild(makeEl("td", "mono cell-num", timeText));

      const flagsTd = makeEl("td");
      const prov = txn.response_provenance || {};
      const res = txn.resource || {};
      if (res.deduplicated || txn.body_status === "DEDUPLICATED") {
        flagsTd.appendChild(makeEl("span", "badge flag-dedup", "dedup"));
      }
      if (prov.from_service_worker) {
        flagsTd.appendChild(makeEl("span", "badge flag-sw", "SW"));
      }
      if (prov.from_disk_cache) {
        flagsTd.appendChild(makeEl("span", "badge flag-disk", "disk"));
      }
      if (txn.error && !txn.status) {
        flagsTd.appendChild(makeEl("span", "badge flag-err", "ERR"));
      }
      tr.appendChild(flagsTd);

      tr.addEventListener("click", () => {
        this.tbody.querySelectorAll("tr.is-selected").forEach((r) => r.classList.remove("is-selected"));
        tr.classList.add("is-selected");
        this.onSelect(txn.sequence);
      });

      frag.appendChild(tr);
    }

    this.tbody.replaceChildren(frag);
    this.emptyState.hidden = filtered.length > 0;
  }
}

function summarizeValue(val) {
  if (val === null || val === undefined) return "—";
  if (typeof val === "object") {
    try {
      return JSON.stringify(val);
    } catch (_err) {
      return String(val);
    }
  }
  return String(val);
}

function findArtifactPath(row) {
  for (const key of ["file_path", "body_file", "screenshot_path", "frame_path", "artifact_path"]) {
    if (typeof row[key] === "string" && row[key]) {
      return row[key];
    }
  }
  return null;
}

export class SecondaryStreamView {
  constructor(root, { title, tabs, mode, apiJson }) {
    this.root = root;
    this.title = title;
    this.tabs = tabs;
    this.defaultMode = mode || "table";
    this.apiJson = apiJson;
    this.activeKey = tabs[0] ? tabs[0].key : "";
    this.offset = 0;
    this.limit = 100;
    this.items = [];
    this.hasMore = false;
    this._build();
  }

  _build() {
    const card = makeEl("div", "subview-card");
    const toolbar = makeEl("div", "subview-toolbar");
    const tabGroup = makeEl("div", "subview-tabs");
    this.tabButtons = new Map();

    for (const tab of this.tabs) {
      const btn = makeEl("button", "chip", tab.label);
      btn.type = "button";
      btn.classList.toggle("is-active", tab.key === this.activeKey);
      btn.addEventListener("click", () => {
        this.activeKey = tab.key;
        this.offset = 0;
        this.items = [];
        this.tabButtons.forEach((b, k) => b.classList.toggle("is-active", k === this.activeKey));
        this.loadActive();
      });
      this.tabButtons.set(tab.key, btn);
      tabGroup.appendChild(btn);
    }

    const actions = makeEl("div", "onboarding-actions");
    const refreshBtn = makeEl("button", "btn btn-secondary btn-sm", "Refresh");
    refreshBtn.type = "button";
    refreshBtn.addEventListener("click", () => {
      this.offset = 0;
      this.items = [];
      this.loadActive();
    });
    actions.appendChild(refreshBtn);

    this.loadMoreBtn = makeEl("button", "btn btn-secondary btn-sm", "Load more");
    this.loadMoreBtn.type = "button";
    this.loadMoreBtn.hidden = true;
    this.loadMoreBtn.addEventListener("click", () => this.loadActive(true));
    actions.appendChild(this.loadMoreBtn);

    toolbar.appendChild(tabGroup);
    toolbar.appendChild(actions);

    this.content = makeEl("div", "subview-content");
    card.appendChild(toolbar);
    card.appendChild(this.content);
    this.root.replaceChildren(card);
  }

  _activeTabMode() {
    const tab = this.tabs.find((t) => t.key === this.activeKey);
    return (tab && tab.mode) || this.defaultMode;
  }

  async loadActive(append = false) {
    if (!this.activeKey) return;
    if (!append) {
      this.offset = 0;
      this.items = [];
      this.content.replaceChildren(makeEl("div", "empty-state", "Loading..."));
    }
    const res = await this.apiJson(
      `/api/streams/${encodeURIComponent(this.activeKey)}?offset=${this.offset}&limit=${this.limit}`
    );
    if (!res.ok) {
      const msg = (res.data && res.data.error) || `Failed to load ${this.activeKey}`;
      this.content.replaceChildren(makeEl("div", "notice-box", msg));
      this.loadMoreBtn.hidden = true;
      return;
    }
    const newItems = Array.isArray(res.data.items) ? res.data.items : [];
    this.items = append ? this.items.concat(newItems) : newItems;
    this.offset += newItems.length;
    this.hasMore = Boolean(res.data.has_more);
    this.loadMoreBtn.hidden = !this.hasMore;
    this._render();
  }

  _render() {
    if (!this.items.length) {
      this.content.replaceChildren(
        makeEl("div", "empty-state", `No entries recorded in ${this.activeKey}.jsonl yet.`)
      );
      return;
    }
    if (this._activeTabMode() === "media") {
      this._renderMediaGrid();
    } else {
      this._renderTable();
    }
  }

  _renderMediaGrid() {
    const grid = makeEl("div", "media-grid");
    for (const row of this.items) {
      const card = makeEl("div", "media-card");
      const artifact = findArtifactPath(row);
      if (artifact) {
        const img = document.createElement("img");
        img.src = `/api/artifact?path=${encodeURIComponent(artifact)}`;
        img.alt = row.label || row.trigger || this.activeKey;
        img.loading = "lazy";
        card.appendChild(img);
      }
      const meta = makeEl("div", "media-meta");
      const lines = [
        row.timestamp || row.ts || "",
        row.trigger || row.event_type || "",
        row.width && row.height ? `${row.width}x${row.height}` : "",
        row.url || "",
        artifact || "",
      ].filter(Boolean);
      meta.textContent = lines.join("\n");
      card.appendChild(meta);
      grid.appendChild(card);
    }
    this.content.replaceChildren(grid);
  }

  _renderTable() {
    const colSet = new Set();
    const preferred =
      this.activeKey === "workers"
        ? ["timestamp", "worker_id", "target_type", "session_id", "kind", "url"]
        : ["timestamp", "ts", "event_type", "type", "level", "kind", "name", "origin", "url", "message", "text"];
    for (const key of preferred) {
      if (this.items.some((r) => r && Object.prototype.hasOwnProperty.call(r, key))) {
        colSet.add(key);
      }
    }
    for (const row of this.items) {
      if (row && typeof row === "object") {
        for (const k of Object.keys(row)) {
          colSet.add(k);
          if (colSet.size >= 10) break;
        }
      }
      if (colSet.size >= 10) break;
    }
    const cols = Array.from(colSet);

    const table = makeEl("table", "data-table");
    const thead = makeEl("thead");
    const hrow = makeEl("tr");
    for (const col of cols) {
      hrow.appendChild(makeEl("th", "", col));
    }
    hrow.appendChild(makeEl("th", "", "Artifact / Flags"));
    thead.appendChild(hrow);
    table.appendChild(thead);

    const tbody = makeEl("tbody");
    for (const row of this.items) {
      const tr = makeEl("tr");
      for (const col of cols) {
        tr.appendChild(makeEl("td", "mono", summarizeValue(row[col])));
      }
      const extraTd = makeEl("td");
      if (row.truncated) {
        extraTd.appendChild(makeEl("span", "badge status-pending", "truncated"));
      }
      const artifact = findArtifactPath(row);
      if (artifact) {
        const link = makeEl("a", "badge flag-disk", "artifact");
        link.href = `/api/artifact?path=${encodeURIComponent(artifact)}`;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        extraTd.appendChild(link);
      }
      tr.appendChild(extraTd);
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    this.content.replaceChildren(table);
  }
}

const SETTINGS_GROUPS = [
  {
    title: "Paths & Mode",
    fields: [
      { key: "browser_mode", kind: "enum", options: ["main_chrome", "isolated", "main_chrome_cdp"] },
      { key: "chrome_channel", kind: "enum", options: ["chrome", "chrome-beta", "chrome-dev", "chrome-canary", "msedge"] },
      { key: "output_dir", kind: "str" },
      { key: "user_data_dir", kind: "str" },
      { key: "extension_path", kind: "str" },
      { key: "dialog_policy", kind: "enum", options: ["auto", "observe_cdp", "auto_safe", "accept", "dismiss"] },
      { key: "headless", kind: "readonly_bool" },
    ],
  },
  {
    title: "Core Capture & Dedup",
    fields: [
      { key: "save_response_bodies", kind: "bool" },
      { key: "save_request_bodies", kind: "bool" },
      { key: "save_cookies", kind: "bool" },
      { key: "enable_dedup", kind: "bool" },
      { key: "enable_cdp", kind: "bool" },
      { key: "enable_dom_snapshots", kind: "bool" },
      { key: "enable_interactions", kind: "bool" },
      { key: "enable_console_capture", kind: "bool" },
      { key: "enable_dialog_capture", kind: "bool" },
      { key: "enable_env_metadata", kind: "bool" },
      { key: "enable_stealth_mode", kind: "bool" },
      { key: "enable_timing_capture", kind: "bool" },
    ],
  },
  {
    title: "Streams & Storage",
    fields: [
      { key: "enable_web_storage_capture", kind: "bool" },
      { key: "enable_indexeddb_capture", kind: "bool" },
      { key: "enable_indexeddb_mutations", kind: "bool" },
      { key: "enable_cache_storage_capture", kind: "bool" },
      { key: "enable_cache_storage_bodies", kind: "bool" },
      { key: "enable_live_cookies", kind: "bool" },
      { key: "enable_sse_capture", kind: "bool" },
      { key: "enable_worker_capture", kind: "bool" },
      { key: "enable_messaging_capture", kind: "bool" },
      { key: "enable_webrtc_capture", kind: "bool" },
    ],
  },
  {
    title: "Screenshots & Screencast",
    fields: [
      { key: "screenshot_mode", kind: "enum", options: ["off", "navigation", "interaction", "interval"] },
      { key: "screenshot_format", kind: "enum", options: ["jpeg", "png"] },
      { key: "screenshot_interval_ms", kind: "int", min: 100 },
      { key: "max_screenshots", kind: "int", min: 0 },
      { key: "max_screenshot_bytes", kind: "int", min: 0 },
      { key: "enable_screencast", kind: "bool" },
      { key: "screencast_format", kind: "enum", options: ["jpeg", "png"] },
      { key: "screencast_quality", kind: "int", min: 0, max: 100 },
      { key: "screencast_every_nth_frame", kind: "int", min: 1 },
      { key: "max_screencast_frames", kind: "int", min: 0 },
      { key: "max_screencast_bytes", kind: "int", min: 0 },
    ],
  },
  {
    title: "Size & Queue Limits",
    fields: [
      { key: "max_resource_size", kind: "int", min: 0 },
      { key: "max_dom_snapshot_size", kind: "int", min: 0 },
      { key: "max_request_body_size", kind: "int", min: 0 },
      { key: "max_ws_frame_size", kind: "int", min: 0 },
      { key: "max_persist_queue_items", kind: "int", min: 1 },
      { key: "max_persist_queue_bytes", kind: "int", min: 1 },
      { key: "max_indexeddb_size", kind: "int", min: 0 },
      { key: "max_idb_binary_bytes", kind: "int", min: 0 },
      { key: "max_idb_mutations", kind: "int", min: 0 },
      { key: "max_cache_storage_body_size", kind: "int", min: 0 },
      { key: "max_cache_storage_bytes", kind: "int", min: 0 },
    ],
  },
];

export class SettingsView {
  constructor(root, { apiJson, showToast, onSettingsUpdated }) {
    this.root = root;
    this.apiJson = apiJson;
    this.showToast = showToast;
    this.onSettingsUpdated = onSettingsUpdated;
    this.editable = true;
    this.values = {};
    this.inputs = new Map();
    this._build();
  }

  _build() {
    const card = makeEl("div", "subview-card");
    const toolbar = makeEl("div", "subview-toolbar");
    toolbar.appendChild(makeEl("strong", "", "Settings (51 AppConfig Fields — Full Unredacted Capture)"));

    const actions = makeEl("div", "onboarding-actions");
    this.saveBtn = makeEl("button", "btn btn-primary btn-sm", "Save Settings");
    this.saveBtn.type = "button";
    this.saveBtn.addEventListener("click", () => this.save());
    actions.appendChild(this.saveBtn);
    toolbar.appendChild(actions);

    this.content = makeEl("div", "subview-content");
    this.lockBanner = makeEl(
      "div",
      "notice-box settings-lock-banner",
      "Settings locked while recording or resetting session."
    );
    this.lockBanner.hidden = true;

    this.errorBox = makeEl("div", "settings-error");
    this.errorBox.hidden = true;

    const groupsWrap = makeEl("div", "settings-groups");
    for (const group of SETTINGS_GROUPS) {
      const box = makeEl("div", "settings-group");
      box.appendChild(makeEl("div", "settings-group-title", group.title));
      const grid = makeEl("div", "settings-grid");

      for (const spec of group.fields) {
        const row = makeEl("div", spec.kind === "bool" || spec.kind === "readonly_bool" ? "setting-row setting-row-check" : "setting-row");
        const label = makeEl("label", "setting-label", spec.key);
        label.htmlFor = `setting-${spec.key}`;
        row.appendChild(label);

        let input;
        if (spec.kind === "bool" || spec.kind === "readonly_bool") {
          input = document.createElement("input");
          input.type = "checkbox";
          input.id = `setting-${spec.key}`;
          if (spec.kind === "readonly_bool") {
            input.checked = false;
            input.disabled = true;
            input.title = "Interactive Web UI always runs with headless=false";
          }
        } else if (spec.kind === "enum") {
          input = document.createElement("select");
          input.className = "setting-input";
          input.id = `setting-${spec.key}`;
          for (const optVal of spec.options) {
            const opt = document.createElement("option");
            opt.value = optVal;
            opt.textContent = optVal;
            input.appendChild(opt);
          }
        } else if (spec.kind === "int") {
          input = document.createElement("input");
          input.type = "number";
          input.className = "setting-input";
          input.id = `setting-${spec.key}`;
          if (spec.min !== undefined) input.min = String(spec.min);
          if (spec.max !== undefined) input.max = String(spec.max);
          input.step = "1";
        } else {
          input = document.createElement("input");
          input.type = "text";
          input.className = "setting-input";
          input.id = `setting-${spec.key}`;
        }
        input.dataset.settingKey = spec.key;
        input.dataset.settingKind = spec.kind;
        this.inputs.set(spec.key, input);
        row.appendChild(input);
        grid.appendChild(row);
      }

      box.appendChild(grid);
      groupsWrap.appendChild(box);
    }

    this.content.appendChild(this.lockBanner);
    this.content.appendChild(this.errorBox);
    this.content.appendChild(groupsWrap);
    card.appendChild(toolbar);
    card.appendChild(this.content);
    this.root.replaceChildren(card);
  }

  setEditable(editable) {
    this.editable = Boolean(editable);
    this.lockBanner.hidden = this.editable;
    this.saveBtn.disabled = !this.editable;
    this.inputs.forEach((input) => {
      if (input.dataset.settingKind === "readonly_bool") {
        input.disabled = true;
      } else {
        input.disabled = !this.editable;
      }
    });
  }

  applyValues(settingsObj, editableFlag) {
    this.values = Object.assign({}, settingsObj || {});
    this.inputs.forEach((input, key) => {
      const val = this.values[key];
      const kind = input.dataset.settingKind;
      if (kind === "bool") {
        input.checked = Boolean(val);
      } else if (kind === "readonly_bool") {
        input.checked = false;
      } else if (val !== undefined && val !== null) {
        input.value = String(val);
      }
    });
    if (editableFlag !== undefined) {
      this.setEditable(editableFlag);
    }
  }

  async load() {
    this.errorBox.hidden = true;
    const res = await this.apiJson("/api/settings");
    if (!res.ok) {
      this.errorBox.textContent = (res.data && res.data.error) || "Failed to load settings";
      this.errorBox.hidden = false;
      return;
    }
    this.applyValues(res.data.settings, Boolean(res.data.editable));
  }

  async save() {
    this.errorBox.hidden = true;
    const patch = {};
    this.inputs.forEach((input, key) => {
      const kind = input.dataset.settingKind;
      if (kind === "readonly_bool") return;
      if (kind === "bool") {
        if (input.checked !== Boolean(this.values[key])) {
          patch[key] = input.checked;
        }
      } else if (kind === "int") {
        const parsed = Number.parseInt(input.value, 10);
        if (Number.isNaN(parsed)) {
          patch[key] = input.value;
        } else if (parsed !== Number(this.values[key])) {
          patch[key] = parsed;
        }
      } else if (input.value !== String(this.values[key] ?? "")) {
        patch[key] = input.value;
      }
    });

    if (Object.keys(patch).length === 0) {
      this.showToast("No settings changed", "info");
      return;
    }

    const res = await this.apiJson("/api/settings", {
      method: "PUT",
      body: patch,
    });
    if (!res.ok) {
      const msg = (res.data && res.data.error) || `Settings update failed (${res.status})`;
      this.errorBox.textContent = msg;
      this.errorBox.hidden = false;
      this.showToast(msg, "error");
      return;
    }
    this.applyValues(res.data.settings, Boolean(res.data.editable));
    this.showToast("Settings saved", "success");
    if (this.onSettingsUpdated) this.onSettingsUpdated(res.data.settings);
  }
}
