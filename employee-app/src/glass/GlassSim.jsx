import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { HubClock, api, wsUrl } from "../api.js";
import { Back } from "../ui.jsx";
import { detectCapabilities, suggestProfile } from "./capabilities.js";
import Hud, { fmt, shopClock } from "./Hud.jsx";
import { PROFILES, PROFILE_ORDER } from "./profiles.js";
import { GlassClient } from "./protocol.js";
import Scene, { PANO_H, PANO_W, VIEW_H, VIEW_W, cupPositions, gazeTargets, stationLayout, STATION_TITLES } from "./Scene.jsx";
import { CameraVision, startCamera, stopCamera } from "./vision.js";
import { Voice } from "./voice.js";
import { enterAR } from "./xr.js";
import "./glass.css";

// Smart-glasses simulator. The same page is also the real device client: on a phone or
// headset browser choose "camera" and it reads printed QR markers through the camera.

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const SAMPLE_CUPS = [
  ["classic_milk_tea", { size: "L", sugar: 50, ice: "less", toppings: ["pearls"] }],
  ["brown_sugar_milk", { size: "M", ice: "regular", toppings: ["pearls"] }],
  ["passion_fruit_tea", { size: "L", sugar: 25, ice: "regular", toppings: ["popping_boba"] }],
  ["jasmine_milk_tea", { size: "M", sugar: 0, ice: "none", toppings: ["cheese_foam"] }],
  ["taro_milk_tea", { size: "L", sugar: 75, ice: "less", toppings: ["pudding"] }],
  ["mango_smoothie", { size: "M", sugar: 50, toppings: [] }],
];

