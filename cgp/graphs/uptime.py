"""Uptime in days, with lines at its maximum and average."""

from __future__ import annotations

from typing import Any

from . import colors, stats
from .base import Graph, Series
from .stacked import stack


class UptimeGraph(Graph):
    kind = "uptime"

    def definitions(self) -> list[str]:
        out = []
        for line in self.lines:
            out += self.defs(line, ("AVERAGE", "MAX"))
            out += [f"CDEF:{line('avg_days')}={line('avg')},86400,/",
                    f"CDEF:{line('max_days')}={line('max')},86400,/",
                    f"VDEF:{line('avg_days_mean')}={line('avg_days')},AVERAGE",
                    f"VDEF:{line('max_days_peak')}={line('max_days')},MAXIMUM"]
        return [*out, *stack(self.lines, "avg_days", "+")]

    def elements(self) -> list[str]:
        out = [f"AREA:{line('area')}#{colors.faded(line.color)}" for line in self.lines]
        fmt = self.spec.legend_format
        for line in self.lines:
            out += [
                f"LINE1:{line('area')}#{line.color}:{self.legend(line)}",
                f"GPRINT:{line('avg_days')}:LAST:{fmt} days\\l",
                f"LINE1:{line('max_days_peak')}#ff0000:Maximum:dashes",
                f"GPRINT:{line('max_days_peak')}:{fmt} days\\l",
                f"LINE1:{line('avg_days_mean')}#0000ff:Average:dashes",
                f"GPRINT:{line('avg_days_mean')}:{fmt} days\\l",
            ]
        return out

    def series(self) -> list[Series]:
        out = []
        for line in self.lines:
            out += [
                Series(line.label, line.color, line("area"), fill=colors.faded(line.color), hover=line("avg_days"),
                       stats={"last": (stats.last, line("avg_days"))}),
                Series("Maximum", "ff0000", dash=True, constant=(stats.maximum, line("max_days")),
                       stats={"max": (stats.maximum, line("max_days"))}),
                Series("Average", "0000ff", dash=True, constant=(stats.average, line("avg_days")),
                       stats={"avg": (stats.average, line("avg_days"))}),
            ]
        return out

    def number_format(self) -> dict[str, Any]:
        # the legend prints values with the format followed by " days"
        fmt = super().number_format()
        return {**fmt, "suffix": fmt["suffix"] + " days"}
