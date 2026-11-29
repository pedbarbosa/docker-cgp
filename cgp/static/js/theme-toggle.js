// The theme button: auto (the system's), light, dark. theme.js applies the
// saved one before the page is drawn.

import { redrawCharts } from "./chart.js";
import { save } from "./storage.js";

const THEMES = ["auto", "light", "dark"];

export function setupTheme() {
  const button = document.getElementById("theme");
  const root = document.documentElement;
  const current = () => root.dataset.theme || "auto";
  if (button) {
    button.title = `Theme: ${current()}`;
    button.addEventListener("click", () => {
      const next = THEMES[(THEMES.indexOf(current()) + 1) % THEMES.length];
      if (next === "auto") delete root.dataset.theme;
      else root.dataset.theme = next;
      save("cgp-theme", next === "auto" ? null : next);
      button.title = `Theme: ${next}`;
      redrawCharts();
    });
  }
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", redrawCharts);
}
