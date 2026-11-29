"""Diagnostics to run inside the container, e.g. docker exec cgp cgp-diag

  cgp-diag                      processes, memory and CPU in the container
  cgp-diag stacks               what each gunicorn worker's threads are doing
                                (printed to docker logs)
  cgp-diag <host> [plugin ...]  times every graph of the plugins at every time
                                range, and describes their RRD files

It uses the same settings as the web app (config.toml, CGP_* variables).
"""

from __future__ import annotations

import json
import os
import signal
import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from . import rrd
from .context import Context
from .graphs import build, listed

CLK_TCK = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE")


def _read(path: str | Path) -> str | None:
    try:
        return Path(path).read_text()
    except OSError:
        return None


def _mb(n: float) -> str:
    return f"{n / 1048576:,.0f} MB"


@dataclass(frozen=True)
class Process:
    pid: int
    ppid: int
    cpu: float
    age: float
    rss: int
    cmd: str


def processes() -> list[Process]:
    uptime = float((_read("/proc/uptime") or "0").split()[0])
    out = []
    for pid in sorted(int(p) for p in os.listdir("/proc") if p.isdigit()):
        stat, statm = _read(f"/proc/{pid}/stat"), _read(f"/proc/{pid}/statm")
        if not stat or not statm:
            continue
        # the command name in brackets may hold spaces, so split after it
        fields = stat[stat.rfind(")") + 2:].split()
        cmd = (_read(f"/proc/{pid}/cmdline") or "").replace("\0", " ").strip()
        out.append(Process(
            pid=pid,
            ppid=int(fields[1]),
            cpu=(int(fields[11]) + int(fields[12])) / CLK_TCK,
            age=uptime - int(fields[19]) / CLK_TCK,
            rss=int(statm.split()[1]) * PAGE,
            cmd=cmd or f"[{stat[stat.find('(') + 1:stat.rfind(')')]}]",
        ))
    return out


def _workers(procs: list[Process]) -> list[Process]:
    return [p for p in procs if p.ppid == 1 and "gunicorn" in p.cmd]


def show_processes(context: Context) -> None:
    procs = processes()
    print(f"{'PID':>6} {'PPID':>6} {'RSS':>10} {'CPU s':>8} {'AGE s':>8}  COMMAND")
    for p in procs:
        print(f"{p.pid:>6} {p.ppid:>6} {_mb(p.rss):>10} {p.cpu:>8.1f} {p.age:>8.0f}  {p.cmd[:150]}")
    print(f"\nTotal resident: {_mb(sum(p.rss for p in procs))}")
    for name in ("memory.current", "memory.peak", "memory.max"):
        value = (_read(f"/sys/fs/cgroup/{name}") or "").strip()
        if value:
            print(f"cgroup {name}: {_mb(int(value)) if value.isdigit() else value}")
    s = context.settings
    print(f"\nrrdtool limits: {s.rrdtool_timeout}s, {s.rrdtool_memory} MB, "
          f"{s.rrdtool_jobs} at once per worker; slow_seconds {s.slow_seconds}")
    print("Workers: " + ", ".join(str(p.pid) for p in _workers(procs)))


def stacks() -> None:
    workers = _workers(processes())
    if not workers:
        print("No gunicorn workers found")
        return
    for p in workers:
        os.kill(p.pid, signal.SIGUSR2)
        print(f"Asked worker {p.pid} for its threads' stacks")
        time.sleep(1)  # so the workers' output doesn't interleave
    print("They're in the container's log: docker logs --tail 300 cgp")


def _span(seconds: int) -> str:
    return f"{seconds / 86400:.1f}d" if seconds >= 86400 else f"{seconds / 3600:.1f}h"


