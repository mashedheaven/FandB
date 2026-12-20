import React, { useEffect, useState } from "react";
import { api } from "./api.js";
import { Glow, I, Mark } from "./ui.jsx";

const initials = (name) => name.split(/[\s/]+/).filter(Boolean).map((p) => p[0]).join("").slice(0, 2).toUpperCase();

export default function Home() {
  const [workers, setWorkers] = useState([]);
  const [err, setErr] = useState(null);
  useEffect(() => { api("/api/workers").then(setWorkers).catch((e) => setErr(e.message)); }, []);
  return (
    <div className="page">
      <Glow tone="mint" at="-210px -170px auto auto" />
      <Glow tone="blue" size={360} at="auto auto -160px -160px" />
      <main className="home">
        <div className="home-top">
          <div className="brand"><Mark /><strong>Kitchen Hub</strong></div>
          {err
            ? <span className="pill bad"><span className="dot" />Hub not reachable</span>
            : <span className="pill glass"><span className="dot" />Hub live</span>}
        </div>

        <div>
          <h1>I am…</h1>
          <p className="lede">Right task, right person, right time.</p>
          {err && <p className="error">Hub not reachable: {err}</p>}
        </div>

        <div className="grid">
          {workers.map((w, i) => (
            <a key={w.id} className="glass tile" href={`#/worker/${w.id}`}>
              <div className="row0">
                <span className={`avatar c${i % 4}`}>{initials(w.name)}</span>
                {w.bot ? <span className="cap">bot</span> : <span className={`state-dot ${w.active ? "" : "off"}`} title={w.active ? "On shift" : "Off shift"} />}
              </div>
              <div className="name"><strong>{w.name}</strong><span className="sub">{w.station}</span></div>
            </a>
          ))}
        </div>

        <div className="glass wide">
          <span className="ico"><I.glasses width="22" height="22" /></span>
          <div className="txt">
            <strong>Smart glasses</strong>
            <span className="sub muted">Hands-free HUD for the same tasks. Runs here as a simulator, on a phone or headset browser with the real camera, and over the Glass Protocol for native ports.</span>
            <div className="wearers">
              {workers.map((w) => <a key={w.id} href={`#/glass/${w.id}`}>{w.name}{w.bot ? " · bot" : ""}</a>)}
            </div>
          </div>
        </div>

        <div className="sect">
          <span className="cap">Screens</span>
          <div className="screens">
            <a className="glass" href="#/board"><I.screen />Order board</a>
            <a className="glass" href="#/manager"><I.chart />Manager</a>
            <a className="glass" href="#/labels"><I.qr />QR labels</a>
          </div>
        </div>
      </main>
    </div>
  );
}
