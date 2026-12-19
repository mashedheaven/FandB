import React, { useEffect, useRef, useState } from "react";
import QRCode from "qrcode";
import { CUP_PREFIX, STATION_PREFIX } from "./protocol.js";

// A simulated bubble tea shop, drawn as a wide panorama the wearer "looks around" in.
// Everything in it is live hub state: cups (with their label codes), equipment timers,
// bin levels and co-workers. The simulated camera "sees" whatever is at the centre of
// the view, exactly like the real device reading a QR marker or cup sticker.

export const PANO_W = 3000;
export const PANO_H = 900;
export const VIEW_W = 1250;
export const VIEW_H = 720;
const COUNTER_Y = 600;
const CUP_Y = COUNTER_Y - 6;

export const STATION_TITLES = {
  prep: "PREP · PEARLS & TEA", tea_bar: "TEA BAR", toppings: "TOPPINGS", sealer: "SEALER",
  pack: "HAND-OFF", pos: "COUNTER", grill: "GRILL", fry: "FRYER", assembly: "ASSEMBLY", drinks: "DRINKS",
};

const DRINK = {
  classic_milk_tea: "#c99a6b", brown_sugar_milk: "#efe3d3", jasmine_milk_tea: "#dfe8b5",
  taro_milk_tea: "#b9a3e3", passion_fruit_tea: "#f5a13b", matcha_latte: "#97c96a", mango_smoothie: "#ffc93a",
};

export function stationLayout(stations) {
  const n = Math.max(stations.length, 1);
  const w = PANO_W / n;
  return stations.map((id, i) => ({ id, x0: i * w, x1: (i + 1) * w, cx: (i + 0.5) * w, w }));
}

export function cupPositions(world, layout) {
  const by = {};
  for (const c of world?.cups || []) (by[c.station] ||= []).push(c);
  const pos = {};
  for (const st of layout) {
    const list = by[st.id] || [];
    const gap = Math.min(66, (st.w - 80) / Math.max(list.length, 1));
    list.forEach((c, i) => {
      pos[c.code] = { x: st.cx + (i - (list.length - 1) / 2) * gap, y: CUP_Y, cup: c };
    });
  }
  return pos;
}

/** What the simulated camera sees at the centre of the view. */
export function gazeTargets(world, layout, yaw, pitch) {
  const cx = yaw + VIEW_W / 2;
  const cy = pitch + VIEW_H / 2;
  const st = layout.find((s) => cx >= s.x0 && cx < s.x1) || null;
  let cup = null;
  let best = 64;
  for (const p of Object.values(cupPositions(world, layout))) {
    const d = Math.hypot(p.x - cx, p.y - 40 - cy);
    if (d < best) { best = d; cup = p.cup; }
  }
  // a station marker is readable when its sign is roughly centred in the view
  const station = st && Math.abs(st.cx - cx) < st.w * 0.42 ? st.id : null;
  return { station, cup, cx, cy };
}

function useQr(text, size = 120) {
  const [url, setUrl] = useState(null);
  useEffect(() => {
    let live = true;
    QRCode.toDataURL(text, { margin: 1, width: size, color: { dark: "#111111", light: "#ffffff" } })
      .then((u) => live && setUrl(u)).catch(() => {});
    return () => { live = false; };
  }, [text, size]);
  return url;
}

function Sign({ st }) {
  const qr = useQr(`${STATION_PREFIX}${st.id}`);
  return (
    <g>
      <rect x={st.cx - 150} y={70} width={300} height={70} rx={10} fill="#2b2f36" />
      <text x={st.cx - 70} y={114} fontSize={24} fontWeight={700} fill="#f3f0e8" textAnchor="middle" letterSpacing={1}>
        {STATION_TITLES[st.id] || st.id.toUpperCase()}
      </text>
      <rect x={st.cx + 66} y={74} width={62} height={62} fill="#fff" />
      {qr && <image href={qr} x={st.cx + 69} y={77} width={56} height={56} />}
    </g>
  );
}

