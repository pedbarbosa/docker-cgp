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

from . import config as config_module
from . import rrd
from .collectd import Collectd, Plugins, TypesDB
from .graphs import build_graph, image_args

CLK_TCK = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE")


def _read(path: str) -> str | None:
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return None


def _mb(n: int | float) -> str:
    return f"{n / 1048576:,.0f} MB"


def processes() -> list[dict]:
    uptime = float((_read("/proc/uptime") or "0").split()[0])
    out = []
    for pid in sorted((int(p) for p in os.listdir("/proc") if p.isdigit())):
        stat = _read(f"/proc/{pid}/stat")
        statm = _read(f"/proc/{pid}/statm")
        cmd = (_read(f"/proc/{pid}/cmdline") or "").replace("\0", " ").strip()
        if not stat or not statm:
            continue
        fields = stat[stat.rfind(")") + 2:].split()
        out.append({
            "pid": pid,
            "ppid": int(fields[1]),
            "cpu": (int(fields[11]) + int(fields[12])) / CLK_TCK,
            "age": uptime - int(fields[19]) / CLK_TCK,
            "rss": int(statm.split()[1]) * PAGE,
            "cmd": cmd or f"[{stat[stat.find('(') + 1:stat.rfind(')')]}]",
        })
    return out


def show_processes(config: dict) -> None:
    procs = processes()
    print(f"{'PID':>6} {'PPID':>6} {'RSS':>10} {'CPU s':>8} {'AGE s':>8}  COMMAND")
    for p in procs:
        print(f"{p['pid']:>6} {p['ppid']:>6} {_mb(p['rss']):>10} {p['cpu']:>8.1f} {p['age']:>8.0f}  {p['cmd'][:150]}")
    print(f"\nTotal resident: {_mb(sum(p['rss'] for p in procs))}")
    for name in ("memory.current", "memory.peak", "memory.max"):
        value = (_read(f"/sys/fs/cgroup/{name}") or "").strip()
        if value:
            print(f"cgroup {name}: {value if not value.isdigit() else _mb(int(value))}")
    print(f"\nrrdtool limits: {config['rrdtool_timeout']}s, {config['rrdtool_memory']} MB, "
          f"{config['rrdtool_jobs']} at once per worker; slow_seconds {config['slow_seconds']}")
    print("Workers: " + ", ".join(str(p["pid"]) for p in _workers(procs)))


def _workers(procs: list[dict]) -> list[dict]:
    return [p for p in procs if p["ppid"] == 1 and "gunicorn" in p["cmd"]]


def stacks() -> None:
    workers = _workers(processes())
    if not workers:
        print("No gunicorn workers found")
        return
    for p in workers:
        os.kill(p["pid"], signal.SIGUSR2)
        print(f"Asked worker {p['pid']} for its threads' stacks")
        time.sleep(1)  # so the workers' output doesn't interleave
    print("They're in the container's log: docker logs --tail 300 cgp")


def _span(seconds: int) -> str:
    return f"{seconds / 86400:.1f}d" if seconds >= 86400 else f"{seconds / 3600:.1f}h"


def describe_rrd(config: dict, path: str) -> str:
    info = rrd.info(config, path) or {}
    step = int(info.get("step", 0) or 0)
    last = int(float(info.get("last_update", 0) or 0))
    lines = [f"  {os.path.relpath(path, config['datadir'])}: step {step}s, "
             f"last update {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(last))} "
             f"({int(time.time()) - last:+d}s ago), {_mb(os.path.getsize(path))} on disk"]
    rras: dict[tuple[int, int], list[str]] = {}
    i = 0
    while f"rra[{i}].cf" in info:
        pdp = int(info.get(f"rra[{i}].pdp_per_row", 0) or 0)
        rows = int(info.get(f"rra[{i}].rows", 0) or 0)
        rras.setdefault((pdp * step, rows), []).append(info[f"rra[{i}].cf"])
        i += 1
    lines.append("    RRAs: " + "; ".join(
        f"{res}s x {rows} = {_span(res * rows)} ({'/'.join(cfs)})" for (res, rows), cfs in rras.items()))
    if last > time.time() + 60:
        lines.append("    !! last update is in the future: newer data will be refused")
    return "\n".join(lines)


def time_graphs(config: dict, host: str, plugin_names: list[str]) -> None:
    collectd, plugins, typesdb = Collectd(config), Plugins(config), TypesDB(config)
    if not collectd.host_dir(host):
        sys.exit(f"No host {host!r} in {config['datadir']}; hosts: {', '.join(collectd.hosts())}")
    names = plugin_names or collectd.plugins(host)
    ranges = sorted(set(int(s) for s in config["term"].values()))
    width = int(config["detail_width"])
    for plugin in names:
        items = collectd.graphs(host, plugin, plugins)
        print(f"\n== {host}/{plugin}: {len(items)} graph(s)")
        for item in items:
            params = {k: v for k, v in item.items() if v}
            params["h"] = host
            graph = build_graph(config, plugins, typesdb, params)
            label = "&".join(f"{k}={v}" for k, v in params.items())
            if graph is None:
                print(f"- {label}: not drawn (type none)")
                continue
            print(f"- {label}: {len(graph.files)} file(s), {len(graph.data_sources)} data source(s) each")
            for path in list(graph.files.values())[:3]:
                print(describe_rrd(config, path))
            if len(graph.files) > 3:
                print(f"  … and {len(graph.files) - 3} more")
            for seconds in ranges:
                params["s"] = seconds
                graph = build_graph(config, plugins, typesdb, params)
                t = time.monotonic()
                try:
                    chart = graph.chart(f"e-{seconds}", "now", width)
                    size = len(json.dumps(chart))
                    rows = len(chart["timestamps"])
                    result = f"{rows} rows of {chart['step']}s, {size / 1024:,.0f} KB JSON"
                except rrd.RRDError as e:
                    result = f"FAILED: {e}"
                took = time.monotonic() - t
                t = time.monotonic()
                try:
                    png = len(rrd.run(config, image_args(build_graph(config, plugins, typesdb, params), "png")))
                    image = f"PNG {png / 1024:,.0f} KB in {time.monotonic() - t:.2f}s"
                except rrd.RRDError as e:
                    image = f"PNG FAILED: {e}"
                flag = "  <-- slow" if took >= float(config["slow_seconds"]) else ""
                print(f"    {seconds:>9}s: chart {took:6.2f}s, {result}; {image}{flag}")


def main(argv: list[str]) -> None:
    config = config_module.load()
    if argv[:1] in (["-h"], ["--help"]):
        print(__doc__)
    elif not argv:
        show_processes(config)
    elif argv == ["stacks"]:
        stacks()
    else:
        time_graphs(config, argv[0], argv[1:])


if __name__ == "__main__":
    main(sys.argv[1:])
