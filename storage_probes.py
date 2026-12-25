"""Browser JS probes for Phase 9 client-side storage capture.

Contains idempotent, bounded, non-breaking JavaScript scripts for:
- Web Storage live mutation hooks and snapshots (`localStorage`, `sessionStorage`)
- IndexedDB database/object-store/record snapshots with safe binary summaries
- Cache Storage metadata-only snapshots

Full unredacted capture is preserved per project data policy.
"""

WEB_STORAGE_HOOK_JS = """(() => {
    if (window.__recorder_webStorageHookInstalled) return;
    try {
        Object.defineProperty(window, '__recorder_webStorageHookInstalled', {
            value: true,
            writable: false,
            configurable: false,
            enumerable: false
        });
    } catch (e) {
        return;
    }

    const MAX_VAL_LEN = 65536;
    const MAX_SNAP_LEN = 2097152;

    function truncVal(v) {
        if (v === null || v === undefined) return { value: null, truncated: false };
        const s = String(v);
        if (s.length > MAX_VAL_LEN) {
            return { value: s.slice(0, MAX_VAL_LEN), truncated: true };
        }
        return { value: s, truncated: false };
    }

    function getOrigin() {
        try {
            return String(window.location ? window.location.origin : '');
        } catch (e) {
            return '';
        }
    }

    function storageName(st) {
        try {
            if (st === window.localStorage) return 'localStorage';
        } catch (e) {}
        try {
            if (st === window.sessionStorage) return 'sessionStorage';
        } catch (e) {}
        return null;
    }

    function emit(payload) {
        if (typeof window.record_web_storage === 'function') {
            try {
                window.record_web_storage(payload).catch(() => {});
            } catch (e) {}
        }
    }

    function snapOne(st, budget) {
        const data = {};
        let truncated = false;
        let remaining = budget;
        try {
            const len = st.length;
            for (let i = 0; i < len; i++) {
                const k = st.key(i);
                if (k === null) continue;
                const rawV = st.getItem(k);
                const tv = truncVal(rawV);
                const cost = k.length + (tv.value ? tv.value.length : 0);
                if (remaining - cost < 0) {
                    truncated = true;
                    break;
                }
                data[k] = tv.value;
                remaining -= cost;
                if (tv.truncated) truncated = true;
            }
        } catch (e) {
            return { data: null, remaining: remaining, truncated: false };
        }
        return { data: data, remaining: remaining, truncated: truncated };
    }

    function sendUnloadSnapshot(ev) {
        const storages = {};
        let truncated = false;
        let remaining = MAX_SNAP_LEN;
        for (const name of ['localStorage', 'sessionStorage']) {
            try {
                const st = window[name];
                if (!st) continue;
                const res = snapOne(st, remaining);
                remaining = res.remaining;
                if (res.data !== null && Object.keys(res.data).length > 0) {
                    storages[name] = res.data;
                }
                if (res.truncated) truncated = true;
            } catch (e) {}
        }
        if (Object.keys(storages).length > 0) {
            emit({
                kind: 'snapshot',
                reason: (ev && ev.type) ? ev.type : 'unload',
                origin: getOrigin(),
                storages: storages,
                truncated: truncated
            });
        }
    }

    if (typeof Storage === 'function' && Storage.prototype) {
        const origSetItem = Storage.prototype.setItem;
        if (typeof origSetItem === 'function') {
            Storage.prototype.setItem = function(key, value) {
                const name = storageName(this);
                let oldRaw = null;
                if (name) {
                    try { oldRaw = this.getItem(key); } catch (e) {}
                }
                const res = origSetItem.call(this, key, value);
                if (name) {
                    const ov = truncVal(oldRaw);
                    const nv = truncVal(value);
                    emit({
                        kind: 'mutation',
                        operation: 'setItem',
                        storage_type: name,
                        origin: getOrigin(),
                        key: String(key),
                        old_value: ov.value,
                        new_value: nv.value,
                        truncated: ov.truncated || nv.truncated
                    });
                }
                return res;
            };
        }

        const origRemoveItem = Storage.prototype.removeItem;
        if (typeof origRemoveItem === 'function') {
            Storage.prototype.removeItem = function(key) {
                const name = storageName(this);
                let oldRaw = null;
                if (name) {
                    try { oldRaw = this.getItem(key); } catch (e) {}
                }
                const res = origRemoveItem.call(this, key);
                if (name) {
                    const ov = truncVal(oldRaw);
                    emit({
                        kind: 'mutation',
                        operation: 'removeItem',
                        storage_type: name,
                        origin: getOrigin(),
                        key: String(key),
                        old_value: ov.value,
                        new_value: null,
                        truncated: ov.truncated
                    });
                }
                return res;
            };
        }

        const origClear = Storage.prototype.clear;
        if (typeof origClear === 'function') {
            Storage.prototype.clear = function() {
                const name = storageName(this);
                const res = origClear.call(this);
                if (name) {
                    emit({
                        kind: 'mutation',
                        operation: 'clear',
                        storage_type: name,
                        origin: getOrigin(),
                        key: null,
                        old_value: null,
                        new_value: null,
                        truncated: false
                    });
                }
                return res;
            };
        }
    }

    window.addEventListener('storage', (ev) => {
        const name = storageName(ev.storageArea);
        const ov = truncVal(ev.oldValue);
        const nv = truncVal(ev.newValue);
        emit({
            kind: 'mutation',
            operation: 'storage_event',
            storage_type: name || 'unknown',
            origin: getOrigin(),
            key: ev.key === null ? null : String(ev.key),
            old_value: ov.value,
            new_value: nv.value,
            truncated: ov.truncated || nv.truncated
        });
    }, { capture: true, passive: true });

    window.addEventListener('pagehide', sendUnloadSnapshot, { capture: true, passive: true });
    window.addEventListener('beforeunload', sendUnloadSnapshot, { capture: true, passive: true });
})();
"""


