// The filter box on host pages: shows graphs whose title has every word typed

export function setupFilter() {
  const input = document.getElementById("filter");
  if (!input) return;
  input.addEventListener("input", () => {
    const terms = input.value.toLowerCase().split(/\s+/).filter(Boolean);
    for (const card of document.querySelectorAll(".graphs .card")) {
      const title = card.dataset.title || "";
      card.classList.toggle("filtered", !terms.every((t) => title.includes(t)));
    }
    for (const section of document.querySelectorAll("section.plugin")) {
      section.classList.toggle("filtered", !section.querySelector(".card:not(.filtered)"));
    }
    // charts that come into view need loading
    dispatchEvent(new Event("scroll"));
  });
}
