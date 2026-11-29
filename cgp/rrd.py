"""Running rrdtool, and asking collectd or rrdcached to flush data first.

rrdtool runs without a shell, so arguments need no shell escaping; values
inside graph definitions are still escaped for rrdtool itself (rrd_escape).

Each rrdtool process is limited in time (`rrdtool_timeout`), memory
(`rrdtool_memory`) and how many run at once in a worker (`rrdtool_jobs`), so
one bad graph can't take the whole host down with it.
"""

from __future__ import annotations

import bisect
import logging
import math
import os
import re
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


# Rows beyond this multiple of what was asked for are consolidated in Python,
# so an unexpected rrdtool result can't fill the worker's memory or the page
MAX_ROWS_FACTOR = 4


def xport(config: dict, start: str, end: str, maxrows: int, defs: list[str], vnames: list[str],
          split_steps: bool = True) -> Xport:
    """Export vnames computed from defs, as columns of floats (None when unknown).

    When the RRD files have different steps (e.g. ping targets added with
    another interval), rrdtool combines them at the greatest common divisor
    of their steps: a year of 10s and 30s files comes back as 1.5 million
    rows whatever -m says. Then each step's files are exported on their own,
    resampled onto the coarsest one's rows, and the CDEFs are computed here.
    split_steps=False skips that, and reading each file's step, for short
    ranges where even the finest rows are few.
    """
    groups = _groups_by_step(config, defs) if split_steps else {}
    if len(groups) > 1:
        try:
            return _xport_mixed(config, start, end, maxrows, defs, vnames, groups)
        except _Unsupported as e:
            log.warning("CGP: can't combine RRD files with different steps here (%s), asking rrdtool", e)
    return _xport(config, start, end, maxrows, defs, vnames)