const eqOf = (world, type) => (world?.equipment || []).find((e) => e.type === type);
const binOf = (world, item) => (world?.bins || []).find((b) => b.item === item);
const fmt = (s) => (s == null ? "" : `${Math.floor(s / 60)}:${String(Math.max(0, Math.round(s % 60))).padStart(2, "0")}`);

function Timer({ x, y, sec, warn }) {
  if (sec == null) return null;
  return (
    <g>
      <rect x={x - 34} y={y - 20} width={68} height={28} rx={6} fill={warn ? "#5a1f1f" : "#1d2a22"} />
      <text x={x} y={y} fontSize={18} textAnchor="middle" fill={warn ? "#ffb4a8" : "#9ff2c0"} fontFamily="ui-monospace, monospace">
        {fmt(sec)}
      </text>
    </g>
  );
}

function Pot({ x, running, timer, label }) {
  return (
    <g>
      <rect x={x - 70} y={COUNTER_Y - 30} width={140} height={30} rx={4} fill="#3a3d44" />
      <path d={`M${x - 58} ${COUNTER_Y - 30} L${x - 52} ${COUNTER_Y - 130} L${x + 52} ${COUNTER_Y - 130} L${x + 58} ${COUNTER_Y - 30} Z`} fill="#8d939c" />
      <rect x={x - 62} y={COUNTER_Y - 140} width={124} height={14} rx={6} fill="#a8adb5" />
      {running && [0, 1, 2].map((i) => (
        <circle key={i} className={`steam s${i}`} cx={x - 25 + i * 25} cy={COUNTER_Y - 160} r={12} fill="#ffffff" opacity={0.35} />
      ))}
      <text x={x} y={COUNTER_Y + 30} fontSize={17} fill="#d9d4ca" textAnchor="middle">{label}</text>
      {running && <Timer x={x} y={COUNTER_Y - 175} sec={timer} />}
    </g>
  );
}

function Urn({ x, label, fill, color }) {
  const h = 120;
  return (
    <g>
      <rect x={x - 38} y={COUNTER_Y - h - 20} width={76} height={h} rx={10} fill="#c9ccd1" />
      <rect x={x - 32} y={COUNTER_Y - 20 - h * Math.max(0.06, fill)} width={64} height={Math.max(2, h * Math.max(0.06, fill) - 6)} rx={6} fill={color} opacity={0.9} />
      <rect x={x - 6} y={COUNTER_Y - 22} width={12} height={22} fill="#6c7078" />
      <text x={x} y={COUNTER_Y + 30} fontSize={16} fill="#d9d4ca" textAnchor="middle">{label}</text>
    </g>
  );
}

function Machine({ x, w = 150, h = 150, label, sub, down, timers = [], slots = 1 }) {
  return (
    <g>
      <rect x={x - w / 2} y={COUNTER_Y - h} width={w} height={h} rx={12} fill={down ? "#5b2626" : "#454a52"} />
      <rect x={x - w / 2 + 12} y={COUNTER_Y - h + 12} width={w - 24} height={34} rx={6} fill="#14181d" />
      <text x={x} y={COUNTER_Y - h + 36} fontSize={18} fill={down ? "#ff9d8f" : "#8de0ff"} textAnchor="middle" fontFamily="ui-monospace, monospace">
        {down ? "JAMMED" : timers.length ? timers.map((t) => fmt(t)).join("  ") : "READY"}
      </text>
      {Array.from({ length: slots }).map((_, i) => (
        <rect key={i} x={x - w / 2 + 18 + i * ((w - 36) / slots)} y={COUNTER_Y - 70} width={(w - 36) / slots - 10} height={58} rx={6}
          fill={i < timers.length ? "#2f6b55" : "#2a2e35"} />
      ))}
      <text x={x} y={COUNTER_Y + 30} fontSize={17} fill="#d9d4ca" textAnchor="middle">{label}</text>
      {sub && <text x={x} y={COUNTER_Y + 52} fontSize={14} fill="#9a958c" textAnchor="middle">{sub}</text>}
    </g>
  );
}

