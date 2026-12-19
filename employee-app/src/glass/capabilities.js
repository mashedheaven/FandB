// Probe what this device can actually do, then pick a sensible glass profile.
// Everything is feature detection - no device is assumed from its name alone.

async function xrSupport(mode) {
  try {
    return !!(navigator.xr && (await navigator.xr.isSessionSupported(mode)));
  } catch {
    return false;
  }
}

async function hasCamera() {
  try {
    if (!navigator.mediaDevices?.enumerateDevices) return false;
    const devices = await navigator.mediaDevices.enumerateDevices();
    return devices.some((d) => d.kind === "videoinput");
  } catch {
    return false;
  }
}

async function barcodeDetector() {
  try {
    if (!("BarcodeDetector" in globalThis)) return false;
    const formats = await globalThis.BarcodeDetector.getSupportedFormats();
    return formats.includes("qr_code");
  } catch {
    return false;
  }
}

function platformHint() {
  const ua = navigator.userAgent || "";
  const touch = navigator.maxTouchPoints || 0;
  if (/OculusBrowser|Quest/i.test(ua)) return "Meta Quest browser";
  if (/Macintosh/.test(ua) && touch > 1 && navigator.xr) return "visionOS Safari (likely)";
  if (/Android/.test(ua) && /XR|Glass|Vuzix|RealWear/i.test(ua)) return "Android head-worn device";
  if (/Android|iPhone|iPad/.test(ua)) return "phone / tablet";
  return "desktop browser";
}

export async function detectCapabilities() {
  const [ar, vr, camera, barcode] = await Promise.all([
    xrSupport("immersive-ar"), xrSupport("immersive-vr"), hasCamera(), barcodeDetector(),
  ]);
  const SR = globalThis.SpeechRecognition || globalThis.webkitSpeechRecognition;
  return {
    platform: platformHint(),
    webxr_ar: ar,
    webxr_vr: vr,
    camera,
    barcode_detector: barcode, // native QR decoding (else the jsQR fallback is used)
    speech_recognition: !!SR,
    speech_synthesis: "speechSynthesis" in globalThis,
    touch: (navigator.maxTouchPoints || 0) > 0,
    screen: { w: screen.width, h: screen.height, dpr: devicePixelRatio || 1 },
  };
}

/** Map capabilities to a profile + the vision source to use. */
export function suggestProfile(caps) {
  if (caps.platform === "Meta Quest browser" || caps.platform.startsWith("visionOS")) {
    return { profile: "spatial", background: caps.camera ? "camera" : "scene", why: `${caps.platform}: spatial panels` };
  }
  if (caps.webxr_ar) {
    return { profile: "binocular", background: "camera", why: "WebXR immersive-ar available: passthrough AR" };
  }
  if (caps.platform === "Android head-worn device") {
    return { profile: "monocular", background: "camera", why: "Android head-worn device: compact HUD" };
  }
  if (caps.platform === "phone / tablet" && caps.camera) {
    return { profile: "binocular", background: "camera", why: "phone camera passthrough (phone-as-glasses)" };
  }
  return { profile: "monocular", background: "scene", why: "desktop: simulated shop scene" };
}