WEB_STORAGE_SNAPSHOT_JS = """(() => {
    const MAX_VAL_LEN = 65536;
    const MAX_SNAP_LEN = 2097152;

    function truncVal(v) {
        if (v === null || v === undefined) return { value: null, truncated: false };
        const s = String(v);
        if (s.length > MAX_VAL_LEN) {
            return { value: s.slice(0, MAX_VAL_LEN), truncated: true };
        }
        return { value: s, truncated: false };
    }

    let origin = '';
    try { origin = String(window.location ? window.location.origin : ''); } catch (e) {}

    const storages = {};
    let truncated = false;
    let remaining = MAX_SNAP_LEN;

    for (const name of ['localStorage', 'sessionStorage']) {
        try {
            const st = window[name];
            if (!st) continue;
            const data = {};
            const len = st.length;
            for (let i = 0; i < len; i++) {
                const k = st.key(i);
                if (k === null) continue;
                const tv = truncVal(st.getItem(k));
                const cost = k.length + (tv.value ? tv.value.length : 0);
                if (remaining - cost < 0) {
                    truncated = true;
                    break;
                }
                data[k] = tv.value;
                remaining -= cost;
                if (tv.truncated) truncated = true;
            }
            if (Object.keys(data).length > 0) {
                storages[name] = data;
            }
        } catch (e) {}
    }

    return { origin: origin, storages: storages, truncated: truncated };
})()"""


