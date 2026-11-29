"""Graphs for a GraphId: which kind, its files, title and options."""

from __future__ import annotations

import re
from dataclasses import replace

from ..collectd import GraphId, GraphSpec
from ..context import Context
from . import cores
from .base import Graph
from .cores import CoresGraph
from .default import DefaultGraph
from .io import IOGraph
from .stacked import StackedGraph
from .uptime import UptimeGraph

KINDS: dict[str, type[Graph]] = {
    "default": DefaultGraph,
    "stacked": StackedGraph,
    "io": IOGraph,
    "uptime": UptimeGraph,
    cores.TYPE: CoresGraph,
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


def spec_for(context: Context, graph: GraphId) -> GraphSpec:
    """How to draw the graph: its plugin JSON entry, or CGP's own for graphs
    no plugin JSON describes (all CPU cores)."""
    if graph.plugin == "cpu" and graph.type == cores.TYPE:
        return cores.SPEC
    return context.specs.spec(described_by(graph).plugin, graph.type)


def listed(context: Context, host: str, plugin: str, overview: bool = False) -> list[GraphId]:
    """A plugin's graphs on a host's pages: all CPU cores' graph first, and
    on the overview, alone."""
    graphs = context.datadir.graphs(host, plugin, context.specs)
    if plugin == "cpu" and cores.core_files(context.datadir, host):
        graphs = [cores.graph_id(host)] if overview else [cores.graph_id(host), *graphs]
    return [g for g in graphs if spec_for(context, g).kind != "none"]


def title(context: Context, graph: GraphId, spec: GraphSpec | None = None) -> str:
    """A graph's title, from its plugin JSON's template, e.g.
    "CPU-{{PI}} usage on {{HOST}}"."""
    described = described_by(graph)
    spec = spec or spec_for(context, graph)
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
    spec = spec_for(context, graph)
    if spec.kind == "none":
        return None
    # without a plugin instance, a line for each plugin instance's file
    merged = spec.merge_instances and not described.plugin_instance
    data_sources = spec.data_sources or context.typesdb.data_sources(graph.type) or ["value"]
    size = settings.network_datasize
    vertical = spec.vertical.replace("{{ND}}", size.capitalize()) if spec.vertical else None
    # CPU states per core, in jiffies: as percentages of their total
    normalise = graph.plugin == "cpu" and graph.type == "cpu" and spec.kind == "stacked"
    if normalise:
        spec, vertical = replace(spec, legend_format="%5.1lf%%"), "Percent"
    scale = spec.scale
    if spec.datasize and settings.network_datasize == "bits":
        scale = (scale or 1) * 8
    return KINDS.get(spec.kind, DefaultGraph)(
        settings=settings,
        id=graph,
        spec=spec,
        files=([f for files in cores.core_files(context.datadir, graph.host).values() for f in files]
               if spec.kind == cores.TYPE else context.datadir.graph_files(graph, merged)),
        data_sources=data_sources,
        title=title(context, graph, spec),
        vertical=vertical,
        merged=merged,
        seconds=seconds or 86400,
        width=width or settings.width,
        height=height or settings.height,
        scale=scale,
        percentile=settings.percentile if graph.type == "if_octets" else None,
        normalise=normalise,
    )
