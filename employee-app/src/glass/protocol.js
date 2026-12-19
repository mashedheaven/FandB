// Glass Protocol v1 client - framework-free, so the same file can run in this web
// simulator, a WebXR page on a headset, or a React Native / Capacitor shell for
// phone-tethered glasses. Native ports (visionOS, Android XR, Unity) implement the
// same JSON messages; see docs/ar-glasses.md.
//
// Events (EventTarget): "hud", "event", "ack", "vision_ack", "say", "status", "message", "reset"

export const PROTOCOL_VERSION = 1;
export const STATION_PREFIX = "KH:S:";
export const CUP_PREFIX = "KH:C:";

export function parsePayload(text) {
  const t = (text || "").trim();
  if (t.startsWith(STATION_PREFIX)) return { kind: "station", value: t.slice(STATION_PREFIX.length) };
  if (t.startsWith(CUP_PREFIX)) return { kind: "cup", value: t.slice(CUP_PREFIX.length) };
  return { kind: "unknown", value: t };
}

const uid = () => (crypto.randomUUID ? crypto.randomUUID() : Math.random().toString(36).slice(2));

export class GlassClient extends EventTarget {
  constructor({ workerId, url, device = {}, sim = false, storage = globalThis.localStorage }) {
    super();
    this.workerId = workerId;
    this.url = url;
    this.device = device;
    this.sim = sim;
    this.storage = storage;
    this.ws = null;
    this.online = false;
    this.hud = null;
    this.stopped = false;
    this.retry = 500;
    this.lastVision = new Map(); // value -> wall ms (client-side throttle)
    this.key = `glass-outbox-${workerId}`;
    try { this.outbox = JSON.parse(this.storage?.getItem(this.key) || "[]"); } catch { this.outbox = []; }
  }

  // ------------------------------------------------------------------ connection
  connect() {
    this.stopped = false;
    const ws = new WebSocket(this.url);
    this.ws = ws;
    ws.onopen = () => {
      this.online = true;
      this.retry = 500;
      this._raw({ type: "hello", v: PROTOCOL_VERSION, device: this.device, sim: this.sim });
      this.outbox.forEach((m) => this._raw(m)); // replay unacknowledged inputs (idempotent keys)
      this._ping = setInterval(() => this._raw({ type: "ping" }), 5000);
      this._emit("status", { online: true });
    };
    ws.onmessage = (e) => {
      let m;
      try { m = JSON.parse(e.data); } catch { return; }
      this._emit("message", { dir: "in", msg: m });
      if (m.type === "hud") this.hud = m;
      if (m.type === "ack") this._ack(m.key);
      if (m.type === "reset") { this.outbox = []; this._save(); }
      this._emit(m.type, m);
    };
    ws.onclose = () => {
      this.online = false;
      clearInterval(this._ping);
      this._emit("status", { online: false });
      if (!this.stopped) setTimeout(() => this.connect(), (this.retry = Math.min(this.retry * 2, 5000)));
    };
    ws.onerror = () => {};
  }

  close() {
    this.stopped = true;
    clearInterval(this._ping);
    this.ws?.close();
  }

  setDevice(device, sim = this.sim) {
    this.device = device;
    this.sim = sim;
    this._raw({ type: "hello", v: PROTOCOL_VERSION, device, sim });
  }

  // ------------------------------------------------------------------ outgoing
  /** Task inputs survive disconnects: persisted, replayed until acknowledged. */
  input(op, taskId = undefined, source = "tap") {
    const msg = { type: "input", op, source, key: `${op}-${taskId || "cur"}-${uid()}` };
    if (taskId) msg.task_id = taskId;
    if (["start", "done", "confirm", "decline", "remake"].includes(op)) {
      this.outbox.push(msg);
      this._save();
    }
    this._raw(msg);
    return msg.key;
  }

  /** Camera sightings are ephemeral: dropped while offline, throttled per value. */
  vision({ payload, kind, value, confidence = 1, source = "camera", bbox }, minGapMs = 1500) {
    const p = payload ? parsePayload(payload) : { kind, value };
    if (!p.value || p.kind === "unknown") return false;
    const k = `${p.kind}:${p.value}`;
    const now = performance.now();
    if (now - (this.lastVision.get(k) || -1e9) < minGapMs) return false;
    this.lastVision.set(k, now);
    return this._raw({ type: "vision", kind: p.kind, value: p.value, confidence, source, bbox });
  }

  // ------------------------------------------------------------------ internals
  _raw(msg) {
    if (this.ws?.readyState === 1) {
      this.ws.send(JSON.stringify(msg));
      if (msg.type !== "ping") this._emit("message", { dir: "out", msg });
      return true;
    }
    return false;
  }
  _ack(key) {
    if (!key) return;
    this.outbox = this.outbox.filter((m) => m.key !== key);
    this._save();
  }
  _save() {
    try { this.storage?.setItem(this.key, JSON.stringify(this.outbox)); } catch { /* private mode */ }
  }
  _emit(type, detail) {
    this.dispatchEvent(new CustomEvent(type, { detail }));
  }
  get queued() {
    return this.outbox.length;
  }
}
