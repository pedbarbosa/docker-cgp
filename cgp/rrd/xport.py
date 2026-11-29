"""`rrdtool xport`: graph data as columns of numbers, for interactive charts.

When the RRD files of a graph have different steps (e.g. ping targets added
with another interval), rrdtool combines them at the greatest common divisor
of their steps: a year of 10s and 30s files comes back as 1.5 million rows
whatever -m says. Then each step's files are exported on their own,
resampled onto the coarsest one's rows, and the CDEFs are computed here.
"""

from __future__ import annotations

import bisect
import logging
import math
import os
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass, field
from typing import NamedTuple

from ..settings import Settings
from .rpn import Unsupported, compile_rpn
from .tool import describe, info, run

log = logging.getLogger(__name__)

# Rows beyond this multiple of what was asked for are consolidated in Python,
# so an unexpected rrdtool result can't fill the worker's memory or the page
MAX_ROWS_FACTOR = 4


@dataclass
class Xport:
    start: int
    end: int
    step: int
    timestamps: list[int] = field(default_factory=list)
    columns: dict[str, list[float | None]] = field(default_factory=dict)


def xport(settings: Settings, start: str, end: str, maxrows: int, defs: list[str], vnames: list[str],
          split_steps: bool = True) -> Xport:
    """Export vnames computed from defs (DEF and CDEF definitions), as columns
    of floats, None where unknown. split_steps=False skips checking the files'
    steps, for short ranges where even the finest rows are few."""
    groups = _defs_by_step(settings, defs) if split_steps else {}
    if len(groups) > 1:
        try:
            return _xport_mixed(settings, start, end, maxrows, defs, vnames, groups)
        except Unsupported as e:
            log.warning("Can't combine RRD files with different steps here (%s), asking rrdtool", e)
    return _xport(settings, start, end, maxrows, defs, vnames)


