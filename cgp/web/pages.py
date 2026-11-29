"""The pages: hosts, a host's graphs, and one graph in detail."""

from __future__ import annotations

from flask import Blueprint, abort, render_template, request

from ..collectd import GraphId
from ..graphs import described_by, title
from . import context
from .hosts import UPDATED_CRIT, UPDATED_WARN, HostCards, categorize
from .params import NAME, WORD, GraphLink, query, valid_params

pages = Blueprint("pages", __name__)


@pages.route("/")
def index():
    ctx = context()
    hosts = ctx.datadir.hosts()
    cards = HostCards(ctx)
    sections = [(name, [cards.card(h) for h in members])
                for name, members in categorize(ctx.settings, hosts, ctx.datadir.plugins)]
    return render_template("index.html", sections=sections, no_hosts=not hosts,
                           updated_warn=UPDATED_WARN, updated_crit=UPDATED_CRIT)


def _graph_links(host: str, plugin: str, overview: bool, seconds: int | None) -> list[GraphLink]:
    ctx = context()
    only = ctx.settings.overview_filter.get(plugin) if overview else None
    links = []
    for graph in ctx.datadir.graphs(host, plugin, ctx.specs):
        query_ = graph.query()
        if only and any(query_.get(k, "") != v for k, v in only.items()):
            continue
        # types marked as not drawn
        if ctx.specs.spec(described_by(graph).plugin, graph.type).kind == "none":
            continue
        links.append(GraphLink(graph, seconds or ctx.settings.time_range_for(plugin), title(ctx, graph)))
    return links


def _host_page(host: str, plugin: str | None = None, type_: str | None = None):
    ctx = context()
    settings = ctx.settings
    if not NAME.fullmatch(host) or any(v and not WORD.fullmatch(v) for v in (plugin, type_)):
        abort(404, "Unknown host")
    host_plugins = ctx.datadir.plugins(host)
    if not host_plugins:
        abort(404, "Unknown host")
    params = valid_params(request.args)
    seconds = int(float(params["s"])) if "s" in params else None
    selected = seconds or settings.time_range_for(plugin)
    overview_plugins = [p for p in settings.overview if p in host_plugins]
    page = {
        "host": host,
        "plugin": plugin,
        # the overview's plugins first, in its order, then the others
        "nav": overview_plugins + [p for p in host_plugins if p not in overview_plugins],
        "seconds": seconds,
        "selected": selected,
        "terms": list(settings.term.items()),
    }
    if type_:
        graph = GraphId(host, plugin, type_, params.get("pi", ""), params.get("c", ""), params.get("ti", ""))
        link = GraphLink(graph, selected, title(ctx, graph))
        return render_template("detail.html", **page, link=link, range_base=query(graph.query()),
                               start=params.get("start"), end=params.get("end"))
    sections = [(p, _graph_links(host, p, not plugin, seconds)) for p in ([plugin] if plugin else overview_plugins)]
    return render_template("host.html", **page, sections=sections, overview=not plugin)


@pages.route("/host/<host>")
def host_overview(host: str):
    return _host_page(host)


@pages.route("/host/<host>/<plugin>")
def host_plugin(host: str, plugin: str):
    return _host_page(host, plugin)


@pages.route("/host/<host>/<plugin>/<type_>")
def detail(host: str, plugin: str, type_: str):
    return _host_page(host, plugin, type_)
