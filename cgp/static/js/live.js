// Live mode: reload graphs every minute (the whole page where there are none)

import { charts } from "./chart.js";
import { load, save } from "./storage.js";

const LIVE_SECONDS = 60;

function tick() {
  if (document.hidden) return;
  if (!charts.length) {
    location.reload();
    return;
  }
  for (const chart of charts) if (chart.data && !chart.zoomed) chart.load({ reload: true });
  for (const img of document.querySelectorAll(".card img")) {
    const url = new URL(img.src);
    url.searchParams.set("_", Date.now());
    img.src = url;
  }
}

export function setupLive() {
  const box = document.getElementById("live");
  if (!box) return;
  let timer = null;
  const apply = () => {
    clearInterval(timer);
    timer = box.checked ? setInterval(tick, LIVE_SECONDS * 1000) : null;
    document.body.classList.toggle("live", box.checked);
  };
  box.checked = load("cgp-live") === "1";
  box.addEventListener("change", () => {
    save("cgp-live", box.checked ? "1" : null);
    apply();
  });
  apply();
}
