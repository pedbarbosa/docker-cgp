#!/usr/bin/env python3
"""Compares the Python CGP with the PHP CGP over the same RRD files.

Usage: tests/parity.py <php container> <python container>

Both containers must hold the same collectd tree (tests/make_rrd_tree.py),
and the PHP one a cmd.php: CGP's graph.php printing its rrdtool arguments as
JSON instead of drawing them. The Python CGP isn't a line-by-line port, so
this checks what it draws rather than how:

- the same plugin JSON files and types.db as CGP, so a CGP change that isn't
  in cgp/data yet shows up;
- the same hosts, each host's plugins, and the same graphs on every page,
  apart from the Python CGP's graph of all CPU cores;
- the same load and memory figures on the index page;
- for every graph, the same rrdtool options (title, axis label, size, time
  range) and the same lines and areas, with their colours and legends.
  Variable names and legend padding may differ, and the axis label of each
  core's CPU graph: the Python CGP draws it in percent.
"""

import html
import json
import re
import shlex
import subprocess
import sys
from urllib.parse import parse_qsl, urlencode

PHP, PY = sys.argv[1], sys.argv[2]
failures = 0


def run(container, *cmd):
    out = subprocess.run(["docker", "exec", container, *cmd], capture_output=True, text=True)
    if out.returncode:
        raise RuntimeError(f"{container} {cmd}: {out.stderr.strip()}")
    return out.stdout


def get(container, path):
    return run(container, "curl", "-fsS", f"http://localhost{path}")


def check(name, php, py):
    global failures
    if php == py:
        return True
    failures += 1
    print(f"FAIL: {name}")
    if isinstance(php, list) and isinstance(py, list):
        for i, (a, b) in enumerate(zip(php, py, strict=False)):
            if a != b:
                print(f"    first difference at {i}:\n      php: {a}\n      py:  {b}")
                break
        if len(php) != len(py):
            print(f"    lengths: php {len(php)}, py {len(py)}")
    else:
        print(f"    php: {php}\n    py:  {py}")
    return False


def params(url):
    return dict(parse_qsl(html.unescape(url).split("?", 1)[1]))


def json_files(container, folder):
    """Every *.json in the folder, parsed, by name."""
    script = ("import json, pathlib, sys; print(json.dumps({p.name: json.loads(p.read_text()) "
              "for p in pathlib.Path(sys.argv[1]).glob('*.json')}))")
    if container == PHP:
        # no Python in the PHP image: cat them and parse here
        names = run(container, "sh", "-c", f"cd {folder} && ls *.json").split()
        return {n: json.loads(run(container, "cat", f"{folder}/{n}")) for n in names}
    return json.loads(run(container, "python", "-c", script, folder))


def drawing(args):
    """What a graph's rrdtool arguments draw: its options, and each line and
    area's colour and legend."""
    first = next((i for i, a in enumerate(args) if a.startswith(("DEF:", "CDEF:", "VDEF:"))), len(args))
    elements = []
    for a in args[first:]:
        if m := re.match(r"(LINE\d?|AREA):[^#]+#(\w{6})(?::(.*?))?(?::dashes)?$", a):
            elements.append((m[1], m[2].lower(), (m[3] or "").replace("\\:", ":").rstrip()))
    return args[:first], elements


def same_colour(a, b):
    # Python rounds halves to even: allow one step per channel
    return all(abs(int(a[i:i + 2], 16) - int(b[i:i + 2], 16)) <= 1 for i in (0, 2, 4))


def without_option(opts, name):
    """opts without the option and its value."""
    if name not in opts:
        return opts
    i = opts.index(name)
    return opts[:i] + opts[i + 2:]


def compare_graph(q):
    global failures
    php_opts, php_elements = drawing([str(a) for a in json.loads(get(PHP, f"/cmd.php?{q}"))])
    py_opts, py_elements = drawing(shlex.split(get(PY, f"/graph.txt?{q}").replace("\\\n", " "))[5:])
    # the Python CGP draws each core's CPU states as percentages of their total
    if {"p": "cpu", "t": "cpu"}.items() <= params(f"?{q}").items():
        php_opts, py_opts = (without_option(o, "-v") for o in (php_opts, py_opts))
    check(f"rrdtool options for {q}", php_opts, py_opts)
    if [(k, label) for k, _, label in php_elements] != [(k, label) for k, _, label in py_elements] or \
            not all(same_colour(a[1], b[1]) for a, b in zip(php_elements, py_elements, strict=False)):
        check(f"lines and areas for {q}", php_elements, py_elements)


