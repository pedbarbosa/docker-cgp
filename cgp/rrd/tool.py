"""Running rrdtool, limited in time, memory and how many run at once.

rrdtool runs without a shell, so arguments need no shell escaping; values
inside graph definitions are still escaped for rrdtool itself (`escape`).
Each rrdtool process is limited in time (`rrdtool_timeout`), memory
(`rrdtool_memory`) and how many run at once in a worker (`rrdtool_jobs`), so
one bad graph can't take the whole host down with it.
"""

from __future__ import annotations

import logging
import math
import os
import shlex
import subprocess
import threading
import time
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from ..settings import Settings

try:
    import resource
except ImportError:  # not on Linux
    resource = None

log = logging.getLogger(__name__)


class RRDError(Exception):
    pass


def escape(value: object) -> str:
    """A value inside an rrdtool definition, e.g. a file name with colons."""
    # https://oss.oetiker.ch/rrdtool/doc/rrdgraph_graph.en.html#IEscaping_the_colon
    return str(value).replace("\\", "\\\\").replace(":", "\\:")


@cache
def _slots(jobs: int) -> threading.BoundedSemaphore:
    return threading.BoundedSemaphore(max(jobs, 1))


def _limit_memory(pid: int, megabytes: int) -> None:
    """Caps a child's address space, so a runaway rrdtool fails instead of
    using all the host's memory. Set right after it starts: rrdtool only
    allocates much once it reads the RRD files."""
    if not megabytes or resource is None or not hasattr(resource, "prlimit"):
        return
    limit = megabytes * 1024 * 1024
    try:
        resource.prlimit(pid, resource.RLIMIT_AS, (limit, limit))
    except (OSError, ValueError) as e:
        log.warning("Couldn't limit rrdtool's memory: %s", e)


def describe(args: list[str]) -> str:
    """An rrdtool command for the logs: the subcommand, time range and files."""
    files = sorted({a.split("=", 1)[1].rsplit(":", 2)[0].replace("\\:", ":")
                    for a in args if a.startswith("DEF:") and "=" in a})
    parts = args[:1]
    for flag in ("-s", "-e", "-m", "-w"):
        if flag in args[:-1]:
            parts.append(f"{flag} {args[args.index(flag) + 1]}")
    if files:
        shown = " ".join(shlex.quote(f) for f in files[:4])
        parts.append(f"{len(files)} file(s): {shown}" + (" …" if len(files) > 4 else ""))
    return " ".join(parts)


def _env(settings: Settings) -> dict[str, str]:
    env = dict(os.environ)
    # rrdtool draws times in the container's timezone; fall back to the
    # configured one when there is none
    if "TZ" not in env and not os.path.exists("/etc/localtime"):
        env["TZ"] = settings.default_timezone or "UTC"
    return env


def run(settings: Settings, args: list[str]) -> bytes:
    """rrdtool's output for the arguments; RRDError when it fails."""
    timeout = settings.rrdtool_timeout or 30
    slots = _slots(settings.rrdtool_jobs)
    queued = time.monotonic()
    # wait for a free slot rather than start yet another rrdtool
    if not slots.acquire(timeout=timeout):
        log.warning("No free rrdtool slot after %ds, giving up on %s", timeout, describe(args))
        raise RRDError("too many rrdtool processes running")
    try:
        started = time.monotonic()
        try:
            proc = subprocess.Popen([settings.rrdtool, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    env=_env(settings))
        except OSError as e:
            raise RRDError(str(e)) from e
        _limit_memory(proc.pid, settings.rrdtool_memory)
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            log.error("rrdtool killed after %ds: %s", timeout, describe(args))
            raise RRDError(f"rrdtool took longer than {timeout}s") from None
    finally:
        slots.release()

    took, waited = time.monotonic() - started, started - queued
    level = logging.WARNING if took + waited >= settings.slow_seconds else logging.DEBUG
    if log.isEnabledFor(level):
        log.log(level, "rrdtool took %.2fs (waited %.2fs for a slot), exit %s, %d bytes: %s",
                took, waited, proc.returncode, len(out), describe(args))

    if proc.returncode == 0:
        return out
    message = err.decode(errors="replace").strip()
    if proc.returncode < 0:
        # out of memory, rrdtool usually crashes rather than says so
        message = (f"killed by signal {-proc.returncode}, perhaps over rrdtool_memory "
                   f"({settings.rrdtool_memory} MB) {message}")
    elif "alloc" in message.lower():
        message += f" (rrdtool_memory is {settings.rrdtool_memory} MB)"
    raise RRDError(f"rrdtool exited {proc.returncode}: {message.strip()}")


# --- rrdtool info ---

@dataclass(frozen=True)
class RRA:
    cf: str
    pdp_per_row: int
    rows: int


@dataclass(frozen=True)
class RRDInfo:
    """What `rrdtool info` says about a file."""

    step: int
    last_update: int
    last_ds: dict[str, float | None] = field(default_factory=dict)
    rras: list[RRA] = field(default_factory=list)

    @classmethod
    def parse(cls, text: str) -> RRDInfo:
        values: dict[str, str] = {}
        for line in text.splitlines():
            key, sep, value = line.partition(" = ")
            if sep:
                values[key] = value.strip('"')
        last_ds = {key[3:-9]: _number(value) for key, value in values.items()
                   if key.startswith("ds[") and key.endswith("].last_ds")}
        rras = []
        while f"rra[{len(rras)}].cf" in values:
            i = len(rras)
            rras.append(RRA(values[f"rra[{i}].cf"], int(values.get(f"rra[{i}].pdp_per_row", 1)),
                            int(values.get(f"rra[{i}].rows", 0))))
        return cls(step=int(_number(values.get("step")) or 0),
                   last_update=int(_number(values.get("last_update")) or 0),
                   last_ds=last_ds, rras=rras)


def _number(value: str | None) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(number) else number


def info(settings: Settings, path: Path | str) -> RRDInfo | None:
    """`rrdtool info` for a file, or None if it's missing or unreadable."""
    if not os.path.isfile(path):
        return None
    try:
        return RRDInfo.parse(run(settings, ["info", str(path)]).decode(errors="replace"))
    except RRDError as e:
        log.warning("%s", e)
        return None
