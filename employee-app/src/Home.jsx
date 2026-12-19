import React, { useEffect, useState } from "react";
import { api } from "./api.js";

export default function Home() {
  const [workers, setWorkers] = useState([]);
  const [err, setErr] = useState(null);
  useEffect(() => { api("/api/workers").then(setWorkers).catch((e) => setErr(e.message)); }, []);
  return (
    <main className="home">
      <h1>Kitchen Hub</h1>
      <p className="muted">Right task, right person, right time.</p>
      {err && <p className="error">Hub not reachable: {err}</p>}
      <h2>I am…</h2>
      <div className="grid">
        {workers.map((w) => (
          <a key={w.id} className="tile" href={`#/worker/${w.id}`}>
            <strong>{w.name}</strong>
            <span className="muted">{w.station}{w.bot ? " · bot" : ""}</span>
          </a>
        ))}
      </div>
      <h2>Smart glasses</h2>
      <p className="muted">Hands-free HUD for the same tasks. Runs here as a simulator (look around a virtual shop),
        on a phone/headset browser with the real camera, and over the Glass Protocol for native ports.</p>
      <div className="grid">
        {workers.map((w) => (
          <a key={w.id} className="tile glass" href={`#/glass/${w.id}`}>
            <strong>👓 {w.name}</strong>
            <span className="muted">glasses view{w.bot ? " · bot" : ""}</span>
          </a>
        ))}
        <a className="tile" href="#/labels"><strong>QR labels</strong><span className="muted">station markers + cup stickers</span></a>
      </div>
      <h2>Screens</h2>
      <div className="grid">
        <a className="tile" href="#/board"><strong>Order status board</strong><span className="muted">customer-facing</span></a>
        <a className="tile" href="#/manager"><strong>Manager</strong><span className="muted">live state, controls, metrics</span></a>
      </div>
    </main>
  );
}
