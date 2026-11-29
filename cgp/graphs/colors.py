"""Line colours: the plugin JSON's, or a rainbow for lines without one."""

from __future__ import annotations

import colorsys
import re

_HEX = re.compile(r"[0-9a-f]{6}")


def valid(color: str | None) -> str:
    """A colour as rrdtool takes it, rrggbb; black when it isn't one."""
    return color if isinstance(color, str) and _HEX.fullmatch(color) else "000000"


def rainbow(n: int) -> list[str]:
    """n colours from red round to orange, skipping the last 30 degrees of hue."""
    hues = [(360 - i * 330 / (n - 1)) % 360 if n > 1 else 0 for i in range(n)]
    return ["".join(f"{round(c * 255):02x}" for c in colorsys.hsv_to_rgb(h / 360, 1, 1)) for h in hues]


def faded(color: str, background: str = "ffffff", amount: float = 0.25) -> str:
    """color mixed with background: a quarter of it by default."""
    fg, bg = bytes.fromhex(valid(color)), bytes.fromhex(valid(background))
    return bytes(round(amount * f + (1 - amount) * b) for f, b in zip(fg, bg, strict=True)).hex()
