"""One graph of every CPU core's usage, with their average.

collectd's cpu plugin writes a file per core and state (cpu-0/cpu-idle.rrd
and so on), in jiffies, or in percent with ValuesPercentage. A core's usage
is the share of its time that wasn't idle: (total - idle) / total, which
works for both. This graph isn't in any plugin JSON: it's listed first among
a host's cpu graphs, and is the only one on its overview, when the host has
more than one core.
"""

from __future__ import annotations

import re
from collections import defaultdict

from .. import rrd
from ..collectd import DataDir, GraphId, GraphSpec, RRDFile, natural_key
from . import colors, stats
from .base import Graph, Line, Series

TYPE = "cores"
SPEC = GraphSpec(kind=TYPE, title="CPU usage on {{HOST}}", vertical="Percent", rrdtool_opts=["-u", "100"],
                 legend_format="%5.1lf%%")
AVERAGE_COLOR = "000000"


def cpu_state_files(datadir: DataDir, host: str) -> list[RRDFile]:
    """The cpu plugin's files by state: percent-* when collectd writes them
    (ValuesPercentage), otherwise cpu-* (jiffies)."""
    by_type: dict[str, list[RRDFile]] = {"cpu": [], "percent": []}
    for f in datadir.files(host):
        g = f.graph
        if g.plugin == "cpu" and g.type in by_type and g.type_instance and not g.category:
            by_type[g.type].append(f)
    return by_type["percent"] or by_type["cpu"]


def core_files(datadir: DataDir, host: str) -> dict[str, list[RRDFile]]:
    """Each core's state files, by core number, when there's more than one
    core. A core without an idle file can't say how busy it is."""
    cores: dict[str, list[RRDFile]] = defaultdict(list)
    for f in cpu_state_files(datadir, host):
        if f.graph.plugin_instance:
            cores[f.graph.plugin_instance].append(f)
    usable = {core: files for core, files in sorted(cores.items(), key=lambda kv: natural_key(kv[0]))
              if any(f.graph.type_instance == "idle" for f in files)}
    return usable if len(usable) > 1 else {}


def graph_id(host: str) -> GraphId:
    return GraphId(host, "cpu", TYPE)


class CoresGraph(Graph):
    kind = TYPE

    def _lines(self) -> list[Line]:
        self.cores: dict[str, list[RRDFile]] = defaultdict(list)
        for f in self.files:
            self.cores[f.graph.plugin_instance].append(f)
        rainbow = colors.rainbow(len(self.cores))
        return [Line(index=i, key=f"cpu{core}", file=files[0], ds="value", label=f"CPU {core}", color=rainbow[i])
                for i, (core, files) in enumerate(self.cores.items())]

    def definitions(self) -> list[str]:
        out = []
        for line in self.lines:
            names = []
            for f in self.cores[line.file.graph.plugin_instance]:
                state = re.sub(r"\W", "_", f.graph.type_instance)
                name = f"avg_{state}_{line.index}"
                out.append(f"DEF:{name}={rrd.escape(f.path)}:value:AVERAGE")
                names.append(name)
            total = line("avg_total")
            out.append(f"CDEF:{total}={names[0]}" + "".join(f",{n},ADDNAN" for n in names[1:]))
            # unknown when idle is: busy would otherwise read as 100%
            out.append(f"CDEF:{line('avg')}={total},avg_idle_{line.index},-,{total},/,100,*")
        busy = [line("avg") for line in self.lines]
        out.append(f"CDEF:avg_all={busy[0]}" + "".join(f",{b},+" for b in busy[1:]) + f",{len(busy)},/")
        return out

    def _gprints(self, vname: str) -> list[str]:
        fmt = self.spec.legend_format
        return [f"GPRINT:{vname}:MIN:{fmt} Min,", f"GPRINT:{vname}:AVERAGE:{fmt} Avg,",
                f"GPRINT:{vname}:MAX:{fmt} Max,", f"GPRINT:{vname}:LAST:{fmt} Last\\l"]

    def elements(self) -> list[str]:
        width = max(len("Average"), *(len(line.label) for line in self.lines))
        out = []
        for line in self.lines:
            out += [f"LINE1:{line('avg')}#{line.color}:{rrd.escape(line.label.ljust(width))}",
                    *self._gprints(line("avg"))]
        return [*out, f"LINE2:avg_all#{AVERAGE_COLOR}:{'Average'.ljust(width)}", *self._gprints("avg_all")]

    @staticmethod
    def _stats(vname: str) -> dict:
        return {"min": (stats.minimum, vname), "avg": (stats.average, vname),
                "max": (stats.maximum, vname), "last": (stats.last, vname)}

    def series(self) -> list[Series]:
        out = [Series(line.label, line.color, line("avg"), width=1, stats=self._stats(line("avg")))
               for line in self.lines]
        return [*out, Series("Average", AVERAGE_COLOR, "avg_all", width=2.5, stats=self._stats("avg_all"))]
