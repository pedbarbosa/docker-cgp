// Numbers as the plugin's rrdtool legend format prints them, e.g. "%5.1lf%sB"

const SI = ["y", "z", "a", "f", "p", "n", "µ", "m", "", "k", "M", "G", "T", "P", "E", "Z", "Y"];

function siScale(v, base) {
  if (!v) return { value: v, prefix: "" };
  const e = Math.max(-8, Math.min(8, Math.floor(Math.log(Math.abs(v)) / Math.log(base) + 1e-9)));
  return { value: v / base ** e, prefix: SI[e + 8] };
}

export function formatValue(v, f) {
  if (v === null || v === undefined || !Number.isFinite(v)) return "–";
  if (!f.si) return f.prefix + v.toFixed(f.decimals) + f.suffix;
  const { value, prefix } = siScale(v, f.base);
  const unit = prefix + f.suffix;
  return f.prefix + value.toFixed(f.decimals) + (unit && !/^\s/.test(unit) ? " " : "") + unit;
}

export function formatAxis(v, f) {
  if (v === null || v === undefined) return "";
  if (!f.si) return String(+v.toPrecision(4));
  const { value, prefix } = siScale(v, f.base);
  return +value.toPrecision(3) + (prefix ? ` ${prefix}` : "");
}
