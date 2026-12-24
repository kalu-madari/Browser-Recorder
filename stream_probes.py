"""Browser JS probes for Phase 10 cross-context messaging and WebRTC signaling.

Contains idempotent, bounded, non-breaking init scripts:
- `MESSAGING_HOOK_JS`: incoming + outgoing `window.postMessage` and `BroadcastChannel`
- `WEBRTC_HOOK_JS`: `RTCPeerConnection` SDP/ICE/state transitions and `RTCDataChannel`

Full unredacted capture is preserved per project data policy.
"""

MESSAGING_HOOK_JS = """(() => {
    if (window.__recorder_messagingHookInstalled) return;
    try {
        Object.defineProperty(window, '__recorder_messagingHookInstalled', {
            value: true,
            writable: false,
            configurable: false,
            enumerable: false
        });
    } catch (e) {
        return;
    }

    const MAX_LEN = 65536;

    function getOrigin() {
        try { return String(window.location ? window.location.origin : ''); } catch (e) { return ''; }
    }

    function safeSerialize(val, seen, depth) {
        if (val === null || val === undefined) return val;
        const t = typeof val;
        if (t === 'string' || t === 'number' || t === 'boolean') return val;
        if (t === 'bigint') return { __type: 'BigInt', value: val.toString() };
        if (t === 'function' || t === 'symbol') return String(val);
        if (depth > 10) return '[MaxDepth]';
        if (val instanceof Date) return val.toISOString();
        if (val instanceof RegExp) return String(val);
        if (typeof MessagePort !== 'undefined' && val instanceof MessagePort) {
            return { __type: 'MessagePort' };
        }
        if (typeof ArrayBuffer !== 'undefined' && val instanceof ArrayBuffer) {
            return { __type: 'ArrayBuffer', byteLength: val.byteLength };
        }
        if (typeof ArrayBuffer !== 'undefined' && ArrayBuffer.isView(val)) {
            return {
                __type: (val.constructor && val.constructor.name) ? val.constructor.name : 'TypedArray',
                byteLength: val.byteLength
            };
        }
        if (typeof File !== 'undefined' && val instanceof File) {
            return { __type: 'File', name: val.name, byteLength: val.size, type: val.type };
        }
        if (typeof Blob !== 'undefined' && val instanceof Blob) {
            return { __type: 'Blob', byteLength: val.size, type: val.type };
        }
        if (seen.has(val)) return '[Circular]';
        seen.add(val);
        if (Array.isArray(val)) {
            return val.map((item) => safeSerialize(item, seen, depth + 1));
        }
        const out = {};
        try {
            for (const k of Object.keys(val)) {
                out[k] = safeSerialize(val[k], seen, depth + 1);
            }
        } catch (e) {
            return String(val);
        }
        return out;
    }

    function capPayload(raw) {
        let safe = safeSerialize(raw, new WeakSet(), 0);
        let encoded;
        try {
            encoded = JSON.stringify(safe);
        } catch (e) {
            encoded = String(safe);
            safe = encoded;
        }
        if (typeof encoded === 'string' && encoded.length > MAX_LEN) {
            return { value: encoded.slice(0, MAX_LEN), truncated: true };
        }
        return { value: safe, truncated: false };
    }

    function emit(payload) {
        if (typeof window.record_messaging === 'function') {
            try {
                window.record_messaging(payload).catch(() => {});
            } catch (e) {}
        }
    }

    // 1. Outgoing window.postMessage
    try {
        const origPostMessage = window.postMessage;
        if (typeof origPostMessage === 'function') {
            window.postMessage = function(message, targetOrigin, transfer) {
                const res = origPostMessage.apply(this, arguments);
                const capped = capPayload(message);
                const tgt = (typeof targetOrigin === 'string')
                    ? targetOrigin
                    : (targetOrigin && typeof targetOrigin === 'object' ? (targetOrigin.targetOrigin || '') : '');
                emit({
                    channel: 'postMessage',
                    direction: 'sent',
                    channel_name: null,
                    origin: getOrigin(),
                    target_origin: tgt,
                    data: capped.value,
                    truncated: capped.truncated
                });
                return res;
            };
        }
    } catch (e) {}

    // 2. Incoming window message event
    window.addEventListener('message', (ev) => {
        const capped = capPayload(ev.data);
        emit({
            channel: 'postMessage',
            direction: 'received',
            channel_name: null,
            origin: String(ev.origin || ''),
            target_origin: getOrigin(),
            data: capped.value,
            truncated: capped.truncated
        });
    }, { capture: true, passive: true });

    // 3. BroadcastChannel constructor + postMessage wrapper
    if (typeof window.BroadcastChannel === 'function') {
        const OrigBC = window.BroadcastChannel;
        function WrappedBroadcastChannel(name) {
            const bc = new OrigBC(name);
            try {
                bc.addEventListener('message', (ev) => {
                    const capped = capPayload(ev.data);
                    emit({
                        channel: 'BroadcastChannel',
                        direction: 'received',
                        channel_name: String(bc.name || name || ''),
                        origin: String(ev.origin || getOrigin()),
                        target_origin: getOrigin(),
                        data: capped.value,
                        truncated: capped.truncated
                    });
                });
            } catch (e) {}
            return bc;
        }
        WrappedBroadcastChannel.prototype = OrigBC.prototype;
        try {
            Object.setPrototypeOf(WrappedBroadcastChannel, OrigBC);
        } catch (e) {}

        const origBCPost = OrigBC.prototype.postMessage;
        if (typeof origBCPost === 'function') {
            OrigBC.prototype.postMessage = function(message) {
                const res = origBCPost.apply(this, arguments);
                const capped = capPayload(message);
                emit({
                    channel: 'BroadcastChannel',
                    direction: 'sent',
                    channel_name: String(this.name || ''),
                    origin: getOrigin(),
                    target_origin: '',
                    data: capped.value,
                    truncated: capped.truncated
                });
                return res;
            };
        }
        try {
            window.BroadcastChannel = WrappedBroadcastChannel;
        } catch (e) {}
    }
})();
"""


