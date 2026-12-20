import React from "react";

// HUD renderer. One data model (the hub's `hud` message), four presentations.
// See-through optics add light to the real world and cannot draw black, so those
// profiles use bright strokes on transparency (CSS mix-blend-mode: screen). Video-
// passthrough headsets can draw opaque panels, so the spatial profile uses frosted cards.

const CH = { counter: "Counter", kiosk: "Kiosk", qr: "QR", grabfood: "GrabFood", foodpanda: "foodpanda", prep: "Prep" };

export const fmt = (s) => {
  if (s == null || Number.isNaN(s)) return "–";
  const neg = s < 0;
  s = Math.abs(Math.round(s));
  return `${neg ? "-" : ""}${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
};

export const shopClock = (now, baseHour = 11) => {
  if (now > 1e9) return new Date(now * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const mins = Math.floor(now / 60) + Math.round(baseHour * 60);
  return `${String(Math.floor(mins / 60) % 24).padStart(2, "0")}:${String(mins % 60).padStart(2, "0")}`;
};

function Chips({ chips = [], max = 6 }) {
  return (
    <div className="g-chips">
      {chips.slice(0, max).map((c, i) => (
        <span key={i} className={`g-chip k-${c.k}`}>{c.v}</span>
      ))}
      {chips.length > max && <span className="g-chip more">+{chips.length - max}</span>}
    </div>
  );
}

function Alert({ a }) {
  if (!a) return null;
  return <div className={`g-alert lv-${a.level}`}>{a.level === "error" ? "⚠ " : a.level === "ok" ? "" : "ℹ "}{a.text}</div>;
}

// Passthrough headsets can draw opaque panels, so the wrong-cup block becomes a card that
// shows the cup in hand next to the one the step is for. See-through optics keep the stroke alert.
function WrongCup({ pc, focus, onAction }) {
  const need = focus?.cup?.code === pc.expected ? focus.cup : null;
  return (
    <div className="g-wrong" role="alert">
      <div className="t">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 3l10 18H2z" /><path d="M12 10v4M12 17.5h.01" /></svg>
        Wrong cup?
      </div>
      <div className="pair">
        <div><span>Holding</span><b>{pc.seen}</b></div>
        <div className="need"><span>Step is for</span><b>{pc.expected}{need && need.of > 1 ? ` · ${need.unit}/${need.of}` : ""}</b>{need && <span>{need.summary}</span>}</div>
      </div>
      <div className="say">Pick up {pc.expected} or say “confirm”.</div>
      <div className="g-actions"><button className="ghost" onClick={() => onAction("confirm")}>Confirm (C)</button></div>
    </div>
  );
}

function Timers({ hud, now }) {
  if (!hud?.timers?.length) return null;
  return (
    <div className="g-timers">
      {hud.timers.slice(0, 2).map((t) => (
        <span key={t.id} className={t.machine_until - now <= 5 ? "due" : ""}>
          ⏱ {t.label.replace(" (machine)", "")} {t.machine_until - now > 0 ? fmt(t.machine_until - now) : "READY"}
        </span>
      ))}
    </div>
  );
}

function BinLine({ b }) {
  const tte = b.time_to_empty;
  return (
    <div className={`g-bin st-${b.status}`}>
      <span className="name">{b.label}</span>
      <span className="meter"><i style={{ width: `${Math.round(Math.min(1, b.fill) * 100)}%` }} /></span>
      <span className="val">
        {Math.round(b.qty)}
        {b.cooking ? ` · cooking${b.ready_in != null ? ` ${fmt(b.ready_in)}` : ""}` : tte != null && tte < 3600 ? ` · ${Math.round(tte / 60)}m` : ""}
      </span>
    </div>
  );
}

function FocusCard({ hud, now, chipsMax, big }) {
  const f = hud?.focus;
  if (!f) {
    return (
      <div className={`g-focus idle ${big ? "big" : ""}`}>
        <div className="g-title">Stand by</div>
        <div className="g-sub">{hud?.queue?.[0] ? `Next: ${hud.queue[0].title} #${hud.queue[0].order}` : "No tasks queued"}</div>
      </div>
    );
  }
  const elapsed = f.state === "in_progress" && hud.current?.started_at != null ? now - hud.current.started_at : null;
  return (
    <div className={`g-focus ${f.micro ? "micro" : ""} ${big ? "big" : ""}`}>
      <div className="g-head">
        <span className="code">{f.cup ? f.cup.code : `#${f.orders.join(",")}`}</span>
        <span className="station">{f.station_name}</span>
        {f.cup && f.cup.of > 1 && <span className="muted">cup {f.cup.unit}/{f.cup.of}</span>}
        <span className="right">{elapsed != null ? fmt(elapsed) : f.state === "assigned" ? "START" : ""}</span>
      </div>
      <div className="g-title">{f.title}</div>
      {f.cup && <Chips chips={f.cup.chips} max={chipsMax} />}
      {!f.cup && f.items?.length > 0 && <div className="g-sub">{f.items.slice(0, 3).join(" · ")}</div>}
      <div className="g-foot">
        <span>{f.reason}</span>
        {f.verify === "cup" && (
          <span className={hud.seen_cup === f.cup?.code ? "ok" : hud.seen_cup ? "bad" : "muted"}>
            {hud.seen_cup === f.cup?.code ? "◉ cup verified" : hud.seen_cup ? `◉ seeing ${hud.seen_cup}` : "◌ look at cup label"}
          </span>
        )}
      </div>
    </div>
  );
}

