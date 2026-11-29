"""Sources stacked on each other, e.g. CPU states adding up to 100%.

With `normalise`, each line is drawn as its share of all lines' total. The
kernel samples busy CPU time at each tick but measures idle time exactly, so
its CPU states add up to a little under 100 jiffies a second, more so under
bursty load; scaled to their total, the stack always reaches 100%.
"""

from __future__ import annotations

from . import colors, stats
from .base import Graph, Line, Series, summary_stats


def stack(lines: list[Line], value: str, op: str = "ADDNAN") -> list[str]:
    """CDEFs of area_N: line N's value plus every line after it."""
    out = []
    for line, above in zip(lines, [*lines[1:], None], strict=True):
        out.append(f"CDEF:{line('area')}={line(value)}" + (f",{above('area')},{op}" if above else ""))
    # each area needs the one above it defined first
    return out[::-1]


class StackedGraph(Graph):
    kind = "stacked"

    @property
    def _value(self) -> str:
        """The variable each line stacks: its average, or its share of the total."""
        return "pct" if self.normalise else "avg"

    def definitions(self) -> list[str]:
        out = super().definitions()
        if self.normalise:
            averages = [line("avg") for line in self.lines]
            out.append("CDEF:avg_total=" + averages[0] + "".join(f",{a},ADDNAN" for a in averages[1:]))
            out += [f"CDEF:{line('pct')}={line('avg')},100,*,avg_total,/" for line in self.lines]
        return [*out, *stack(self.lines, self._value)]

    def gprints(self, line: Line, eol: bool = True) -> list[str]:
        if not self.normalise:
            return super().gprints(line, eol)
        fmt, value = self.spec.legend_format, line("pct")
        return [f"GPRINT:{value}:MIN:{fmt} Min,", f"GPRINT:{value}:AVERAGE:{fmt} Avg,",
                f"GPRINT:{value}:MAX:{fmt} Max,", f"GPRINT:{value}:LAST:{fmt} Last" + ("\\l" if eol else "")]

    def elements(self) -> list[str]:
        out = [f"AREA:{line('area')}#{colors.faded(line.color)}" for line in self.lines]
        for line in self.lines:
            out.append(f"LINE1:{line('area')}#{line.color}:{self.legend(line)}")
            out += self.gprints(line)
        return out

    def _stats(self, line: Line) -> dict:
        if not self.normalise:
            return summary_stats(line)
        # of the shares: the files' MIN and MAX are in jiffies
        value = line("pct")
        return {"min": (stats.minimum, value), "avg": (stats.average, value),
                "max": (stats.maximum, value), "last": (stats.last, value)}

    def series(self) -> list[Series]:
        return [Series(line.label, line.color, line("area"), fill=colors.faded(line.color), hover=line(self._value),
                       stats=self._stats(line))
                for line in self.lines]
