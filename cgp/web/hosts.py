"""The index page: hosts in categories, each with a card of figures."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from .. import rrd
from ..collectd import GraphId
from ..context import Context
from ..graphs import build
from ..settings import Settings

log = logging.getLogger(__name__)

# "Updated" turns yellow, then red, after this many seconds. collectd often
# holds data back a minute or two before writing it.
UPDATED_WARN = 300
UPDATED_CRIT = 900


def usage_level(percent: float) -> str:
    return "crit" if percent > 90 else "warn" if percent > 70 else ""


@dataclass(frozen=True)
class Figure:
    value: float
    level: str = ""


@dataclass(frozen=True)
class Updated:
    epoch: int
    age: int

    @property
    def level(self) -> str:
        return "crit" if self.age > UPDATED_CRIT else "warn" if self.age > UPDATED_WARN else ""

    @property
    def iso(self) -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(self.epoch))


@dataclass
class HostCard:
    host: str
    load: list[Figure | None] = field(default_factory=list)
    cores: int = 0
    memory: Figure | None = None
    cpu: Figure | None = None
    updated: Updated | None = None


def categorize(settings: Settings, hosts: list[str],
               plugins_of: Callable[[str], list[str]]) -> list[tuple[str, list[str]]]:
    """The index page's sections: the `cat` categories, then the other hosts
    grouped by their plugins (`cat_by_plugin`, or `cat_other` for the rest)."""
    sections, shown = [], set()
    for name, members in settings.cat.items():
        if isinstance(members, str):
            # a regular expression, also accepted between slashes as in PHP
            m = re.fullmatch(r"/(.*)/([a-z]*)", members, re.S)
            pattern = re.compile(m[1], re.I if "i" in m[2] else 0) if m else re.compile(members)
            members = [h for h in hosts if pattern.search(h)]
        members = [str(h) for h in members]
        sections.append((name, members))
        shown.update(members)

    wanted = {name: {plugins} if isinstance(plugins, str) else set(plugins)
              for name, plugins in settings.cat_by_plugin.items()}
    by_plugin: dict[str, list[str]] = {name: [] for name in wanted}
    other = []
    for host in hosts:
        if host in shown:
            continue
        have = set(plugins_of(host)) if wanted else set()
        name = next((name for name, plugins in wanted.items() if have & plugins), None)
        (by_plugin[name] if name else other).append(host)
    if other:
        sections.append((settings.cat_other or "uncategorized", other))
    return sections + [(name, members) for name, members in by_plugin.items() if members]


def cpu_used(x: rrd.Xport, idle: list[str], window: int = 60) -> float | None:
    """Percent of CPU time that wasn't idle, over the last `window` seconds of
    rows with every file's value (the newest ones are often still unknown)."""
    names = [n for n, column in x.columns.items() if any(v is not None for v in column)]
    idle = [n for n in idle if n in names]
    if not idle:
        return None
    complete = [i for i in range(len(x.timestamps)) if all(x.columns[n][i] is not None for n in names)]
    if not complete:
        return None
    newest = x.timestamps[complete[-1]]
    rows = [i for i in complete if x.timestamps[i] > newest - window]
    total = sum(x.columns[n][i] for n in names for i in rows)
    if total <= 0:
        return None
    idle_total = sum(x.columns[n][i] for n in idle for i in rows)
    return min(max(100 * (1 - idle_total / total), 0.0), 100.0)


class HostCards:
    """Figures for each host's card."""

    def __init__(self, context: Context):
        self.context = context
        self.settings = context.settings

    def card(self, host: str) -> HostCard:
        card = HostCard(host)
        s = self.settings
        if s.showload or s.showtime:
            self._load(card)
        if s.showmem:
            card.memory = self._memory(host)
        if s.showcpu:
            card.cpu = self._cpu(host)
        return card

    def _load(self, card: HostCard) -> None:
        graph = build(self.context, GraphId(card.host, "load", "load"))
        if graph:
            graph.flush()
        details = rrd.info(self.settings, self.settings.datadir / card.host / "load" / "load.rrd")
        if not details:
            return
        if self.settings.showtime and details.last_update:
            card.updated = Updated(details.last_update, int(time.time()) - details.last_update)
        if self.settings.showload and "shortterm" in details.last_ds:
            card.cores = len(self.context.datadir.graphs(card.host, "cpu", self.context.specs))
            card.load = [self._load_figure(details.last_ds.get(ds), card.cores)
                         for ds in ("shortterm", "midterm", "longterm")]

    @staticmethod
    def _load_figure(value: float | None, cores: int) -> Figure | None:
        if value is None:
            return None
        level = ("crit" if value > cores * 2 else "warn" if value > cores else "") if cores else ""
        return Figure(value, level)

    def _memory(self, host: str) -> Figure | None:
        values = {}
        for name in ("used", "free", "buffered", "cached"):
            details = rrd.info(self.settings, self.settings.datadir / host / "memory" / f"memory-{name}.rrd")
            values[name] = details.last_ds.get("value") if details else None
        if None in values.values() or (total := sum(values.values())) <= 0:
            return None
        percent = values["used"] * 100 / total
        return Figure(int(percent), usage_level(percent))

    def _cpu(self, host: str) -> Figure | None:
        """CPU used over the last minute, from the cpu plugin's files by state:
        cpu-* (jiffies) or, with ValuesPercentage, percent-*."""
        by_type: dict[str, list] = {"cpu": [], "percent": []}
        for f in self.context.datadir.files(host):
            g = f.graph
            if g.plugin == "cpu" and g.type in by_type and g.type_instance and not g.category:
                by_type[g.type].append(f)
        files = by_type["percent"] or by_type["cpu"]
        if not files:
            return None
        rrd.flush(self.settings, [f.identifier for f in files])
        defs = [f"DEF:c{i}={rrd.escape(f.path)}:value:AVERAGE" for i, f in enumerate(files)]
        idle = [f"c{i}" for i, f in enumerate(files) if f.graph.type_instance == "idle"]
        try:
            # a short range: few rows even at the finest step, so no need
            # to read every file's step first
            x = rrd.xport(self.settings, "e-900", "now", 900, defs, [f"c{i}" for i in range(len(files))],
                          split_steps=False)
        except rrd.RRDError as e:
            log.warning("No CPU figure for %s: %s", host, e)
            return None
        used = cpu_used(x, idle)
        return None if used is None else Figure(int(used), usage_level(used))
