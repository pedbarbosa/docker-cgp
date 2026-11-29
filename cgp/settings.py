"""Settings, with the names of CGP's conf/config.php (dashes became underscores).

They come from three places, each overriding the one before:

1. The defaults below.
2. A TOML file, `/etc/cgp/config.toml` or the path in `CGP_CONFIG`.
3. Environment variables: `CGP_` and the upper-case setting name, e.g.
   `CGP_DATADIR=/srv/rrd` or `CGP_OVERVIEW=load,cpu,memory`. Lists are
   comma-separated; booleans are true/false. Tables (e.g. `cat`) can only
   be set in the TOML file.
"""

from __future__ import annotations

import dataclasses
import logging
import os
import tomllib
import types
import typing
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

log = logging.getLogger(__name__)

PACKAGE_DIR = Path(__file__).resolve().parent
DATA_DIR = PACKAGE_DIR / "data"
DEFAULT_CONFIG_FILE = Path("/etc/cgp/config.toml")

GraphType = Literal["interactive", "png", "svg"]

DEFAULT_TERMS = {
    "2hour": 3600 * 2,
    "8hour": 3600 * 8,
    "day": 86400,
    "week": 86400 * 7,
    "month": 86400 * 31,
    "quarter": 86400 * 31 * 3,
    "year": 86400 * 365,
}


