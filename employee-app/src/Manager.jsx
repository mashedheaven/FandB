import React, { useEffect, useState } from "react";
import { CHANNEL_LABEL, api, fmtSec, virtualClockLabel } from "./api.js";
import { Back, Glow } from "./ui.jsx";

const METRICS = [
  ["instore_wait_mean", "In-store wait · mean"],
  ["instore_wait_p95", "In-store wait · p95"],
  ["instore_wait_max", "In-store wait · max"],
  ["delivery_late_mean", "Delivery lateness"],
  ["rider_wait_mean", "Rider wait"],
  ["food_idle_mean", "Food idle before pickup"],
];

export default function Manager() {
  const [s, setS] = useState(null);
  const [meta, setMeta] = useState(null);
  const [err, setErr] = useState(null);
  const [form, setForm] = useState({ scenario: "normal_lunch", policy: "hub", humans: "" });
  const [order, setOrder] = useState("burger_meal");

  useEffect(() => {
    api("/api/meta").then(setMeta).catch(() => {});
    let stop = false;
    const poll = async () => {
      try { setS(await api("/api/state")); setErr(null); } catch (e) { setErr(e.message); }
      if (!stop) setTimeout(poll, 1000);
    };
    poll();
    return () => { stop = true; };
  }, []);

  const act = async (fn) => { try { await fn(); } catch (e) { alert(e.message); } };
  if (!s) return <div className="page"><main className="manager"><p className="muted">{err || "Loading…"}</p></main></div>;
  const m = s.metrics;
  const glasses = s.glass_devices || {};

  return (
    <div className="page">
      <Glow tone="mint" size={900} at="-360px auto auto 30%" />
      <main className="manager">
        <header>
          <Back />
          <div className="who"><h1>Manager</h1><span>{s.scenario}{err ? ` · ${err}` : ""}</span></div>
          <span className="glass pill">Policy: {s.policy}</span>
          <span className="glass pill">{virtualClockLabel(s.now, s.clock_base_hour)} · {s.scale}×</span>
          {s.network_down
            ? <span className="pill bad"><span className="dot" />Outage</span>
            : <span className="pill up">Network up</span>}
        </header>

        <section className="cards">
          {METRICS.map(([k, label]) => (
            <div className="glass card" key={k}><span>{label}</span><strong>{fmtSec(m[k])}</strong></div>
          ))}
          <div className="glass card"><span>Orders done / open</span><strong>{m.completed} / {m.open_orders}</strong></div>
          <div className="glass card"><span>Micro-tasks per worker-hour</span><strong>{(m.micro_per_worker_h || 0).toFixed(2)}</strong></div>
          {m.pearls_empty_min != null && <div className="glass card"><span>Pearls empty (min)</span><strong>{m.pearls_empty_min.toFixed(1)}</strong></div>}
          {m.glass && Object.keys(m.glass).length > 0 && (
            <div className="glass card"><span>Glasses · verified / wrong cups caught</span>
              <strong>{m.glass.verified_done || 0} / {m.glass.wrong_cup_caught || 0}</strong></div>
          )}
        </section>

        {s.holding?.length > 0 && (
          <section className="sec">
            <div className="sec-h"><h2>Prep bins</h2></div>
            <div className="bins">
              {s.holding.map((b) => (
                <div key={b.item} className={`glass bin ${b.qty < 1 ? "out" : b.fill < 0.2 ? "low" : ""}`}>
                  <div className="row0"><b>{b.label}</b><span>{Math.round(b.qty)} / {b.batch_size}</span></div>
                  <div className="meter"><i style={{ width: `${Math.min(100, b.fill * 100)}%` }} /></div>
                  <span className="note">
                    {b.time_to_empty != null ? `Out in ~${Math.round(b.time_to_empty / 60)} min` : "No demand yet"}
                    {b.expires_in != null ? ` · oldest expires in ${Math.round(b.expires_in / 60)} min` : ""}
                    {b.wasted ? ` · wasted ${Math.round(b.wasted)}` : ""}
                  </span>
                  <button className="btn" onClick={() => act(() => api(`/api/holding/${b.item}`, { method: "POST", body: { empty: true } }))}>Empty (ruined)</button>
                </div>
              ))}
            </div>
          </section>
        )}

        {Object.keys(glasses).length > 0 && (
          <p className="devices">
            Glasses connected: {Object.entries(glasses).map(([w, d]) => `${w} (${d.profile || d.kind || "device"}${d.platform ? ", " + d.platform : ""})`).join(" · ")}
          </p>
        )}

        <section className="glass panel">
          <div className="sec-h"><h2>Staff</h2><span>Per-worker speed is used only for assignment and ETAs, never for ranking</span></div>
          <div className="scroll">
            <table style={{ minWidth: 760 }}>
              <thead><tr><th>Worker</th><th>Station</th><th>Doing</th><th>Load</th><th /></tr></thead>
              <tbody>
                {s.workers.map((w) => (
                  <tr key={w.id} className={w.active ? "" : "dim"}>
                    <th scope="row">
                      {w.name}
                      {w.bot && <span className="tag">bot</span>}
                      {glasses[w.id] && <span className="tag">glasses</span>}
                      {w.stale && <span className="tag warn">stale device</span>}
                    </th>
                    <td>{w.station}</td>
                    <td>
                      {w.current ? <>{w.current.label} · #{w.current.orders.join(", #")} <span className="muted">({w.current.state})</span>{w.current.micro && <span className="tag micro"> quick task</span>}</> : <span className="muted">idle</span>}
                      {w.paused ? <span className="tag">+{w.paused} paused</span> : null}
                    </td>
                    <td className="mono">{Math.round(w.util * 100)}%</td>
                    <td><button className="btn" onClick={() => act(() => api(`/api/workers/${w.id}/active`, { method: "POST", body: { active: !w.active } }))}>{w.active ? "Off shift" : "On shift"}</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section className="glass panel">
          <div className="sec-h"><h2>Open orders</h2><span>Predicted time p50 / p80</span></div>
          <div className="scroll">
            <table style={{ minWidth: 900 }}>
              <thead><tr><th>Order</th><th>Channel</th><th>Waiting</th><th>Due in</th><th>Predicted</th><th>Tasks</th></tr></thead>
              <tbody>
                {s.orders.map((o) => (
                  <tr key={o.id}>
                    <th scope="row" className="mono">{o.code}</th>
                    <td><span className={`ch ${o.channel}`}>{CHANNEL_LABEL[o.channel]}</span>{o.jit_hold && <span className="tag">JIT hold</span>}</td>
                    <td className="mono">{fmtSec(s.now - o.placed_at)}</td>
                    <td className="mono">{fmtSec(o.due_at - s.now)}</td>
                    <td className="mono">{fmtSec(o.pred_p50)} / {fmtSec(o.pred_p80)}</td>
                    <td><div className="tasks">{o.tasks.map((t) => (
                      <span key={t.id} className={`tchip ${t.state}`} title={t.worker || ""}>
                        {t.label}{t.state === "running" && t.machine_until ? ` ${fmtSec(t.machine_until - s.now)}` : ""}
                        {t.state === "done" && t.label.startsWith("Assemble") && (
                          <button className="btn link" onClick={() => act(() => api(`/api/tasks/${t.id}/remake`, { method: "POST", body: { worker_id: t.worker || s.workers[0].id } }))}>remake</button>
                        )}
                      </span>
                    ))}</div></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section className="split">
          <div className="glass">
            <h2>Equipment</h2>
            {s.equipment.map((e) => (
              <div className="row" key={e.type}>
                <span>{e.type} · {e.in_use} of {e.capacity} in use</span>
                <button className="btn" onClick={() => act(() => api(`/api/equipment/${e.type}`, { method: "POST", body: { down: !e.down } }))}>{e.down ? "Mark up" : "Mark down"}</button>
              </div>
            ))}
            <h2>Inventory</h2>
            {Object.entries(s.inventory.stock).map(([k, v]) => (
              <div className="row" key={k}>
                <span>{k} · <span className="mono">{Math.round(v)}</span></span>
                <button className="btn" onClick={() => act(() => api(`/api/inventory/${k}`, { method: "POST", body: { add: 50 } }))}>+50</button>
              </div>
            ))}
            {s.inventory.unavailable.length > 0 && <p className="error">86'd on all channels: {s.inventory.unavailable.join(", ")}</p>}
          </div>

          <div className="glass">
            <h2>Counter order (test)</h2>
            <div className="row end">
              <label className="field">Item
                <select value={order} onChange={(e) => setOrder(e.target.value)}>
                  {["burger_meal", "chicken_meal", "nugget_meal", "burger", "fries", "drink", "sundae"].map((x) => <option key={x}>{x}</option>)}
                </select>
              </label>
              <button className="btn" onClick={() => act(() => api("/api/pos/orders", { method: "POST", body: { channel: "counter", items: [{ menu_id: order, qty: 1 }] } }))}>Place</button>
            </div>
            <h2>Reset run</h2>
            {meta && (
              <div className="formgrid">
                <label className="field">Scenario <select value={form.scenario} onChange={(e) => setForm({ ...form, scenario: e.target.value })}>
                  {Object.entries(meta.scenarios).map(([k, d]) => <option key={k} value={k} title={d}>{k}</option>)}</select></label>
                <label className="field">Policy <select value={form.policy} onChange={(e) => setForm({ ...form, policy: e.target.value })}>
                  {meta.policies.map((p) => <option key={p}>{p}</option>)}</select></label>
                <label className="field">Human workers <input placeholder="e.g. w4" value={form.humans} onChange={(e) => setForm({ ...form, humans: e.target.value })} /></label>
                <button className="btn danger" onClick={() => act(() => api("/admin/reset", { method: "POST", body: { ...form, humans: form.humans.split(",").map((x) => x.trim()).filter(Boolean) } }))}>Reset hub</button>
                <p className="hint">For a full scenario run use <code>python -m sil.runner</code>.</p>
              </div>
            )}
          </div>
        </section>
      </main>
    </div>
  );
}