def _xport(settings: Settings, start: str, end: str, maxrows: int, defs: list[str], vnames: list[str]) -> Xport:
    # XPORT legends are the vnames, so columns can be found by name
    args = ["xport", "-s", start, "-e", end, "-m", str(maxrows), *defs, *(f"XPORT:{v}:{v}" for v in vnames)]
    root = ET.fromstring(run(settings, args))
    meta = root.find("meta")
    first, step = int(meta.findtext("start")), int(meta.findtext("step"))
    legend = [entry.text or "" for entry in meta.find("legend").iter("entry")]
    result = Xport(start=first, end=int(meta.findtext("end")), step=step, columns={name: [] for name in legend})
    for i, row in enumerate(root.find("data").iter("row")):
        t = row.findtext("t")
        result.timestamps.append(int(t) if t is not None else first + i * step)
        for name, v in zip(legend, row.iter("v"), strict=False):
            result.columns[name].append(_value(v.text))

    # -m is only a hint to rrdtool
    rows = len(result.timestamps)
    if rows > MAX_ROWS_FACTOR * maxrows:
        log.warning("rrdtool xport gave %d rows (step %ds) where %d were asked for, consolidating them: %s",
                    rows, step, maxrows, describe(args))
        factor = -(-rows // maxrows)
        grid = result.timestamps[factor - 1::factor]
        if grid[-1] != result.timestamps[-1]:
            grid.append(result.timestamps[-1])
        result = resample(result, grid, step * factor, {name: _cf_from_vname(name) for name in legend})
    return result


def _value(text: str | None) -> float | None:
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


# --- RRD files with different steps ---

class Def(NamedTuple):
    vname: str
    file: str
    ds: str
    cf: str
    definition: str

    @classmethod
    def parse(cls, definition: str) -> Def:
        """DEF:vname=file:ds:CF[:options], unescaping the file name."""
        vname, _, rest = definition.removeprefix("DEF:").partition("=")
        parts, current, chars = [], [], iter(rest)
        for c in chars:
            if c == "\\":
                current.append(next(chars, ""))
            elif c == ":":
                parts.append("".join(current))
                current = []
            else:
                current.append(c)
        parts.append("".join(current))
        if len(parts) < 3:
            raise Unsupported(f"unexpected {definition}")
        return cls(vname, *parts[:3], definition)


_steps: dict[tuple[str, int], int | None] = {}


def file_step(settings: Settings, path: str) -> int | None:
    """An RRD file's step, which never changes once it's created."""
    try:
        key = (path, os.stat(path).st_ino)
    except OSError:
        return None
    if key not in _steps:
        details = info(settings, path)
        _steps[key] = details.step if details else None
    return _steps[key]


def _defs_by_step(settings: Settings, defs: list[str]) -> dict[int | None, list[Def]]:
    groups: dict[int | None, list[Def]] = defaultdict(list)
    for d in defs:
        if d.startswith("DEF:"):
            try:
                parsed = Def.parse(d)
            except Unsupported:
                return {}
            groups[file_step(settings, parsed.file)].append(parsed)
    return dict(groups)


def _cf_from_vname(name: str) -> str:
    # CGP's vnames start with the consolidation they show: min…, max…, avg…
    return "MIN" if name.startswith("min") else "MAX" if name.startswith("max") else "AVERAGE"


def resample(x: Xport, grid: list[int], step: int, cfs: dict[str, str]) -> Xport:
    """Consolidate x's rows into rows ending at the grid's times, each covering step seconds."""
    combine = {"MIN": min, "MAX": max}
    sums: dict[str, list[float | None]] = {name: [None] * len(grid) for name in x.columns}
    counts: dict[str, list[int]] = {name: [0] * len(grid) for name in x.columns}
    for i, t in enumerate(x.timestamps):
        k = bisect.bisect_left(grid, t)
        if k >= len(grid) or grid[k] - step >= t:
            continue
        for name, column in x.columns.items():
            if (v := column[i]) is None:
                continue
            current = sums[name][k]
            fn = combine.get(cfs.get(name, "AVERAGE"))
            sums[name][k] = v if current is None else fn(current, v) if fn else current + v
            counts[name][k] += 1
    columns = {
        name: values if cfs.get(name) in combine
        else [None if v is None else v / n for v, n in zip(values, counts[name], strict=True)]
        for name, values in sums.items()
    }
    return Xport(start=grid[0] - step if grid else x.start, end=grid[-1] if grid else x.end, step=step,
                 timestamps=list(grid), columns=columns)


def _xport_mixed(settings: Settings, start: str, end: str, maxrows: int, defs: list[str], vnames: list[str],
                 groups: dict[int | None, list[Def]]) -> Xport:
    cdefs = []
    for d in defs:
        if d.startswith("CDEF:"):
            name, _, expr = d.removeprefix("CDEF:").partition("=")
            cdefs.append((name, compile_rpn(expr)))
        elif not d.startswith("DEF:"):
            raise Unsupported(d.split(":", 1)[0])
    by_vname = {d.vname: d for group in groups.values() for d in group}
    parts = [_xport(settings, start, end, maxrows, [d.definition for d in group], [d.vname for d in group])
             for group in groups.values()]
    # the coarsest export's rows, with the finer ones consolidated into them
    ref = max(parts, key=lambda p: (p.step, -len(p.timestamps)))
    cfs = {vname: d.cf for vname, d in by_vname.items()}
    columns: dict[str, list[float | None]] = {}
    for part in parts:
        columns |= part.columns if part is ref else resample(part, ref.timestamps, ref.step, cfs).columns
    for name, compute in cdefs:
        columns[name] = compute(columns, len(ref.timestamps))
    if missing := [v for v in vnames if v not in columns]:
        raise Unsupported(f"no {', '.join(missing)}")
    log.debug("Combined %d RRD steps (%s) at %ds", len(groups), ", ".join(map(str, groups)), ref.step)
    return Xport(start=ref.start, end=ref.end, step=ref.step, timestamps=ref.timestamps,
                 columns={v: columns[v] for v in vnames})
