// Minimal WebXR passthrough: start an `immersive-ar` session and show the HUD DOM on top
// of the camera view via the DOM Overlay module (supported by Chrome on ARCore Android
// devices; other runtimes may refuse it). The WebGL layer only clears to transparent -
// the real world shows through and the HUD stays plain HTML, so the same HUD code runs.
// Headsets without immersive-ar + dom-overlay (e.g. Vision Pro Safari, Quest browser)
// use the page as a floating window instead; native ports cover world-locked rendering.

export async function xrArSupported() {
  try {
    return !!(navigator.xr && (await navigator.xr.isSessionSupported("immersive-ar")));
  } catch {
    return false;
  }
}

export async function enterAR(overlayRoot, onEnd) {
  const session = await navigator.xr.requestSession("immersive-ar", {
    optionalFeatures: ["dom-overlay", "local-floor"],
    domOverlay: { root: overlayRoot },
  });
  const canvas = document.createElement("canvas");
  const gl = canvas.getContext("webgl", { xrCompatible: true, alpha: true });
  if (gl.makeXRCompatible) await gl.makeXRCompatible();
  session.updateRenderState({ baseLayer: new XRWebGLLayer(session, gl) });
  await session.requestReferenceSpace("local");
  const frame = () => {
    const layer = session.renderState.baseLayer;
    gl.bindFramebuffer(gl.FRAMEBUFFER, layer.framebuffer);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    session.requestAnimationFrame(frame);
  };
  session.requestAnimationFrame(frame);
  session.addEventListener("end", () => onEnd?.());
  return { session, domOverlay: session.domOverlayState?.type || null };
}