function Bin({ x, b, color }) {
  if (!b) return null;
  const fill = Math.max(0, Math.min(1, b.fill));
  const low = b.qty < 1 || fill < 0.2;
  return (
    <g>
      <rect x={x - 34} y={COUNTER_Y - 92} width={68} height={86} rx={6} fill="#d8dadd" />
      <rect x={x - 29} y={COUNTER_Y - 10 - 76 * fill} width={58} height={Math.max(0, 76 * fill)} rx={4} fill={color} />
      <text x={x} y={COUNTER_Y + 26} fontSize={14} fill={low ? "#ff9d8f" : "#d9d4ca"} textAnchor="middle">{b.label.split(" ").slice(-1)[0]}</text>
      <text x={x} y={COUNTER_Y + 44} fontSize={13} fill={low ? "#ff9d8f" : "#9a958c"} textAnchor="middle">{Math.round(b.qty)} left</text>
    </g>
  );
}

function StationProps({ st, world }) {
  const x = st.cx;
  switch (st.id) {
    case "prep": {
      const pots = eqOf(world, "pearl_pot");
      const brew = eqOf(world, "tea_brewer");
      return (
        <g>
          <Pot x={x - 150} running={pots?.timers?.length > 0} timer={pots?.timers?.[0]} label="Pearl pot 1" />
          <Pot x={x} running={pots?.timers?.length > 1} timer={pots?.timers?.[1]} label="Pearl pot 2" />
          <Machine x={x + 160} w={120} h={170} label="Tea brewer" slots={2} timers={brew?.timers || []} />
        </g>
      );
    }
    case "tea_bar": {
      const shaker = eqOf(world, "shaker");
      const blender = eqOf(world, "blender");
      const bt = binOf(world, "black_tea");
      const jt = binOf(world, "jasmine_tea");
      return (
        <g>
          <Urn x={x - 175} label={`Black tea ${bt ? Math.round(bt.qty) : ""}`} fill={bt?.fill ?? 0} color="#7a4a24" />
          <Urn x={x - 85} label={`Jasmine ${jt ? Math.round(jt.qty) : ""}`} fill={jt?.fill ?? 0} color="#c8c46a" />
          <Machine x={x + 50} w={150} h={160} label="Shaker" slots={2} timers={shaker?.timers || []} down={shaker?.down} />
          <Machine x={x + 185} w={90} h={150} label="Blender" timers={blender?.timers || []} down={blender?.down} />
        </g>
      );
    }
    case "toppings": {
      const items = [["pearls", "#3b2a20"], ["grass_jelly", "#24221f"], ["pudding", "#f0c25a"],
        ["coconut_jelly", "#f1f0e6"], ["popping_boba", "#ff7a59"], ["cheese_foam", "#fff7e0"]];
      return <g>{items.map(([item, c], i) => <Bin key={item} x={x - 200 + i * 80} b={binOf(world, item)} color={c} />)}</g>;
    }
    case "sealer": {
      const s = eqOf(world, "sealer");
      return <Machine x={x} w={170} h={190} label="Cup sealer" timers={s?.timers || []} down={s?.down} sub="one cup at a time" />;
    }
    case "pack":
      return (
        <g>
          <rect x={x - 200} y={COUNTER_Y - 220} width={400} height={12} fill="#6b5a46" />
          <text x={x} y={COUNTER_Y - 232} fontSize={18} fill="#d9d4ca" textAnchor="middle">PICK-UP SHELF</text>
          <rect x={x + 120} y={COUNTER_Y - 120} width={70} height={110} rx={6} fill="#c7b08a" />
          <text x={x + 155} y={COUNTER_Y - 60} fontSize={14} fill="#4b3c28" textAnchor="middle">bags</text>
        </g>
      );
    case "pos":
      return (
        <g>
          <rect x={x - 90} y={COUNTER_Y - 170} width={150} height={110} rx={10} fill="#1c2026" />
          <rect x={x - 80} y={COUNTER_Y - 160} width={130} height={80} rx={4} fill="#2f7bd8" opacity={0.75} />
          <rect x={x - 40} y={COUNTER_Y - 60} width={50} height={60} fill="#2b2f36" />
          <rect x={x + 90} y={COUNTER_Y - 90} width={90} height={84} rx={8} fill="#eceae4" />
          <text x={x + 135} y={COUNTER_Y - 40} fontSize={13} fill="#555" textAnchor="middle">label printer</text>
        </g>
      );
    default:
      return <rect x={x - 120} y={COUNTER_Y - 140} width={240} height={140} rx={10} fill="#3d424a" />;
  }
}

