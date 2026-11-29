"""Sources stacked on each other, e.g. CPU states adding up to 100%."""

from __future__ import annotations

from . import colors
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

    def definitions(self) -> list[str]:
        return [*super().definitions(), *stack(self.lines, "avg")]

    def elements(self) -> list[str]:
        out = [f"AREA:{line('area')}#{colors.faded(line.color)}" for line in self.lines]
        for line in self.lines:
            out.append(f"LINE1:{line('area')}#{line.color}:{self.legend(line)}")
            out += self.gprints(line)
        return out

    def series(self) -> list[Series]:
        return [Series(line.label, line.color, line("area"), fill=colors.faded(line.color), hover=line("avg"),
                       stats=summary_stats(line))
                for line in self.lines]
