"""Plugin JSON files: how to draw each collectd type.

CGP's own files are in cgp/data/plugin, with local overrides in its local/
folder and the `plugin_dir` setting's folder, each merged over the one before.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..settings import DATA_DIR, Settings

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class LegendEntry:
    label: str
    color: str | None = None


@dataclass(frozen=True)
class GraphSpec:
    """One type's entry in a plugin's JSON."""

    kind: str = "default"
    title: str | None = None
    vertical: str | None = None
    # the legend's lines, in order, by type instance or data source
    legend: dict[str, LegendEntry] = field(default_factory=dict)
    # draw only these data sources, rather than all the type's
    data_sources: list[str] | None = None
    rrdtool_opts: list[str] = field(default_factory=list)
    # bytes, drawn as bits when network_datasize is "bits"
    datasize: bool = False
    scale: float | None = None
    base: int | None = None
    legend_format: str = "%5.1lf%s"
    # a line per plugin instance, e.g. per disk
    merge_instances: bool = False

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> GraphSpec:
        legend = {}
        for key, entry in (data.get("legend") or {}).items():
            entry = entry if isinstance(entry, dict) else {}
            legend[key] = LegendEntry(str(entry.get("name", key)), entry.get("color"))
        sources = data.get("data_sources")
        opts = data.get("rrdtool_opts", [])
        return cls(
            kind=data.get("type", "default"),
            title=data.get("title"),
            vertical=data.get("vertical"),
            legend=legend,
            data_sources=[sources] if isinstance(sources, str) else sources,
            rrdtool_opts=opts.split() if isinstance(opts, str) else [str(o) for o in opts],
            datasize=bool(data.get("datasize")),
            scale=float(data["scale"]) if "scale" in data else None,
            base=int(data["base"]) if "base" in data else None,
            legend_format=data.get("legend_format", "%5.1lf%s"),
            merge_instances=bool(data.get("merge_instances")),
        )


def _deep_merge(base: dict, override: dict) -> dict:
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = value
    return base


class PluginSpecs:
    """Every plugin's JSON, reloaded when a file changes."""

    def __init__(self, settings: Settings):
        self.dirs = [DATA_DIR / "plugin", DATA_DIR / "plugin" / "local"]
        if settings.plugin_dir:
            self.dirs.append(Path(settings.plugin_dir))
        self._cache: dict[str, tuple[tuple, dict]] = {}

    def load(self, plugin: str | None) -> dict[str, Any]:
        if not plugin or not re.fullmatch(r"\w+", plugin):
            return {}
        files = [d / f"{plugin}.json" for d in self.dirs]
        stamp = tuple(f.stat().st_mtime if f.is_file() else None for f in files)
        if (cached := self._cache.get(plugin)) and cached[0] == stamp:
            return cached[1]
        merged: dict[str, Any] = {}
        for f in files:
            if not f.is_file():
                continue
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                log.error("Invalid JSON in %s: %s", f, e)
                continue
            if isinstance(data, dict):
                _deep_merge(merged, data)
            else:
                log.error("Invalid JSON in %s: not an object", f)
        self._cache[plugin] = (stamp, merged)
        return merged

    def spec(self, plugin: str | None, type_: str | None) -> GraphSpec:
        data = self.load(plugin).get(type_ or "")
        try:
            return GraphSpec.from_json(data if isinstance(data, dict) else {})
        except (TypeError, ValueError, AttributeError) as e:
            log.error("Invalid entry for %s in %s.json: %s", type_, plugin, e)
            return GraphSpec()
