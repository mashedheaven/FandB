// Display profiles: how much the HUD may show and where, per class of head-worn device.
// Device names are examples of the class, not a claim that this web build runs on them;
// see docs/ar-glasses.md for the porting path of each.

export const PROFILES = {
  monocular: {
    id: "monocular",
    name: "Monocular HUD",
    examples: "Glass-style single display: Google Glass EE2, Vuzix, RealWear, Meta Ray-Ban Display-class",
    optics: "see-through", // additive light: black is transparent
    box: { right: 3, top: 5, width: 34, height: 30 }, // % of view
    queue: 1, bins: 1, chips: 5, anchors: false, feed: false,
    inputs: ["temple touchpad", "voice", "camera"],
  },
  binocular: {
    id: "binocular",
    name: "Binocular AR",
    examples: "See-through stereo glasses: XREAL / Magic Leap / Orion-class",
    optics: "see-through",
    box: { left: 17, top: 6, width: 66, height: 38 },
    queue: 2, bins: 3, chips: 6, anchors: true, feed: true,
    inputs: ["voice", "hand / ring", "camera"],
  },
  spatial: {
    id: "spatial",
    name: "Spatial passthrough",
    examples: "Video-passthrough headsets: Apple Vision Pro, Meta Quest 3, Android XR",
    optics: "passthrough", // can draw opaque, blurred panels
    box: { left: 3, top: 4, width: 94, height: 44 },
    queue: 4, bins: 6, chips: 8, anchors: true, feed: true,
    inputs: ["gaze + pinch", "voice", "camera"],
  },
  lite: {
    id: "lite",
    name: "Text-only lite",
    examples: "Phone-tethered text displays: Even Realities G1, Brilliant Labs Frame-class",
    optics: "see-through",
    mono: true,
    box: { left: 25, bottom: 6, width: 50, height: 17 },
    queue: 1, bins: 1, chips: 4, anchors: false, feed: false,
    inputs: ["voice", "phone"],
  },
};

export const PROFILE_ORDER = ["monocular", "binocular", "spatial", "lite"];