INDEXEDDB_SNAPSHOT_JS = """async (opts) => {
    const maxRecords = (opts && opts.maxRecordsPerStore) ? opts.maxRecordsPerStore : 1000;
    const maxBinaryBytes = (opts && typeof opts.maxBinaryBytes === 'number') ? opts.maxBinaryBytes : (2 * 1024 * 1024);
    const initialRemaining = (opts && typeof opts.remainingTotalBytes === 'number') ? opts.remainingTotalBytes : (25 * 1024 * 1024);
    let remainingBinaryBudget = Math.max(0, initialRemaining);
    const MAX_DEPTH = 12;

    function uint8ToBase64(bytes) {
        const CHUNK = 0x4000;
        let bin = '';
        for (let i = 0; i < bytes.length; i += CHUNK) {
            bin += String.fromCharCode.apply(null, bytes.subarray(i, i + CHUNK));
        }
        return btoa(bin);
    }

    function makeKeyPreview(k) {
        try {
            if (typeof k === 'string') return k.slice(0, 120);
            if (typeof k === 'number' || typeof k === 'boolean') return String(k);
            return JSON.stringify(k).slice(0, 120);
        } catch (e) {
            return String(k).slice(0, 120);
        }
    }

    let origin = '';
    try { origin = String(window.location ? window.location.origin : ''); } catch (e) {}

    if (typeof indexedDB === 'undefined' || typeof indexedDB.databases !== 'function') {
        return { origin: origin, databases: [], binary_artifacts: [], truncated: false };
    }

    const pendingBinaries = [];

    function pushBinaryBuffer(ctx, typeName, byteLen, copyFn) {
        if (!ctx) return;
        if (byteLen > maxBinaryBytes) {
            pendingBinaries.push({
                database: ctx.database,
                store: ctx.store,
                key_preview: ctx.key_preview,
                type: typeName,
                byte_length: byteLen,
                mime_type: null,
                file_name: null,
                bytes: null,
                blobRef: null,
                truncated: true,
                truncation_reason: 'max_idb_binary_bytes'
            });
            return;
        }
        if (byteLen > remainingBinaryBudget) {
            pendingBinaries.push({
                database: ctx.database,
                store: ctx.store,
                key_preview: ctx.key_preview,
                type: typeName,
                byte_length: byteLen,
                mime_type: null,
                file_name: null,
                bytes: null,
                blobRef: null,
                truncated: true,
                truncation_reason: 'max_indexeddb_size'
            });
            return;
        }
        let copied = null;
        try {
            copied = copyFn();
        } catch (e) {
            pendingBinaries.push({
                database: ctx.database,
                store: ctx.store,
                key_preview: ctx.key_preview,
                type: typeName,
                byte_length: byteLen,
                mime_type: null,
                file_name: null,
                bytes: null,
                blobRef: null,
                truncated: false,
                truncation_reason: 'read_error',
                read_error: String(e)
            });
            return;
        }
        remainingBinaryBudget -= byteLen;
        pendingBinaries.push({
            database: ctx.database,
            store: ctx.store,
            key_preview: ctx.key_preview,
            type: typeName,
            byte_length: byteLen,
            mime_type: null,
            file_name: null,
            bytes: copied,
            blobRef: null,
            truncated: false,
            truncation_reason: null
        });
    }

    function safeVal(v, seen, depth, ctx) {
        if (v === null || v === undefined) return v;
        const t = typeof v;
        if (t === 'string' || t === 'number' || t === 'boolean') return v;
        if (t === 'bigint') return { __type: 'BigInt', value: v.toString() };
        if (t === 'function' || t === 'symbol') return String(v);
        if (depth > MAX_DEPTH) return '[MaxDepth]';
        if (v instanceof Date) return v.toISOString();
        if (v instanceof RegExp) return String(v);
        if (typeof ArrayBuffer !== 'undefined' && v instanceof ArrayBuffer) {
            pushBinaryBuffer(ctx, 'ArrayBuffer', v.byteLength, () => new Uint8Array(v).slice());
            return { __type: 'ArrayBuffer', byteLength: v.byteLength };
        }
        if (typeof ArrayBuffer !== 'undefined' && ArrayBuffer.isView(v)) {
            const typeName = (v.constructor && v.constructor.name) ? v.constructor.name : 'TypedArray';
            pushBinaryBuffer(
                ctx,
                typeName,
                v.byteLength,
                () => new Uint8Array(v.buffer, v.byteOffset, v.byteLength).slice()
            );
            return {
                __type: typeName,
                byteLength: v.byteLength
            };
        }
        if (typeof File !== 'undefined' && v instanceof File) {
            if (ctx) {
                pendingBinaries.push({
                    database: ctx.database,
                    store: ctx.store,
                    key_preview: ctx.key_preview,
                    type: 'File',
                    byte_length: v.size,
                    mime_type: v.type || null,
                    file_name: v.name || null,
                    bytes: null,
                    blobRef: v,
                    truncated: false,
                    truncation_reason: null
                });
            }
            return { __type: 'File', name: v.name, byteLength: v.size, type: v.type };
        }
        if (typeof Blob !== 'undefined' && v instanceof Blob) {
            if (ctx) {
                pendingBinaries.push({
                    database: ctx.database,
                    store: ctx.store,
                    key_preview: ctx.key_preview,
                    type: 'Blob',
                    byte_length: v.size,
                    mime_type: v.type || null,
                    file_name: null,
                    bytes: null,
                    blobRef: v,
                    truncated: false,
                    truncation_reason: null
                });
            }
            return { __type: 'Blob', byteLength: v.size, type: v.type };
        }
        if (seen.has(v)) return '[Circular]';
        seen.add(v);
        if (Array.isArray(v)) {
            return v.map((item) => safeVal(item, seen, depth + 1, ctx));
        }
        const out = {};
        try {
            for (const k of Object.keys(v)) {
                out[k] = safeVal(v[k], seen, depth + 1, ctx);
            }
        } catch (e) {
            return String(v);
        }
        return out;
    }

    function readStore(store, limit, dbName, storeName) {
        return new Promise((resolve) => {
            const records = [];
            let truncated = false;
            let req;
            try {
                req = store.openCursor();
            } catch (e) {
                resolve({ records: [], truncated: false, error: String(e) });
                return;
            }
            // Synchronous cursor handler: ZERO awaits before cursor.continue().
            req.onsuccess = (ev) => {
                try {
                    const cursor = ev.target.result;
                    if (!cursor) {
                        resolve({ records: records, truncated: truncated });
                        return;
                    }
                    if (records.length >= limit) {
                        truncated = true;
                        resolve({ records: records, truncated: true });
                        return;
                    }
                    const keySafe = safeVal(cursor.key, new WeakSet(), 0, null);
                    const ctx = {
                        database: dbName,
                        store: storeName,
                        key_preview: makeKeyPreview(keySafe)
                    };
                    records.push({
                        key: keySafe,
                        value: safeVal(cursor.value, new WeakSet(), 0, ctx)
                    });
                    cursor.continue();
                } catch (e) {
                    resolve({ records: records, truncated: truncated, error: String(e) });
                }
            };
            req.onerror = () => resolve({ records: records, truncated: truncated });
        });
    }

    function dumpDb(info) {
        return new Promise((resolve) => {
            if (!info || !info.name) {
                resolve(null);
                return;
            }
            let openReq;
            try {
                openReq = indexedDB.open(info.name);
            } catch (e) {
                resolve(null);
                return;
            }
            openReq.onupgradeneeded = () => {
                try { openReq.transaction.abort(); } catch (e) {}
                resolve(null);
            };
            openReq.onerror = () => resolve(null);
            openReq.onblocked = () => resolve(null);
            openReq.onsuccess = async () => {
                const db = openReq.result;
                db.onversionchange = () => {
                    try { db.close(); } catch (e) {}
                };
                let dbTrunc = false;
                const stores = [];
                try {
                    const names = Array.from(db.objectStoreNames || []);
                    for (const sName of names) {
                        let tx;
                        try {
                            tx = db.transaction(sName, 'readonly');
                            const store = tx.objectStore(sName);
                            const dumped = await readStore(store, maxRecords, info.name, sName);
                            if (dumped.truncated) dbTrunc = true;
                            stores.push({
                                name: sName,
                                key_path: store.keyPath,
                                auto_increment: Boolean(store.autoIncrement),
                                record_count: dumped.records.length,
                                truncated: dumped.truncated,
                                records: dumped.records
                            });
                        } catch (e) {}
                    }
                } finally {
                    try { db.close(); } catch (e) {}
                }
                resolve({
                    name: info.name,
                    version: info.version,
                    truncated: dbTrunc,
                    object_stores: stores
                });
            };
        });
    }

    let dbInfos = [];
    try {
        dbInfos = await indexedDB.databases();
    } catch (e) {
        return { origin: origin, databases: [], binary_artifacts: [], truncated: false };
    }

    const databases = [];
    let anyTrunc = false;
    for (const info of dbInfos) {
        const dumped = await dumpDb(info);
        if (dumped) {
            if (dumped.truncated) anyTrunc = true;
            databases.push(dumped);
        }
    }

    // Pass 2: encode deferred binary buffers and read Blob/File slices outside any cursor/transaction.
    const binaryArtifacts = [];
    for (const item of pendingBinaries) {
        const base = {
            database: item.database,
            store: item.store,
            key_preview: item.key_preview,
            type: item.type,
            byte_length: item.byte_length,
            mime_type: item.mime_type,
            file_name: item.file_name,
            data_b64: null,
            truncated: Boolean(item.truncated),
            truncation_reason: item.truncation_reason || null
        };
        if (item.read_error) {
            base.read_error = item.read_error;
        }
        if (base.truncated || item.read_error) {
            binaryArtifacts.push(base);
            continue;
        }
        if (item.bytes) {
            try {
                base.data_b64 = uint8ToBase64(item.bytes);
            } catch (e) {
                base.read_error = String(e);
                base.truncation_reason = 'read_error';
            }
            binaryArtifacts.push(base);
            continue;
        }
        if (item.blobRef) {
            if (item.byte_length > maxBinaryBytes) {
                base.truncated = true;
                base.truncation_reason = 'max_idb_binary_bytes';
                binaryArtifacts.push(base);
                continue;
            }
            if (item.byte_length > remainingBinaryBudget) {
                base.truncated = true;
                base.truncation_reason = 'max_indexeddb_size';
                binaryArtifacts.push(base);
                continue;
            }
            try {
                const sliced = item.blobRef.slice(0, maxBinaryBytes);
                const ab = await sliced.arrayBuffer();
                const u8 = new Uint8Array(ab);
                if (u8.byteLength > remainingBinaryBudget) {
                    base.truncated = true;
                    base.truncation_reason = 'max_indexeddb_size';
                } else {
                    remainingBinaryBudget -= u8.byteLength;
                    base.data_b64 = uint8ToBase64(u8);
                    base.byte_length = u8.byteLength;
                }
            } catch (e) {
                base.read_error = String(e);
                base.truncation_reason = 'read_error';
            }
            binaryArtifacts.push(base);
        }
    }

    return {
        origin: origin,
        databases: databases,
        binary_artifacts: binaryArtifacts,
        truncated: anyTrunc
    };
}"""


