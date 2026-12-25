"""Browser JS probes for Phase 11 timing waterfalls, environment metadata, and Phase 20 Web Vitals."""

WEB_VITALS_OBSERVER_JS = """(() => {
    if (window.__recorder_webVitalsInstalled) return;
    try {
        Object.defineProperty(window, '__recorder_webVitalsInstalled', {
            value: true,
            writable: false,
            configurable: false,
            enumerable: false
        });
    } catch (e) {
        return;
    }

    const VITAL_TYPES = ['paint', 'largest-contentful-paint', 'layout-shift', 'longtask', 'mark', 'measure'];
    const MAX_VITALS = 500;
    const MAX_DETAIL_LEN = 4096;
    const entries = [];
    const observers = [];
    let truncated = false;

    function getOrigin() {
        try { return String(window.location ? window.location.origin : ''); } catch (e) { return ''; }
    }

    function round2(n) {
        return (typeof n === 'number' && Number.isFinite(n)) ? Math.round(n * 100) / 100 : null;
    }

    function round4(n) {
        return (typeof n === 'number' && Number.isFinite(n)) ? Math.round(n * 10000) / 10000 : null;
    }

    function safeDetail(d) {
        if (d === undefined || d === null) return null;
        try {
            const s = JSON.stringify(d);
            if (typeof s !== 'string') return null;
            if (s.length > MAX_DETAIL_LEN) {
                return { __truncated: true, preview: s.slice(0, MAX_DETAIL_LEN) };
            }
            return JSON.parse(s);
        } catch (e) {
            try {
                return String(d).slice(0, MAX_DETAIL_LEN);
            } catch (e2) {
                return null;
            }
        }
    }

    function mapVital(e) {
        const t = e.entryType;
        if (t === 'paint') {
            return {
                entryType: t,
                name: e.name || '',
                startTime: round2(e.startTime),
                duration: round2(e.duration)
            };
        }
        if (t === 'largest-contentful-paint') {
            let tag = null;
            try {
                if (e.element && e.element.tagName) {
                    tag = String(e.element.tagName).toLowerCase();
                }
            } catch (err) {}
            return {
                entryType: t,
                name: e.name || '',
                startTime: round2(e.startTime),
                renderTime: round2(e.renderTime),
                loadTime: round2(e.loadTime),
                size: typeof e.size === 'number' ? e.size : null,
                id: e.id || '',
                url: e.url || '',
                element_tag: tag
            };
        }
        if (t === 'layout-shift') {
            return {
                entryType: t,
                name: e.name || '',
                startTime: round2(e.startTime),
                value: round4(e.value),
                hadRecentInput: Boolean(e.hadRecentInput),
                lastInputTime: round2(e.lastInputTime)
            };
        }
        if (t === 'longtask') {
            return {
                entryType: t,
                name: e.name || '',
                startTime: round2(e.startTime),
                duration: round2(e.duration)
            };
        }
        return {
            entryType: t,
            name: e.name || '',
            startTime: round2(e.startTime),
            duration: round2(e.duration),
            detail: safeDetail(e.detail)
        };
    }

    function pushEntry(e) {
        if (!e || typeof e !== 'object') return;
        if (entries.length >= MAX_VITALS) {
            truncated = true;
            return;
        }
        try {
            entries.push(mapVital(e));
        } catch (err) {}
    }

    if (typeof PerformanceObserver === 'function') {
        for (const t of VITAL_TYPES) {
            try {
                const po = new PerformanceObserver((list) => {
                    try {
                        for (const item of list.getEntries()) {
                            pushEntry(item);
                        }
                    } catch (err) {}
                });
                po.observe({ type: t, buffered: true });
                observers.push(po);
            } catch (err) {}
        }
    }

    function getWebVitals() {
        for (const po of observers) {
            try {
                const recs = po.takeRecords();
                if (recs && recs.length) {
                    for (const item of recs) {
                        pushEntry(item);
                    }
                }
            } catch (err) {}
        }
        return {
            origin: getOrigin(),
            entries: entries.slice(),
            truncated: truncated
        };
    }

    try {
        Object.defineProperty(window, '__recorder_getWebVitals', {
            value: getWebVitals,
            writable: false,
            configurable: false,
            enumerable: false
        });
    } catch (e) {}

    function flushVitals(ev) {
        if (typeof window.record_timing_vitals !== 'function') return;
        try {
            const snap = getWebVitals();
            if (!snap.entries.length) return;
            window.record_timing_vitals({
                reason: (ev && ev.type) ? ev.type : 'unload',
                origin: snap.origin,
                entries: snap.entries,
                truncated: snap.truncated
            }).catch(() => {});
        } catch (e) {}
    }

    try {
        document.addEventListener('visibilitychange', (ev) => {
            if (document.visibilityState === 'hidden') flushVitals(ev);
        }, { capture: true, passive: true });
    } catch (e) {}
    try {
        window.addEventListener('pagehide', flushVitals, { capture: true, passive: true });
    } catch (e) {}
    try {
        window.addEventListener('beforeunload', flushVitals, { capture: true, passive: true });
    } catch (e) {}
})();
"""


