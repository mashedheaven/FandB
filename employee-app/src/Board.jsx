import React, { useEffect, useRef, useState } from "react";
import { CHANNEL_LABEL, HubClock, wsUrl } from "./api.js";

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
  if (!b) return <main className="board"><p>Loading…</p></main>;
  const now = clock.current.now();
  const preparing = b.orders.filter((o) => o.status === "queued" || o.status === "cooking");
  const ready = b.orders.filter((o) => o.status === "ready" || o.status === "picked_up").slice(-12).reverse();
  return (
    <main className="board">
      <section>
        <h1>Preparing</h1>
        <div className="codes">
          {preparing.map((o) => (
            <div key={o.code} className="code">
              <span className="num">{o.code}</span>
              <span className="muted">{CHANNEL_LABEL[o.channel]} · ~{Math.max(1, Math.ceil((o.eta - now) / 60))} min</span>
            </div>
          ))}
        </div>
      </section>
      <section className="readycol">
        <h1>Ready</h1>
        <div className="codes">
          {ready.map((o) => (
            <div key={o.code} className={`code ready ${o.status === "picked_up" ? "gone" : ""}`}>
              <span className="num">{o.code}</span><span className="muted">{CHANNEL_LABEL[o.channel]}</span>
            </div>
          ))}
        </div>
      </section>
    </main>
  );
}
