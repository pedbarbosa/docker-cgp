// Interactive charts: data from /api/graph drawn with uPlot, with a legend table

import { alpha, cssVar, isBlank, isDark, lineColor, mix } from "./colors.js";
import { formatAxis, formatValue } from "./format.js";

// longer than the server's rrdtool timeout plus waiting for a free slot
const LOAD_TIMEOUT = 90;
const STAT_COLUMNS = [["min", "Min"], ["avg", "Avg"], ["max", "Max"], ["last", "Last"], ["total", "Total"],
  ["pct", "Value"]];

export const charts = [];

const now = () => Math.floor(Date.now() / 1000);

export class Chart {
  constructor(el) {
    this.el = el;
    this.plot = el.querySelector(".plot");
    this.src = el.dataset.src;
    this.big = el.hasAttribute("data-big");
    this.start = el.dataset.start ? +el.dataset.start : null;
    this.end = el.dataset.end ? +el.dataset.end : null;
    this.data = null;
    this.uplot = null;
    this.hidden = new Set();
    this.loading = false;
    el.classList.toggle("zoomed", this.zoomed);
    charts.push(this);
  }

  get zoomed() {
    return this.start !== null;
  }

  // the time range shown: the zoomed one, or the data's
  get range() {
    if (this.zoomed) return [this.start, this.end];
    return this.data ? [this.data.start, this.data.end] : null;
  }

  async load({ reload = false } = {}) {
    if (this.loading) return;
    this.loading = true;
    const url = new URL(this.src, location.href);
    url.searchParams.set("w", Math.round(Math.max(this.plot.clientWidth, 100)));
    if (this.zoomed) {
      url.searchParams.set("start", this.start);
      url.searchParams.set("end", this.end);
    }
    this.el.classList.add("busy");
    try {
      // give up rather than spin forever when the server is stuck
      const response = await fetch(url, {
        cache: reload ? "no-cache" : "default",
        signal: AbortSignal.timeout(LOAD_TIMEOUT * 1000),
      });
      const body = await response.json();
      if (body.none) {
        const card = this.el.closest(".card");
        if (card) card.hidden = true;
        return;
      }
      if (!response.ok) throw new Error(body.error || "Couldn't load the graph");
      this.data = body;
      this.render();
      this.markEmpty();
    } catch (e) {
      this.showError(e.name === "TimeoutError" ? "The graph took too long to load" : e.message);
    } finally {
      this.loading = false;
      this.el.classList.remove("busy");
    }
  }

  // no data at all for the time range: hidden unless it's the page's only graph
  get empty() {
    return this.data !== null && this.data.series.every((s) => s.values.every((v) => v === null));
  }

  markEmpty() {
    this.el.closest(".card")?.classList.toggle("empty", this.empty && charts.length > 1);
    document.dispatchEvent(new CustomEvent("cgp:chart", { detail: this }));
  }

  clear() {
    this.uplot?.destroy();
    this.uplot = null;
    this.plot.replaceChildren();
  }

  showError(message) {
    this.clear();
    const p = document.createElement("p");
    p.className = "chart-error";
    p.textContent = message;
    this.plot.append(p);
  }

  render() {
    const d = this.data;
    this.clear();
    if (this.big) {
      const caption = this.el.closest(".card")?.querySelector("figcaption .title");
      if (caption) caption.textContent = d.title;
    }
    this.uplot = new uPlot(this.options(), [d.timestamps, ...d.series.map((s) => s.values)], this.plot);
    this.uplot.over.addEventListener("dblclick", () => this.reset());
    this.renderLegend();
  }

  options() {
    const d = this.data;
    const surface = cssVar("--surface");
    const background = surface.startsWith("#") ? surface : "#ffffff";
    const axis = { stroke: cssVar("--muted"), grid: { stroke: cssVar("--grid"), width: 1 },
      ticks: { stroke: cssVar("--grid"), width: 1 } };
    // stacked areas are drawn solid, others see-through
    const opaque = d.kind === "stacked" || d.kind === "uptime";

    const series = d.series.map((s, i) => {
      const opts = { label: s.label, stroke: lineColor(s.color), width: s.width, points: { show: false },
        show: !this.hidden.has(i) };
      if (s.dash) opts.dash = [6, 4];
      // light grey marks unused capacity (CPU idle, apache's open slots):
      // leave it unfilled, so the band above the busy states stays empty
      if (s.fill && !(opaque && isBlank(s.color))) {
        opts.fill = opaque ? mix(s.color, background, isDark() ? 0.45 : 0.3) : alpha(s.color, 0.22);
      }
      return opts;
    });

    return {
      width: this.plot.clientWidth,
      height: parseInt(this.plot.style.height, 10) || 200,
      series: [{}, ...series],
      legend: { show: false },
      scales: { x: { time: true }, y: yScale(d.ylim) },
      axes: [
        axis,
        { ...axis, label: d.vertical || undefined, labelSize: 20, labelFont: "12px system-ui, sans-serif", size: 60,
          values: (u, splits) => splits.map((v) => formatAxis(v, d.format)) },
      ],
      cursor: {
        sync: { key: "cgp" },
        drag: { x: true, y: false, setScale: false },
        bind: { dblclick: () => null },
      },
      hooks: {
        setCursor: [(u) => this.showCursor(u.cursor.idx)],
        setSelect: [(u) => {
          if (u.select.width > 5) {
            this.zoomTo(Math.floor(u.posToVal(u.select.left, "x")),
              Math.ceil(u.posToVal(u.select.left + u.select.width, "x")));
          }
          u.setSelect({ left: 0, top: 0, width: 0, height: 0 }, false);
        }],
      },
    };
  }