def describe_rrd(context: Context, path: Path) -> str:
    details = rrd.info(context.settings, path) or rrd.RRDInfo(step=0, last_update=0)
    last = details.last_update
    lines = [f"  {path.relative_to(context.settings.datadir)}: step {details.step}s, "
             f"last update {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(last))} "
             f"({int(time.time()) - last:+d}s ago), {_mb(path.stat().st_size)} on disk"]
    rras: dict[tuple[int, int], list[str]] = defaultdict(list)
    for rra in details.rras:
        rras[rra.pdp_per_row * details.step, rra.rows].append(rra.cf)
    lines.append("    RRAs: " + "; ".join(
        f"{res}s x {rows} = {_span(res * rows)} ({'/'.join(cfs)})" for (res, rows), cfs in rras.items()))
    if last > time.time() + 60:
        lines.append("    !! last update is in the future: newer data will be refused")
    return "\n".join(lines)


def stack_report(chart: dict) -> str:
    """How far a stacked graph's top strays from flat, e.g. CPU states that
    should add up to 100, and which lines are unknown where others aren't:
    a gap in one line drops every line stacked on it."""
    lines = [s for s in chart["series"] if s.get("hover") is not None]
    rows = [r for r in range(len(chart["timestamps"])) if any(s["hover"][r] is not None for s in lines)]
    tops = [chart["series"][0]["values"][r] for r in rows if chart["series"][0]["values"][r] is not None]
    if not tops:
        return "      stack: no data"
    gaps = {s["label"]: sum(s["hover"][r] is None for r in rows) for s in lines}
    gaps_text = ", ".join(f"{label} {n}" for label, n in gaps.items() if n) or "none"
    return (f"      stack total over {len(rows)} rows of {chart['step']}s: min {min(tops):.2f}, "
            f"avg {sum(tops) / len(tops):.2f}, max {max(tops):.2f}; rows where a line is unknown: {gaps_text}")


def time_graphs(context: Context, host: str, plugin_names: list[str]) -> None:
    datadir, settings = context.datadir, context.settings
    if not datadir.host_dir(host):
        sys.exit(f"No host {host!r} in {settings.datadir}; hosts: {', '.join(datadir.hosts())}")
    ranges = sorted(set(settings.term.values()))
    for plugin in plugin_names or datadir.plugins(host):
        graph_ids = listed(context, host, plugin)
        print(f"\n== {host}/{plugin}: {len(graph_ids)} graph(s)")
        for graph_id in graph_ids:
            label = "&".join(f"{k}={v}" for k, v in graph_id.query().items())
            graph = build(context, graph_id)
            if graph is None:
                print(f"- {label}: not drawn (type none)")
                continue
            print(f"- {label}: {len(graph.files)} file(s), {len(graph.data_sources)} data source(s) each")
            for f in graph.files[:3]:
                print(describe_rrd(context, f.path))
            if len(graph.files) > 3:
                print(f"  … and {len(graph.files) - 3} more")
            for seconds in ranges:
                graph = build(context, graph_id, seconds=seconds)
                started = time.monotonic()
                try:
                    chart = graph.chart(f"e-{seconds}", "now", settings.detail_width)
                    result = (f"{len(chart['timestamps'])} rows of {chart['step']}s, "
                              f"{len(json.dumps(chart)) / 1024:,.0f} KB JSON")
                except rrd.RRDError as e:
                    result = f"FAILED: {e}"
                took = time.monotonic() - started
                started = time.monotonic()
                try:
                    png = len(rrd.run(settings, graph.image_args("png")))
                    image = f"PNG {png / 1024:,.0f} KB in {time.monotonic() - started:.2f}s"
                except rrd.RRDError as e:
                    image = f"PNG FAILED: {e}"
                flag = "  <-- slow" if took >= settings.slow_seconds else ""
                print(f"    {seconds:>9}s: chart {took:6.2f}s, {result}; {image}{flag}")
                if graph.kind == "stacked" and seconds == ranges[0] and not result.startswith("FAILED"):
                    print(stack_report(chart))


def main(argv: list[str]) -> None:
    if argv[:1] in (["-h"], ["--help"]):
        print(__doc__)
        return
    context = Context.create()
    match argv:
        case []:
            show_processes(context)
        case ["stacks"]:
            stacks()
        case [host, *plugins]:
            time_graphs(context, host, plugins)


if __name__ == "__main__":
    main(sys.argv[1:])
