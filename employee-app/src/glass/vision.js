// Camera vision for the glasses: read printed QR codes (station markers + cup stickers).
// Uses the native Shape Detection API (BarcodeDetector) when the browser has it, else the
// pure-JS jsQR decoder. QR markers are deliberately chosen over object recognition: they
// are cheap, work on any camera, and are unambiguous about *which* cup is in view.

import jsQR from "jsqr";

export class QrScanner {
  constructor() {
    this.native = null;
    this.canvas = document.createElement("canvas");
    this.ctx = this.canvas.getContext("2d", { willReadFrequently: true });
    this.ready = this._init();
  }

  async _init() {
    try {
      if ("BarcodeDetector" in globalThis) {
        const formats = await globalThis.BarcodeDetector.getSupportedFormats();
        if (formats.includes("qr_code")) this.native = new globalThis.BarcodeDetector({ formats: ["qr_code"] });
      }
    } catch {
      this.native = null;
    }
    return this.native ? "native" : "jsqr";
  }

  get engine() {
    return this.native ? "BarcodeDetector" : "jsQR";
  }

  /** Returns [{text, points:[{x,y}x4], box:{x,y,w,h}}] in source pixel coordinates. */
  async scan(source, maxWidth = 720) {
    await this.ready;
    const sw = source.videoWidth || source.naturalWidth || source.width;
    const sh = source.videoHeight || source.naturalHeight || source.height;
    if (!sw || !sh) return [];
    if (this.native) {
      try {
        const found = await this.native.detect(source);
        return found.map((d) => ({ text: d.rawValue, points: d.cornerPoints, box: rect(d.boundingBox) }));
      } catch {
        /* fall through to jsQR */
      }
    }
    const scale = Math.min(1, maxWidth / sw);
    const w = Math.round(sw * scale);
    const h = Math.round(sh * scale);
    this.canvas.width = w;
    this.canvas.height = h;
    this.ctx.drawImage(source, 0, 0, w, h);
    const img = this.ctx.getImageData(0, 0, w, h);
    const code = jsQR(img.data, w, h, { inversionAttempts: "attemptBoth" });
    if (!code) return [];
    const loc = code.location;
    const pts = [loc.topLeftCorner, loc.topRightCorner, loc.bottomRightCorner, loc.bottomLeftCorner].map((p) => ({
      x: p.x / scale, y: p.y / scale,
    }));
    const xs = pts.map((p) => p.x), ys = pts.map((p) => p.y);
    const box = { x: Math.min(...xs), y: Math.min(...ys), w: Math.max(...xs) - Math.min(...xs), h: Math.max(...ys) - Math.min(...ys) };
    return [{ text: code.data, points: pts, box }];
  }
}

function rect(b) {
  return { x: b.x, y: b.y, w: b.width, h: b.height };
}

export async function startCamera(video) {
  const stream = await navigator.mediaDevices.getUserMedia({
    video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 } },
    audio: false,
  });
  video.srcObject = stream;
  video.setAttribute("playsinline", "");
  video.muted = true;
  await video.play();
  return stream;
}

export function stopCamera(stream) {
  stream?.getTracks().forEach((t) => t.stop());
}

/** Scan the video every `intervalMs`; calls onDetections(list) with source-pixel boxes. */
export class CameraVision {
  constructor(video, onDetections, intervalMs = 250) {
    this.video = video;
    this.onDetections = onDetections;
    this.intervalMs = intervalMs;
    this.scanner = new QrScanner();
    this.running = false;
  }
  start() {
    this.running = true;
    const loop = async () => {
      if (!this.running) return;
      const t0 = performance.now();
      try {
        this.onDetections(await this.scanner.scan(this.video));
      } catch {
        /* keep scanning */
      }
      setTimeout(loop, Math.max(30, this.intervalMs - (performance.now() - t0)));
    };
    loop();
  }
  stop() {
    this.running = false;
  }
}