export default function GlassSim({ workerId }) {
  const params = useMemo(() => new URLSearchParams(location.hash.split("?")[1] || ""), []);
  const [caps, setCaps] = useState(null);
  const [suggest, setSuggest] = useState(null);
  const [profileId, setProfileId] = useState(params.get("device") || "auto");
  const [bgPref, setBgPref] = useState(params.get("bg") || "auto");
  const [hud, setHud] = useState(null);
  const [online, setOnline] = useState(false);
  const [queued, setQueued] = useState(0);
  const [toasts, setToasts] = useState([]);
  const [log, setLog] = useState([]);
  const [voiceState, setVoiceState] = useState({});
  const [tts, setTts] = useState(params.get("tts") !== "0");
  const [yaw, setYaw] = useState(400);
  const [pitch, setPitch] = useState(130);
  const [camDets, setCamDets] = useState([]);
  const [camError, setCamError] = useState(null);
  const [engine, setEngine] = useState("");
  const [preview, setPreview] = useState(0);
  const [showLog, setShowLog] = useState(params.get("log") === "1");
  const [showBounds, setShowBounds] = useState(true);
  const [sideOpen, setSideOpen] = useState(params.get("ui") !== "min");
  const [workers, setWorkers] = useState([]);
  const [xr, setXr] = useState(null);
  const [, tick] = useState(0);

  const client = useRef(null);
  const clock = useRef(new HubClock());
  const voice = useRef(null);
  const video = useRef(null);
  const view = useRef(null);
  const ttsRef = useRef(tts);
  ttsRef.current = tts;
  const lastGaze = useRef({});

  const profile = PROFILES[profileId === "auto" ? suggest?.profile || "monocular" : profileId] || PROFILES.monocular;
  const bg = bgPref === "auto" ? suggest?.background || "scene" : bgPref;
  const stations = hud?.world?.stations || ["prep", "tea_bar", "toppings", "sealer", "pack", "pos"];
  const layout = useMemo(() => stationLayout(stations), [stations.join(",")]);

  const say = useCallback((text, interrupt = false) => {
    if (ttsRef.current && voice.current) voice.current.speak(text, { interrupt });
  }, []);

  // ------------------------------------------------------------------ capabilities
  useEffect(() => {
    detectCapabilities().then((c) => { setCaps(c); setSuggest(suggestProfile(c)); });
    api("/api/workers").then(setWorkers).catch(() => {});
    const t = setInterval(() => tick((x) => x + 1), 250);
    return () => clearInterval(t);
  }, []);

  // ------------------------------------------------------------------ protocol client
  const device = useMemo(() => ({
    app: "web-glass-sim", profile: profile.id, optics: profile.optics, background: bg,
    platform: caps?.platform, caps: caps ? Object.keys(caps).filter((k) => caps[k] === true) : [],
  }), [profile.id, bg, caps]);

  useEffect(() => {
    const c = new GlassClient({ workerId, url: wsUrl(`/ws/glass/${workerId}`), device, sim: bg === "scene" });
    client.current = c;
    const on = (type, fn) => c.addEventListener(type, (e) => fn(e.detail));
    on("hud", (m) => { clock.current.sync(m.now, m.scale); setHud(m); setQueued(c.queued); });
    on("status", (s) => setOnline(s.online));
    on("event", (m) => {
      if (m.event === "new_order") {
        setToasts((t) => [...t.slice(-4), { ...m, until: performance.now() + 7000 }]);
        say(m.speak);
      }
    });
    on("say", (m) => say(m.text, true));
    on("ack", (m) => {
      setQueued(c.queued);
      if (!m.ok && m.error === "wrong_cup") say("Wrong cup. Check the label.", true);
    });
    on("vision_ack", (m) => {
      if (m.result === "match" && m.alert?.code === "cup_ok") navigator.vibrate?.(20);
    });
    on("message", ({ dir, msg }) => {
      const brief = msg.type === "hud"
        ? `hud focus=${msg.focus ? msg.focus.title : "-"} queue=${msg.queue?.length ?? 0} alerts=${msg.alerts?.length ?? 0}`
        : JSON.stringify(msg).slice(0, 220);
      setLog((l) => [...l.slice(-80), { t: new Date().toLocaleTimeString(), dir, type: msg.type, brief }]);
    });
    c.connect();
    return () => c.close();
  }, [workerId]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { client.current?.setDevice(device, bg === "scene"); }, [device, bg]);

  // ------------------------------------------------------------------ voice
  useEffect(() => {
    voice.current = new Voice({
      onCommand: (op) => act(op, "voice"),
      onState: (s) => setVoiceState((v) => ({ ...v, ...s })),
    });
    return () => voice.current?.stop();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // ------------------------------------------------------------------ actions
  const act = useCallback((op, source = "tap") => {
    const c = client.current;
    const h = c?.hud;
    if (!c) return;
    if (op === "primary") op = h?.focus?.state === "assigned" ? "start" : "done";
    if (op === "next") return setPreview((p) => p + 1);
    if (op === "prev") return setPreview((p) => Math.max(0, p - 1));
    if (op === "repeat" && h?.focus) return say(h.focus.speak, true);
    if (["start", "done", "decline"].includes(op) && !h?.focus) return say("No task right now.", true);
    c.input(op, ["start", "done", "decline"].includes(op) ? h?.focus?.task_id : undefined, source);
    setQueued(c.queued);
    navigator.vibrate?.(25);
  }, [say]);

  // ------------------------------------------------------------------ head pose (scene)
  const look = useCallback((dx, dy) => {
    setYaw((y) => clamp(y + dx, 0, PANO_W - VIEW_W));
    setPitch((p) => clamp(p + dy, 0, PANO_H - VIEW_H));
  }, []);

  const pose = useRef({ yaw, pitch });
  pose.current = { yaw, pitch };
  const animateTo = useCallback((tx, ty) => {
    const start = performance.now();
    const { yaw: y0, pitch: p0 } = pose.current;
    const step = () => {
      const k = Math.min(1, (performance.now() - start) / 450);
      const e = 1 - Math.pow(1 - k, 3);
      setYaw(clamp(y0 + (tx - y0) * e, 0, PANO_W - VIEW_W));
      setPitch(clamp(p0 + (ty - p0) * e, 0, PANO_H - VIEW_H));
      if (k < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }, []);

  const lookAtStation = (id) => {
    const st = layout.find((s) => s.id === id);
    if (st) animateTo(st.cx - VIEW_W / 2, 130);
  };
  // Picking a cup up puts its label right in front of the camera: it keeps being read
  // for a while wherever you look (cups move between stations as they are made).
  const held = useRef(null);
  const pickUp = (code) => {
    if (!code) return;
    held.current = { code, until: performance.now() + 15000 };
    client.current?.vision({ kind: "cup", value: code, source: "sim-pickup" }, 0);
    const p = cupPositions(hud?.world, layout)[code];
    if (p) animateTo(p.x - VIEW_W / 2, p.y - 40 - VIEW_H / 2);
  };
  const lookAtCup = (code) => pickUp(code);
  const lookAtWrongCup = () => {
    const mine = hud?.focus?.cup?.code;
    const cups = (hud?.world?.cups || []).filter((c) => c.code !== mine && !["ready", "collected"].includes(c.state));
    const sameStation = cups.filter((c) => c.station === hud?.focus?.station);
    const pick = (sameStation.length ? sameStation : cups)[0];
    if (pick) pickUp(pick.code);
  };
  const putDown = () => { held.current = null; };
  const holding = held.current && held.current.until > performance.now() ? held.current.code : null;

  // gaze detection: whatever is centred in view is "read" by the simulated camera
  const gaze = bg === "scene" && hud?.world ? gazeTargets(hud.world, layout, yaw, pitch) : null;
  useEffect(() => {
    const c = client.current;
    if (!c || !gaze) return;
    if (gaze.station) c.vision({ kind: "station", value: gaze.station, source: "sim-camera" }, 2000);
    if (holding) c.vision({ kind: "cup", value: holding, source: "sim-held" }, 1800);
    else if (gaze.cup) c.vision({ kind: "cup", value: gaze.cup.code, source: "sim-camera" }, 1800);
    lastGaze.current = gaze;
  });

  // ------------------------------------------------------------------ real camera
  useEffect(() => {
    if (bg !== "camera" || xr) return undefined;
    let stream, cv, stopped = false;
    setCamError(null);
    (async () => {
      try {
        stream = await startCamera(video.current);
        if (stopped) return stopCamera(stream);
        cv = new CameraVision(video.current, (dets) => {
          setCamDets(dets);
          dets.forEach((d) => client.current?.vision({ payload: d.text, bbox: d.box, source: "camera" }, 1500));
        });
        await cv.scanner.ready;
        setEngine(`QR: ${cv.scanner.engine}`);
        cv.start();
      } catch (e) {
        setCamError(e?.message || String(e));
      }
    })();
    return () => { stopped = true; cv?.stop(); stopCamera(stream); setCamDets([]); };
  }, [bg, xr]);

  // ------------------------------------------------------------------ keyboard
  useEffect(() => {
    const onKey = (e) => {
      if (e.target.closest && e.target.closest("input, select, textarea")) return;
      const k = e.key.toLowerCase();
      const map = { enter: "primary", " ": "primary", c: "confirm", x: "decline", r: "repeat", o: "orders", n: "next", b: "prev" };
      if (map[k]) { e.preventDefault(); act(map[k], "keyboard"); return; }
      const stepL = e.shiftKey ? 200 : 70;
      if (k === "arrowleft" || k === "a") { e.preventDefault(); look(-stepL, 0); }
      if (k === "arrowright" || k === "d") { e.preventDefault(); look(stepL, 0); }
      if (k === "arrowup" || k === "w") { e.preventDefault(); look(0, -50); }
      if (k === "arrowdown" || k === "s") { e.preventDefault(); look(0, 50); }
      if (k === "v") toggleVoice();
      if (k === "f") hud?.focus?.cup && lookAtCup(hud.focus.cup.code);
      if (k === "g") lookAtWrongCup();
      if (/^[1-9]$/.test(k) && layout[Number(k) - 1]) lookAtStation(layout[Number(k) - 1].id);
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  });

  const toggleVoice = () => {
    const v = voice.current;
    if (!v?.supported) return setVoiceState({ error: "Speech recognition not supported in this browser" });
    v.listening ? v.stop() : v.start();
  };

  // ------------------------------------------------------------------ temple touchpad
  const pad = useRef(null);
  const onPadDown = (e) => { pad.current = { x: e.clientX, t: performance.now() }; };
  const onPadUp = (e) => {
    const p = pad.current;
    pad.current = null;
    if (!p) return;
    const dx = e.clientX - p.x;
    const dt = performance.now() - p.t;
    if (Math.abs(dx) > 40) return act(dx < 0 ? "next" : "prev", "touchpad");
    if (dt > 600) return act("repeat", "touchpad");
    const now = performance.now();
    if (now - (pad.lastTap || 0) < 300) { pad.lastTap = 0; return act("confirm", "touchpad"); }
    pad.lastTap = now;
    setTimeout(() => { if (pad.lastTap === now) act("primary", "touchpad"); }, 310);
  };

  // ------------------------------------------------------------------ demo helpers
  const placeOrder = async (n = 1) => {
    const items = Array.from({ length: n }, () => {
      const [menu_id, mods] = SAMPLE_CUPS[Math.floor(Math.random() * SAMPLE_CUPS.length)];
      return { menu_id, qty: 1, mods };
    });
    try { await api("/api/pos/orders", { method: "POST", body: { channel: "kiosk", items } }); } catch (e) { alert(e.message); }
  };
  const startXR = async () => {
    try {
      const s = await enterAR(view.current, () => setXr(null));
      setXr(s);
    } catch (e) {
      alert(`Could not start WebXR AR: ${e.message}`);
    }
  };

  // expire toasts
  const now = clock.current.now();
  const liveToasts = toasts.filter((t) => t.until > performance.now());
  const focusCup = hud?.focus?.cup?.code;
  const focusStation = hud?.focus?.station;

  // camera boxes -> view coordinates (object-fit: cover)
  const camBoxes = useMemo(() => {
    const v = video.current, el = view.current;
    if (!v || !el || !camDets.length || !v.videoWidth) return [];
    const r = el.getBoundingClientRect();
    const s = Math.max(r.width / v.videoWidth, r.height / v.videoHeight);
    const ox = (r.width - v.videoWidth * s) / 2, oy = (r.height - v.videoHeight * s) / 2;
    return camDets.map((d) => ({ ...d, x: ox + d.box.x * s, y: oy + d.box.y * s, w: d.box.w * s, h: d.box.h * s }));
  }, [camDets]);

  return (
    <main className={`glass-sim ${sideOpen ? "" : "side-closed"}`}>
      <aside className="gs-side">
        <header>
          <Back />
          <div><b>Glass simulator</b><div className="muted">wearing as {hud?.worker?.name || workerId}</div></div>
        </header>

        <label>Worker
          <select value={workerId} onChange={(e) => { location.hash = `#/glass/${e.target.value}`; location.reload(); }}>
            {(workers.length ? workers : [{ id: workerId, name: workerId }]).map((w) => (
              <option key={w.id} value={w.id}>{w.name}{w.bot ? " (bot)" : ""}</option>
            ))}
          </select>
        </label>

        <label>Device profile
          <select value={profileId} onChange={(e) => setProfileId(e.target.value)}>
            <option value="auto">Auto-detect{suggest ? ` → ${PROFILES[suggest.profile].name}` : ""}</option>
            {PROFILE_ORDER.map((id) => <option key={id} value={id}>{PROFILES[id].name}</option>)}
          </select>
        </label>
        <p className="muted small">{profile.examples}. Inputs: {profile.inputs.join(", ")}.</p>

        <label>World
          <select value={bgPref} onChange={(e) => setBgPref(e.target.value)}>
            <option value="auto">Auto{suggest ? ` → ${suggest.background}` : ""}</option>
            <option value="scene">Simulated shop (look around)</option>
            <option value="camera">Real camera (reads printed QR codes)</option>
          </select>
        </label>
        {camError && bg === "camera" && <p className="error small">Camera: {camError}</p>}

        <div className="gs-row">
          <button onClick={toggleVoice} className={voiceState.listening ? "on" : ""}>{voiceState.listening ? "🎙 Listening" : "🎙 Voice"}</button>
          <button onClick={() => setTts((t) => !t)} className={tts ? "on" : ""}>{tts ? "🔊 Speech on" : "🔈 Speech off"}</button>
        </div>
        {voiceState.error && <p className="muted small">Voice: {voiceState.error}</p>}

        {bg === "scene" && (
          <>
            <h4>Look at</h4>
            <div className="gs-stations">
              {layout.map((s, i) => (
                <button key={s.id} onClick={() => lookAtStation(s.id)} className={gaze?.station === s.id ? "on" : ""}>
                  {i + 1} {STATION_TITLES[s.id]?.split(" ·")[0] || s.id}
                </button>
              ))}
            </div>
            <div className="gs-row">
              <button disabled={!focusCup} onClick={() => lookAtCup(focusCup)}>Pick up my cup (F)</button>
              <button className="wrong" onClick={lookAtWrongCup}>Grab a wrong cup (G)</button>
              {holding && <button onClick={putDown}>Put down {holding}</button>}
            </div>
          </>
        )}

        <h4>Act</h4>
        <div className="gs-row">
          <button className="primary" onClick={() => act("primary")}>{hud?.focus?.state === "assigned" ? "Start" : "Done"} ⏎</button>
          <button onClick={() => act("confirm")} disabled={!hud?.pending_confirm}>Confirm (C)</button>
          <button onClick={() => act("decline")}>Can't now (X)</button>
          <button onClick={() => act("repeat")}>Repeat (R)</button>
        </div>

        <h4>Demo</h4>
        <div className="gs-row">
          <button onClick={() => placeOrder(1)}>+ Order (1 cup)</button>
          <button onClick={() => placeOrder(3)}>+ Order (3 cups)</button>
          {caps?.webxr_ar && !xr && <button onClick={startXR}>Enter AR (WebXR)</button>}
          {xr && <button onClick={() => xr.session.end()}>Exit AR</button>}
        </div>

        <h4>This device</h4>
        {caps ? (
          <ul className="gs-caps">
            <li><b>{caps.platform}</b> → {suggest?.why}</li>
            {["webxr_ar", "webxr_vr", "camera", "barcode_detector", "speech_recognition", "speech_synthesis", "touch"].map((k) => (
              <li key={k} className={caps[k] ? "yes" : "no"}>{caps[k] ? "✓" : "✗"} {k.replace(/_/g, " ")}</li>
            ))}
          </ul>
        ) : <p className="muted small">probing…</p>}

        <div className="gs-row">
          <button onClick={() => setShowBounds((b) => !b)}>{showBounds ? "Hide" : "Show"} display bounds</button>
          <button onClick={() => setShowLog((b) => !b)}>{showLog ? "Hide" : "Show"} protocol log</button>
          <a className="btn" href="#/labels" target="_blank" rel="noreferrer">Print QR labels</a>
        </div>
        <p className="muted small keys">Keys: ⏎/Space start·done · C confirm · X can't · R repeat · O orders · N/B next/prev · ←→↑↓ look · 1–6 stations · F pick up my cup · G grab a wrong cup · V voice</p>
      </aside>

      <section className={`gs-view bg-${bg} ${profile.optics}`} ref={view}>
        {bg === "scene" ? (
          <Scene world={hud?.world} stations={stations} yaw={yaw} pitch={pitch} onLook={look} detected={gaze}
            focusCode={profile.anchors ? focusCup : null} focusStation={profile.anchors ? focusStation : null}
            showAnchors={profile.anchors} />
        ) : (
          <video ref={video} className="gs-video" playsInline muted />
        )}
        {bg === "camera" && camBoxes.map((b, i) => (
          <div key={i} className="gs-det" style={{ left: b.x, top: b.y, width: b.w, height: b.h }}>
            <span>{b.text.replace(/^KH:[SC]:/, "")}</span>
          </div>
        ))}
        {profile.optics === "see-through" && <div className="gs-lens" />}
        {showBounds && <div className={`gs-bounds ${profile.id}`} style={Object.fromEntries(Object.entries(profile.box).map(([k, v]) => [k, `${v}%`]))} />}
        <Hud hud={hud} profile={profile} now={now} online={online} queued={queued} toasts={liveToasts}
          voice={voiceState} engine={bg === "camera" ? engine : holding ? `holding ${holding}` : gaze?.cup ? `seeing ${gaze.cup.code}` : gaze?.station ? `seeing ${gaze.station} marker` : ""}
          onAction={(op) => act(op, "pinch")} preview={preview} />
        <div className="gs-reticle" />
        <div className="gs-touchpad" onPointerDown={onPadDown} onPointerUp={onPadUp} title="Temple touchpad: tap = start/done, swipe = next/prev, hold = repeat, double-tap = confirm">
          temple touchpad
        </div>
        <button className="gs-sidetoggle" onClick={() => setSideOpen((o) => !o)}>{sideOpen ? "⟨" : "☰"}</button>
        {!hud && <div className="gs-connecting">Connecting to hub… {online ? "" : "(offline)"}</div>}
      </section>

      {showLog && (
        <aside className="gs-log">
          <header><b>Glass Protocol v1</b> <span className="muted">/ws/glass/{workerId}</span></header>
          <div className="gs-logrows">
            {log.slice().reverse().map((r, i) => (
              <div key={i} className={`r ${r.dir}`}><span className="muted">{r.t}</span> {r.dir === "in" ? "←" : "→"} <b>{r.type}</b> {r.brief}</div>
            ))}
          </div>
        </aside>
      )}
    </main>
  );
}

export { fmt, shopClock };