function Cup({ p, focus, seen, hint }) {
  const { x, y, cup } = p;
  const color = DRINK[cup.menu_id] || "#cfc6b8";
  const tops = cup.mods?.toppings || [];
  const sealed = ["made", "ready", "collected"].includes(cup.state);
  const level = cup.state === "waiting" && cup.progress === 0 ? 0 : Math.min(1, 0.25 + cup.progress * 0.75);
  const H = 82, TW = 46, BW = 34;
  const top = y - H;
  const liquidTop = y - H * level;
  const k = (yy) => (TW - (TW - BW) * ((yy - top) / H)) / 2; // half-width at height yy
  return (
    <g className={cup.state === "in_progress" ? "cup active" : "cup"}>
      {(focus || seen || hint) && (
        <rect x={x - 36} y={top - 26} width={72} height={H + 40} rx={10} fill="none"
          stroke={focus ? "#7df9ff" : seen ? "#b0ff9e" : "#ffd36e"} strokeWidth={focus ? 4 : 3} strokeDasharray={focus ? "" : "8 6"} />
      )}
      <path d={`M${x - TW / 2} ${top} L${x + TW / 2} ${top} L${x + BW / 2} ${y} L${x - BW / 2} ${y} Z`} fill="#ffffff" opacity={0.22} stroke="#e8e8e8" strokeWidth={1.5} />
      {level > 0 && (
        <path d={`M${x - k(liquidTop)} ${liquidTop} L${x + k(liquidTop)} ${liquidTop} L${x + BW / 2} ${y} L${x - BW / 2} ${y} Z`} fill={color} />
      )}
      {cup.menu_id === "brown_sugar_milk" && level > 0 && [0, 1, 2].map((i) => (
        <path key={i} d={`M${x - 14 + i * 9} ${y - 10} q 6 -25 2 -50`} stroke="#6b3a1f" strokeWidth={4} fill="none" opacity={0.8} />
      ))}
      {tops.includes("pearls") && level > 0 && [0, 1, 2, 3, 4, 5].map((i) => (
        <circle key={i} cx={x - 12 + (i % 3) * 12} cy={y - 7 - Math.floor(i / 3) * 9} r={5} fill="#2a1b12" />
      ))}
      {tops.includes("cheese_foam") && sealed && <rect x={x - TW / 2} y={top - 2} width={TW} height={12} rx={5} fill="#fff8e6" />}
      {sealed && <rect x={x - TW / 2 - 2} y={top - 4} width={TW + 4} height={5} rx={2} fill="#7df9ff" opacity={0.8} />}
      <rect x={x - 19} y={top + 24} width={38} height={22} rx={3} fill="#fbfbf6" />
      <text x={x} y={top + 40} fontSize={13} fontWeight={700} textAnchor="middle" fill="#222" fontFamily="ui-monospace, monospace">
        {cup.code}
      </text>
    </g>
  );
}

function Worker({ x, w }) {
  return (
    <g opacity={w.active ? 0.9 : 0.35}>
      <circle cx={x} cy={COUNTER_Y - 300} r={26} fill="#e7c7a3" />
      <rect x={x - 34} y={COUNTER_Y - 270} width={68} height={110} rx={22} fill={w.bot ? "#3a6fb0" : "#d0773a"} />
      <rect x={x - 18} y={COUNTER_Y - 304} width={36} height={9} rx={4} fill="#1b1e22" opacity={0.85} />
      <text x={x} y={COUNTER_Y - 336} fontSize={16} textAnchor="middle" fill="#e9e4da">{w.name}{w.bot ? "" : " (you)"}</text>
    </g>
  );
}

