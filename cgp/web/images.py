"""Graphs: rrdtool images, the rrdtool command, and chart data as JSON."""

from __future__ import annotations

import base64
import logging
import re
import shlex
import time

from flask import Blueprint, Response, jsonify, request, send_file

from .. import rrd
from ..collectd import GraphId
from ..graphs import Graph, build
from ..settings import DATA_DIR
from . import context
from .params import query, valid_params

log = logging.getLogger(__name__)

images = Blueprint("images", __name__)

# 1x1 transparent PNG, for types marked as not drawn ("type": "none")
BLANK_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


class BadRequest(Exception):
    pass


def _graph(params: dict[str, str]) -> tuple[GraphId, Graph | None]:
    """The graph the parameters ask for; BadRequest when they can't."""
    settings = context().settings
    if "h" not in params:
        raise BadRequest("missing host")
    size = {}
    for key, limit in (("x", settings.max_width), ("y", settings.max_height)):
        if key in params:
            value = float(params[key])
            if not value.is_integer() or not 10 <= value <= limit:
                log.warning('Invalid image dimension, %s="%s"', key, params[key])
                raise BadRequest("invalid dimension")
            size[key] = int(value)
    graph = GraphId.from_query(params)
    seconds = int(float(params["s"])) if "s" in params else None
    return graph, build(context(), graph, seconds=seconds, width=size.get("x"), height=size.get("y"))


def _error_image() -> tuple[Response, int]:
    return send_file(DATA_DIR / "error.png", mimetype="image/png", max_age=0), 400


def _cached(resp: Response) -> Response:
    if (seconds := context().settings.cache) > 0:
        resp.cache_control.max_age = seconds
        resp.expires = int(time.time() + seconds)
    return resp


def _image(fmt: str):
    try:
        graph_id, graph = _graph(valid_params(request.args))
    except BadRequest:
        return _error_image()
    if graph is None:
        return Response(BLANK_PNG, mimetype="image/png")
    where = f"{graph_id.host}/{graph_id.plugin}"
    if not graph.files:
        log.error("No RRD files found for %s", where)
        return _error_image()
    graph.flush()
    try:
        data = rrd.run(context().settings, graph.image_args(fmt))
    except rrd.RRDError as e:
        log.error("%s for %s", e, where)
        return _error_image()
    if not data or (fmt == "png" and not data.startswith(b"\x89PNG")):
        log.error("rrdtool exited 0 without an image for %s", where)
        return _error_image()
    resp = Response(data, mimetype="image/svg+xml" if fmt == "svg" else "image/png")
    filename = re.sub(r"[^\w .()-]", "_", graph.title, flags=re.ASCII).strip() or "graph"
    resp.headers["Content-Disposition"] = f'inline; filename="{filename}.{fmt}"'
    return _cached(resp)


@images.route("/graph.png")
def graph_png():
    return _image("png")


@images.route("/graph.svg")
def graph_svg():
    return _image("svg")


@images.route("/graph.txt")
def graph_txt():
    """The rrdtool command for a graph, one argument per line, for debugging."""
    try:
        _, graph = _graph(valid_params(request.args))
    except BadRequest as e:
        return Response(f"{e}\n", mimetype="text/plain", status=400)
    if graph is None:
        return Response("not drawn: the type is marked as none\n", mimetype="text/plain")
    args = [context().settings.rrdtool, *graph.image_args("png")]
    return Response(" \\\n".join(shlex.quote(a) for a in args) + "\n", mimetype="text/plain")


@images.route("/api/graph")
def graph_json():
    params = valid_params(request.args)
    try:
        graph_id, graph = _graph(params)
    except BadRequest as e:
        return jsonify(error=str(e)), 400
    if graph is None:
        return jsonify(none=True)
    where = f"{graph_id.host}/{graph_id.plugin}"
    if not graph.files:
        log.error("No RRD files found for %s", where)
        return jsonify(error="No RRD files found", title=graph.title), 404
    width = min(max(int(float(params.get("w", context().settings.width))), 10), 4000)
    if "start" in params and "end" in params and float(params["start"]) < float(params["end"]):
        start, end = str(int(float(params["start"]))), str(int(float(params["end"])))
    else:
        start, end = f"e-{graph.seconds}", "now"
    graph.flush()
    try:
        chart = graph.chart(start, end, width)
    except rrd.RRDError as e:
        log.error("%s for %s", e, where)
        return jsonify(error="rrdtool failed", title=graph.title), 500
    chart["png"] = "/graph.png?" + query({k: v for k, v in params.items() if k not in ("w", "start", "end")})
    return _cached(jsonify(chart))
