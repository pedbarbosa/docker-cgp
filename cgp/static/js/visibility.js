// Which graph cards and sections show: the filter hides cards whose title
// doesn't match, and graphs without data are hidden unless "Empty" is on

const showsEmpty = () => document.body.classList.contains("show-empty");

const visible = (card) => !card.hidden && !card.classList.contains("filtered")
  && !(card.classList.contains("empty") && !showsEmpty());

// Hides sections without a visible graph, and says so when that's every graph
export function updateSections() {
  for (const section of document.querySelectorAll("section.plugin")) {
    section.classList.toggle("filtered", ![...section.querySelectorAll(".card")].some(visible));
  }
  const cards = [...document.querySelectorAll(".graphs .card")];
  const notice = document.getElementById("all-empty");
  if (notice) notice.hidden = !(cards.length && cards.every((c) => c.classList.contains("empty")) && !showsEmpty());
  // charts that come into view need loading
  dispatchEvent(new Event("scroll"));
}
