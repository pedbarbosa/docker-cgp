"""Request parameters, kept to the characters and numbers CGP accepts."""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import quote, urlencode

from ..collectd import GraphId

log = logging.getLogger(__name__)

NAME = re.compile(r"[\w\-.: ]+")
WORD = re.compile(r"\w+")
NUMBER = re.compile(r"\s*[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?\s*")

# each parameter: what it is, and what it must match
RULES: dict[str, tuple[str, re.Pattern]] = {
    "h": ("host", NAME),
    "pi": ("plugin instance", NAME),
    "ti": ("type instance", NAME),
    "p": ("plugin", WORD),
    "c": ("category", WORD),
    "t": ("type", WORD),
    "s": ("seconds", NUMBER),
    "x": ("width", NUMBER),
    "y": ("height", NUMBER),
    "start": ("start", NUMBER),
    "end": ("end", NUMBER),
    "w": ("chart width", NUMBER),
}


def valid_params(args: Mapping[str, str]) -> dict[str, str]:
    """The valid, non-empty parameters; invalid ones are logged and dropped."""
    out = {}
    for key, (what, pattern) in RULES.items():
        value = args.get(key)
        if not value:
            continue
        if pattern.fullmatch(value):
            out[key] = value
        else:
            log.warning('Invalid %s in request["%s"]: "%s"', what, key, value)
    return out


def query(params: Mapping[str, object]) -> str:
    """A query string of the parameters that have a value."""
    return urlencode({k: v for k, v in params.items() if v not in (None, "")})


@dataclass(frozen=True)
class GraphLink:
    """A graph on a page: its title, and its URLs for a time range."""

    id: GraphId
    seconds: int
    title: str

    @property
    def query(self) -> str:
        return query({**self.id.query(), "s": self.seconds})

    @property
    def detail(self) -> str:
        g = self.id
        extra = query({k: v for k, v in g.query().items() if k not in ("h", "p", "t")} | {"s": self.seconds})
        return f"/host/{quote(g.host)}/{g.plugin}/{g.type or g.plugin}?{extra}"
