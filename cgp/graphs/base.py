"""A graph: its lines, the rrdtool arguments that draw it, and chart data.

Each kind of graph (default, stacked, io, uptime) says how to draw its lines
twice: as rrdtool definitions and drawing elements, for PNG and SVG images,
and as series for the interactive charts. Both use the same DEF and CDEF
definitions: charts export them with `rrdtool xport`.

Variable names follow one rule, which xport relies on to consolidate rows:
they start with the consolidation they hold (min_, max_, or anything else
for averages), and end with the line's number, e.g. avg_0, max_days_2.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any, ClassVar

from .. import rrd
from ..collectd import GraphId, GraphSpec, RRDFile, natural_key
from ..settings import Settings
from . import colors, stats
from .format import number, parse_format, y_limits

StatFn = Callable[[stats.Column, int], float | None]
# Files not written for this long are left out of a graph's end: they've
# stopped, e.g. a disk that's gone, rather than waiting in collectd's cache
STALE_SECONDS = 600
CF_NAMES = {"MIN": "min", "AVERAGE": "avg", "MAX": "max"}


@dataclass(frozen=True)
class Line:
    """One line of a graph: a data source of one RRD file."""

    index: int
    key: str  # the type instance or data source, e.g. "idle", "rx", "sda-read"
    file: RRDFile
    ds: str
    label: str
    color: str

    def __call__(self, name: str) -> str:
        """The line's variable for name, e.g. line("avg") is "avg_0"."""
        return f"{name}_{self.index}"


@dataclass
class Series:
    """One series of an interactive chart, with its legend statistics."""

    label: str
    color: str
    vname: str | None = None
    # a horizontal line at a statistic of a column, e.g. a percentile
    constant: tuple[StatFn, str] | None = None
    fill: str | None = None
    # the values shown on hover, when they aren't the plotted ones (stacked)
    hover: str | None = None
    dash: bool = False
    legend: bool = True
    width: float = 1.5
    stats: dict[str, tuple[StatFn, str]] = field(default_factory=dict)

    def vnames(self) -> list[str]:
        names = [self.vname, self.hover, self.constant and self.constant[1]]
        names += [vname for _, vname in self.stats.values()]
        return [n for n in names if n]

    def to_json(self, data: rrd.Xport) -> dict[str, Any]:
        def column(vname: str) -> list[float | None]:
            return data.columns.get(vname, [])

        out: dict[str, Any] = {"label": self.label, "color": f"#{self.color}", "dash": self.dash,
                               "legend": self.legend, "width": self.width}
        if self.constant:
            fn, vname = self.constant
            out["values"] = [fn(column(vname), data.step)] * len(data.timestamps)
        else:
            out["values"] = column(self.vname)
        if self.fill:
            out["fill"] = f"#{self.fill}"
        if self.hover:
            out["hover"] = column(self.hover)
        if self.stats:
            out["stats"] = {key: fn(column(vname), data.step) for key, (fn, vname) in self.stats.items()}
        return out


def summary_stats(line: Line, value: str = "avg") -> dict[str, tuple[StatFn, str]]:
    """The legend's usual Min, Avg, Max and Last."""
    return {"min": (stats.minimum, line("min")), "avg": (stats.average, line(value)),
            "max": (stats.maximum, line("max")), "last": (stats.last, line(value))}


