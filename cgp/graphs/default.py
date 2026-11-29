"""Lines of each source's average, with optional min/max lines (graph_minmax)."""

from __future__ import annotations

from . import colors
from .base import Graph, Series, summary_stats


class DefaultGraph(Graph):
    kind = "default"

    def elements(self) -> list[str]:
        out = []
        if self.settings.graph_minmax:
            for line in self.lines:
                faded = colors.faded(line.color)
                out += [f"LINE1:{line('max')}#{faded}", f"LINE1:{line('min')}#{faded}"]
        for line in self.lines:
            out.append(f"LINE1:{line('avg')}#{line.color}:{self.legend(line)}")
            out += self.gprints(line)
        return out

    def series(self) -> list[Series]:
        out = []
        if self.settings.graph_minmax:
            for line in self.lines:
                faded = colors.faded(line.color)
                out += [Series("max", faded, line("max"), legend=False, width=1),
                        Series("min", faded, line("min"), legend=False, width=1)]
        out += [Series(line.label, line.color, line("avg"), stats=summary_stats(line)) for line in self.lines]
        return out
