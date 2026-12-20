import React from "react";

// Shared bits for the glass theme: stroke icons, the soft background glows and the
// round back button. Icons inherit currentColor unless a stroke is passed.

const Svg = ({ children, sw = 2, fill = "none", ...p }) => (
  <svg viewBox="0 0 24 24" fill={fill} stroke="currentColor" strokeWidth={sw} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...p}>
    {children}
  </svg>
);

export const I = {
  pulse: (p) => <Svg sw={2.2} {...p}><path d="M4 12h4l2-6 4 12 2-6h4" /></Svg>,
  back: (p) => <Svg sw={2.2} {...p}><path d="M15 6l-6 6 6 6" /></Svg>,
  chevron: (p) => <Svg {...p}><path d="M9 6l6 6-6 6" /></Svg>,
  clock: (p) => <Svg {...p}><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></Svg>,
  play: (p) => <Svg fill="currentColor" stroke="none" {...p}><path d="M7 5l12 7-12 7z" /></Svg>,
  check: (p) => <Svg sw={2.6} {...p}><path d="M5 12.5l4.5 4.5L19 7.5" /></Svg>,
  bolt: (p) => <Svg {...p}><path d="M13 3L5 14h6l-1 7 8-11h-6z" /></Svg>,
  wifiOff: (p) => <Svg {...p}><path d="M2 8.5a15 15 0 0 1 20 0M5.5 12a10 10 0 0 1 13 0M9 15.5a5 5 0 0 1 6 0M12 19h.01M3 3l18 18" /></Svg>,
  retry: (p) => <Svg {...p}><path d="M20 11a8 8 0 1 0-2.3 5.7M20 5v6h-6" /></Svg>,
  glasses: (p) => <Svg sw={1.7} {...p}><circle cx="6.5" cy="14" r="3.5" /><circle cx="17.5" cy="14" r="3.5" /><path d="M10 14h4M3 14l1.5-6h2M21 14l-1.5-6h-2" /></Svg>,
  screen: (p) => <Svg sw={1.8} {...p}><rect x="3" y="4" width="18" height="12" rx="2" /><path d="M8 20h8" /></Svg>,
  chart: (p) => <Svg sw={1.8} {...p}><path d="M4 19V9M10 19V5M16 19v-7M22 19H2" /></Svg>,
  qr: (p) => <Svg sw={1.8} {...p}><rect x="3" y="3" width="7" height="7" rx="1" /><rect x="14" y="3" width="7" height="7" rx="1" /><rect x="3" y="14" width="7" height="7" rx="1" /><path d="M14 14h3v3h-3zM20 20h1M17 20h1" /></Svg>,
  alert: (p) => <Svg {...p}><path d="M12 3l10 18H2z" /><path d="M12 10v4M12 17.5h.01" /></Svg>,
};

/** Soft colour glow behind a page. `at` is a CSS inset string, e.g. "-210px -170px auto auto". */
export const Glow = ({ tone = "mint", size = 420, at }) => {
  const [top, right, bottom, left] = at.split(" ");
  return <div className={`glow ${tone}`} aria-hidden="true" style={{ width: size, height: size, top, right, bottom, left }} />;
};

export const Back = ({ href = "#/", label = "Back to home" }) => (
  <a href={href} className="glass round" aria-label={label}><I.back /></a>
);

export const Mark = () => <span className="mark"><I.pulse stroke="var(--ink)" /></span>;
