"""Reading rrdtool's number formats and axis options, for interactive charts."""

from __future__ import annotations

import re
from typing import TypedDict

_FORMAT = re.compile(r"%-?\d*(?:\.(\d+))?l?[fFeEgG]")


class NumberFormat(TypedDict):
    decimals: int
    si: bool
    base: int
    prefix: str
    suffix: str


class YLimits(TypedDict):
    min: float | None
    max: float | None
    rigid: bool
    log: bool


def number(value: float) -> str:
    """A number as rrdtool reads it, never in exponent notation (1.2E-5)."""
    return f"{value:.15f}".rstrip("0").rstrip(".")


def parse_format(fmt: str, base: int | None = None) -> NumberFormat:
    """How to print values from an rrdtool format, e.g. '%5.1lf%sB'."""
    m = _FORMAT.search(fmt)
    prefix, rest = (fmt[:m.start()], fmt[m.end():]) if m else ("", "")
    return {
        "decimals": int(m[1]) if m and m[1] is not None else 2,
        "si": "%s" in rest or "%S" in rest,
        "base": 1024 if base == 1024 else 1000,
        "prefix": prefix.replace("%%", "%"),
        "suffix": rest.replace("%s", "").replace("%S", "").replace("%%", "%"),
    }


def _float(value: str | None) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def y_limits(opts: list[str]) -> YLimits:
    """The Y axis limits that rrdtool options set."""
    limits: YLimits = {"min": None, "max": None, "rigid": False, "log": False}
    args = iter(opts)
    for opt in args:
        name, _, value = opt.partition("=")
        key = {"-l": "min", "--lower-limit": "min", "-u": "max", "--upper-limit": "max"}.get(name)
        if key:
            # "-l 0", or "--lower-limit=0"
            number_ = _float(value) if value else _float(next(args, None))
            if number_ is not None:
                limits[key] = number_
        elif opt in ("-r", "--rigid"):
            limits["rigid"] = True
        elif opt in ("-o", "--logarithmic"):
            limits["log"] = True
    return limits
