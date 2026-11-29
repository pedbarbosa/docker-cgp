"""The web app: pages, graph images and chart data."""

from __future__ import annotations

import logging
import os
import re
import time

from flask import Flask, Response, current_app, g, jsonify, render_template, request, send_file
from werkzeug.exceptions import HTTPException

from ..context import Context
from ..settings import PACKAGE_DIR, Settings

log = logging.getLogger(__name__)


def context() -> Context:
    """The running app's settings and collectd data."""
    return current_app.extensions["cgp"]


def rss_mb() -> int | None:
    """This process's resident memory in MB (Linux only)."""
    try:
        with open("/proc/self/statm") as f:
            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") // (1024 * 1024)
    except (OSError, ValueError, IndexError):
        return None


def _revision() -> str:
    """The docker-cgp commit for the page footer: CGP_REVISION, or the
    cgp/REVISION file ./rebuild writes before building the image."""
    if revision := os.environ.get("CGP_REVISION", "").strip():
        return revision
    try:
        return (PACKAGE_DIR / "REVISION").read_text().strip() or "dev"
    except OSError:
        return "dev"


def create_app(settings: Settings | None = None) -> Flask:
    from .images import images
    from .pages import pages

    app = Flask(__name__, static_folder=str(PACKAGE_DIR / "static"), template_folder=str(PACKAGE_DIR / "templates"))
    app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 3600
    app.extensions["cgp"] = ctx = Context.create(settings)
    app.register_blueprint(pages)
    app.register_blueprint(images)

    revision = _revision()

    @app.context_processor
    def template_globals():
        return {
            "settings": ctx.settings,
            "revision": revision,
            "short_revision": revision[:7] if re.fullmatch(r"[0-9a-f]{40}", revision) else revision,
        }

    @app.route("/LICENSE")
    def license_():
        return send_file(PACKAGE_DIR.parent / "LICENSE", mimetype="text/plain")

    @app.errorhandler(HTTPException)
    def http_error(e: HTTPException):
        if request.path.startswith("/api/"):
            return jsonify(error=e.description), e.code
        return render_template("error.html", code=e.code, message=e.description), e.code

    @app.before_request
    def start_timer():
        g.started = time.monotonic()

    @app.after_request
    def log_slow(resp: Response) -> Response:
        took = time.monotonic() - g.get("started", time.monotonic())
        if took >= ctx.settings.slow_seconds:
            log.warning("Slow request, %.2fs, status %s, %s MB resident in worker %d: %s",
                        took, resp.status_code, rss_mb(), os.getpid(), request.full_path.rstrip("?"))
        return resp

    @app.after_request
    def security_headers(resp: Response) -> Response:
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'self'")
        return resp

    return app
