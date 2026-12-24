"""Browser JS probes for Phase 11 timing waterfalls and environment metadata."""

TIMING_SNAPSHOT_JS = """(opts) => {
    const maxEntries = (opts && opts.maxEntries) ? opts.maxEntries : 500;
    if (typeof performance === 'undefined' || typeof performance.getEntriesByType !== 'function') {
        return { origin: '', entries: [], truncated: false };
    }
    let origin = '';
    try { origin = String(window.location ? window.location.origin : ''); } catch (e) {}

    function diff(a, b) {
        if (typeof a !== 'number' || typeof b !== 'number') return null;
        if (a <= 0 && b <= 0) return null;
        const d = b - a;
        return (d >= 0 && Number.isFinite(d)) ? Math.round(d * 100) / 100 : null;
    }

    function mapEntry(e) {
        const tls = (typeof e.secureConnectionStart === 'number' && e.secureConnectionStart > 0)
            ? diff(e.secureConnectionStart, e.connectEnd)
            : null;
        const out = {
            entryType: e.entryType,
            name: e.name,
            initiatorType: e.initiatorType || null,
            startTime: typeof e.startTime === 'number' ? Math.round(e.startTime * 100) / 100 : null,
            duration: typeof e.duration === 'number' ? Math.round(e.duration * 100) / 100 : null,
            dns_ms: diff(e.domainLookupStart, e.domainLookupEnd),
            tcp_ms: diff(e.connectStart, e.connectEnd),
            tls_ms: tls,
            ttfb_ms: diff(e.requestStart, e.responseStart),
            download_ms: diff(e.responseStart, e.responseEnd),
            total_ms: typeof e.duration === 'number' ? Math.round(e.duration * 100) / 100 : null,
            transferSize: typeof e.transferSize === 'number' ? e.transferSize : null,
            encodedBodySize: typeof e.encodedBodySize === 'number' ? e.encodedBodySize : null,
            decodedBodySize: typeof e.decodedBodySize === 'number' ? e.decodedBodySize : null,
            nextHopProtocol: e.nextHopProtocol || null
        };
        if (e.entryType === 'navigation') {
            out.dom_content_loaded_ms = diff(e.startTime, e.domContentLoadedEventEnd);
            out.load_ms = diff(e.startTime, e.loadEventEnd);
        }
        return out;
    }

    const raw = [];
    try {
        for (const e of performance.getEntriesByType('navigation')) raw.push(e);
    } catch (e) {}
    try {
        for (const e of performance.getEntriesByType('resource')) raw.push(e);
    } catch (e) {}

    let truncated = false;
    let slice = raw;
    if (raw.length > maxEntries) {
        truncated = true;
        slice = raw.slice(0, maxEntries);
    }
    return { origin: origin, entries: slice.map(mapEntry), truncated: truncated };
}"""


ENV_METADATA_JS = """() => {
    let tz = null;
    try { tz = Intl.DateTimeFormat().resolvedOptions().timeZone || null; } catch (e) {}
    let locale = null;
    try { locale = navigator.language || null; } catch (e) {}
    let ua = null;
    try { ua = navigator.userAgent || null; } catch (e) {}
    let dpr = null;
    try { dpr = typeof window.devicePixelRatio === 'number' ? window.devicePixelRatio : null; } catch (e) {}
    let viewport = null;
    try {
        viewport = {
            width: window.innerWidth,
            height: window.innerHeight
        };
    } catch (e) {}
    return {
        viewport: viewport,
        devicePixelRatio: dpr,
        userAgent: ua,
        locale: locale,
        timezone: tz
    };
}"""
