import React, { useEffect, useState } from "react";
import QRCode from "qrcode";
import { api } from "../api.js";
import { Back } from "../ui.jsx";
import "./glass.css";

// Printable markers for real-camera tests: one QR per station (stick it where the glasses
// will see it) and one sticker per open cup - the same payloads a cup-label printer
// would put on each cup in a shop.

function Qr({ text, size }) {
  const [src, setSrc] = useState(null);
  useEffect(() => {
    QRCode.toDataURL(text, { margin: 1, width: size * 2, errorCorrectionLevel: "M" }).then(setSrc).catch(() => {});
  }, [text, size]);
  return src ? <img src={src} width={size} height={size} alt={text} /> : <div style={{ width: size, height: size }} />;
}

export default function Labels() {
  const [data, setData] = useState(null);
  const [err, setErr] = useState(null);
  const load = () => api("/api/glass/labels").then(setData).catch((e) => setErr(e.message));
  useEffect(() => { load(); }, []);
  if (!data) return <main className="labels"><p className="muted">{err || "Loading…"}</p></main>;
  return (
    <main className="labels">
      <header className="glass noprint">
        <Back />
        <div className="what">
          <b>QR labels</b>
          <span className="muted">Print, stick station markers at each station, put cup stickers on cups, then open the glass simulator with “Real camera”.</span>
        </div>
        <button className="btn" onClick={load}>Refresh cups</button>
        <button className="btn go" onClick={() => print()}>Print</button>
      </header>
      <div className="sheet">
        <div className="sheet-h"><h2>Station markers</h2></div>
        <div className="lbl-grid stations">
          {data.stations.map((s) => (
            <div key={s.station} className="lbl station">
              <Qr text={s.payload} size={150} />
              <b>{s.name}</b>
              <code>{s.payload}</code>
            </div>
          ))}
        </div>
        <div className="sheet-h"><h2>Cup stickers</h2><span>{data.cups.length} open</span></div>
        {data.cups.length === 0 && <p className="sheet-empty">No open cups. Place an order, then refresh.</p>}
        <div className="lbl-grid cups">
          {data.cups.map((c) => (
            <div key={c.code} className="lbl cup">
              <Qr text={c.payload} size={96} />
              <div>
                <b className="lbl-code">{c.code}</b>
                <div className="sum">{c.summary}</div>
                <div className="ch-name">{c.channel}</div>
              </div>
            </div>
          ))}
        </div>
      </div>
    </main>
  );
}