export default function Scene({ world, stations, yaw, pitch, onLook, detected, focusCode, focusStation, anchors = [], showAnchors }) {
  const ref = useRef(null);
  const drag = useRef(null);
  const layout = stationLayout(stations);
  const positions = cupPositions(world, layout);

  const onPointerDown = (e) => {
    drag.current = { x: e.clientX, y: e.clientY };
    e.currentTarget.setPointerCapture?.(e.pointerId);
  };
  const onPointerMove = (e) => {
    if (!drag.current || !ref.current) return;
    const r = ref.current.getBoundingClientRect();
    const scale = Math.max(r.width / VIEW_W, r.height / VIEW_H);
    onLook(-(e.clientX - drag.current.x) / scale, -(e.clientY - drag.current.y) / scale);
    drag.current = { x: e.clientX, y: e.clientY };
  };
  const onPointerUp = () => { drag.current = null; };

  const workersAt = {};
  for (const w of world?.workers || []) {
    const s = w.doing || w.station;
    (workersAt[s] ||= []).push(w);
  }

  return (
    <svg ref={ref} className="scene" viewBox={`${yaw} ${pitch} ${VIEW_W} ${VIEW_H}`} preserveAspectRatio="xMidYMid slice"
      onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerUp} onPointerLeave={onPointerUp}
      onWheel={(e) => onLook(e.deltaX || e.deltaY, 0)}>
      <defs>
        <linearGradient id="wall" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#3b3430" /><stop offset="1" stopColor="#5a4d43" />
        </linearGradient>
        <linearGradient id="counter" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#d8cfc0" /><stop offset="1" stopColor="#b7ab98" />
        </linearGradient>
      </defs>
      <rect x={0} y={0} width={PANO_W} height={PANO_H} fill="url(#wall)" />
      <rect x={0} y={170} width={PANO_W} height={10} fill="#2a2420" opacity={0.5} />
      {layout.map((st) => (
        <g key={st.id}>
          <Sign st={st} />
          {(workersAt[st.id] || []).map((w, i) => <Worker key={w.id} x={st.cx + 120 - i * 90} w={w} />)}
        </g>
      ))}
      <rect x={0} y={COUNTER_Y} width={PANO_W} height={26} fill="url(#counter)" />
      <rect x={0} y={COUNTER_Y + 26} width={PANO_W} height={PANO_H - COUNTER_Y} fill="#2e2a27" />
      {layout.map((st) => <StationProps key={st.id} st={st} world={world} />)}
      {layout.map((st, i) => i > 0 && <line key={st.id} x1={st.x0} y1={180} x2={st.x0} y2={COUNTER_Y} stroke="#000" opacity={0.15} />)}
      {Object.values(positions).map((p) => (
        <Cup key={p.cup.code} p={p} focus={p.cup.code === focusCode} seen={detected?.cup?.code === p.cup.code}
          hint={anchors.some((a) => a.cup === p.cup.code)} />
      ))}
      {/* camera detection boxes (what the simulated camera "reads") */}
      {detected?.station && (() => {
        const st = layout.find((s) => s.id === detected.station);
        return st && <rect x={st.cx + 60} y={68} width={74} height={74} fill="none" stroke="#b0ff9e" strokeWidth={4} />;
      })()}
      {/* world-locked anchors: drawn in the scene so they stay put as the head turns */}
      {showAnchors && focusStation && (() => {
        const st = layout.find((s) => s.id === focusStation);
        return st && (
          <g className="anchor">
            <rect x={st.cx - 130} y={190} width={260} height={46} rx={23} fill="none" stroke="#7df9ff" strokeWidth={3} />
            <text x={st.cx} y={221} fontSize={22} textAnchor="middle" fill="#7df9ff" fontWeight={700}>▼ YOUR NEXT STEP IS HERE</text>
          </g>
        );
      })()}
      {showAnchors && focusCode && positions[focusCode] && (
        <text x={positions[focusCode].x} y={positions[focusCode].y - 122} fontSize={20} textAnchor="middle" fill="#7df9ff" fontWeight={700} className="anchor">
          THIS CUP
        </text>
      )}
    </svg>
  );
}

export { CUP_PREFIX };
