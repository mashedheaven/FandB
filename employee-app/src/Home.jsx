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
      <h2>Screens</h2>
      <div className="grid">
        <a className="tile" href="#/board"><strong>Order status board</strong><span className="muted">customer-facing</span></a>
        <a className="tile" href="#/manager"><strong>Manager</strong><span className="muted">live state, controls, metrics</span></a>
      </div>
    </main>
  );
}
