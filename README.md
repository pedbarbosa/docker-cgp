# cgp

## CollectD Graph Panel (CGP), rewritten in Python

A Python rewrite of [CGP](https://github.com/pedbarbosa/CGP), the web front-end for the RRD files [collectd](https://collectd.org/) writes, published to Docker Hub as [`pedbarbosa/cgp:latest`](https://hub.docker.com/r/pedbarbosa/cgp/tags), with a dated tag for each build.

The PHP CGP, which this replaces, is on the [`php`](https://github.com/pedbarbosa/docker-cgp/tree/php) branch and published as `pedbarbosa/cgp:php`, and as `pedbarbosa/cgp:php-dev` from a CGP branch.

It reads the same files and plugin definitions and draws the same graphs as the PHP CGP. Graphs are interactive and drawn in the browser, and rrdtool PNG and SVG images are still available for every graph.

### Running it

```yaml
services:
  cgp:
    image: pedbarbosa/cgp
    container_name: cgp
    volumes:
      - /var/lib/collectd/rrd:/var/lib/collectd/rrd:ro
      # optional: settings and extra plugin JSON files, see below
      # - ./cgp:/etc/cgp:ro
    environment:
      # the user and group CGP runs as, 1000 by default
      PUID: "1000"
      PGID: "1000"
      # the timezone of rrdtool's images and the logs, UTC by default
      TZ: Australia/Brisbane
    ports:
      - 8085:80
    restart: unless-stopped
```

It is a drop-in replacement for the PHP image: it listens on port 80, reads `/var/lib/collectd/rrd`, and works with the same `curl` healthcheck. It runs gunicorn as an unprivileged user, with the IDs in `PUID` and `PGID` (1000 and 1000 when they're unset), and has its own `HEALTHCHECK`. The container starts as root to set those IDs, then drops to them; with `docker run --user` (or compose's `user:`) it runs as that user instead, and ignores `PUID` and `PGID`. `docker exec` runs as root unless given `--user cgp`. `TZ` sets the timezone, and the container's `/etc/localtime` follows it; mounting the host's `/etc/localtime` still works, but isn't needed.

### What's new compared with the PHP CGP

- **Interactive graphs** ([uPlot](https://github.com/leeoniya/uPlot), served from the image with no CDN):
  - Hover to read every line's value at that time. The crosshair follows across all graphs on the page.
  - Drag to zoom in: it loads finer data for the range. Double-click to go back.
  - On the detail page you can move earlier or later, zoom out, and share the zoomed range: it is kept in the address.
- **A legend table** under each graph with Min, Avg, Max, Last (and Total for I/O graphs), computed as rrdtool's legend does. Click a row to hide or show that line.
- **Light and dark themes** that follow the system, with a toggle in the top bar.
- **Live mode**: graphs reload every minute, except zoomed ones. On the index page, the whole page reloads.
- **Filter box** on host pages, e.g. `temperature` on the SMART page.
- **CPU states in percent**: each core's stacked CPU graph shows every state as a share of the time the kernel counted, so it always reaches 100%. The kernel samples busy time at each tick but measures idle time exactly, so in jiffies its states add up to a little under 100, more so under bursty load.
- **Empty graphs hidden**: graphs without data for the time range are hidden, unless one is the page's only graph. The **Empty** toggle in the top bar shows them.
- **Lazy loading**: graphs load as they scroll into view, so long pages (SMART, disks) open quickly.
- **Responsive layout**: on phones, the plugin list becomes a scrolling bar and graphs take the full width.
- **All CPU cores in one graph**: each core's usage and their average, first on the cpu page and the only CPU graph on the overview, for hosts with more than one core.
- **Index cards** showing load (coloured by CPU count), memory used with a bar, and time since the last update. Memory and last update are now on by default.
- A **PNG download** for every graph, and **PNG and SVG** downloads at detail size.

### Feature comparison with the PHP CGP

Checked against CGP `dev` (5b72ff2). The Python CGP is written in its own way rather than ported line by line, so `tests/compare-with-php` compares what both draw from the same data: the same plugin JSON files and `types.db`, the same hosts, plugins and graphs on every page, and in every graph the same rrdtool options and the same lines and areas, with their colours and legends. Only the names of rrdtool variables and the legend's padding differ.

| PHP CGP | Python CGP |
|---|---|
| Index: hosts with 1/5/15-minute load, warn/crit by CPU count (`showload`) | Same |
| Memory used % (`showmem`) | Same, with a bar; on by default |
| — | CPU used over the last minute, with a bar (`showcpu`) |
| Last update, with jQuery timeago (`showtime`) | Same, without jQuery; on by default. Yellow after 5 minutes, red after 15 |
| Host categories by list or regular expression (`cat`) | Same: regular expressions in Python syntax; `/…/` delimiters still accepted |
| Other hosts under "uncategorized" | Grouped by their plugins (`cat_by_plugin`): "network devices" for hosts with `iwinfo` (OpenWrt), "servers" (`cat_other`) for the rest |
| "No collectd hosts found" warning | Same |
| Host overview of the `overview` plugins, and `overview_filter` | Same, with one graph of all CPU cores instead of one per core |
| Plugin list: overview plugins first, then the rest | Same; a scrolling bar instead of the hamburger menu on phones |
| Graphs sorted with PHP's comparison of numeric strings | Sorted with numbers in names compared by value (`cpu-2` before `cpu-10`), the same on collectd's usual names |
| Time ranges (`term`), kept when switching plugins | Same, as a segmented control |
| Default time range per plugin (`time_range`) | Same |
| Detail page with a large graph | Same, plus zoom, pan and a shareable range |
| Graph types `default`, `stacked`, `io`, `uptime`, `none` | Same graphs; in the browser: lines, stacked areas, mirrored I/O, and uptime with max/avg lines |
| CPU graphs per core in jiffies | In percent of the counted total, so the stack reaches 100% |
| Plugin JSON: titles, legends, colours, `rrdtool_opts`, `scale`, `base`, `datasize`, `legend_format`, `vertical` | Same files, same results |
| `merge_instances`, `data_sources`, `plugin/local/` overrides | Same, plus a mountable `/etc/cgp/plugin/` |
| `percentile`, `negative_io`, `graph_minmax`, `graph_smooth`, `network_datasize`, `rrdtool_opts` | Same |
| `aggregation` plugin, `varnish` categories, libvirt/snmp/vmem grouping | Same |
| `graph_type` `png` / `svg` | Same; the default is now `interactive` |
| `graph_type` `canvas` / `hybrid` (jsrrdgraph) | Replaced by interactive charts |
| `rrd.php`, `rrd_url`, `rrd_fetch_method` (raw RRD files for canvas) | Dropped |
| Flushing collectd or rrdcached first (`socket`, `flush_type`) | Same |
| Browser caching of graphs (`cache`) | Same (`Cache-Control` and `Expires`) |
| Graph sizes and limits (`width`, `detail-width`, `max-width`, …) | Same, spelled `detail_width`, `max_width`, … |
| `page_refresh` meta refresh | Dropped; use the Live toggle |
| collectd 4 compatibility (`version`) | Dropped |
| `conf/config.local.php` | A TOML file and environment variables, see below |
| Debug output of the rrdtool command | `/graph.txt?…` |
| Request validation, error image for bad requests | Same rules; host names must also be directories inside the datadir |
| Footer with CGP's version and licence | The image's docker-cgp commit and the GPLv3 licence |
| `index.php`, `host.php`, `detail.php`, `graph.php` URLs | New URLs, below; the old ones aren't kept |
| Graph times in the server's timezone (`default_timezone`) | rrdtool images: the container's, set with `TZ` (`default_timezone` when there's neither `TZ` nor `/etc/localtime`). Interactive graphs: the browser's timezone |

### Pages and URLs

| URL | What it is |
|---|---|
| `/` | Hosts |
| `/host/<host>` | A host's overview |
| `/host/<host>/<plugin>` | All graphs of a plugin |
| `/host/<host>/<plugin>/<type>?pi=…&ti=…` | One graph, large (`start` and `end` keep a zoomed range) |
| `/graph.png?h=…&p=…&pi=…&t=…&ti=…&s=…&x=…&y=…` | rrdtool PNG, as CGP's `graph.php` |
| `/graph.svg?…` | rrdtool SVG |
| `/graph.txt?…` | The rrdtool command for a graph |
| `/api/graph?…&w=…&start=…&end=…` | A graph's data and legend as JSON |

Parameters keep CGP's names: `h` host, `p` plugin, `pi` plugin instance, `c` category, `t` type, `ti` type instance, `s` seconds.

### Settings

Settings have the names and defaults of CGP's `conf/config.php` (dashes became underscores). Change them in `/etc/cgp/config.toml` (or the path in `CGP_CONFIG`), or with environment variables named `CGP_` plus the setting's name in capitals. Lists in environment variables are comma-separated.

```toml
overview = ["load", "cpu", "memory", "swap", "interface"]
percentile = 95
network_datasize = "bits"
graph_type = "interactive"    # or "png", "svg"
socket = "unix:///var/run/collectd-unixsock"

[time_range]
default = 86400
uptime = 31536000

[overview_filter.interface]
pi = "eth0"
t = "if_octets"

[cat]
Mailservers = 'mail\d+'
Web = ["web1", "web2"]

# hosts in no category above: the first category whose plugins they have,
# otherwise cat_other
[cat_by_plugin]
"network devices" = ["iwinfo"]
```

```yaml
    environment:
      CGP_PERCENTILE: "95"
      CGP_OVERVIEW: load,cpu,memory,interface
```

Plugin JSON files in `/etc/cgp/plugin/` (`plugin_dir`) are merged over CGP's own, as `plugin/local/` was in the PHP CGP. `CGP_WORKERS` and `CGP_THREADS` set gunicorn's processes (2) and threads per process (8), `CGP_MAX_REQUESTS` how many requests a process serves before it's replaced (5000), and `PORT` its port (80).

Settings that aren't in the PHP CGP, to keep one graph from taking the host down:

| Setting | Default | What it does |
|---|---|---|
| `rrdtool_timeout` | `30` | Seconds before an rrdtool process is killed |
| `rrdtool_memory` | `1024` | Memory (address space) each rrdtool process may use, in MB; `0` for no limit |
| `rrdtool_jobs` | `4` | rrdtool processes running at once in each gunicorn process; others wait |
| `slow_seconds` | `5` | Requests and rrdtool runs taking longer are logged |

### Debugging

- `docker logs cgp` has every request, errors, and slow requests and rrdtool runs, with the files they read. `CGP_LOG_LEVEL=DEBUG` logs every rrdtool run with its time and output size.
- `docker exec cgp cgp-diag` lists the container's processes with their memory and CPU time.
- `docker exec cgp cgp-diag stacks` prints what each gunicorn process's threads are doing to `docker logs`, for one that is stuck or busy.
- `docker exec cgp cgp-diag <host> [plugin ...]` describes the RRD files of each graph (step, last update, archives) and times drawing it at every time range. For stacked graphs such as CPU states, it also says how far their total strays from flat, and which lines have gaps: a gap in one line drops every line stacked on it.

### Building and testing

- `./rebuild` builds, tests and publishes the image with [docker-image-refresh](https://gist.github.com/pedbarbosa/5a6ea23c8bcaf90f063eb0a082277d79), which runs `./test <image>` before tagging it `latest` and a dated tag, and prunes old dated tags. It first writes the commit to `cgp/REVISION`, for the page footer.
- `./rebuild --local` only builds `pedbarbosa/cgp:local` and runs `./test` on it; `./rebuild --local --compare` also compares it with the PHP CGP.
- `./test <image>` starts the image and checks it lists and graphs collectd data.
- `python -m pytest` runs the unit tests (`pip install -r requirements.txt pytest` first).
- `tests/compare-with-php <python image> [php image]` makes two days of collectd data (`tests/make_rrd_tree.py`) in both images and compares every page and graph (`tests/parity.py`).

The code, in `cgp/`:

| Module | What it does |
|---|---|
| `settings.py` | The `Settings` dataclass: defaults, `config.toml` and `CGP_*` variables |
| `collectd/` | collectd's data: the RRD tree (`DataDir`, `GraphId` naming a graph), plugin JSON (`GraphSpec`), `types.db` |
| `graphs/` | `build()` makes a graph for a `GraphId`; a module per kind (`default`, `stacked`, `io`, `uptime`, and `cores` for all CPU cores) gives both its rrdtool arguments and its chart series |
| `rrd/` | Running rrdtool with its limits, `rrdtool info` and `xport`, combining files with different steps, flushing collectd |
| `web/` | The Flask app: page and graph blueprints, request parameters, the index page's host cards |
| `diag.py` | `cgp-diag` |
| `static/js/` | The browser side, as ES modules: `chart.js` draws with uPlot; the others are live mode, theme, filter and times |

Two workflows publish the images:

- [Publish image](.github/workflows/publish.yml), on every push to `main`, daily, and by hand (`force` publishes regardless):
  1. Runs the unit tests.
  2. Publishes `latest` with `./rebuild` when the published image is out of date: new commits (other than docs, CI, tests and the compose example), a new `python` base image, or Debian package updates.
  3. Compares the new image with `pedbarbosa/cgp:php-dev`. A CGP change that isn't ported yet fails the run without holding up the image.
- [Publish PHP image](.github/workflows/publish-php.yml) builds the `php` branch: `php` daily when it's out of date (including new CGP commits), and `php-dev` from a CGP branch when run by hand. It's here because GitHub only runs scheduled workflows from the default branch.

Failures go to Slack. The workflows use the `DOCKERHUB_TOKEN` secret, a Docker Hub access token with Read, Write and Delete access so old tags can be pruned, and the `SLACK_WEBHOOK_URL` secret.

`requirements.txt` is compiled from `pyproject.toml` with `pip-compile --strip-extras`.

### Licence

CGP is distributed under the [GNU General Public License v3](LICENSE), and so is this rewrite, which includes CGP's plugin definitions and `types.db`. CGP was written by Pim van den Berg with contributions from many others. uPlot is MIT-licensed ([licence](cgp/static/vendor/uPlot.LICENSE)).
