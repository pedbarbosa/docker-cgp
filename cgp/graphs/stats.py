"""Legend statistics over exported columns, as rrdtool's VDEFs compute them."""

from __future__ import annotations

import math
from collections.abc import Sequence

Column = Sequence[float | None]


def _known(column: Column) -> list[float]:
    return [v for v in column if v is not None]


def minimum(column: Column, step: int) -> float | None:
    return min(_known(column), default=None)


def maximum(column: Column, step: int) -> float | None:
    return max(_known(column), default=None)


def average(column: Column, step: int) -> float | None:
    known = _known(column)
    return sum(known) / len(known) if known else None


def last(column: Column, step: int) -> float | None:
    known = _known(column)
    return known[-1] if known else None


def total(column: Column, step: int) -> float | None:
    """The sum over time, e.g. bytes from bytes per second."""
    known = _known(column)
    return sum(known) * step if known else None


def percentile(p: float):
    def compute(column: Column, step: int) -> float | None:
        # unknown values sort below everything, as in rrdtool's PERCENT
        ordered = sorted(column, key=lambda v: -math.inf if v is None else v)
        return ordered[int((len(ordered) - 1) * p / 100)] if ordered else None
    return compute
