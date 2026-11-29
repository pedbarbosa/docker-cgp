"""Graphs for a GraphId: which kind, its files, title and options."""

from __future__ import annotations

import re
from dataclasses import replace

from ..collectd import GraphId, GraphSpec
from ..context import Context
from .base import Graph
from .default import DefaultGraph
from .io import IOGraph
from .stacked import StackedGraph
from .uptime import UptimeGraph

KINDS: dict[str, type[Graph]] = {
    "default": DefaultGraph,
    "stacked": StackedGraph,
    "io": IOGraph,
    "uptime": UptimeGraph,
}


def described_by(graph: GraphId) -> GraphId:
    """The GraphId whose plugin JSON describes the graph. The aggregation
    plugin's graphs are described by the aggregated plugin's JSON: its
    instance cpu-sum is the cpu plugin's "sum" instance."""
    if graph.plugin != "aggregation":
        return graph
    plugin, _, instance = graph.plugin_instance.partition("-")
    return replace(graph, plugin=plugin if re.fullmatch(r"\w+", plugin) else "", plugin_instance=instance)


def default_title(graph: GraphId) -> str:
    title = graph.plugin
    if graph.type != graph.plugin:
        title += f" {graph.type}"
    if graph.plugin_instance:
        title += f" ({graph.plugin_instance})"
    if graph.category:
        title += f" ({graph.category})"
    return title


def title(context: Context, graph: GraphId, spec: GraphSpec | None = None) -> str:
    """A graph's title, from its plugin JSON's template, e.g.
    "CPU-{{PI}} usage on {{HOST}}"."""
    described = described_by(graph)
    spec = spec or context.specs.spec(described.plugin, graph.type)
    if spec.title is None:
        return default_title(graph)
    return (spec.title.replace("{{PI}}", described.plugin_instance)
            .replace("{{TI}}", graph.type_instance)
            .replace("{{HOST}}", graph.host))


def build(context: Context, graph: GraphId, *, seconds: int | None = None, width: int | None = None,
          height: int | None = None) -> Graph | None:
    """The graph, or None for types marked as not drawn ("type": "none")."""
    settings = context.settings
    described = described_by(graph)
    spec = context.specs.spec(described.plugin, graph.type)
    if spec.kind == "none":
        return None
    # without a plugin instance, a line for each plugin instance's file
    merged = spec.merge_instances and not described.plugin_instance
    data_sources = spec.data_sources or context.typesdb.data_sources(graph.type) or ["value"]
    scale = spec.scale
    if spec.datasize and settings.network_datasize == "bits":
        scale = (scale or 1) * 8
    size = settings.network_datasize
    return KINDS.get(spec.kind, DefaultGraph)(
        settings=settings,
        id=graph,
        spec=spec,
        files=context.datadir.graph_files(graph, merged),
        data_sources=data_sources,
        title=title(context, graph, spec),
        vertical=spec.vertical.replace("{{ND}}", size.capitalize()) if spec.vertical else None,
        merged=merged,
        seconds=seconds or 86400,
        width=width or settings.width,
        height=height or settings.height,
        scale=scale,
        percentile=settings.percentile if graph.type == "if_octets" else None,
    )
