import React, { useCallback, useEffect, useRef, useState } from "react";
import { CHANNEL_LABEL, HubClock, Outbox, fmtSec, wsUrl } from "./api.js";
import { Back, Glow, I } from "./ui.jsx";

const MOD_LABEL = { size: "Size", sugar: "Sugar", ice: "Ice", topping: "Top" };

// Elapsed vs the hands-on estimate, as a ring.
function Ring({ elapsed, total }) {
  const r = 47, c = 2 * Math.PI * r;
  const frac = total > 0 ? Math.min(1, Math.max(0, elapsed / total)) : 0;
  return (
    <div className="ring">
      <svg width="108" height="108" viewBox="0 0 108 108" aria-hidden="true">
        <circle cx="54" cy="54" r={r} fill="none" stroke="rgba(255,255,255,0.09)" strokeWidth="7" />
        <circle cx="54" cy="54" r={r} fill="none" stroke={elapsed > total ? "var(--warn)" : "var(--info)"} strokeWidth="7"
          strokeLinecap="round" strokeDasharray={c} strokeDashoffset={c * (1 - frac)} />
      </svg>
      <div className="num"><b>{fmtSec(elapsed)}</b><span>of ~{fmtSec(total)}</span></div>
    </div>
  );
}

// One current task + "next up", a reason code, big Start/Done buttons.
// Works through Wi-Fi drops: taps go to a persistent outbox and are replayed.
export default function WorkerScreen({ workerId }) {
  const [view, setView] = useState(null);
  const [online, setOnline] = useState(false);
  const [queued, setQueued] = useState(0);
  const [toast, setToast] = useState(null);
  const [, tick] = useState(0);
  const wsRef = useRef(null);
  const kick = useRef(() => {});   // reconnect right away ("Try again now")
  const clock = useRef(new HubClock());
  const outbox = useRef(new Outbox(workerId));
  const optimistic = useRef({});   // task_id -> "in_progress" | "done" while offline

  const flush = useCallback(() => {
    const ws = wsRef.current;
    if (ws && ws.readyState === 1) outbox.current.items.forEach((m) => ws.send(JSON.stringify(m)));
    setQueued(outbox.current.size);
  }, []);

  useEffect(() => {
    let stop = false, retry = 500, ping, again;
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
        if (!stop && wsRef.current === ws) again = setTimeout(connect, (retry = Math.min(retry * 2, 5000)));
      };
    };
    kick.current = () => {
      const ws = wsRef.current;
      if (ws && ws.readyState <= 1) return;   // already open or connecting
      clearTimeout(again); retry = 500; connect();
    };
    try { const cached = localStorage.getItem(`view-${workerId}`); if (cached) setView(JSON.parse(cached)); } catch { /* ignore */ }
    connect();
    const t = setInterval(() => tick((x) => x + 1), 250);
    return () => { stop = true; clearInterval(t); clearInterval(ping); clearTimeout(again); wsRef.current?.close(); };
  }, [workerId, flush]);

  useEffect(() => { if (toast) { const t = setTimeout(() => setToast(null), 4000); return () => clearTimeout(t); } }, [toast]);

  const send = (op, task) => {
    outbox.current.add(op, task.id);
    if (op === "start") optimistic.current[task.id] = "in_progress";
    if (op === "done") optimistic.current[task.id] = "done";
    if (navigator.vibrate) navigator.vibrate(30);
    flush(); tick((x) => x + 1);
  };

  if (!view) return <div className="page"><main className="worker"><p className="muted">Connecting to hub…</p></main></div>;
  const now = clock.current.now();
  const w = view.worker;
  const cur = view.current;
  const curState = cur ? optimistic.current[cur.id] || cur.state : null;
  const offline = !online || view.network_down;
  const glow = offline ? "amber" : curState === "in_progress" ? "blue" : cur?.micro ? "violet" : "mint";
  const orderCode = cur ? (cur.cup ? cur.cup.code : `#${cur.orders.join(", #")}`) : "";

  return (
    <div className="page">
      <Glow tone={glow} size={460} at="90px auto auto -80px" />
      <main className="worker">
        <header className="bar">
          <Back />
          <div className="who"><strong>{w.name}</strong><span>{w.station}{w.bot ? " · bot" : ""}</span></div>
          {offline
            ? <span className="pill bad"><span className="dot" />Offline</span>
            : <span className="pill glass"><span className="dot" />Live</span>}
        </header>

        {offline && (
          <div className="banner warn">
            <div className="head"><I.wifiOff stroke="var(--warn)" /><strong>Hub unreachable</strong></div>
            <p>Keep working from the screen. If this lasts, switch to the printed tickets (first come, first served).</p>
            <div className="sync">
              {queued > 0 && <span className="mono">{queued} tap{queued > 1 ? "s" : ""} will sync</span>}
              {!online && <span>Retrying every 5 s</span>}
            </div>
          </div>
        )}
        {!w.active && <div className="banner">You are marked off shift.</div>}

        {view.paused.length > 0 && (
          <div className="banner resume">
            <I.bolt stroke="var(--micro-text)" />
            <span><strong>Paused: {view.paused[0].label}</strong> (#{view.paused[0].order}). Do the quick task, then resume.</span>
          </div>
        )}

        {cur && curState !== "done" ? (
          curState === "assigned" ? (
            <section className={`glass task ${cur.micro ? "micro" : ""}`}>
              <div className="reason">{cur.micro ? <I.bolt /> : <I.clock />}{cur.reason || " "}</div>
              <h2>{cur.label}</h2>
              <div className="meta">
                <span className="order">{orderCode}</span>
                <span className={`ch ${cur.channel}`}>{CHANNEL_LABEL[cur.channel]}</span>
                {cur.cup && cur.cup.of > 1 && <span>Cup {cur.cup.unit} of {cur.cup.of}</span>}
                {cur.batch_size > 1 && <span>Batch ×{cur.batch_size}</span>}
              </div>
              {cur.cup?.chips?.length > 0 && (
                <div className="mods">
                  {cur.cup.chips.map((c, i) => (
                    <div key={i} className={`k-${c.k}`}><span>{MOD_LABEL[c.k] || c.k}</span><strong>{c.k === "ice" ? c.v.replace(/ ice$/i, "") : c.v}</strong></div>
                  ))}
                </div>
              )}
              {cur.items.length > 0 && <ul className="items">{cur.items.map((i) => <li key={i}>{i}</li>)}</ul>}
              <div className="estimate">
                <span>About {fmtSec(cur.hands_sec)} hands-on</span>
                {cur.machine_sec ? <span>+ {fmtSec(cur.machine_sec)} {cur.equipment}</span> : null}
              </div>
              <button className="cta start" onClick={() => send("start", cur)}><I.play />Start</button>
              <button className="quiet" onClick={() => send("decline", cur)} title="Hand this task back">Can’t do this now</button>
            </section>
          ) : (
            <section className={`glass task ${cur.micro ? "micro" : ""}`}>
              <div className="head">
                <span className="reason">{cur.micro ? <I.bolt /> : null}{cur.reason || " "}</span>
                <span className="mono muted" style={{ fontSize: 12 }}>{orderCode}</span>
              </div>
              <div className="live">
                {cur.started_at != null && <Ring elapsed={now - cur.started_at} total={cur.hands_sec} />}
                <div>
                  <h2>{cur.label}</h2>
                  <div className="sub">{cur.cup ? cur.cup.summary : cur.items.slice(0, 3).join(" · ")}</div>
                </div>
              </div>
              <button className="cta done" onClick={() => send("done", cur)}>
                <I.check />{cur.machine_sec ? `Loaded – start ${cur.equipment} timer` : "Done"}
              </button>
            </section>
          )
        ) : (
          <section className="glass task idle">
            <div className="check"><I.check stroke="var(--ok)" /></div>
            <h2>{cur ? "Sent" : "No task – stand by"}</h2>
            <p className="muted">{cur ? "Waiting for the hub…" : "The hub will send your next task here."}</p>
            {!online && <button className="glass retry" onClick={() => kick.current()}><I.retry />Try again now</button>}
          </section>
        )}

        {view.timers.length > 0 && (
          <section className="sect">
            <h3>Running</h3>
            <div className="timers">
              {view.timers.map((t) => {
                const left = t.machine_until - now;
                const label = `${t.label}${t.batch_size > 1 ? ` ×${t.batch_size}` : ""}`;
                if (left <= 0) {
                  return <div key={t.id} className="timer ready"><span>{label}</span><strong>READY</strong></div>;
                }
                const pct = t.machine_sec ? Math.min(100, (1 - left / t.machine_sec) * 100) : 0;
                return (
                  <div key={t.id} className={`glass timer ${left <= 10 ? "due" : ""}`}>
                    <span>{label}</span>
                    <strong>{fmtSec(left)}</strong>
                    <div className="meter"><i style={{ width: `${pct}%` }} /></div>
                  </div>
                );
              })}
            </div>
          </section>
        )}

        <section className="sect">
          <div className="h">
            <h3>{offline ? "Last known queue" : "Next up"}</h3>
            {view.next_up.length > 0 && <span className="cap">{view.next_up.length} queued</span>}
          </div>
          <div className="glass list">
            {view.next_up.length ? view.next_up.map((n, i) => (
              <div key={i} className="li"><span className="code">#{n.order}</span><span className="what">{n.label}</span><span className="why">{n.reason}</span></div>
            )) : <div className="empty">Nothing queued.</div>}
          </div>
        </section>
        {toast && <div className="toast">{toast}</div>}
      </main>
    </div>
  );
}
