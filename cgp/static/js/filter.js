// The filter box on host pages: shows graphs whose title has every word typed

import { updateSections } from "./visibility.js";

export function setupFilter() {
  const input = document.getElementById("filter");
  if (!input) return;
  input.addEventListener("input", () => {
    const terms = input.value.toLowerCase().split(/\s+/).filter(Boolean);
    for (const card of document.querySelectorAll(".graphs .card")) {
      const title = card.dataset.title || "";
      card.classList.toggle("filtered", !terms.every((t) => title.includes(t)));
    }
    updateSections();
  });
}