  renderLegend() {
    const d = this.data;
    this.el.querySelector("table.legend")?.remove();
    const rows = d.series.map((s, i) => [s, i]).filter(([s]) => s.legend);
    if (!rows.length) return;
    const columns = STAT_COLUMNS.filter(([key]) => rows.some(([s]) => s.stats && key in s.stats));

    const table = document.createElement("table");
    table.className = "legend";
    const head = table.createTHead().insertRow();
    this.cursorHead = document.createElement("th");
    this.cursorHead.className = "cursor";
    head.append(document.createElement("th"), this.cursorHead,
      ...columns.map(([, title]) => Object.assign(document.createElement("th"), { textContent: title })));

    const body = table.createTBody();
    this.cursorCells = [];
    for (const [s, i] of rows) {
      const tr = body.insertRow();
      tr.tabIndex = 0;
      tr.title = "Show or hide this line";
      tr.classList.toggle("off", this.hidden.has(i));
      const name = tr.insertCell();
      name.className = "name";
      const swatch = document.createElement("span");
      swatch.className = s.dash ? "swatch dashed" : "swatch";
      swatch.style.setProperty("--c", lineColor(s.color));
      name.append(swatch, s.label);
      const cursor = tr.insertCell();
      cursor.className = "cursor";
      this.cursorCells.push([cursor, s]);
      for (const [key] of columns) {
        tr.insertCell().textContent = s.stats && key in s.stats ? formatValue(s.stats[key], d.format) : "";
      }
      const toggle = () => {
        const hide = !this.hidden.has(i);
        if (hide) this.hidden.add(i);
        else this.hidden.delete(i);
        tr.classList.toggle("off", hide);
        this.uplot.setSeries(i + 1, { show: !hide });
      };
      tr.addEventListener("click", toggle);
      tr.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          toggle();
        }
      });
    }
    this.el.append(table);
    this.showCursor(null);
  }

  // the values under the cursor, in the legend's second column
  showCursor(idx) {
    if (!this.cursorCells) return;
    const has = idx !== null && idx !== undefined;
    this.el.classList.toggle("hovering", has);
    this.cursorHead.textContent = has ? new Date(this.data.timestamps[idx] * 1000).toLocaleString([], {
      month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
    }) : "";
    for (const [cell, s] of this.cursorCells) {
      cell.textContent = has ? formatValue((s.hover || s.values)[idx], this.data.format) : "";
    }
  }

  zoomTo(start, end) {
    this.start = Math.round(start);
    this.end = Math.round(end);
    this.el.classList.add("zoomed");
    this.syncUrl();
    this.load();
  }

  reset() {
    if (!this.zoomed) return;
    this.start = this.end = null;
    this.el.classList.remove("zoomed");
    this.syncUrl();
    this.load();
  }

  // The detail page keeps a zoomed range in its address, to share or reload
  syncUrl() {
    if (!this.big) return;
    const url = new URL(location.href);
    if (this.zoomed) {
      url.searchParams.set("start", this.start);
      url.searchParams.set("end", this.end);
    } else {
      url.searchParams.delete("start");
      url.searchParams.delete("end");
    }
    history.replaceState(null, "", url);
  }

  resize() {
    this.uplot?.setSize({ width: this.plot.clientWidth, height: this.uplot.height });
  }
}

function yScale(lim) {
  return {
    distr: lim.log ? 3 : 1,
    range(u, min, max) {
      if (lim.log) return [min || 1, max || 10];
      if (lim.rigid && lim.min !== null && lim.max !== null) return [lim.min, lim.max];
      if (min === null || max === null) [min, max] = [lim.min || 0, lim.max || 1];
      if (lim.min !== null) min = Math.min(min, lim.min);
      if (lim.max !== null) max = Math.max(max, lim.max);
      if (max === min) max = min + 1;
      const pad = (max - min) * 0.05;
      return [min < 0 ? min - pad : min, max + pad];
    },
  };
}

// The detail page's buttons: earlier, later, zoom out, reset
function setupMoveButtons() {
  for (const button of document.querySelectorAll("[data-move], [data-zoom], [data-reset]")) {
    button.addEventListener("click", () => {
      const chart = charts[0];
      const range = chart?.range;
      if (!range) return;
      const [start, end] = range, span = end - start;
      if (button.hasAttribute("data-reset")) {
        chart.reset();
      } else if (button.dataset.move) {
        const newEnd = Math.min(end + span * +button.dataset.move, now());
        chart.zoomTo(newEnd - span, newEnd);
      } else {
        const mid = (start + end) / 2, half = (span * +button.dataset.zoom) / 2;
        chart.zoomTo(mid - half, Math.min(mid + half, now()));
      }
    });
  }
}

export function redrawCharts() {
  for (const chart of charts) if (chart.data) chart.render();
}

export function setupCharts() {
  if (typeof uPlot === "undefined") return;
  // charts load as they come into view
  const observer = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (entry.isIntersecting) {
        observer.unobserve(entry.target);
        entry.target.chart.load();
      }
    }
  }, { rootMargin: "300px 0px" });
  for (const el of document.querySelectorAll(".chart[data-src]")) {
    el.chart = new Chart(el);
    observer.observe(el);
  }

  let timer;
  addEventListener("resize", () => {
    clearTimeout(timer);
    timer = setTimeout(() => charts.forEach((c) => c.resize()), 150);
  });
  setupMoveButtons();
}