INDEXEDDB_HOOK_JS = """(() => {
    if (window.__recorder_indexedDbHookInstalled) return;
    try {
        Object.defineProperty(window, '__recorder_indexedDbHookInstalled', {
            value: true,
            writable: false,
            configurable: false,
            enumerable: false
        });
    } catch (e) {
        return;
    }

    const MAX_DEPTH = 12;
    const MAX_STR_LEN = 65536;
    const MAX_KEYS = 100;
    const MAX_NODES = 1000;
    const MAX_TOTAL_CHARS = 196608;

    function getOrigin() {
        try {
            return String(window.location ? window.location.origin : '');
        } catch (e) {
            return '';
        }
    }

    function emit(payload) {
        if (typeof window.record_indexeddb_mutation === 'function') {
            try {
                window.record_indexeddb_mutation(payload).catch(() => {});
            } catch (e) {}
        }
    }

    function safeVal(v, seen, depth, state) {
        state.nodes = (state.nodes || 0) + 1;
        if (state.nodes > MAX_NODES) {
            state.truncated = true;
            return '[MaxNodes]';
        }
        if (v === null || v === undefined) return v;
        const t = typeof v;
        if (t === 'string') {
            let s = v;
            if (s.length > MAX_STR_LEN) {
                state.truncated = true;
                s = s.slice(0, MAX_STR_LEN);
            }
            const used = state.chars || 0;
            if (used + s.length > MAX_TOTAL_CHARS) {
                state.truncated = true;
                const rem = Math.max(0, MAX_TOTAL_CHARS - used);
                state.chars = used + rem;
                return s.slice(0, rem);
            }
            state.chars = used + s.length;
            return s;
        }
        if (t === 'number' || t === 'boolean') return v;
        if (t === 'bigint') return { __type: 'BigInt', value: v.toString() };
        if (t === 'function' || t === 'symbol') return String(v);
        if (depth > MAX_DEPTH) {
            state.truncated = true;
            return '[MaxDepth]';
        }
        if (v instanceof Date) return v.toISOString();
        if (v instanceof RegExp) return String(v);
        if (typeof IDBKeyRange !== 'undefined' && v instanceof IDBKeyRange) {
            return {
                __type: 'IDBKeyRange',
                lower: safeVal(v.lower, seen, depth + 1, state),
                upper: safeVal(v.upper, seen, depth + 1, state),
                lowerOpen: Boolean(v.lowerOpen),
                upperOpen: Boolean(v.upperOpen)
            };
        }
        if (typeof ArrayBuffer !== 'undefined' && v instanceof ArrayBuffer) {
            return { __type: 'ArrayBuffer', byteLength: v.byteLength };
        }
        if (typeof ArrayBuffer !== 'undefined' && ArrayBuffer.isView(v)) {
            return {
                __type: (v.constructor && v.constructor.name) ? v.constructor.name : 'TypedArray',
                byteLength: v.byteLength
            };
        }
        if (typeof File !== 'undefined' && v instanceof File) {
            return { __type: 'File', name: v.name, byteLength: v.size, type: v.type };
        }
        if (typeof Blob !== 'undefined' && v instanceof Blob) {
            return { __type: 'Blob', byteLength: v.size, type: v.type };
        }
        if (seen.has(v)) return '[Circular]';
        seen.add(v);
        if (Array.isArray(v)) {
            const outArr = [];
            const arrLen = Math.min(v.length, MAX_KEYS);
            if (v.length > MAX_KEYS) state.truncated = true;
            for (let i = 0; i < arrLen; i++) {
                if (state.nodes >= MAX_NODES) {
                    state.truncated = true;
                    break;
                }
                outArr.push(safeVal(v[i], seen, depth + 1, state));
            }
            return outArr;
        }
        const out = {};
        try {
            const keys = Object.keys(v);
            const keyLen = Math.min(keys.length, MAX_KEYS);
            if (keys.length > MAX_KEYS) state.truncated = true;
            for (let i = 0; i < keyLen; i++) {
                if (state.nodes >= MAX_NODES) {
                    state.truncated = true;
                    break;
                }
                const k = keys[i];
                out[k] = safeVal(v[k], seen, depth + 1, state);
            }
        } catch (e) {
            return String(v);
        }
        return out;
    }

    if (typeof IDBObjectStore === 'function' && IDBObjectStore.prototype) {
        for (const op of ['add', 'put', 'delete', 'clear']) {
            const orig = IDBObjectStore.prototype[op];
            if (typeof orig !== 'function') continue;
            IDBObjectStore.prototype[op] = function() {
                let storeName = '';
                let dbName = '';
                try {
                    storeName = String(this.name || '');
                    if (this.transaction && this.transaction.db) {
                        dbName = String(this.transaction.db.name || '');
                    }
                } catch (e) {}
                // Invoke original synchronously FIRST; never swallow exceptions.
                const res = orig.apply(this, arguments);
                const state = { truncated: false, nodes: 0, chars: 0 };
                let key = null;
                let value = null;
                try {
                    if (op === 'add' || op === 'put') {
                        value = safeVal(arguments[0], new WeakSet(), 0, state);
                        if (arguments.length > 1) {
                            key = safeVal(arguments[1], new WeakSet(), 0, state);
                        }
                    } else if (op === 'delete') {
                        key = safeVal(arguments[0], new WeakSet(), 0, state);
                    }
                } catch (e) {}
                emit({
                    kind: 'mutation',
                    operation: op,
                    origin: getOrigin(),
                    database: dbName,
                    store: storeName,
                    key: key,
                    value: value,
                    truncated: state.truncated
                });
                return res;
            };
        }
    }

    if (typeof IDBDatabase === 'function' && IDBDatabase.prototype) {
        for (const op of ['createObjectStore', 'deleteObjectStore']) {
            const orig = IDBDatabase.prototype[op];
            if (typeof orig !== 'function') continue;
            IDBDatabase.prototype[op] = function() {
                let dbName = '';
                try {
                    dbName = String(this.name || '');
                } catch (e) {}
                // Invoke original synchronously FIRST; never swallow exceptions.
                const res = orig.apply(this, arguments);
                const state = { truncated: false, nodes: 0, chars: 0 };
                let storeName = '';
                let options = null;
                try {
                    storeName = arguments.length > 0 ? String(arguments[0]) : '';
                    if (op === 'createObjectStore' && arguments.length > 1 && arguments[1] !== undefined) {
                        options = safeVal(arguments[1], new WeakSet(), 0, state);
                    }
                } catch (e) {}
                emit({
                    kind: 'mutation',
                    operation: op,
                    origin: getOrigin(),
                    database: dbName,
                    store: storeName,
                    key: null,
                    value: options,
                    truncated: state.truncated
                });
                return res;
            };
        }
    }
})();
"""