# --- plugin definitions ---
for folder, py_folder in (("plugin", "plugin"), ("plugin/local", "plugin/local")):
    php_json = json_files(PHP, f"/usr/src/CGP/{folder}")
    py_json = json_files(PY, f"/app/cgp/data/{py_folder}")
    check(f"{folder} files", sorted(php_json), sorted(py_json))
    for name in sorted(php_json.keys() & py_json.keys()):
        check(f"{folder}/{name}", php_json[name], py_json[name])
check("types.db", run(PHP, "cat", "/usr/src/CGP/inc/types.db"), run(PY, "cat", "/app/cgp/data/types.db"))

# --- hosts ---
php_index = get(PHP, "/")
py_index = get(PY, "/")
php_hosts = re.findall(r'<label><a href="/host\.php\?h=([^"]+)">', php_index)
py_hosts = re.findall(r'<a class="card host" href="/host/([^"]+)">', py_index)
# the Python CGP groups hosts differently (cat_by_plugin)
check("hosts", sorted(php_hosts), sorted(py_hosts))

# --- index figures ---
for host in php_hosts:
    # the row ends with the last field's, hostinfo's and the row's </div>
    block = php_index.split(f'host.php?h={host}"', 1)[1].split("</div></div></div>", 1)[0] + "</div>"
    php_fields = re.findall(r'<div class="field([^"]*)">([^<]+)</div>', block)
    py_block = py_index.split(f'href="/host/{host}"', 1)[1].split("</a>", 1)[0]
    # the PHP CGP has no CPU figure
    py_block = re.sub(r'<span class="metric cpu".*?<span class="bar">.*?</span></span>', "", py_block, flags=re.S)
    py_fields = re.findall(r'<span class="value ?([^"]*)">([^<]+)</span>', py_block)
    check(f"index figures for {host}",
          [(c.strip(), v) for c, v in php_fields], [(c.strip(), v) for c, v in py_fields])

# --- each host's pages and graphs ---
graphs_checked = 0
for host in php_hosts:
    php_page = get(PHP, f"/host.php?h={host}")
    php_plugins = re.findall(r'<li><a [^>]*href="/host\.php\?h=[^&"]+&amp;p=(\w+)">', php_page)
    py_page = get(PY, f"/host/{host}")
    py_plugins = re.findall(rf'<li><a href="/host/{re.escape(host)}/(\w+)"', py_page)
    check(f"plugins of {host}", php_plugins, py_plugins)

    for plugin in [None] + php_plugins:
        php_page = get(PHP, f"/host.php?h={host}" + (f"&p={plugin}" if plugin else ""))
        py_page = get(PY, f"/host/{host}" + (f"/{plugin}" if plugin else ""))
        php_graphs = sorted(sorted(params(u).items()) for u in re.findall(r'<img src="(/graph\.php\?[^"]+)"', php_page))
        py_graphs = sorted(sorted(params(u).items()) for u in re.findall(r'data-src="(/api/graph\?[^"]+)"', py_page))
        # the Python CGP's graph of all CPU cores, which the PHP CGP doesn't
        # have, replaces the per-core graphs on the overview
        if ("t", "cores") in (item for g in py_graphs for item in g):
            py_graphs = [g for g in py_graphs if ("t", "cores") not in g]
            if not plugin:
                php_graphs = [g for g in php_graphs if ("p", "cpu") not in g]
        if not check(f"graphs on {host}/{plugin or 'overview'}", php_graphs, py_graphs):
            continue
        for g in php_graphs:
            compare_graph(urlencode(g))
            graphs_checked += 1

# --- detail size, aggregation and varnish graphs, which pages don't list ---
for q in ("h=mc&p=load&t=load&s=3600&x=1000&y=600",
          "h=mc&p=aggregation&pi=cpu-sum&t=cpu&s=86400",
          "h=mc&p=varnish&c=default&pi=backend&t=total_requests&s=86400",
          "h=mc&p=smart&pi=sda&t=smart_temperature&s=86400",
          "h=mc&p=interface&pi=enp3s0&t=if_octets&s=604800"):
    compare_graph(q)
    graphs_checked += 1

print(f"{graphs_checked} graphs compared, {failures} failure(s)")
sys.exit(1 if failures else 0)
