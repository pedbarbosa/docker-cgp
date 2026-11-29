"""collectd's RRD tree: hosts, their files, and the graphs those make.

Files are named <host>/<plugin>[-<plugin instance>]/<type>[-<type instance>].rrd,
with a category after the plugin for varnish: varnish-<category>-<instance>.
"""

from __future__ import annotations

import glob
import os
import re
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

if TYPE_CHECKING:
    from .plugins import PluginSpecs

FILE_RE = re.compile(
    r"""
    (?P<plugin>\w+)
    (?:(?<=varnish)-(?P<category>\w+))?
    (?:-(?P<plugin_instance>.+))?
    /
    (?P<type>\w+)
    (?:-(?P<type_instance>.+))?
    \.rrd$
    """,
    re.VERBOSE | re.ASCII,
)

# Seconds a scan of a host's files is reused; one page asks for it many times
SCAN_TTL = 5


def natural_key(value: str) -> list[str | int]:
    """Sorts numbers inside names by value: cpu-2 before cpu-10."""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", value)]


@dataclass(frozen=True)
class GraphId:
    """Which graph: a host's plugin (instance) and type (instance)."""

    host: str
    plugin: str
    type: str = ""
    plugin_instance: str = ""
    category: str = ""
    type_instance: str = ""

    # the URL parameters, as CGP named them
    QUERY_KEYS: ClassVar[dict[str, str]] = {
        "h": "host", "p": "plugin", "pi": "plugin_instance", "c": "category", "t": "type", "ti": "type_instance",
    }

    @classmethod
    def from_query(cls, query: dict[str, str]) -> GraphId:
        return cls(**{field: query.get(key) or "" for key, field in cls.QUERY_KEYS.items()})

    def query(self) -> dict[str, str]:
        """The non-empty URL parameters."""
        return {key: value for key, field in self.QUERY_KEYS.items() if (value := getattr(self, field))}

    @property
    def sort_key(self) -> tuple:
        return tuple(natural_key(v) for v in (self.category, self.plugin_instance, self.type, self.type_instance))


@dataclass(frozen=True)
class RRDFile:
    """One RRD file, and its parts of collectd's naming."""

    path: Path
    graph: GraphId

    @classmethod
    def parse(cls, host: str, host_dir: Path, relative: str) -> RRDFile | None:
        m = FILE_RE.fullmatch(relative)
        if not m:
            return None
        return cls(host_dir / relative, GraphId(host=host, **{k: v or "" for k, v in m.groupdict().items()}))

    @property
    def identifier(self) -> str:
        """collectd's name for it: host/plugin-instance/type-instance."""
        return f"{self.path.parent.parent.name}/{self.path.parent.name}/{self.path.stem}"


# Plugins whose type instances each get a graph, instead of sharing one
_GRAPH_PER_TYPE_INSTANCE = {("libvirt", None), ("snmp", "if_octets"), ("vmem", "vmpage_io")}


class DataDir:
    """collectd's datadir: its hosts and their RRD files."""

    def __init__(self, path: Path):
        self.path = path
        self._scans: dict[str, tuple[float, list[RRDFile]]] = {}
        self._lock = threading.Lock()

    def hosts(self) -> list[str]:
        """Every host directory, sorted by name."""
        try:
            return sorted(e.name for e in os.scandir(self.path) if e.is_dir())
        except OSError:
            return []

    def host_dir(self, host: str) -> Path | None:
        """The host's directory, or None if it isn't one inside the datadir."""
        if not host or host in (".", "..") or "/" in host:
            return None
        path = self.path / host
        return path if path.is_dir() else None

    def files(self, host: str) -> list[RRDFile]:
        """The host's RRD files, in name order."""
        host_dir = self.host_dir(host)
        if not host_dir:
            return []
        now = time.monotonic()
        with self._lock:
            cached = self._scans.get(host)
        if cached and now - cached[0] < SCAN_TTL:
            return cached[1]
        files = []
        for root, dirs, names in os.walk(host_dir):
            dirs.sort()
            relative = os.path.relpath(root, host_dir)
            if relative == ".":
                continue
            files += filter(None, (RRDFile.parse(host, host_dir, f"{relative}/{name}")
                                   for name in sorted(names) if name.endswith(".rrd")))
        with self._lock:
            self._scans[host] = (now, files)
        return files

    def plugins(self, host: str) -> list[str]:
        return sorted({f.graph.plugin for f in self.files(host)}, key=natural_key)

    def graphs(self, host: str, plugin: str, specs: PluginSpecs) -> list[GraphId]:
        """The graphs of one of a host's plugins: files that share a graph
        are merged, and the graphs sorted by their instances."""
        graphs: dict[GraphId, None] = {}
        for f in self.files(host):
            g = f.graph
            if g.plugin != plugin:
                continue
            if specs.spec(g.plugin, g.type).merge_instances:
                # one graph per type (instance), with a line per plugin instance
                g = replace(g, plugin_instance="")
            elif not {(g.plugin, None), (g.plugin, g.type)} & _GRAPH_PER_TYPE_INSTANCE:
                # type instances share a graph
                g = replace(g, type_instance="")
            graphs[g] = None
        return sorted(graphs, key=lambda g: g.sort_key)

    def graph_files(self, graph: GraphId, merge_instances: bool) -> list[RRDFile]:
        """A graph's files: those of its type, of any type instance unless it
        names one, and of every plugin instance when they're merged. Read
        afresh rather than from the host's scan, so a new file shows at once."""
        host_dir = self.host_dir(graph.host)
        if not host_dir:
            return []

        def wanted(f: RRDFile | None) -> bool:
            if f is None:
                return False
            g = f.graph
            return (g.plugin == graph.plugin and g.category == graph.category and g.type == graph.type
                    and (bool(g.plugin_instance) if merge_instances else g.plugin_instance == graph.plugin_instance)
                    and (not graph.type_instance or g.type_instance == graph.type_instance))

        prefix = graph.plugin + (f"-{graph.category}" if graph.category else "")
        files = []
        for d in sorted(host_dir.iterdir()):
            if d.is_dir() and (d.name == prefix or d.name.startswith(f"{prefix}-")):
                candidates = (RRDFile.parse(graph.host, host_dir, f"{d.name}/{f.name}")
                              for f in sorted(d.glob(f"{glob.escape(graph.type)}*.rrd")))
                files += filter(wanted, candidates)
        return files