def _xport(config: dict, start: str, end: str, maxrows: int, defs: list[str], vnames: list[str]) -> Xport:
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
    # -m is only a hint to rrdtool
    rows = len(result.timestamps)
    if rows > MAX_ROWS_FACTOR * maxrows:
        log.warning("CGP: rrdtool xport gave %d rows (step %ds) where %d were asked for, consolidating them: %s",
                    rows, step, maxrows, describe(args))
        factor = -(-rows // maxrows)
        grid = result.timestamps[factor - 1::factor]
        if grid[-1] != result.timestamps[-1]:
            grid.append(result.timestamps[-1])
        result = resample(result, grid, step * factor, {name: _cf_from_name(name) for name in legend})
    return result


# --- RRD files with different steps ---

class _Unsupported(Exception):
    pass


_step_cache: dict[tuple[str, int], int | None] = {}


def file_step(config: dict, path: str) -> int | None:
    """An RRD file's step, which never changes once it's created."""
    try:
        key = (path, os.stat(path).st_ino)
    except OSError:
        return None
    if key not in _step_cache:
        i = info(config, path)
        _step_cache[key] = int(float(i["step"])) if i and "step" in i else None
    return _step_cache[key]


def parse_def(definition: str) -> tuple[str, str, str, str]:
    """DEF:vname=file:ds:CF[:options] as (vname, file, ds, CF), unescaping the file name."""
    vname, _, rest = definition[len("DEF:"):].partition("=")
    parts, current, i = [], "", 0
    while i < len(rest):
        c = rest[i]
        if c == "\\" and i + 1 < len(rest):
            current += rest[i + 1]
            i += 2
            continue
        if c == ":":
            parts.append(current)
            current = ""
        else:
            current += c
        i += 1
    parts.append(current)
    if len(parts) < 3:
        raise _Unsupported(f"unexpected {definition}")
    return vname, parts[0], parts[1], parts[2]


def _groups_by_step(config: dict, defs: list[str]) -> dict[int | None, list[str]]:
    groups: dict[int | None, list[str]] = {}
    for d in defs:
        if d.startswith("DEF:"):
            try:
                path = parse_def(d)[1]
            except _Unsupported:
                return {}
            groups.setdefault(file_step(config, path), []).append(d)
    return groups


def _cf_from_name(name: str) -> str:
    # CGP's vnames start with the consolidation they show: min_…, max_…, avg_…
    return "MIN" if name.startswith("min") else "MAX" if name.startswith("max") else "AVERAGE"


def resample(x: Xport, grid: list[int], step: int, cfs: dict[str, str]) -> Xport:
    """Consolidate x's rows into rows ending at the grid's times, each covering step seconds."""
    acc: dict[str, list] = {name: [None] * len(grid) for name in x.columns}
    counts: dict[str, list[int]] = {name: [0] * len(grid) for name in x.columns}
    for i, t in enumerate(x.timestamps):
        k = bisect.bisect_left(grid, t)
        if k >= len(grid) or grid[k] - step >= t:
            continue
        for name, column in x.columns.items():
            v = column[i]
            if v is None:
                continue
            cur = acc[name][k]
            cf = cfs.get(name, "AVERAGE")
            if cur is None:
                acc[name][k] = v
            elif cf == "MIN":
                acc[name][k] = min(cur, v)
            elif cf == "MAX":
                acc[name][k] = max(cur, v)
            else:
                acc[name][k] = cur + v
            counts[name][k] += 1
    for name in acc:
        if cfs.get(name, "AVERAGE") not in ("MIN", "MAX"):
            acc[name] = [None if v is None else v / n for v, n in zip(acc[name], counts[name])]
    return Xport(start=grid[0] - step if grid else x.start, end=grid[-1] if grid else x.end, step=step,
                 timestamps=list(grid), columns=acc)


def _xport_mixed(config, start, end, maxrows, defs, vnames, groups) -> Xport:
    cdefs = []
    for d in defs:
        if d.startswith("CDEF:"):
            name, _, expr = d[len("CDEF:"):].partition("=")
            cdefs.append((name, compile_rpn(expr)))
        elif not d.startswith("DEF:"):
            raise _Unsupported(d.split(":", 1)[0])
    cfs = {}
    parts = []
    for group in groups.values():
        names = [parse_def(d)[0] for d in group]
        cfs.update({parse_def(d)[0]: parse_def(d)[3] for d in group})
        parts.append(_xport(config, start, end, maxrows, group, names))
    # the coarsest export's rows, with the finer ones consolidated into them
    ref = max(parts, key=lambda p: (p.step, -len(p.timestamps)))
    columns: dict[str, list] = {}
    for p in parts:
        columns.update(p.columns if p is ref else resample(p, ref.timestamps, ref.step, cfs).columns)
    n = len(ref.timestamps)
    for name, fn in cdefs:
        columns[name] = fn(columns, n)
    missing = [v for v in vnames if v not in columns]
    if missing:
        raise _Unsupported(f"no {', '.join(missing)}")
    log.debug("CGP: combined %d RRD steps (%s) at %ds", len(groups), ", ".join(map(str, groups)), ref.step)
    return Xport(start=ref.start, end=ref.end, step=ref.step, timestamps=ref.timestamps,
                 columns={v: columns[v] for v in vnames})


# --- the few RPN operators CGP's CDEFs use, as rrdtool computes them ---

def _addnan(a, b):
    if math.isnan(a):
        return b
    return a if math.isnan(b) else a + b


def _compare(op):
    return lambda a, b: math.nan if math.isnan(a) or math.isnan(b) else float(op(a, b))


def _div(a, b):
    try:
        return a / b
    except ZeroDivisionError:
        return math.nan


_BINARY = {
    "+": lambda a, b: a + b,
    "-": lambda a, b: a - b,
    "*": lambda a, b: a * b,
    "/": _div,
    "ADDNAN": _addnan,
    "MIN": lambda a, b: math.nan if math.isnan(a) or math.isnan(b) else min(a, b),
    "MAX": lambda a, b: math.nan if math.isnan(a) or math.isnan(b) else max(a, b),
    "LT": _compare(lambda a, b: a < b),
    "LE": _compare(lambda a, b: a <= b),
    "GT": _compare(lambda a, b: a > b),
    "GE": _compare(lambda a, b: a >= b),
    "EQ": _compare(lambda a, b: a == b),
    "NE": _compare(lambda a, b: a != b),
}


def compile_rpn(expr: str):
    """A function computing an RPN expression for each row of the columns."""
    tokens = expr.split(",")
    for tok in tokens:
        if tok not in _BINARY and tok not in ("IF", "UN") and not re.fullmatch(r"\w+|[-+]?[\d.]+(e[-+]?\d+)?", tok, re.I):
            raise _Unsupported(f"RPN {tok}")

    def compute(columns: dict, n: int) -> list:
        program = []
        for tok in tokens:
            if tok in _BINARY or tok in ("IF", "UN"):
                program.append((tok, None))
            elif tok in columns:
                program.append(("col", columns[tok]))
            else:
                try:
                    program.append(("num", float(tok)))
                except ValueError:
                    raise _Unsupported(f"unknown name {tok}") from None
        out = []
        for i in range(n):
            stack = []
            for op, arg in program:
                if op == "col":
                    v = arg[i] if i < len(arg) else None
                    stack.append(math.nan if v is None else v)
                elif op == "num":
                    stack.append(arg)
                elif op == "UN":
                    stack.append(1.0 if math.isnan(stack.pop()) else 0.0)
                elif op == "IF":
                    c, b, a = stack.pop(), stack.pop(), stack.pop()
                    stack.append(c if math.isnan(a) or a == 0 else b)
                else:
                    b, a = stack.pop(), stack.pop()
                    stack.append(_BINARY[op](a, b))
            v = stack[-1] if stack else math.nan
            out.append(None if math.isnan(v) or math.isinf(v) else v)
        return out

    return compute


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
