import React, { useEffect, useRef, useState } from "react";
import { CHANNEL_LABEL, HubClock, virtualClockLabel, wsUrl } from "./api.js";
import { Glow, Mark } from "./ui.jsx";

const minsLeft = (eta, now) => Math.max(1, Math.ceil((eta - now) / 60));

// Customer-facing order status board. Transparency about order (and accurate ETAs)
// is what makes a non-FCFS kitchen feel fair.
export default function Board() {
  const [b, setB] = useState(null);
  const [, tick] = useState(0);
  const clock = useRef(new HubClock());
  useEffect(() => {
    let stop = false, ws;
    const connect = () => {
      ws = new WebSocket(wsUrl("/ws/board"));
      ws.onmessage = (e) => { const m = JSON.parse(e.data); if (m.type === "board") { clock.current.sync(m.now, m.scale); setB(m); } };
      ws.onclose = () => !stop && setTimeout(connect, 2000);
    };
    connect();
    const t = setInterval(() => tick((x) => x + 1), 1000);
    return () => { stop = true; clearInterval(t); ws?.close(); };
  }, []);
  if (!b) return <div className="page"><main className="board"><p className="empty">Loading…</p></main></div>;
  const now = clock.current.now();
  const preparing = b.orders.filter((o) => o.status === "queued" || o.status === "cooking");
  const ready = b.orders.filter((o) => o.status === "ready" || o.status === "picked_up").slice(-12).reverse();
  const [latest, ...rest] = ready;
  const waits = ready.filter((o) => o.ready_at != null).map((o) => o.ready_at - o.placed_at);
  const avgWait = waits.length ? Math.max(1, Math.round(waits.reduce((a, x) => a + x, 0) / waits.length / 60)) : null;

  return (
    <div className="page">
      <Glow tone="mint" size={1100} at="-300px -260px auto auto" />
      <main className="board">
        <header className="board-top">
          <div className="brand"><Mark /><strong>Order status</strong></div>
          <div className="pills">
            {avgWait != null && <span className="glass pill">Recent average wait <b>{avgWait} min</b></span>}
            <span className="glass pill clock">{virtualClockLabel(now, b.clock_base_hour)}</span>
          </div>
        </header>

        <div className="board-cols">
          <section className="glass board-col">
            <div className="h"><h1>Preparing</h1><span>{preparing.length} {preparing.length === 1 ? "order" : "orders"}</span></div>
            <div className="codes">
              {preparing.map((o) => {
                const span = o.eta != null ? o.eta - o.placed_at : 0;
                const pct = span > 0 ? Math.min(100, Math.max(4, ((now - o.placed_at) / span) * 100)) : 4;
                return (
                  <div key={o.code} className="code">
                    <span className="num">{o.code}</span>
                    <div className="row0">
                      <span className={`ch ${o.channel}`}>{CHANNEL_LABEL[o.channel]}</span>
                      {o.eta != null && <span className="eta">~{minsLeft(o.eta, now)} min</span>}
                    </div>
                    <div className="meter"><i style={{ width: `${pct}%` }} /></div>
                  </div>
                );
              })}
            </div>
          </section>

          <section className="board-col ready">
            <div className="h"><h1>Ready</h1></div>
            {latest ? (
              <div className="hero" style={latest.status === "picked_up" ? { opacity: 0.6 } : null}>
                <span className="num">{latest.code}</span>
                <span className="when">
                  <span>{latest.ready_at != null && now - latest.ready_at < 60 ? "Just now" : latest.ready_at != null ? `${Math.floor((now - latest.ready_at) / 60)} min ago` : ""}</span>
                  <span>{CHANNEL_LABEL[latest.channel]}</span>
                </span>
              </div>
            ) : <p className="empty">Nothing ready yet.</p>}
            <div className="ready-list">
              {rest.map((o) => (
                <div key={o.code} className={`r ${o.status === "picked_up" ? "gone" : ""}`}>
                  <b>{o.code}</b><span>{CHANNEL_LABEL[o.channel]}</span>
                </div>
              ))}
            </div>
          </section>
        </div>
      </main>
    </div>
  );
}
