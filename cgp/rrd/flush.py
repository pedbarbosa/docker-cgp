"""Asking collectd (unixsock plugin) or rrdcached to write a graph's data first."""

from __future__ import annotations

import logging
import socket
from typing import BinaryIO

from ..settings import Settings

log = logging.getLogger(__name__)


def _command(sock: BinaryIO, command: str) -> bool:
    try:
        sock.write(command.encode())
        sock.flush()
        response = sock.readline()
    except OSError as e:
        log.error("Failed to talk to the flush socket for %s: %s", command.strip(), e)
        return False
    if not response:
        log.error("No response from the flush socket for %s", command.strip())
        return False
    # "<n> lines follow", then the n lines
    try:
        lines = int(response.split()[0])
    except (ValueError, IndexError):
        lines = 0
    for _ in range(max(lines, 0)):
        sock.readline()
    return True


def flush(settings: Settings, identifiers: list[str]) -> bool:
    """Flush the identifiers' data, e.g. "host/load/load"; False when there's
    no socket configured or it can't be reached."""
    if not settings.socket or not identifiers:
        return False
    path = settings.socket.removeprefix("unix://")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(5)
            s.connect(path)
            with s.makefile("rwb") as f:
                if settings.flush_type == "rrdcached":
                    for ident in identifiers:
                        _command(f, "FLUSH {}.rrd\n".format(ident.replace(" ", "\\ ")))
                else:
                    _command(f, "FLUSH" + "".join(f' identifier="{i}"' for i in identifiers) + "\n")
    except OSError as e:
        log.error("Failed to open unix socket %s: %s", settings.socket, e)
        return False
    return True