@dataclass(frozen=True, kw_only=True)
class Settings:
    # collectd's datadir
    datadir: Path = Path("/var/lib/collectd/rrd")
    # types.db files; CGP's own copy is used when the first is missing
    typesdb: list[Path] = field(default_factory=lambda: [Path("/usr/share/collectd/types.db")])
    # extra or overriding plugin JSON files, merged over CGP's own
    plugin_dir: Path | None = Path("/etc/cgp/plugin")

    # rrdtool, and extra options for every graph
    rrdtool: str = "/usr/bin/rrdtool"
    rrdtool_opts: list[str] = field(default_factory=list)
    # limits for each rrdtool process: seconds before it's killed, memory
    # (address space) in MB, 0 for no limit, and how many run at once in
    # each gunicorn worker
    rrdtool_timeout: int = 30
    rrdtool_memory: int = 1024
    rrdtool_jobs: int = 4
    # requests and rrdtool runs that take longer are logged, in seconds
    slow_seconds: int = 5

    # host categories on the index page: a list of hosts, or a regular
    # expression (Python syntax) matched against host names
    cat: dict[str, list[str] | str] = field(default_factory=dict)
    # hosts in no category above are grouped by the plugins they have: the
    # first category with a plugin the host has (iwinfo is OpenWrt's
    # wireless plugin), otherwise cat_other
    cat_by_plugin: dict[str, list[str]] = field(default_factory=lambda: {"network devices": ["iwinfo"]})
    cat_other: str = "servers"
    # load averages, used memory, CPU used and last update on the index page
    showload: bool = True
    showmem: bool = True
    showcpu: bool = True
    showtime: bool = True

    # plugins shown on a host's overview page, in this order
    overview: list[str] = field(default_factory=lambda: ["load", "cpu", "memory", "swap"])
    # limit a plugin's graphs on the overview page, e.g.
    # {"interface": {"pi": "eth0", "t": "if_octets"}}
    overview_filter: dict[str, dict[str, str]] = field(default_factory=dict)
    # default time range of a plugin's graphs, in seconds
    time_range: dict[str, int] = field(default_factory=lambda: {"default": 86400, "uptime": 31536000})
    # the time ranges to choose from
    term: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_TERMS))

    # "interactive" (charts drawn in the browser), "png" or "svg" (rrdtool
    # images); /graph.png and /graph.svg work whichever is chosen
    graph_type: GraphType = "interactive"
    # network graphs in "bits" or "bytes"
    network_datasize: Literal["bits", "bytes"] = "bytes"
    # use the negative Y axis for the second line of I/O graphs
    negative_io: bool = False
    # add an Nth percentile line to network graphs; none when unset
    percentile: int | None = None
    # smooth graphs (rrdtool -E)
    graph_smooth: bool = False
    # draw min/max lines in a lighter colour in graphs of type default
    graph_minmax: bool = False
    # how long browsers may cache graphs, in seconds
    cache: int = 90
    # graph sizes, and the largest that may be asked for (twice the detail
    # size when unset)
    width: int = 500
    height: int = 200
    detail_width: int = 1000
    detail_height: int = 600
    max_width: int | None = None
    max_height: int | None = None

    # collectd's unixsock plugin or rrdcached socket, to flush data before
    # drawing: e.g. "unix:///var/run/collectd-unixsock"; unset to disable
    socket: str | None = None
    flush_type: Literal["collectd", "rrdcached"] = "collectd"
    # timezone for rrdtool images when the container has none
    default_timezone: str = "UTC"

    def __post_init__(self) -> None:
        # derived defaults; the dataclass is frozen once built
        fix = {"datadir": Path(str(self.datadir).rstrip("/") or "/")}
        if self.max_width is None:
            fix["max_width"] = self.detail_width * 2
        if self.max_height is None:
            fix["max_height"] = self.detail_height * 2
        if self.graph_type not in typing.get_args(GraphType):
            log.warning("Unknown graph_type %r, using interactive", self.graph_type)
            fix["graph_type"] = "interactive"
        for name, value in fix.items():
            object.__setattr__(self, name, value)

    @classmethod
    def load(cls, environ: Mapping[str, str] | None = None) -> Settings:
        environ = os.environ if environ is None else environ
        values: dict[str, Any] = {}
        path = Path(environ.get("CGP_CONFIG", DEFAULT_CONFIG_FILE))
        if path.is_file():
            with path.open("rb") as f:
                values.update(tomllib.load(f))
        hints = typing.get_type_hints(cls)
        names = {f.name for f in dataclasses.fields(cls)}
        for unknown in sorted(set(values) - names):
            log.warning("Unknown setting %r in %s", unknown, path)
            del values[unknown]
        for name in names:
            raw = environ.get(f"CGP_{name.upper()}")
            if raw is not None and not _is_dict(hints[name]):
                values[name] = raw
        # a [time_range] table adds to the default ranges rather than replacing them
        if isinstance(values.get("time_range"), Mapping):
            values["time_range"] = {**cls().time_range, **values["time_range"]}
        return cls(**{name: _coerce(hints[name], value) for name, value in values.items()})

    def time_range_for(self, plugin: str | None) -> int:
        return int(self.time_range.get(plugin or "", self.time_range.get("default", 86400)))


# --- turning TOML and environment values into the settings' types ---

_FALSE = {"", "0", "false", "no", "off", "none"}


def _is_dict(hint: Any) -> bool:
    return typing.get_origin(hint) is dict


def _coerce(hint: Any, value: Any) -> Any:
    origin, args = typing.get_origin(hint), typing.get_args(hint)
    if origin in (types.UnionType, typing.Union):
        if value is None or (isinstance(value, str) and value.strip().lower() in _FALSE) or value is False:
            return None
        hint = next(a for a in args if a is not type(None))
        origin, args = typing.get_origin(hint), typing.get_args(hint)
    if hint is bool:
        return value.strip().lower() not in _FALSE if isinstance(value, str) else bool(value)
    if hint is int:
        return int(value)
    if hint is Path:
        return Path(value)
    if origin is list:
        items = [v.strip() for v in value.split(",") if v.strip()] if isinstance(value, str) else list(value)
        return [_coerce(args[0], v) for v in items]
    if origin is dict and isinstance(value, Mapping):
        if args[1] in (int, str):
            return {str(k): _coerce(args[1], v) for k, v in value.items()}
        return {str(k): v for k, v in value.items()}
    return str(value) if isinstance(value, (int, float)) and hint is str else value
