"""Running rrdtool, and asking collectd or rrdcached to flush data first.

rrdtool runs without a shell, so arguments need no shell escaping; values
inside graph definitions are still escaped for rrdtool itself (rrd_escape).

Each rrdtool process is limited in time (`rrdtool_timeout`), memory
(`rrdtool_memory`) and how many run at once in a worker (`rrdtool_jobs`), so
one bad graph can't take the whole host down with it.
"""

from __future__ import annotations

import logging
import math
import os
import shlex
import socket
import subprocess
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

try:
    import resource
except ImportError:  # not on Linux
    resource = None

log = logging.getLogger(__name__)

_slots_lock = threading.Lock()
_slots: dict[int, threading.BoundedSemaphore] = {}


class RRDError(Exception):
    pass


def _jobs(config: dict) -> threading.BoundedSemaphore:
    n = max(int(config.get("rrdtool_jobs") or 4), 1)
    with _slots_lock:
        if n not in _slots:
            _slots[n] = threading.BoundedSemaphore(n)
        return _slots[n]


def _limit_memory(pid: int, megabytes) -> None:
    """Caps a child's address space, so a runaway rrdtool fails instead of
    using all the host's memory. Set right after it starts: rrdtool only
    allocates much once it reads the RRD files."""
    if not megabytes or resource is None or not hasattr(resource, "prlimit"):
        return
    limit = int(megabytes) * 1024 * 1024
    try:
        resource.prlimit(pid, resource.RLIMIT_AS, (limit, limit))
    except (OSError, ValueError) as e:
        log.warning("CGP: couldn't limit rrdtool's memory: %s", e)


def describe(args: list[str]) -> str:
    """An rrdtool command for the logs: the subcommand, time range and files."""
    files = sorted({a.split("=", 1)[1].rsplit(":", 2)[0].replace("\\:", ":")
                    for a in args if a.startswith("DEF:") and "=" in a})
    parts = [args[0]] if args else []
    for flag in ("-s", "-e", "-m", "-w"):
        if flag in args[:-1]:
            parts.append(f"{flag} {args[args.index(flag) + 1]}")
    if files:
        parts.append(f"{len(files)} file(s): " + " ".join(shlex.quote(f) for f in files[:4])
                     + (" …" if len(files) > 4 else ""))
    return " ".join(parts)


def _env(config: dict) -> dict:
    env = dict(os.environ)
    # rrdtool draws times in the container's timezone; fall back to the
    # configured one when there is none
    if "TZ" not in env and not os.path.exists("/etc/localtime"):
        env["TZ"] = config.get("default_timezone") or "UTC"
    return env


def run(config: dict, args: list[str]) -> bytes:
    cmd = [config["rrdtool"], *args]
    timeout = float(config.get("rrdtool_timeout") or 30)
    slow = float(config.get("slow_seconds") or 5)
    jobs = _jobs(config)
    queued = time.monotonic()
    # wait for a free slot rather than start yet another rrdtool
    if not jobs.acquire(timeout=timeout):
        log.warning("CGP: no free rrdtool slot after %.0fs, giving up on %s", timeout, describe(args))
        raise RRDError("too many rrdtool processes running")
    try:
        started = time.monotonic()
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=_env(config))
        except OSError as e:
            raise RRDError(str(e)) from e
        _limit_memory(proc.pid, config.get("rrdtool_memory"))
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            log.error("CGP: rrdtool killed after %.0fs: %s", timeout, describe(args))
            raise RRDError(f"rrdtool took longer than {timeout:.0f}s") from None
    finally:
        jobs.release()
    took = time.monotonic() - started
    waited = started - queued
    level = logging.WARNING if took + waited >= slow else logging.DEBUG
    if log.isEnabledFor(level):
        log.log(level, "CGP: rrdtool took %.2fs (waited %.2fs for a slot), exit %s, %d bytes: %s",
                took, waited, proc.returncode, len(out), describe(args))
    if proc.returncode != 0:
        message = err.decode(errors="replace").strip()
        memory = config.get("rrdtool_memory")
        if proc.returncode < 0:
            # out of memory, rrdtool usually crashes rather than says so
            message = f"killed by signal {-proc.returncode}, perhaps over rrdtool_memory ({memory} MB) {message}"
        elif "alloc" in message.lower():
            message += f" (rrdtool_memory is {memory} MB)"
        raise RRDError(f"rrdtool exited {proc.returncode}: {message.strip()}")
    return out


