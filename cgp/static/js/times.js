// "Updated 5 minutes ago" on the index page, kept current while it's open

const UNITS = [["day", 86400], ["hour", 3600], ["minute", 60], ["second", 1]];

export function setupTimes() {
  const times = document.querySelectorAll("time.ago[data-epoch]");
  if (!times.length) return;
  const format = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });
  const update = () => {
    const now = Date.now() / 1000;
    for (const t of times) {
      const diff = Math.round(+t.dataset.epoch - now), age = -diff;
      const [unit, seconds] = UNITS.find(([, s]) => Math.abs(diff) >= s) ?? UNITS.at(-1);
      t.textContent = format.format(Math.round(diff / seconds), unit);
      t.title = new Date(+t.dataset.epoch * 1000).toLocaleString();
      // the colour too
      if (t.dataset.warn && t.dataset.crit) {
        t.classList.toggle("crit", age > +t.dataset.crit);
        t.classList.toggle("warn", age > +t.dataset.warn && age <= +t.dataset.crit);
      }
    }
  };
  update();
  setInterval(update, 15000);
}
