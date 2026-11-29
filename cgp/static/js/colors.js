// Colours from the plugin JSON, adapted to the page's theme

export const cssVar = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

export const isDark = () => cssVar("--scheme") === "dark";

function rgb(hex) {
  const m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex);
  return m ? m.slice(1).map((c) => parseInt(c, 16)) : [0, 0, 0];
}

// A solid colour between fg and bg, like rrdtool's faded areas but on any background
export function mix(fg, bg, amount) {
  const b = rgb(bg);
  return `rgb(${rgb(fg).map((c, i) => Math.round(c * amount + b[i] * (1 - amount))).join(",")})`;
}

export const alpha = (hex, a) => `rgba(${rgb(hex).join(",")},${a})`;

// A light, neutral grey such as CPU idle's e8e8e8: unused capacity
export function isBlank(hex) {
  const c = rgb(hex);
  const lo = Math.min(...c), hi = Math.max(...c);
  return lo >= 0xd0 && hi - lo <= 0x10;
}

// Near-black lines (e.g. CPU steal) disappear on a dark background
export function lineColor(hex) {
  if (!isDark()) return hex;
  const [r, g, b] = rgb(hex);
  return r + g + b < 120 ? "#b0b0b0" : hex;
}