TIMING_SNAPSHOT_JS = """(opts) => {
    const maxEntries = (opts && opts.maxEntries) ? opts.maxEntries : 500;
    if (typeof performance === 'undefined' || typeof performance.getEntriesByType !== 'function') {
        return { origin: '', entries: [], truncated: false };
    }
    let origin = '';
    try { origin = String(window.location ? window.location.origin : ''); } catch (e) {}

    const VITAL_TYPES = ['paint', 'largest-contentful-paint', 'layout-shift', 'longtask', 'mark', 'measure'];
    const MAX_DETAIL_LEN = 4096;

    function round2(n) {
        return (typeof n === 'number' && Number.isFinite(n)) ? Math.round(n * 100) / 100 : null;
    }

    function round4(n) {
        return (typeof n === 'number' && Number.isFinite(n)) ? Math.round(n * 10000) / 10000 : null;
    }

    function safeDetail(d) {
        if (d === undefined || d === null) return null;
        try {
            const s = JSON.stringify(d);
            if (typeof s !== 'string') return null;
            if (s.length > MAX_DETAIL_LEN) {
                return { __truncated: true, preview: s.slice(0, MAX_DETAIL_LEN) };
            }
            return JSON.parse(s);
        } catch (e) {
            try { return String(d).slice(0, MAX_DETAIL_LEN); } catch (e2) { return null; }
        }
    }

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

    function mapVitalFallback(e) {
        const t = e.entryType;
        if (t === 'paint') {
            return { entryType: t, name: e.name || '', startTime: round2(e.startTime), duration: round2(e.duration) };
        }
        if (t === 'largest-contentful-paint') {
            let tag = null;
            try { if (e.element && e.element.tagName) tag = String(e.element.tagName).toLowerCase(); } catch (err) {}
            return {
                entryType: t,
                name: e.name || '',
                startTime: round2(e.startTime),
                renderTime: round2(e.renderTime),
                loadTime: round2(e.loadTime),
                size: typeof e.size === 'number' ? e.size : null,
                id: e.id || '',
                url: e.url || '',
                element_tag: tag
            };
        }
        if (t === 'layout-shift') {
            return {
                entryType: t,
                name: e.name || '',
                startTime: round2(e.startTime),
                value: round4(e.value),
                hadRecentInput: Boolean(e.hadRecentInput),
                lastInputTime: round2(e.lastInputTime)
            };
        }
        if (t === 'longtask') {
            return { entryType: t, name: e.name || '', startTime: round2(e.startTime), duration: round2(e.duration) };
        }
        return {
            entryType: t,
            name: e.name || '',
            startTime: round2(e.startTime),
            duration: round2(e.duration),
            detail: safeDetail(e.detail)
        };
    }

    const navEntries = [];
    try {
        for (const e of performance.getEntriesByType('navigation')) navEntries.push(mapEntry(e));
    } catch (e) {}
    const resourceEntries = [];
    try {
        for (const e of performance.getEntriesByType('resource')) resourceEntries.push(mapEntry(e));
    } catch (e) {}

    const vitalEntries = [];
    let truncated = false;
    if (typeof window.__recorder_getWebVitals === 'function') {
        try {
            const vitals = window.__recorder_getWebVitals();
            if (vitals && Array.isArray(vitals.entries)) {
                for (const ve of vitals.entries) vitalEntries.push(ve);
                if (vitals.truncated) truncated = true;
            }
        } catch (e) {}
    } else {
        for (const vt of VITAL_TYPES) {
            try {
                for (const e of performance.getEntriesByType(vt)) {
                    vitalEntries.push(mapVitalFallback(e));
                }
            } catch (e) {}
        }
    }

    const priority = navEntries.concat(vitalEntries);
    let slice;
    if (priority.length >= maxEntries) {
        truncated = truncated || priority.length > maxEntries || resourceEntries.length > 0;
        slice = priority.slice(0, maxEntries);
    } else {
        const resBudget = maxEntries - priority.length;
        if (resourceEntries.length > resBudget) {
            truncated = true;
            slice = priority.concat(resourceEntries.slice(0, resBudget));
        } else {
            slice = priority.concat(resourceEntries);
        }
    }
    return { origin: origin, entries: slice, truncated: truncated };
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
