/**
 * XSS-safe Request Inspector (Headers | Body | Timing | TLS) + waterfall footer.
 * Displays ALL headers, cookies, tokens, and bodies FULL AND UNREDACTED verbatim
 * in both themes (zero dot-masking).
 * Strictly uses document.createElement + textContent; HTML preview uses <iframe sandbox="">.
 */

function makeEl(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function shellQuote(value) {
  return `'${String(value ?? "").replace(/'/g, "'\\''")}'`;
}

function appendKvSection(container, title, entries) {
  const section = makeEl("div", "kv-section");
  section.appendChild(makeEl("h3", "kv-section-title", title));
  if (!entries.length) {
    section.appendChild(makeEl("div", "kv-empty", "None"));
    container.appendChild(section);
    return;
  }
  const list = makeEl("div", "kv-list");
  for (const [key, val] of entries) {
    const row = makeEl("div", "kv-row");
    row.appendChild(makeEl("span", "kv-key", key));
    row.appendChild(makeEl("span", "kv-sep", ":"));
    row.appendChild(makeEl("span", "kv-val", val === null || val === undefined ? "—" : String(val)));
    list.appendChild(row);
  }
  section.appendChild(list);
  container.appendChild(section);
}

function formatCompactUrl(rawUrl) {
  const s = String(rawUrl || "");
  try {
    const parsed = new URL(s);
    if (parsed.protocol === "http:" || parsed.protocol === "https:" || parsed.protocol === "ws:" || parsed.protocol === "wss:") {
      return `${parsed.pathname}${parsed.search}${parsed.hash}` || "/";
    }
  } catch (_err) {
    // Non-absolute URL fallback.
  }
  return s;
}

function dictEntries(obj) {
  if (!obj || typeof obj !== "object") return [];
  return Object.entries(obj).map(([k, v]) => [k, typeof v === "object" ? JSON.stringify(v) : String(v)]);
}

function appendJsonNode(parent, value, indent = 0) {
  const pad = "  ".repeat(indent);
  if (value === null) {
    parent.appendChild(makeEl("span", "json-null", "null"));
    return;
  }
  if (typeof value === "boolean") {
    parent.appendChild(makeEl("span", "json-bool", String(value)));
    return;
  }
  if (typeof value === "number") {
    parent.appendChild(makeEl("span", "json-number", String(value)));
    return;
  }
  if (typeof value === "string") {
    parent.appendChild(makeEl("span", "json-string", JSON.stringify(value)));
    return;
  }
  if (Array.isArray(value)) {
    if (!value.length) {
      parent.appendChild(document.createTextNode("[]"));
      return;
    }
    parent.appendChild(document.createTextNode("[\n"));
    value.forEach((item, idx) => {
      parent.appendChild(document.createTextNode(`${pad}  `));
      appendJsonNode(parent, item, indent + 1);
      if (idx < value.length - 1) parent.appendChild(document.createTextNode(","));
      parent.appendChild(document.createTextNode("\n"));
    });
    parent.appendChild(document.createTextNode(`${pad}]`));
    return;
  }
  if (typeof value === "object") {
    const keys = Object.keys(value);
    if (!keys.length) {
      parent.appendChild(document.createTextNode("{}"));
      return;
    }
    parent.appendChild(document.createTextNode("{\n"));
    keys.forEach((k, idx) => {
      parent.appendChild(document.createTextNode(`${pad}  `));
      parent.appendChild(makeEl("span", "json-key", JSON.stringify(k)));
      parent.appendChild(document.createTextNode(": "));
      appendJsonNode(parent, value[k], indent + 1);
      if (idx < keys.length - 1) parent.appendChild(document.createTextNode(","));
      parent.appendChild(document.createTextNode("\n"));
    });
    parent.appendChild(document.createTextNode(`${pad}}`));
    return;
  }
  parent.appendChild(document.createTextNode(String(value)));
}

function buildWaterfallSegments(txn) {
  const prov = txn && txn.response_provenance;
  const timing = prov && prov.timing;
  if (!timing || typeof timing !== "object") return null;

  const num = (v) => (typeof v === "number" && Number.isFinite(v) && v >= 0 ? v : null);
  const dnsStart = num(timing.dnsStart) ?? 0;
  const dnsEnd = num(timing.dnsEnd);
  const connStart = num(timing.connectStart) ?? (dnsEnd ?? 0);
  const connEnd = num(timing.connectEnd);
  const sslStart = num(timing.sslStart);
  const sslEnd = num(timing.sslEnd);
  const sendEnd = num(timing.sendEnd) ?? (connEnd ?? 0);
  const recvStart = num(timing.receiveHeadersStart) ?? num(timing.receiveHeadersEnd);
  const recvEnd = num(timing.receiveHeadersEnd) ?? recvStart;

  const dns = dnsEnd !== null && dnsEnd >= dnsStart ? dnsEnd - dnsStart : 0;
  let tcp = 0;
  let tls = 0;
  if (connEnd !== null && connEnd >= connStart) {
    if (sslStart !== null && sslEnd !== null && sslEnd >= sslStart) {
      tls = sslEnd - sslStart;
      tcp = Math.max(0, sslStart - connStart);
    } else {
      tcp = connEnd - connStart;
    }
  }
  const ttfb = recvStart !== null && recvStart >= sendEnd ? recvStart - sendEnd : 0;
  const download =
    recvEnd !== null && recvStart !== null && recvEnd > recvStart
      ? recvEnd - recvStart
      : (typeof txn.duration_ms === "number" && recvStart !== null && txn.duration_ms > recvStart
          ? txn.duration_ms - recvStart
          : 0);

  const segments = [
    { key: "dns", label: "DNS", cls: "wf-dns", ms: roundMs(dns) },
    { key: "tcp", label: "TCP", cls: "wf-tcp", ms: roundMs(tcp) },
    { key: "tls", label: "TLS", cls: "wf-tls", ms: roundMs(tls) },
    { key: "ttfb", label: "TTFB", cls: "wf-ttfb", ms: roundMs(ttfb) },
    { key: "download", label: "Download", cls: "wf-download", ms: roundMs(download) },
  ];
  const total = segments.reduce((acc, s) => acc + s.ms, 0);
  if (total <= 0) return null;
  return { segments, total: roundMs(total) };
}

function roundMs(n) {
  return Math.round(Number(n || 0) * 100) / 100;
}

function isJsonMime(mime) {
  const m = String(mime || "").toLowerCase();
  return m.includes("json");
}

function isHtmlMime(mime) {
  const m = String(mime || "").toLowerCase();
  return m.includes("html");
}

export class RequestInspector {
  constructor(root, { apiJson, showToast, formatBytes }) {
    this.root = root;
    this.apiJson = apiJson;
    this.showToast = showToast;
    this.formatBytes = formatBytes;
    this.txn = null;
    this.activeTab = "headers";
    this.bodySide = "response";
    this.bodyCache = new Map();
    this.showHtmlPreview = false;
    this.renderEmpty();
  }

  renderEmpty() {
    this.root.replaceChildren(
      makeEl("div", "empty-state", "Select a request row to inspect full unredacted headers, body, timing, and TLS details.")
    );
  }

  selectTransaction(txn) {
    this.txn = txn;
    this.showHtmlPreview = false;
    if (!txn) {
      this.renderEmpty();
      return;
    }
    this.render();
  }

  updateTransaction(txn) {
    if (!this.txn || !txn || this.txn.sequence !== txn.sequence) return;
    this.txn = txn;
    this.bodyCache.delete(`${txn.sequence}:response`);
    this.bodyCache.delete(`${txn.sequence}:request`);
    this.render();
  }

  _copyCurl() {
    const t = this.txn;
    if (!t) return;
    const parts = ["curl", "-X", shellQuote(t.method || "GET")];
    const hdrs = t.request_headers || {};
    for (const [k, v] of Object.entries(hdrs)) {
      if (String(k).startsWith(":")) continue;
      parts.push("-H", shellQuote(`${k}: ${v}`));
    }
    if (t.has_post_data) {
      parts.push("--data-raw", shellQuote("<inspect Request Body tab for full payload>"));
    }
    parts.push(shellQuote(t.url || ""));
    this._copyText(parts.join(" "), "cURL command copied");
  }

  async _copyText(text, successMsg) {
    try {
      await navigator.clipboard.writeText(String(text || ""));
      this.showToast(successMsg, "success");
    } catch (_err) {
      this.showToast("Clipboard unavailable", "error");
    }
  }

  render() {
    const t = this.txn;
    if (!t) {
      this.renderEmpty();
      return;
    }

    const wrap = document.createDocumentFragment();
    const header = makeEl("div", "inspector-header");

    const topRow = makeEl("div", "inspector-top-row");
    topRow.appendChild(makeEl("h2", "inspector-heading", "Request Inspector"));

    const utilBtns = makeEl("div", "inspector-util-btns");
    const copyUrlBtn = makeEl("button", "btn btn-ghost btn-sm", "Copy");
    copyUrlBtn.type = "button";
    copyUrlBtn.title = "Copy full URL";
    copyUrlBtn.addEventListener("click", () => this._copyText(t.url || "", "URL copied"));
    const curlBtn = makeEl("button", "btn btn-ghost btn-sm", "Copy cURL");
    curlBtn.type = "button";
    curlBtn.title = "Copy as cURL command";
    curlBtn.addEventListener("click", () => this._copyCurl());
    utilBtns.appendChild(copyUrlBtn);
    utilBtns.appendChild(curlBtn);
    topRow.appendChild(utilBtns);

    const subtitleRow = makeEl("div", "inspector-subtitle");
    const compactPath = formatCompactUrl(t.url);
    const urlEl = makeEl("span", "inspector-url", `${t.method || "?"} ${compactPath}`);
    urlEl.title = t.url || "";
    const statusLabel =
      t.status !== null && t.status !== undefined
        ? `${t.status} ${t.status_text || ""}`.trim()
        : (t.error ? "ERR" : "PENDING");
    const statusCls = t.is_error || (t.status && Number(t.status) >= 400)
      ? "inspector-status-badge is-err"
      : (t.status === null || t.status === undefined ? "inspector-status-badge is-pending" : "inspector-status-badge is-ok");
    const statusBadge = makeEl("span", statusCls, statusLabel);
    subtitleRow.appendChild(urlEl);
    subtitleRow.appendChild(statusBadge);

    const tabs = makeEl("div", "inspector-tabs");
    for (const [key, label] of [
      ["headers", "Headers"],
      ["body", "Body"],
      ["timing", "Timing"],
      ["tls", "TLS"],
    ]) {
      const btn = makeEl("button", "tab-btn", label);
      btn.type = "button";
      btn.classList.toggle("is-active", this.activeTab === key);
      btn.addEventListener("click", () => {
        this.activeTab = key;
        this.render();
      });
      tabs.appendChild(btn);
    }

    header.appendChild(topRow);
    header.appendChild(subtitleRow);
    header.appendChild(tabs);
    wrap.appendChild(header);

    const body = makeEl("div", "inspector-body");
    if (this.activeTab === "headers") this._renderHeadersTab(body, t);
    if (this.activeTab === "body") this._renderBodyTab(body, t);
    if (this.activeTab === "timing") this._renderTimingTab(body, t);
    if (this.activeTab === "tls") this._renderTlsTab(body, t);
    wrap.appendChild(body);

    wrap.appendChild(this._buildWaterfallFooter(t));
    this.root.replaceChildren(wrap);
  }

  _renderHeadersTab(container, t) {
    appendKvSection(container, "Request Headers", dictEntries(t.request_headers));
    if (t.extra_request_headers && Object.keys(t.extra_request_headers).length) {
      appendKvSection(container, "Extra Wire Request Headers", dictEntries(t.extra_request_headers));
    }
    appendKvSection(container, "Response Headers", dictEntries(t.response_headers));
    if (t.extra_response_headers && Object.keys(t.extra_response_headers).length) {
      appendKvSection(container, "Extra Wire Response Headers", dictEntries(t.extra_response_headers));
    }

    if (isJsonMime(t.content_type) && t.resource && t.resource.file_path) {
      const previewSlot = makeEl("div", "json-preview-wrap");
      const holder = makeEl("pre", "body-pre", "Loading JSON preview...");
      previewSlot.appendChild(holder);
      container.appendChild(previewSlot);
      this._fetchBody(t.sequence, "response").then((res) => {
        if (!this.txn || this.txn.sequence !== t.sequence) return;
        if (res.status === 202) {
          holder.textContent = "Finalizing response body on disk...";
          return;
        }
        if (!res.ok || !res.data || res.data.status !== "ok" || !res.data.text) {
          holder.textContent = (res.data && res.data.body_status) || "Preview unavailable";
          return;
        }
        const pre = makeEl("pre", "body-pre");
        try {
          appendJsonNode(pre, JSON.parse(res.data.text));
        } catch (_err) {
          pre.textContent = res.data.text;
        }
        previewSlot.replaceChild(pre, holder);
      });
    }

    const generalEntries = [
      ["URL", t.url],
      ["Method", t.method],
      ["Status", t.status !== null && t.status !== undefined ? `${t.status} ${t.status_text || ""}`.trim() : "—"],
      ["Resource Type", t.resource_type || "—"],
      ["Content Type", t.content_type || "—"],
      ["Body Status", t.body_status || "PENDING"],
      ["Request Body Status", t.request_body_status || "—"],
      ["Correlation", t.correlation_state || "UNKNOWN"],
      ["Error", t.error || "—"],
    ];
    appendKvSection(container, "General", generalEntries);
  }

  async _fetchBody(seq, side) {
    const cacheKey = `${seq}:${side}`;
    if (this.bodyCache.has(cacheKey)) {
      return this.bodyCache.get(cacheKey);
    }
    const res = await this.apiJson(`/api/transactions/${seq}/body?side=${side}`);
    if (res.status !== 202) {
      this.bodyCache.set(cacheKey, res);
    }
    return res;
  }

  _renderBodyTab(container, t) {
    const toolbar = makeEl("div", "body-toolbar");
    const sideToggle = makeEl("div", "filter-chips");
    for (const [side, label] of [
      ["response", "Response"],
      ["request", "Request"],
    ]) {
      const btn = makeEl("button", "chip", label);
      btn.type = "button";
      btn.classList.toggle("is-active", this.bodySide === side);
      btn.addEventListener("click", () => {
        this.bodySide = side;
        this.showHtmlPreview = false;
        this.render();
      });
      sideToggle.appendChild(btn);
    }

    const actions = makeEl("div", "onboarding-actions");
    const dlLink = makeEl("a", "btn btn-secondary btn-sm", "Download");
    dlLink.href = `/api/transactions/${t.sequence}/body?side=${this.bodySide}&download=1`;
    dlLink.target = "_blank";
    dlLink.rel = "noopener noreferrer";
    actions.appendChild(dlLink);

    toolbar.appendChild(sideToggle);
    toolbar.appendChild(actions);
    container.appendChild(toolbar);

    const slot = makeEl("div");
    slot.appendChild(makeEl("div", "empty-state", "Loading body..."));
    container.appendChild(slot);

    const activeSide = this.bodySide;
    this._fetchBody(t.sequence, activeSide).then((res) => {
      if (!this.txn || this.txn.sequence !== t.sequence || this.bodySide !== activeSide) return;
      const frag = document.createDocumentFragment();
      if (res.status === 202) {
        frag.appendChild(makeEl("div", "notice-box is-info", "Body is still finalizing to disk (HTTP 202 pending)."));
        slot.replaceChildren(frag);
        return;
      }
      if (!res.ok) {
        frag.appendChild(makeEl("div", "notice-box", (res.data && res.data.error) || `Body fetch failed (${res.status})`));
        slot.replaceChildren(frag);
        return;
      }
      const d = res.data || {};
      if (d.status !== "ok") {
        const lines = [`Status: ${d.body_status || "UNAVAILABLE"}`];
        if (d.post_data_sha256) lines.push(`post_data_sha256: ${d.post_data_sha256}`);
        frag.appendChild(makeEl("div", "notice-box is-info", lines.join(" | ")));
        slot.replaceChildren(frag);
        return;
      }

      const metaBar = makeEl("div", "notice-box is-info");
      metaBar.textContent = `${d.content_type || "application/octet-stream"} | ${this.formatBytes(d.total_bytes || d.size)} | ${d.body_status || "SAVED"}`;
      frag.appendChild(metaBar);

      if (d.truncated) {
        frag.appendChild(
          makeEl("div", "notice-box", "Preview truncated at 1 MiB. Click Download to fetch the full unredacted file.")
        );
      }

      if (d.encoding === "image" && d.artifact_url) {
        const img = document.createElement("img");
        img.className = "artifact-preview-img";
        img.src = d.artifact_url;
        img.alt = "Captured image body";
        frag.appendChild(img);
      } else if (d.encoding === "utf-8") {
        const text = d.text || "";
        const copyBtn = makeEl("button", "btn btn-secondary btn-sm", "Copy Body");
        copyBtn.type = "button";
        copyBtn.addEventListener("click", () => this._copyText(text, "Body copied"));
        actions.insertBefore(copyBtn, dlLink);

        if (isHtmlMime(d.content_type)) {
          const togglePreview = makeEl(
            "button",
            "btn btn-secondary btn-sm",
            this.showHtmlPreview ? "Hide HTML Preview" : "Sandboxed HTML Preview"
          );
          togglePreview.type = "button";
          togglePreview.addEventListener("click", () => {
            this.showHtmlPreview = !this.showHtmlPreview;
            this.render();
          });
          actions.insertBefore(togglePreview, dlLink);

          if (this.showHtmlPreview) {
            const iframe = document.createElement("iframe");
            iframe.className = "html-preview-frame";
            // Empty sandbox attribute: blocks scripts, forms, popups, and same-origin access.
            iframe.setAttribute("sandbox", "");
            iframe.srcdoc = text;
            frag.appendChild(iframe);
          }
        }

        const pre = makeEl("pre", "body-pre");
        if (isJsonMime(d.content_type)) {
          try {
            appendJsonNode(pre, JSON.parse(text));
          } catch (_err) {
            pre.textContent = text;
          }
        } else {
          pre.textContent = text;
        }
        frag.appendChild(pre);
      } else {
        const pre = makeEl("pre", "body-pre");
        pre.textContent = d.data_b64 || "";
        frag.appendChild(pre);
      }

      slot.replaceChildren(frag);
    });
  }

  _renderTimingTab(container, t) {
    const wf = buildWaterfallSegments(t);
    if (!wf) {
      container.appendChild(makeEl("div", "notice-box is-info", "No CDP timing available for this transaction."));
      return;
    }

    const block = makeEl("div", "kv-section");
    block.appendChild(makeEl("h3", "kv-section-title", `Timing Waterfall (${wf.total} ms)`));
    const rows = makeEl("div", "waterfall-rows");
    let offsetPct = 0;

    for (const seg of wf.segments) {
      const widthPct = wf.total > 0 ? Math.max(0, (seg.ms / wf.total) * 100) : 0;
      const row = makeEl("div", "waterfall-row");
      row.appendChild(makeEl("span", "", seg.label));

      const bg = makeEl("div", "waterfall-bar-bg");
      const fill = makeEl("div", `waterfall-bar-fill ${seg.cls}`);
      // Applied via CSSOM so CSP style-src 'self' remains clean.
      fill.style.marginLeft = `${offsetPct.toFixed(2)}%`;
      fill.style.width = `${widthPct.toFixed(2)}%`;
      bg.appendChild(fill);
      row.appendChild(bg);

      row.appendChild(makeEl("span", "", `${seg.ms} ms`));
      rows.appendChild(row);
      offsetPct += widthPct;
    }

    block.appendChild(rows);
    container.appendChild(block);
    appendKvSection(container, "Raw CDP Timing", dictEntries((t.response_provenance || {}).timing));
  }

  _renderTlsTab(container, t) {
    appendKvSection(container, "TLS Security Details", dictEntries(t.tls_security_details));
    appendKvSection(container, "Response Provenance", dictEntries(t.response_provenance));
    if (t.extra_response_status_code !== null && t.extra_response_status_code !== undefined) {
      appendKvSection(container, "Extra Wire Response", [
        ["extra_response_status_code", t.extra_response_status_code],
        ["extra_response_headers_text", t.extra_response_headers_text || "—"],
      ]);
    }
    if (t.extra_request_metadata) {
      appendKvSection(container, "Extra Request Metadata", dictEntries(t.extra_request_metadata));
    }
    if (t.extra_response_metadata) {
      appendKvSection(container, "Extra Response Metadata", dictEntries(t.extra_response_metadata));
    }
  }

  _buildWaterfallFooter(t) {
    const footer = makeEl("div", "waterfall-footer");
    const wf = buildWaterfallSegments(t);
    if (!wf) {
      footer.appendChild(makeEl("div", "waterfall-legend", "Timing: no CDP waterfall data"));
      return footer;
    }

    const track = makeEl("div", "waterfall-track");
    const legend = makeEl("div", "waterfall-legend");
    for (const seg of wf.segments) {
      const pct = wf.total > 0 ? (seg.ms / wf.total) * 100 : 0;
      const bar = makeEl("div", `wf-segment ${seg.cls}`);
      bar.style.width = `${pct.toFixed(2)}%`;
      bar.title = `${seg.label}: ${seg.ms} ms`;
      track.appendChild(bar);

      const item = makeEl("span", "wf-legend-item");
      const top = makeEl("span", "wf-legend-top");
      top.appendChild(makeEl("span", `wf-dot ${seg.cls}`));
      top.appendChild(document.createTextNode(seg.label));
      item.appendChild(top);
      item.appendChild(makeEl("span", "wf-legend-val", `${seg.ms}ms`));
      legend.appendChild(item);
    }
    footer.appendChild(track);
    footer.appendChild(legend);
    return footer;
  }
}
