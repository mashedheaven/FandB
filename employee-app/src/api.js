// Small client helpers: hub clock interpolation, REST, and an offline outbox.

const wsBase = () => `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}`;
export const wsUrl = (path) => wsBase() + path;

export async function api(path, opts = {}) {
  const r = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
}

// The hub runs on a (possibly accelerated) virtual clock. Every message carries the
// server's `now` and `scale`; we interpolate between messages for timers.
export class HubClock {
  constructor() { this.server = 0; this.at = performance.now(); this.scale = 1; }
  sync(now, scale) { if (now == null) return; this.server = now; this.at = performance.now(); if (scale != null) this.scale = scale; }
  now() { return this.server + ((performance.now() - this.at) / 1000) * this.scale; }
}

// Outbox: Start/Done taps survive Wi-Fi drops. Each action has an idempotency key, is
// persisted to localStorage, and is replayed until the hub acknowledges it.
export class Outbox {
  constructor(workerId) {
    this.k = `outbox-${workerId}`;
    try { this.items = JSON.parse(localStorage.getItem(this.k) || "[]"); } catch { this.items = []; }
  }
  save() { try { localStorage.setItem(this.k, JSON.stringify(this.items)); } catch { /* private mode */ } }
  add(op, taskId) {
    const msg = { op, task_id: taskId, key: `${op}-${taskId}-${crypto.randomUUID?.() || Math.random().toString(36).slice(2)}` };
    this.items.push(msg); this.save(); return msg;
  }
  ack(key) { this.items = this.items.filter((m) => m.key !== key); this.save(); }
  get size() { return this.items.length; }
}

export const fmtSec = (s) => {
  if (s == null || Number.isNaN(s)) return "–";
  const neg = s < 0; s = Math.abs(Math.round(s));
  const m = Math.floor(s / 60), r = s % 60;
  return `${neg ? "-" : ""}${m}:${String(r).padStart(2, "0")}`;
};

export const virtualClockLabel = (t, baseHour = 11) => {
  // virtual time 0 = scenario start (11:00 lunch, 13:00 bubble tea); epoch values = local time
  if (t > 1e9) return new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const mins = Math.floor(t / 60) + Math.round(baseHour * 60);
  return `${String(Math.floor(mins / 60) % 24).padStart(2, "0")}:${String(mins % 60).padStart(2, "0")}`;
};

export const CHANNEL_LABEL = { counter: "Counter", kiosk: "Kiosk", qr: "QR", grabfood: "GrabFood", foodpanda: "foodpanda", prep: "Prep" };
