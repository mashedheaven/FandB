import React, { useCallback, useEffect, useRef, useState } from "react";
import { CHANNEL_LABEL, HubClock, Outbox, fmtSec, wsUrl } from "./api.js";

// One current task + "next up", a reason code, big Start/Done buttons.
// Works through Wi-Fi drops: taps go to a persistent outbox and are replayed.
export default function WorkerScreen({ workerId }) {
  const [view, setView] = useState(null);
  const [online, setOnline] = useState(false);
  const [queued, setQueued] = useState(0);
  const [toast, setToast] = useState(null);
  const [, tick] = useState(0);
  const wsRef = useRef(null);
  const clock = useRef(new HubClock());
  const outbox = useRef(new Outbox(workerId));
  const optimistic = useRef({});   // task_id -> "in_progress" | "done" while offline

  const flush = useCallback(() => {
    const ws = wsRef.current;
    if (ws && ws.readyState === 1) outbox.current.items.forEach((m) => ws.send(JSON.stringify(m)));
    setQueued(outbox.current.size);
  }, []);

  useEffect(() => {
    let stop = false, retry = 500, ping;
    const connect = () => {
      if (stop) return;
      const ws = new WebSocket(wsUrl(`/ws/worker/${workerId}`));
      wsRef.current = ws;
      ws.onopen = () => {
        setOnline(true); retry = 500; flush();
        ping = setInterval(() => ws.readyState === 1 && ws.send(JSON.stringify({ op: "ping" })), 5000);
      };
      ws.onmessage = (e) => {
        const m = JSON.parse(e.data);
        if (m.type === "view") {
          clock.current.sync(m.now, m.scale);
          optimistic.current = {};
          setView(m);
          try { localStorage.setItem(`view-${workerId}`, e.data); } catch { /* ignore */ }
        } else if (m.type === "pong") {
          clock.current.sync(m.now);
        } else if (m.type === "ack") {
          outbox.current.ack(m.key); setQueued(outbox.current.size);
          if (!m.ok && m.status !== 503) setToast(m.error);
        } else if (m.type === "reset") {
          outbox.current.items = []; outbox.current.save(); setQueued(0);
        }
      };
      ws.onclose = () => {
        setOnline(false); clearInterval(ping);
        if (!stop) setTimeout(connect, (retry = Math.min(retry * 2, 5000)));
      };
    };
    try { const cached = localStorage.getItem(`view-${workerId}`); if (cached) setView(JSON.parse(cached)); } catch { /* ignore */ }
    connect();
    const t = setInterval(() => tick((x) => x + 1), 250);
    return () => { stop = true; clearInterval(t); clearInterval(ping); wsRef.current?.close(); };
  }, [workerId, flush]);

  useEffect(() => { if (toast) { const t = setTimeout(() => setToast(null), 4000); return () => clearTimeout(t); } }, [toast]);

  const send = (op, task) => {
    outbox.current.add(op, task.id);
    if (op === "start") optimistic.current[task.id] = "in_progress";
    if (op === "done") optimistic.current[task.id] = "done";
    if (navigator.vibrate) navigator.vibrate(30);
    flush(); tick((x) => x + 1);
  };

  if (!view) return <main className="worker"><p className="muted">Connecting to hub…</p></main>;
  const now = clock.current.now();
  const w = view.worker;
  const cur = view.current;
  const curState = cur ? optimistic.current[cur.id] || cur.state : null;
  const offline = !online || view.network_down;

  return (
    <main className="worker">
      <header className="bar">
        <a href="#/" className="back" aria-label="Back">‹</a>
        <div><strong>{w.name}</strong> <span className="muted">· {w.station}</span></div>
        <span className={`pill ${offline ? "bad" : "ok"}`}>{offline ? "Offline" : "Live"}</span>
      </header>

      {offline && (
        <div className="banner warn">
          Hub unreachable. Keep working from the screen{queued ? ` – ${queued} tap${queued > 1 ? "s" : ""} will sync` : ""}.
          If this lasts, switch to the printed tickets (first come, first served).
        </div>
      )}
      {!w.active && <div className="banner">You are marked off shift.</div>}

      {view.paused.length > 0 && (
        <div className="banner resume">
          Paused: <strong>{view.paused[0].label}</strong> (#{view.paused[0].order}). Do the quick task, then resume.
        </div>
      )}

      {cur && curState !== "done" ? (
        <section className={`task ${cur.micro ? "micro" : ""}`}>
          <div className="reason">{cur.micro ? "⚡ " : ""}{cur.reason || " "}</div>
          <h2>{cur.label}</h2>
          <div className="meta">
            <span className="order">#{cur.orders.join(", #")}</span>
            <span className={`ch ${cur.channel}`}>{CHANNEL_LABEL[cur.channel]}</span>
            {cur.batch_size > 1 && <span className="pill">batch ×{cur.batch_size}</span>}
            <span className="muted">~{fmtSec(cur.hands_sec)} hands-on{cur.machine_sec ? ` + ${fmtSec(cur.machine_sec)} ${cur.equipment}` : ""}</span>
          </div>
          {cur.items.length > 0 && <ul className="items">{cur.items.map((i) => <li key={i}>{i}</li>)}</ul>}
          {curState === "assigned" ? (
            <div className="actions">
              <button className="big start" onClick={() => send("start", cur)}>Start</button>
              <button className="small" onClick={() => send("decline", cur)} title="Hand this task back">Can’t do now</button>
            </div>
          ) : (
            <div className="actions">
              <button className="big done" onClick={() => send("done", cur)}>
                {cur.machine_sec ? `Loaded – start ${cur.equipment} timer` : "Done"}
              </button>
              {cur.started_at != null && <span className="elapsed">{fmtSec(now - cur.started_at)}</span>}
            </div>
          )}
        </section>
      ) : (
        <section className="task idle">
          <h2>{cur ? "Sent ✓" : "No task – stand by"}</h2>
          <p className="muted">{cur ? "Waiting for the hub…" : "The hub will send your next task here."}</p>
        </section>
      )}

      {view.timers.length > 0 && (
        <section className="timers">
          {view.timers.map((t) => {
            const left = t.machine_until - now;
            return (
              <div key={t.id} className={`timer ${left <= 10 ? "due" : ""}`}>
                <span>{t.label} {t.batch_size > 1 ? `×${t.batch_size}` : ""}</span>
                <strong>{left > 0 ? fmtSec(left) : "READY"}</strong>
              </div>
            );
          })}
        </section>
      )}

      <section className="next">
        <h3>Next up</h3>
        {view.next_up.length ? view.next_up.map((n, i) => (
          <div key={i} className="nextrow"><span>{n.label} <span className="muted">#{n.order}</span></span><span className="muted">{n.reason}</span></div>
        )) : <p className="muted">Nothing queued.</p>}
      </section>
      {toast && <div className="toast">{toast}</div>}
    </main>
  );
}