CACHE_STORAGE_SNAPSHOT_JS = """async (opts) => {
    const maxCaches = (opts && opts.maxCaches) ? opts.maxCaches : 50;
    const maxEntries = (opts && opts.maxEntriesPerCache) ? opts.maxEntriesPerCache : 500;
    const captureBodies = Boolean(opts && opts.captureBodies);
    const maxBodyBytes = (opts && typeof opts.maxBodyBytes === 'number') ? opts.maxBodyBytes : (2 * 1024 * 1024);
    const initialRemaining = (opts && typeof opts.remainingTotalBytes === 'number') ? opts.remainingTotalBytes : (25 * 1024 * 1024);
    let remainingTotal = Math.max(0, initialRemaining);

    function uint8ToBase64(bytes) {
        const CHUNK = 0x4000;
        let bin = '';
        for (let i = 0; i < bytes.length; i += CHUNK) {
            bin += String.fromCharCode.apply(null, bytes.subarray(i, i + CHUNK));
        }
        return btoa(bin);
    }

    async function readBoundedResponseBody(resp, maxBytes) {
        if (!resp || resp.type === 'opaque' || resp.type === 'opaqueredirect') {
            return {
                opaque: true,
                body_status: 'UNAVAILABLE',
                body_b64: null,
                body_size: 0,
                body_truncated: false,
                truncation_reason: 'opaque'
            };
        }
        const clHeader = resp.headers ? resp.headers.get('content-length') : null;
        const cl = (clHeader !== null && clHeader !== '') ? parseInt(clHeader, 10) : NaN;
        if (!Number.isNaN(cl) && cl > maxBytes) {
            return {
                opaque: false,
                body_status: 'TRUNCATED',
                body_b64: null,
                body_size: cl,
                body_truncated: true,
                truncation_reason: 'max_cache_storage_body_size'
            };
        }
        let clone;
        try {
            clone = resp.clone();
        } catch (e) {
            return {
                opaque: false,
                body_status: 'READ_ERROR',
                body_b64: null,
                body_size: 0,
                body_truncated: false,
                truncation_reason: 'read_error'
            };
        }
        if (clone.body && typeof clone.body.getReader === 'function') {
            const reader = clone.body.getReader();
            const chunks = [];
            let total = 0;
            try {
                while (true) {
                    const part = await reader.read();
                    if (part.done) break;
                    const value = part.value;
                    if (!value) continue;
                    total += value.byteLength;
                    const effectiveLimit = Math.min(maxBytes, remainingTotal);
                    if (total > effectiveLimit) {
                        try { reader.cancel().catch(() => {}); } catch (e) {}
                        const reason = (total > maxBytes) ? 'max_cache_storage_body_size' : 'max_cache_storage_bytes';
                        return {
                            opaque: false,
                            body_status: 'TRUNCATED',
                            body_b64: null,
                            body_size: total,
                            body_truncated: true,
                            truncation_reason: reason
                        };
                    }
                    chunks.push(value);
                }
            } catch (e) {
                return {
                    opaque: false,
                    body_status: 'READ_ERROR',
                    body_b64: null,
                    body_size: total,
                    body_truncated: false,
                    truncation_reason: 'read_error'
                };
            }
            const merged = new Uint8Array(total);
            let offset = 0;
            for (const c of chunks) {
                merged.set(c, offset);
                offset += c.byteLength;
            }
            if (total > remainingTotal) {
                return {
                    opaque: false,
                    body_status: 'TRUNCATED',
                    body_b64: null,
                    body_size: total,
                    body_truncated: true,
                    truncation_reason: 'max_cache_storage_bytes'
                };
            }
            remainingTotal -= total;
            return {
                opaque: false,
                body_status: 'CAPTURED',
                body_b64: uint8ToBase64(merged),
                body_size: total,
                body_truncated: false,
                truncation_reason: null
            };
        }
        try {
            const buf = new Uint8Array(await clone.arrayBuffer());
            if (buf.byteLength > maxBytes) {
                return {
                    opaque: false,
                    body_status: 'TRUNCATED',
                    body_b64: null,
                    body_size: buf.byteLength,
                    body_truncated: true,
                    truncation_reason: 'max_cache_storage_body_size'
                };
            }
            if (buf.byteLength > remainingTotal) {
                return {
                    opaque: false,
                    body_status: 'TRUNCATED',
                    body_b64: null,
                    body_size: buf.byteLength,
                    body_truncated: true,
                    truncation_reason: 'max_cache_storage_bytes'
                };
            }
            remainingTotal -= buf.byteLength;
            return {
                opaque: false,
                body_status: 'CAPTURED',
                body_b64: uint8ToBase64(buf),
                body_size: buf.byteLength,
                body_truncated: false,
                truncation_reason: null
            };
        } catch (e) {
            return {
                opaque: false,
                body_status: 'READ_ERROR',
                body_b64: null,
                body_size: 0,
                body_truncated: false,
                truncation_reason: 'read_error'
            };
        }
    }

    let origin = '';
    try { origin = String(window.location ? window.location.origin : ''); } catch (e) {}

    if (typeof caches === 'undefined' || typeof caches.keys !== 'function') {
        return { origin: origin, entries: [], cache_count: 0, truncated: false };
    }

    let names = [];
    try {
        names = await caches.keys();
    } catch (e) {
        return { origin: origin, entries: [], cache_count: 0, truncated: false };
    }

    let truncated = false;
    if (names.length > maxCaches) {
        truncated = true;
        names = names.slice(0, maxCaches);
    }

    const entries = [];
    for (const cacheName of names) {
        try {
            const cache = await caches.open(cacheName);
            let reqs = await cache.keys();
            if (reqs.length > maxEntries) {
                truncated = true;
                reqs = reqs.slice(0, maxEntries);
            }
            for (const req of reqs) {
                let status = null;
                let statusText = '';
                const headers = {};
                let contentLength = null;
                let bodyInfo = {
                    opaque: false,
                    body_status: captureBodies ? 'UNAVAILABLE' : 'DISABLED',
                    body_b64: null,
                    body_size: 0,
                    body_truncated: false,
                    truncation_reason: null
                };
                try {
                    const resp = await cache.match(req);
                    if (resp) {
                        status = resp.status;
                        statusText = resp.statusText || '';
                        if (resp.headers && typeof resp.headers.forEach === 'function') {
                            resp.headers.forEach((v, k) => {
                                headers[k] = v;
                            });
                        }
                        const cl = resp.headers ? resp.headers.get('content-length') : null;
                        if (cl !== null && cl !== '') {
                            const parsed = parseInt(cl, 10);
                            if (!Number.isNaN(parsed)) contentLength = parsed;
                        }
                        const isOpaque = Boolean(resp.type === 'opaque' || resp.type === 'opaqueredirect');
                        if (isOpaque) {
                            bodyInfo = {
                                opaque: true,
                                body_status: 'UNAVAILABLE',
                                body_b64: null,
                                body_size: 0,
                                body_truncated: false,
                                truncation_reason: 'opaque'
                            };
                        } else if (!captureBodies) {
                            bodyInfo = {
                                opaque: false,
                                body_status: 'DISABLED',
                                body_b64: null,
                                body_size: 0,
                                body_truncated: false,
                                truncation_reason: null
                            };
                        } else if (remainingTotal <= 0) {
                            bodyInfo = {
                                opaque: false,
                                body_status: 'TRUNCATED',
                                body_b64: null,
                                body_size: contentLength !== null ? contentLength : 0,
                                body_truncated: true,
                                truncation_reason: 'max_cache_storage_bytes'
                            };
                        } else {
                            bodyInfo = await readBoundedResponseBody(resp, maxBodyBytes);
                        }
                    }
                } catch (e) {
                    bodyInfo = {
                        opaque: false,
                        body_status: 'READ_ERROR',
                        body_b64: null,
                        body_size: 0,
                        body_truncated: false,
                        truncation_reason: 'read_error'
                    };
                }
                entries.push({
                    cache_name: cacheName,
                    url: req.url,
                    method: req.method,
                    status: status,
                    status_text: statusText,
                    headers: headers,
                    content_length: contentLength,
                    opaque: bodyInfo.opaque,
                    body_status: bodyInfo.body_status,
                    body_b64: bodyInfo.body_b64,
                    body_size: bodyInfo.body_size,
                    body_truncated: bodyInfo.body_truncated,
                    truncation_reason: bodyInfo.truncation_reason
                });
            }
        } catch (e) {}
    }

    return {
        origin: origin,
        entries: entries,
        cache_count: names.length,
        truncated: truncated
    };
}"""