@dataclass(kw_only=True)
class Graph:
    kind: ClassVar[str] = "default"

    settings: Settings
    id: GraphId
    spec: GraphSpec
    files: list[RRDFile]
    data_sources: list[str]
    title: str
    vertical: str | None = None
    # name lines after their plugin instance (merge_instances)
    merged: bool = False
    seconds: int = 86400
    width: int = 500
    height: int = 200
    scale: float | None = None
    percentile: int | None = None
    lines: list[Line] = field(init=False)

    def __post_init__(self) -> None:
        self.lines = self._lines()

    # --- lines ---

    def _instances(self) -> dict[str, RRDFile]:
        """The files by the name their lines take: the type instance, or the
        plugin instance for merged graphs, e.g. a disk."""
        instances = {}
        for f in self.files:
            name = f.graph.type_instance or "value"
            if self.merged:
                pi = f.graph.plugin_instance
                name = pi if name == "value" or self.id.type_instance else f"{pi}-{name}"
            instances[name] = f
        names = sorted(instances, key=natural_key)
        # the plugin JSON's legend order first
        ordered = [key for key in self.spec.legend if key in instances]
        return {name: instances[name] for name in [*ordered, *(n for n in names if n not in ordered)]}

    def _lines(self) -> list[Line]:
        instances = self._instances()
        several_ds = len(self.data_sources) > 1
        if len(instances) == 1:
            # one file: its lines are named after the data sources
            [(name, f)] = instances.items()
            keys = [(name if self.data_sources == ["value"] else ds, f, ds) for ds in self.data_sources]
        else:
            keys = [(f"{name}-{ds}" if several_ds else name, f, ds)
                    for name, f in instances.items() for ds in self.data_sources]
        rainbow = colors.rainbow(len(keys))
        lines = []
        for i, (key, f, ds) in enumerate(keys):
            entry = self.spec.legend.get(key)
            lines.append(Line(index=i, key=key, file=f, ds=ds, label=(entry and entry.label) or key,
                              color=colors.valid(entry.color) if entry and entry.color else rainbow[i]))
        return lines

    # --- rrdtool ---

    def options(self) -> list[str]:
        opts = [*self.settings.rrdtool_opts, *self.spec.rrdtool_opts]
        if self.settings.graph_smooth:
            opts.append("-E")
        if self.spec.base:
            opts += ["--base", str(self.spec.base)]
        if "-l" not in opts:
            opts += ["-l", "0"]
        opts += ["-w", str(self.width), "-h", str(self.height), "-t", self.title]
        if self.vertical:
            opts += ["-v", self.vertical]
        if self.data_end is not None:
            opts += ["-e", str(self.data_end)]
        # relative to the end
        return [*opts, "-s", f"e-{self.seconds}"]

    @cached_property
    def data_end(self) -> int | None:
        """Where a graph of several files should end: when the one written
        longest ago was last written, less a step. collectd's write cache
        writes each file on its own schedule, so for a minute or two some
        files are ahead of others, and a stacked graph would dip at its right
        edge where a line is still unknown. None for a single file."""
        if len(self.files) < 2:
            return None
        now = time.time()
        written = []
        for f in self.files:
            try:
                mtime = f.path.stat().st_mtime
            except OSError:
                continue
            if now - mtime <= STALE_SECONDS:
                written.append(mtime)
        if not written:
            return None
        step = max(filter(None, (rrd.file_step(self.settings, str(f.path)) for f in self.files)), default=0)
        return int(min(written)) - step

    def defs(self, line: Line, cfs: tuple[str, ...] = ("MIN", "AVERAGE", "MAX")) -> list[str]:
        """DEFs of the line's file, scaled with CDEFs when the graph is."""
        path = rrd.escape(line.file.path)
        out = []
        for cf in cfs:
            name = line(CF_NAMES[cf])
            if self.scale is None:
                out.append(f"DEF:{name}={path}:{line.ds}:{cf}")
            else:
                out += [f"DEF:{name}_raw={path}:{line.ds}:{cf}", f"CDEF:{name}={name}_raw,{number(self.scale)},*"]
        return out

    def legend(self, line: Line) -> str:
        """The line's legend, padded so the GPRINTs after it line up."""
        width = max(len(line.label) for line in self.lines)
        return rrd.escape(line.label.ljust(width))

    def gprints(self, line: Line, eol: bool = True) -> list[str]:
        fmt = self.spec.legend_format
        return [
            f"GPRINT:{line('min')}:MIN:{fmt} Min,",
            f"GPRINT:{line('avg')}:AVERAGE:{fmt} Avg,",
            f"GPRINT:{line('max')}:MAX:{fmt} Max,",
            f"GPRINT:{line('avg')}:LAST:{fmt} Last" + ("\\l" if eol else ""),
        ]

    def definitions(self) -> list[str]:
        """DEF, CDEF and VDEF definitions."""
        return [d for line in self.lines for d in self.defs(line)]

    def elements(self) -> list[str]:
        """What rrdtool draws: lines, areas and the legend."""
        raise NotImplementedError

    def rrd_args(self) -> list[str]:
        return [*self.options(), *self.definitions(), *self.elements()]

    def image_args(self, fmt: str) -> list[str]:
        return ["graph", "-", "-a", "SVG" if fmt == "svg" else "PNG", *self.rrd_args()]

    def flush(self) -> None:
        rrd.flush(self.settings, [f.identifier for f in self.files])

    # --- interactive charts ---

    def series(self) -> list[Series]:
        raise NotImplementedError

    def number_format(self) -> dict[str, Any]:
        return dict(parse_format(self.spec.legend_format, self.spec.base))

    def _clamp_end(self, start: str, end: str) -> str:
        """end, or data_end when that's earlier, unless a zoomed range would
        end up empty."""
        if self.data_end is None:
            return end
        if end == "now":
            return str(self.data_end)
        if end.isdigit() and int(end) > self.data_end and not (start.isdigit() and int(start) >= self.data_end):
            return str(self.data_end)
        return end

    def chart(self, start: str, end: str, maxrows: int) -> dict[str, Any]:
        """The chart's data from start to end (rrdtool times), about maxrows rows."""
        series = self.series()
        definitions = [d for d in self.definitions() if d.startswith(("DEF:", "CDEF:"))]
        vnames = list(dict.fromkeys(v for s in series for v in s.vnames()))
        end = self._clamp_end(start, end)
        data = rrd.xport(self.settings, start, end, maxrows, definitions, vnames)
        return {
            "kind": self.kind,
            "title": self.title,
            "vertical": self.vertical or "",
            "format": self.number_format(),
            "ylim": y_limits(self.options()),
            "start": data.start,
            "end": data.end,
            "step": data.step,
            "timestamps": data.timestamps,
            "series": [s.to_json(data) for s in series],
        }