def info(config: dict, path: str) -> dict[str, str] | None:
    """`rrdtool info` as a dict of strings, or None if the file is missing."""
    if not os.path.isfile(path):
        return None
    try:
        out = run(config, ["info", path]).decode(errors="replace")
    except RRDError as e:
        log.warning("CGP: %s", e)
        return None
    result = {}
    for line in out.splitlines():
        key, sep, value = line.partition(" = ")
        if sep:
            result[key] = value.replace('"', "")
    return result


def info_float(info_: dict | None, key: str) -> float | None:
    if not info_ or key not in info_:
        return None
    try:
        value = float(info_[key])
    except ValueError:
        return None
    return None if math.isnan(value) else value


@dataclass
class Xport:
    start: int
    end: int
    step: int
    timestamps: list[int] = field(default_factory=list)
    columns: dict[str, list[float | None]] = field(default_factory=dict)


def xport(config: dict, start: str, end: str, maxrows: int, defs: list[str], vnames: list[str]) -> Xport:
    """Export vnames computed from defs, as columns of floats (None when unknown)."""
    # XPORT legends are the vnames, so columns can be found by name
    args = ["xport", "-s", start, "-e", end, "-m", str(maxrows), *defs]
    args += [f"XPORT:{v}:{v}" for v in vnames]
    root = ET.fromstring(run(config, args))
    meta = root.find("meta")
    start_ = int(meta.findtext("start"))
    step = int(meta.findtext("step"))
    legend = [e.text or "" for e in meta.find("legend").findall("entry")]
    result = Xport(start=start_, end=int(meta.findtext("end")), step=step,
                   columns={name: [] for name in legend})
    for i, row in enumerate(root.find("data").findall("row")):
        t = row.findtext("t")
        result.timestamps.append(int(t) if t is not None else start_ + i * step)
        for name, v in zip(legend, row.findall("v")):
            try:
                value = float(v.text)
            except (TypeError, ValueError):
                value = math.nan
            result.columns[name].append(None if math.isnan(value) or math.isinf(value) else value)
    # -m is only a hint to rrdtool; far more rows would mean a huge page
    if len(result.timestamps) > 4 * maxrows:
        log.warning("CGP: rrdtool xport gave %d rows (step %ds) where %d were asked for: %s",
                    len(result.timestamps), step, maxrows, describe(args))
    return result


# --- flushing ---

def _socket_cmd(sock_file, cmd: str) -> bool:
    try:
        sock_file.write(cmd.encode())
        sock_file.flush()
        resp = sock_file.readline()
    except OSError as e:
        log.error("ERROR: Failed to talk to the flush socket for command %s: %s", cmd.strip(), e)
        return False
    if not resp:
        log.error("ERROR: Failed to read response from collectd for command: %s", cmd.strip())
        return False
    try:
        n = int(resp.split()[0])
    except (ValueError, IndexError):
        n = 0
    for _ in range(max(n, 0)):
        sock_file.readline()
    return True


def flush(config: dict, identifiers: list[str]) -> bool:
    """Tell collectd (unixsock) or rrdcached to flush the identifiers' data."""
    target = config.get("socket")
    if not target or not identifiers:
        return False
    path = target[len("unix://"):] if target.startswith("unix://") else target
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(5)
            s.connect(path)
            with s.makefile("rwb") as f:
                if config.get("flush_type") == "rrdcached":
                    for ident in identifiers:
                        _socket_cmd(f, "FLUSH {}.rrd\n".format(ident.replace(" ", "\\ ")))
                else:
                    cmd = "FLUSH" + "".join(f' identifier="{ident}"' for ident in identifiers) + "\n"
                    _socket_cmd(f, cmd)
    except OSError as e:
        log.error("ERROR: Failed to open unix-socket to %s: %s", target, e)
        return False
    return True
