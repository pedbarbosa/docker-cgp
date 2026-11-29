"""The few RPN operators CGP's CDEFs use, computed as rrdtool does.

Unknown values are NaN while computing: arithmetic and comparisons with NaN
give NaN, except ADDNAN, which treats one unknown value as zero.
"""

from __future__ import annotations

import math
import operator
import re
from collections.abc import Callable, Mapping, Sequence

Column = Sequence[float | None]


class Unsupported(Exception):
    """An expression this module can't compute; rrdtool has to."""


def _nan_if_unknown(op: Callable[[float, float], float]) -> Callable[[float, float], float]:
    def wrapped(a: float, b: float) -> float:
        return math.nan if math.isnan(a) or math.isnan(b) else float(op(a, b))
    return wrapped


def _addnan(a: float, b: float) -> float:
    if math.isnan(a):
        return b
    return a if math.isnan(b) else a + b


def _div(a: float, b: float) -> float:
    return a / b if b else math.nan


BINARY: dict[str, Callable[[float, float], float]] = {
    "+": operator.add,
    "-": operator.sub,
    "*": operator.mul,
    "/": _div,
    "ADDNAN": _addnan,
    "MIN": _nan_if_unknown(min),
    "MAX": _nan_if_unknown(max),
    "LT": _nan_if_unknown(operator.lt),
    "LE": _nan_if_unknown(operator.le),
    "GT": _nan_if_unknown(operator.gt),
    "GE": _nan_if_unknown(operator.ge),
    "EQ": _nan_if_unknown(operator.eq),
    "NE": _nan_if_unknown(operator.ne),
}
_NAME = re.compile(r"\w+")


def _number(token: str) -> float | None:
    try:
        return float(token)
    except ValueError:
        return None


def compile_rpn(expr: str) -> Callable[[Mapping[str, Column], int], list[float | None]]:
    """A function computing the expression for each of n rows of the columns.

    Raises Unsupported for operators it doesn't know, when compiling, or for
    names that aren't columns, when computing."""
    tokens = expr.split(",")
    for token in tokens:
        if token not in BINARY and token not in ("IF", "UN") and _number(token) is None \
                and not _NAME.fullmatch(token):
            raise Unsupported(f"RPN {token}")

    def compute(columns: Mapping[str, Column], n: int) -> list[float | None]:
        # resolve names once, then run the program for every row
        program: list[tuple[str, object]] = []
        for token in tokens:
            if token in BINARY or token in ("IF", "UN"):
                program.append((token, None))
            elif token in columns:
                program.append(("column", columns[token]))
            elif (number := _number(token)) is not None:
                program.append(("number", number))
            else:
                raise Unsupported(f"unknown name {token}")

        out: list[float | None] = []
        for i in range(n):
            stack: list[float] = []
            for op, arg in program:
                match op:
                    case "column":
                        value = arg[i] if i < len(arg) else None
                        stack.append(math.nan if value is None else value)
                    case "number":
                        stack.append(arg)
                    case "UN":
                        stack.append(float(math.isnan(stack.pop())))
                    case "IF":
                        otherwise, then, condition = stack.pop(), stack.pop(), stack.pop()
                        stack.append(otherwise if math.isnan(condition) or condition == 0 else then)
                    case _:
                        b, a = stack.pop(), stack.pop()
                        stack.append(BINARY[op](a, b))
            value = stack[-1] if stack else math.nan
            out.append(value if math.isfinite(value) else None)
        return out

    return compute