WEBRTC_HOOK_JS = """(() => {
    if (window.__recorder_webrtcHookInstalled) return;
    if (typeof window.RTCPeerConnection !== 'function') return;
    try {
        Object.defineProperty(window, '__recorder_webrtcHookInstalled', {
            value: true,
            writable: false,
            configurable: false,
            enumerable: false
        });
    } catch (e) {
        return;
    }

    const MAX_LEN = 65536;
    let nextPcId = 1;
    let nextDcId = 1;

    function truncStr(s) {
        if (s === null || s === undefined) return { value: null, truncated: false };
        const str = String(s);
        if (str.length > MAX_LEN) return { value: str.slice(0, MAX_LEN), truncated: true };
        return { value: str, truncated: false };
    }

    function serializeDcData(data) {
        if (typeof data === 'string') {
            const ts = truncStr(data);
            return { value: ts.value, payload_type: 'text', truncated: ts.truncated };
        }
        if (typeof ArrayBuffer !== 'undefined' && data instanceof ArrayBuffer) {
            return { value: { __type: 'ArrayBuffer', byteLength: data.byteLength }, payload_type: 'binary', truncated: false };
        }
        if (typeof ArrayBuffer !== 'undefined' && ArrayBuffer.isView(data)) {
            return {
                value: {
                    __type: (data.constructor && data.constructor.name) ? data.constructor.name : 'TypedArray',
                    byteLength: data.byteLength
                },
                payload_type: 'binary',
                truncated: false
            };
        }
        if (typeof Blob !== 'undefined' && data instanceof Blob) {
            return { value: { __type: 'Blob', byteLength: data.size, type: data.type }, payload_type: 'binary', truncated: false };
        }
        const ts = truncStr(data);
        return { value: ts.value, payload_type: 'other', truncated: ts.truncated };
    }

    function emit(payload) {
        if (typeof window.record_webrtc === 'function') {
            try {
                window.record_webrtc(payload).catch(() => {});
            } catch (e) {}
        }
    }

    function hookDataChannel(pcId, dc, direction) {
        if (!dc || dc.__recorder_dcHooked) return;
        const dcId = 'dc-' + (nextDcId++);
        try {
            Object.defineProperty(dc, '__recorder_dcHooked', { value: true, enumerable: false });
        } catch (e) {}
        const label = String(dc.label || '');
        emit({
            kind: 'datachannel',
            event: 'created',
            pc_id: pcId,
            dc_id: dcId,
            label: label,
            direction: direction
        });
        try {
            dc.addEventListener('open', () => {
                emit({ kind: 'datachannel', event: 'open', pc_id: pcId, dc_id: dcId, label: label });
            });
            dc.addEventListener('close', () => {
                emit({ kind: 'datachannel', event: 'close', pc_id: pcId, dc_id: dcId, label: label });
            });
            dc.addEventListener('message', (ev) => {
                const ser = serializeDcData(ev.data);
                emit({
                    kind: 'datachannel',
                    event: 'message',
                    direction: 'received',
                    pc_id: pcId,
                    dc_id: dcId,
                    label: label,
                    payload_type: ser.payload_type,
                    data: ser.value,
                    truncated: ser.truncated
                });
            });
            const origSend = dc.send;
            if (typeof origSend === 'function') {
                dc.send = function(data) {
                    const res = origSend.apply(this, arguments);
                    const ser = serializeDcData(data);
                    emit({
                        kind: 'datachannel',
                        event: 'send',
                        direction: 'sent',
                        pc_id: pcId,
                        dc_id: dcId,
                        label: label,
                        payload_type: ser.payload_type,
                        data: ser.value,
                        truncated: ser.truncated
                    });
                    return res;
                };
            }
        } catch (e) {}
    }

    function recordSdp(pcId, eventName, desc) {
        if (!desc) return;
        const sdp = truncStr(desc.sdp || '');
        emit({
            kind: 'sdp',
            event: eventName,
            pc_id: pcId,
            sdp_type: desc.type || null,
            sdp: sdp.value,
            truncated: sdp.truncated
        });
    }

    const OrigPC = window.RTCPeerConnection;
    function WrappedRTCPeerConnection(config) {
        const pc = (arguments.length > 0) ? new OrigPC(config) : new OrigPC();
        const pcId = 'pc-' + (nextPcId++);
        emit({ kind: 'lifecycle', event: 'created', pc_id: pcId });

        try {
            pc.addEventListener('connectionstatechange', () => {
                emit({ kind: 'state', event: 'connectionstatechange', pc_id: pcId, state: pc.connectionState });
            });
            pc.addEventListener('iceconnectionstatechange', () => {
                emit({ kind: 'state', event: 'iceconnectionstatechange', pc_id: pcId, state: pc.iceConnectionState });
            });
            pc.addEventListener('signalingstatechange', () => {
                emit({ kind: 'state', event: 'signalingstatechange', pc_id: pcId, state: pc.signalingState });
            });
            pc.addEventListener('icecandidate', (ev) => {
                if (ev.candidate) {
                    const cand = truncStr(ev.candidate.candidate || '');
                    emit({
                        kind: 'ice',
                        event: 'icecandidate',
                        pc_id: pcId,
                        candidate: cand.value,
                        sdp_mid: ev.candidate.sdpMid || null,
                        sdp_mline_index: ev.candidate.sdpMLineIndex,
                        truncated: cand.truncated
                    });
                }
            });
            pc.addEventListener('datachannel', (ev) => {
                hookDataChannel(pcId, ev.channel, 'incoming');
            });

            const origCreateDC = pc.createDataChannel.bind(pc);
            pc.createDataChannel = function(label, options) {
                const dc = origCreateDC.apply(pc, arguments);
                hookDataChannel(pcId, dc, 'outgoing');
                return dc;
            };

            for (const m of ['createOffer', 'createAnswer']) {
                const orig = pc[m].bind(pc);
                pc[m] = function(...args) {
                    const p = orig.apply(pc, args);
                    if (p && typeof p.then === 'function') {
                        p.then((desc) => recordSdp(pcId, m, desc), () => {});
                    }
                    return p;
                };
            }
            for (const m of ['setLocalDescription', 'setRemoteDescription']) {
                const orig = pc[m].bind(pc);
                pc[m] = function(desc) {
                    if (desc) recordSdp(pcId, m, desc);
                    return orig.apply(pc, arguments);
                };
            }
            const origAddIce = pc.addIceCandidate.bind(pc);
            pc.addIceCandidate = function(candidate) {
                if (candidate && typeof candidate === 'object') {
                    const cand = truncStr(candidate.candidate || '');
                    emit({
                        kind: 'ice',
                        event: 'addIceCandidate',
                        pc_id: pcId,
                        candidate: cand.value,
                        sdp_mid: candidate.sdpMid || null,
                        sdp_mline_index: candidate.sdpMLineIndex,
                        truncated: cand.truncated
                    });
                }
                return origAddIce.apply(pc, arguments);
            };
        } catch (e) {}

        return pc;
    }
    WrappedRTCPeerConnection.prototype = OrigPC.prototype;
    try {
        Object.setPrototypeOf(WrappedRTCPeerConnection, OrigPC);
    } catch (e) {}
    try {
        window.RTCPeerConnection = WrappedRTCPeerConnection;
    } catch (e) {}
})();
"""