function Toasts({ toasts }) {
  if (!toasts.length) return null;
  const t = toasts[toasts.length - 1];
  return (
    <div className="g-toast">
      <b>NEW ORDER {t.code}</b> · {CH[t.channel] || t.channel} · {t.cups} {t.cups === 1 ? "drink" : "drinks"}
      {t.lines?.[0] && <div className="g-sub">{t.lines[0]}{t.lines.length > 1 ? ` +${t.lines.length - 1}` : ""}</div>}
    </div>
  );
}

function StationStrip({ s }) {
  if (!s) return null;
  const eq = s.equipment.map((e) => `${e.type}: ${e.down ? "DOWN" : e.timers.length ? e.timers.map(fmt).join(" ") : "free"}`);
  return (
    <div className="g-station">
      <b>{s.name}</b>
      {eq.length > 0 && <span>{eq.join(" · ")}</span>}
      <span>{s.waiting} waiting</span>
      {s.hint && <span className="hint">→ {s.hint}</span>}
    </div>
  );
}

function StatusLine({ hud, now, online, queued, voice, engine }) {
  return (
    <div className="g-status">
      <span className={online ? "ok" : "bad"}>{online ? "●" : "○"} {online ? "live" : `offline${queued ? ` · ${queued} queued` : ""}`}</span>
      {voice?.listening && <span className="mic">🎙 {voice.heard ? `“${voice.heard}”` : "listening"}</span>}
      {engine && <span className="muted">{engine}</span>}
      <span className="right">{hud ? shopClock(now, hud.clock_base_hour) : ""}</span>
    </div>
  );
}

const SEVERITY = { error: 3, warn: 2, ok: 1, info: 0 };

/** Most important live alert; an unresolved wrong-cup block always wins. */
function pickAlert(hud) {
  if (hud?.pending_confirm) {
    const pc = hud.pending_confirm;
    return { level: "error", code: "wrong_cup", text: `Wrong cup? Holding ${pc.seen}, step is for ${pc.expected}. Pick up ${pc.expected} or say “confirm”.` };
  }
  const list = hud?.alerts || [];
  let best = null;
  for (const a of list) if (!best || SEVERITY[a.level] > SEVERITY[best.level] || (SEVERITY[a.level] === SEVERITY[best.level] && a.t >= best.t)) best = a;
  return best;
}

