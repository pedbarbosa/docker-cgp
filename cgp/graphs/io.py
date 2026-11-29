"""Input and output, e.g. received and sent: the second line drawn below the
axis with negative_io, and an Nth percentile line with `percentile`.

Lines come in pairs; the second of each pair is the "output" one.
"""

from __future__ import annotations

from . import colors, stats
from .base import Graph, Line, Series, summary_stats


class IOGraph(Graph):
    kind = "io"

    def _output(self, line: Line) -> bool:
        return len(self.lines) >= 2 and line.index % 2 == 1

    def _plotted(self, line: Line) -> str:
        """The variable drawn: negated for output lines with negative_io."""
        return line("avg_neg") if self._output(line) and self.settings.negative_io else line("avg")

    def _overlap(self) -> bool:
        # where both areas cover the same ground, without negative_io
        return len(self.lines) >= 2 and not self.settings.negative_io

    def definitions(self) -> list[str]:
        out = []
        for line in self.lines:
            out += self.defs(line)
            if self._negated(line):
                out.append(f"CDEF:{line('avg_neg')}={line('avg')},-1,*")
            out.append(f"VDEF:{line('tot')}={line('avg')},TOTAL")
            if self.percentile:
                out.append(f"VDEF:{line('pct')}={line('avg')},{self.percentile},PERCENT")
                if self._negated(line):
                    # below the axis, the Nth percentile is the (100 - N)th of the negated values
                    out.append(f"VDEF:{line('pct_neg')}={line('avg_neg')},{100 - self.percentile},PERCENT")
        if self._overlap():
            a, b = self.lines[0]("avg"), self.lines[1]("avg")
            out.append(f"CDEF:overlap={a},{b},LT,{a},{b},IF")
        return out

    def _negated(self, line: Line) -> bool:
        return self._plotted(line) != line("avg")

    def elements(self) -> list[str]:
        out = [f"AREA:{self._plotted(line)}#{colors.faded(line.color)}" for line in self.lines]
        if self._overlap():
            first, second = (colors.faded(line.color) for line in self.lines[:2])
            out.append(f"AREA:overlap#{colors.faded(first, second)}")
        fmt = self.spec.legend_format
        for line in self.lines:
            out.append(f"LINE1:{self._plotted(line)}#{line.color}:{self.legend(line)}")
            out += [*self.gprints(line, eol=False), f"GPRINT:{line('tot')}:{fmt} Total\\l"]
        if self.percentile:
            out.append("COMMENT: \\l")
            for line in self.lines:
                drawn = line("pct_neg") if self._negated(line) else line("pct")
                out += [f"LINE:{drawn}#{self._percentile_color(line)}:"
                        f"{self.percentile}th Percentile {self.legend(line)}",
                        f"GPRINT:{line('pct')}:{fmt}\\l"]
        return out

    def _percentile_color(self, line: Line) -> str:
        return colors.faded(line.color, "000000", 0.6)

    def series(self) -> list[Series]:
        out = [Series(line.label, line.color, self._plotted(line), fill=colors.faded(line.color),
                      hover=line("avg"),
                      stats={**summary_stats(line), "total": (stats.total, line("avg"))})
               for line in self.lines]
        if self.percentile:
            for line in self.lines:
                out.append(Series(
                    f"{self.percentile}th percentile {line.label}", self._percentile_color(line), dash=True,
                    constant=(stats.percentile(100 - self.percentile if self._negated(line) else self.percentile),
                              self._plotted(line)),
                    stats={"pct": (stats.percentile(self.percentile), line("avg"))}))
        return out
