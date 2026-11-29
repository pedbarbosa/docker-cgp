// "Empty": shows the graphs without data for the time range, which are
// hidden by default. Only on pages with more than one graph: a page's only
// graph always shows.

import { charts } from "./chart.js";
import { load, save } from "./storage.js";
import { updateSections } from "./visibility.js";

export function setupEmpty() {
  const box = document.getElementById("show-empty");
  if (!box || charts.length < 2) return;
  box.closest(".toggle").hidden = false;
  const apply = () => {
    document.body.classList.toggle("show-empty", box.checked);
    updateSections();
  };
  box.checked = load("cgp-show-empty") === "1";
  box.addEventListener("change", () => {
    save("cgp-show-empty", box.checked ? "1" : null);
    apply();
  });
  // each chart says whether it's empty once it has loaded
  document.addEventListener("cgp:chart", updateSections);
  apply();
}