export default function Hud({ hud, profile, now, online, queued, toasts, voice, engine, onAction, preview = 0 }) {
  const p = profile;
  const alert = pickAlert(hud);
  const box = Object.fromEntries(Object.entries(p.box).map(([k, v]) => [k, `${v}%`]));
  const optic = p.optics === "passthrough" ? "optic-pass" : "optic-see";
  const queue = (hud?.queue || []).slice(preview, preview + p.queue);

  if (p.id === "lite") {
    const f = hud?.focus;
    const chips = f?.cup ? f.cup.chips.map((c) => c.v).join(" ") : "";
    const b = hud?.bins?.[0];
    const lines = alert ? [alert.text] : [
      f ? `${f.cup ? f.cup.code : "#" + f.orders.join(",")} ${f.title}`.toUpperCase() : "STAND BY",
      chips || (f?.reason ?? ""),
      toasts.length ? `+ NEW ${toasts[toasts.length - 1].code} (${toasts[toasts.length - 1].cups})` : queue[0] ? `next: ${queue[0].title}` : b ? `${b.label} ${Math.round(b.qty)}` : "",
    ];
    return (
      <div className={`g-hud lite ${optic}`} style={box}>
        {lines.map((l, i) => <div key={i} className="g-line">{l}</div>)}
      </div>
    );
  }

  if (p.id === "spatial") {
    return (
      <div className={`g-hud spatial ${optic}`} style={box}>
        <div className="g-panel feed">
          <div className="g-ptitle">New orders</div>
          {(hud?.feed || []).slice().reverse().slice(0, 4).map((o) => (
            <div key={o.order_id} className="g-feedrow">
              <b>{o.code}</b> <span className="muted">{CH[o.channel]}</span>
              <div className="g-sub">{o.lines.slice(0, 2).join(" / ")}</div>
            </div>
          ))}
          <Toasts toasts={toasts} />
        </div>
        <div className="g-panel now">
          {hud?.pending_confirm ? <WrongCup pc={hud.pending_confirm} focus={hud.focus} onAction={onAction} /> : <Alert a={alert} />}
          <FocusCard hud={hud} now={now} chipsMax={p.chips} big />
          <Timers hud={hud} now={now} />
          <div className="g-actions">
            {hud?.focus && <button onClick={() => onAction(hud.focus.state === "assigned" ? "start" : "done")}>
              {hud.focus.state === "assigned" ? "Start" : "Done"}</button>}
            <button className="ghost" onClick={() => onAction("repeat")}>Repeat</button>
            {hud?.focus?.state === "assigned" && <button className="ghost" onClick={() => onAction("decline")}>Can't now</button>}
          </div>
          <StationStrip s={hud?.station} />
          <StatusLine hud={hud} now={now} online={online} queued={queued} voice={voice} engine={engine} />
        </div>
        <div className="g-panel side">
          <div className="g-ptitle">Prep & bins</div>
          {(hud?.bins || []).slice(0, p.bins).map((b) => <BinLine key={b.item} b={b} />)}
          <div className="g-ptitle">Up next</div>
          {queue.length ? queue.map((q, i) => (
            <div key={i} className="g-next">{q.title} <span className="muted">#{q.order}</span></div>
          )) : <div className="muted">nothing queued</div>}
        </div>
      </div>
    );
  }

  // monocular + binocular
  return (
    <div className={`g-hud ${p.id} ${optic}`} style={box}>
      <Toasts toasts={toasts} />
      <Alert a={alert} />
      <div className="g-grid">
        <div className="g-main">
          <FocusCard hud={hud} now={now} chipsMax={p.chips} big={p.id === "binocular"} />
          <Timers hud={hud} now={now} />
        </div>
        {p.id === "binocular" && (
          <div className="g-side">
            {queue.map((q, i) => <div key={i} className="g-next">▸ {q.title} <span className="muted">#{q.order}</span></div>)}
            {(hud?.bins || []).slice(0, p.bins).map((b) => <BinLine key={b.item} b={b} />)}
          </div>
        )}
      </div>
      {p.id === "monocular" && queue[0] && <div className="g-next mono">▸ {queue[0].title} <span className="muted">#{queue[0].order}</span></div>}
      {p.id === "monocular" && hud?.bins?.[0] && hud.bins[0].status !== "ok" && <BinLine b={hud.bins[0]} />}
      {p.id === "binocular" && <StationStrip s={hud?.station} />}
      <StatusLine hud={hud} now={now} online={online} queued={queued} voice={voice} engine={engine} />
    </div>
  );
}
