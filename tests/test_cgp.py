"""Unit tests for the parts of CGP that don't need rrdtool."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from cgp import rrd
from cgp.collectd import FILE_RE, GraphId, PluginSpecs, TypesDB, natural_key
from cgp.context import Context
from cgp.graphs import build, colors, default_title, listed, title
from cgp.graphs.format import number, parse_format, y_limits
from cgp.settings import Settings
from cgp.web.hosts import categorize, cpu_used
from cgp.web.params import GraphLink, valid_params


@pytest.fixture
def settings(tmp_path):
    return Settings.load({"CGP_CONFIG": str(tmp_path / "none.toml"), "CGP_DATADIR": str(tmp_path / "rrd"),
                          "CGP_PLUGIN_DIR": str(tmp_path / "plugins")})


def make_context(settings, **changes) -> Context:
    return Context.create(dataclasses.replace(settings, **changes))


@pytest.fixture
def context(settings):
    return make_context(settings)


def touch(root: Path, *paths: str) -> None:
    for p in paths:
        path = root / p
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()


# --- collectd's files ---

def test_names_sort_numbers_by_value():
    assert sorted(["cpu-10", "cpu-2", "cpu-1", "NMI"], key=natural_key) == ["NMI", "cpu-1", "cpu-2", "cpu-10"]


@pytest.mark.parametrize("path, expected", [
    ("load/load.rrd", ("load", "", "", "load", "")),
    ("cpu-0/cpu-idle.rrd", ("cpu", "", "0", "cpu", "idle")),
    ("df-mnt-data/df_complex-free.rrd", ("df", "", "mnt-data", "df_complex", "free")),
    ("varnish-default-backend/total_requests-received.rrd",
     ("varnish", "default", "backend", "total_requests", "received")),
    ("smart-sda/smart_attribute-airflow-temperature-celsius.rrd",
     ("smart", "", "sda", "smart_attribute", "airflow-temperature-celsius")),
])
def test_file_names(path, expected):
    m = FILE_RE.fullmatch(path)
    assert (m["plugin"], m["category"] or "", m["plugin_instance"] or "", m["type"], m["type_instance"] or "") \
        == expected


def test_plugins_and_graph_grouping(context):
    touch(context.settings.datadir,
          "mc/load/load.rrd", "mc/cpu-0/cpu-idle.rrd", "mc/cpu-0/cpu-user.rrd", "mc/cpu-10/cpu-idle.rrd",
          "mc/cpu-2/cpu-idle.rrd", "mc/vmem/vmpage_io-memory.rrd", "mc/vmem/vmpage_io-swap.rrd",
          "mc/smart-sda/smart_temperature.rrd", "mc/smart-sdb/smart_temperature.rrd",
          "mc/stray.rrd", "notahost.txt")
    datadir, specs = context.datadir, context.specs
    assert datadir.hosts() == ["mc"]
    assert datadir.plugins("mc") == ["cpu", "load", "smart", "vmem"]
    # type instances share a graph; plugin instances sort numerically
    assert [g.plugin_instance for g in datadir.graphs("mc", "cpu", specs)] == ["0", "2", "10"]
    # vmem's vmpage_io keeps a graph per type instance
    assert [g.type_instance for g in datadir.graphs("mc", "vmem", specs)] == ["memory", "swap"]
    # smart merges its disks into one graph per type
    assert datadir.graphs("mc", "smart", specs) == [GraphId("mc", "smart", "smart_temperature")]


def test_new_files_are_graphed_at_once(context):
    touch(context.settings.datadir, "mc/load/load.rrd")
    assert context.datadir.plugins("mc") == ["load"]
    # within the host scan's cache time
    touch(context.settings.datadir, "mc/disk-sda/disk_io_time.rrd", "mc/disk-sda/disk_octets.rrd")
    graph = build(context, GraphId("mc", "disk", "disk_io_time", plugin_instance="sda"))
    assert [f.path.name for f in graph.files] == ["disk_io_time.rrd"]


def test_host_dir_stays_inside_datadir(context):
    touch(context.settings.datadir, "mc/load/load.rrd")
    datadir = context.datadir
    assert datadir.host_dir("mc")
    assert datadir.host_dir("..") is None
    assert datadir.host_dir(".") is None
    assert datadir.files("..") == []


def test_local_plugin_json_overrides(settings):
    settings.plugin_dir.mkdir()
    (settings.plugin_dir / "load.json").write_text(
        '{"load": {"title": "Load {{HOST}}", "legend": {"shortterm": {"color": "123456"}}}}')
    spec = PluginSpecs(settings).spec("load", "load")
    assert spec.title == "Load {{HOST}}"
    # merged over CGP's own load.json, keeping its other settings
    assert spec.legend["shortterm"].label == " 1 min" and spec.legend["shortterm"].color == "123456"
    assert spec.legend_format == "%.2lf"


def test_typesdb_falls_back_to_cgps_copy(settings):
    types = TypesDB(dataclasses.replace(settings, typesdb=[Path("/nonexistent/types.db")]))
    assert types.data_sources("load") == ["shortterm", "midterm", "longterm"]
    assert types.data_sources("if_octets") == ["rx", "tx"]
    assert types.data_sources("nonexistent") is None


# --- graphs ---

def test_stacked_graph_lines_and_colours(context):
    touch(context.settings.datadir, *[f"mc/cpu-0/cpu-{s}.rrd" for s in ("system", "idle", "user", "steal")])
    graph = build(context, GraphId("mc", "cpu", "cpu", plugin_instance="0"))
    assert graph.kind == "stacked"
    assert graph.title == "CPU-0 usage on mc"
    # the legend's order comes from cpu.json
    assert [line.key for line in graph.lines] == ["idle", "user", "system", "steal"]
    args = graph.rrd_args()
    assert args[:4] == ["-u", "100", "-l", "0"]
    assert f"AREA:area_0#{colors.faded('e8e8e8')}" in args
    # each area adds the ones above it, defined before it
    assert args.index("CDEF:area_3=pct_3") < args.index("CDEF:area_2=pct_2,area_3,ADDNAN")
    assert "LINE1:area_1#0000ff:User  " in args


CPU_STATES = ("idle", "user", "system", "wait")


def test_all_cores_graph_comes_first_and_alone_on_the_overview(context):
    touch(context.settings.datadir, *[f"mc/cpu-{c}/cpu-{s}.rrd" for c in (0, 1, 10) for s in CPU_STATES],
          *[f"one/cpu-0/cpu-{s}.rrd" for s in CPU_STATES])
    cores = GraphId("mc", "cpu", "cores")
    assert listed(context, "mc", "cpu") == [cores, *(GraphId("mc", "cpu", "cpu", plugin_instance=c)
                                                    for c in ("0", "1", "10"))]
    assert listed(context, "mc", "cpu", overview=True) == [cores]
    # one core: nothing to add
    assert listed(context, "one", "cpu", overview=True) == [GraphId("one", "cpu", "cpu", plugin_instance="0")]


def test_all_cores_graph_draws_each_cores_usage_and_their_average(context):
    touch(context.settings.datadir, *[f"mc/cpu-{c}/cpu-{s}.rrd" for c in (0, 1) for s in CPU_STATES])
    graph = build(context, GraphId("mc", "cpu", "cores"))
    assert graph.title == "CPU usage on mc"
    assert [line.label for line in graph.lines] == ["CPU 0", "CPU 1"]
    args = graph.rrd_args()
    assert "CDEF:avg_total_0=avg_idle_0,avg_system_0,ADDNAN,avg_user_0,ADDNAN,avg_wait_0,ADDNAN" in args
    assert "CDEF:avg_0=avg_total_0,avg_idle_0,-,avg_total_0,/,100,*" in args
    assert "CDEF:avg_all=avg_0,avg_1,+,2,/" in args
    assert args[-5].startswith("LINE2:avg_all#000000:Average")
    # computed from the same definitions in Python, for files with different steps
    columns = {"avg_idle_0": [75.0, None], "avg_user_0": [25.0, 50.0], "avg_system_0": [None, 0.0],
               "avg_wait_0": [0.0, 0.0]}
    total = rrd.compile_rpn("avg_idle_0,avg_user_0,ADDNAN,avg_system_0,ADDNAN,avg_wait_0,ADDNAN")(columns, 2)
    busy = rrd.compile_rpn("avg_total_0,avg_idle_0,-,avg_total_0,/,100,*")({**columns, "avg_total_0": total}, 2)
    # unknown, rather than 100% busy, when idle is unknown
    assert busy == [25.0, None]


def test_cpu_states_are_drawn_as_shares_of_their_total(context):
    touch(context.settings.datadir, *[f"mc/cpu-0/cpu-{s}.rrd" for s in CPU_STATES])
    graph = build(context, GraphId("mc", "cpu", "cpu", plugin_instance="0"))
    assert graph.normalise and graph.vertical == "Percent"
    args = graph.rrd_args()
    assert "CDEF:avg_total=avg_0,avg_1,ADDNAN,avg_2,ADDNAN,avg_3,ADDNAN" in args
    assert "CDEF:pct_0=avg_0,100,*,avg_total,/" in args
    assert "CDEF:area_3=pct_3" in args and "GPRINT:pct_0:AVERAGE:%5.1lf%% Avg," in args
    # the kernel's states add up to 98.5 here, and wait is unknown in the second row
    columns = {"avg_0": [70.0, 60.0], "avg_1": [20.0, 30.0], "avg_2": [7.5, 8.5], "avg_3": [1.0, None]}
    total = rrd.compile_rpn("avg_0,avg_1,ADDNAN,avg_2,ADDNAN,avg_3,ADDNAN")(columns, 2)
    shares = [rrd.compile_rpn(f"avg_{i},100,*,avg_total,/")({**columns, "avg_total": total}, 2) for i in range(4)]
    assert [round(sum(v or 0 for v in row), 9) for row in zip(*shares, strict=True)] == [100.0, 100.0]
    # other stacked graphs keep their units
    touch(context.settings.datadir, "mc/memory/memory-used.rrd", "mc/memory/memory-free.rrd")
    assert not build(context, GraphId("mc", "memory", "memory")).normalise


def test_merged_instances_name_lines_after_disks(context):
    touch(context.settings.datadir, "mc/smart-sda/smart_temperature.rrd", "mc/smart-sdb/smart_temperature.rrd")
    graph = build(context, GraphId("mc", "smart", "smart_temperature"))
    assert graph.merged
    assert [line.key for line in graph.lines] == ["sda", "sdb"]
    assert graph.title == "Disk temperature on mc"


def test_io_graph_with_percentile_and_negative_io(context):
    touch(context.settings.datadir, "mc/interface-eth0/if_octets.rrd")
    ctx = make_context(context.settings, percentile=95, negative_io=True, network_datasize="bits")
    graph = build(ctx, GraphId("mc", "interface", "if_octets", plugin_instance="eth0"))
    args = graph.rrd_args()
    assert "-v" in args and args[args.index("-v") + 1] == "Bits per second"
    assert "CDEF:avg_0=avg_0_raw,8,*" in args
    assert "CDEF:avg_neg_1=avg_1,-1,*" in args
    # below the axis, the 95th percentile is the 5th of the negated values
    assert "VDEF:pct_neg_1=avg_neg_1,5,PERCENT" in args
    assert "LINE1:avg_neg_1#00b000:Transmit" in args
    # no overlap area when the second line is below the axis
    assert not any(a.startswith("AREA:overlap") for a in args)
    series = graph.series()
    assert [s.label for s in series][-2:] == ["95th percentile Receive", "95th percentile Transmit"]


def test_unsupported_type_has_no_graph(context):
    context.settings.plugin_dir.mkdir()
    (context.settings.plugin_dir / "foo.json").write_text('{"bar": {"type": "none"}}')
    assert build(context, GraphId("mc", "foo", "bar")) is None


def test_titles(context):
    assert default_title(GraphId("h", "load", "load")) == "load"
    assert default_title(GraphId("h", "disk", "disk_ops", plugin_instance="sda")) == "disk disk_ops (sda)"
    # the aggregation plugin's graphs use the aggregated plugin's JSON
    assert title(context, GraphId("mc", "aggregation", "cpu", plugin_instance="cpu-sum")) == "CPU-sum usage on mc"


def test_colours():
    assert colors.faded("0000ff") == "bfbfff"
    assert colors.faded("zzz") == "bfbfbf"
    assert colors.rainbow(1) == ["ff0000"]
    # red, then round the hue wheel to orange
    assert colors.rainbow(3) == ["ff0000", "00bfff", "ff8000"]


def test_numbers_for_rrdtool():
    assert number(0.0000115740740741) == "0.000011574074074"
    assert number(8) == "8"
    assert rrd.escape("C:\\x:y") == "C\\:\\\\x\\:y"


@pytest.mark.parametrize("fmt, base, expected", [
    ("%5.1lf%s", None, {"decimals": 1, "si": True, "base": 1000, "prefix": "", "suffix": ""}),
    ("%5.1lf%sB", 1024, {"decimals": 1, "si": True, "base": 1024, "prefix": "", "suffix": "B"}),
    ("%5.1lf%%", None, {"decimals": 1, "si": False, "base": 1000, "prefix": "", "suffix": "%"}),
    ("%.2lf", None, {"decimals": 2, "si": False, "base": 1000, "prefix": "", "suffix": ""}),
])
def test_parse_format(fmt, base, expected):
    assert parse_format(fmt, base) == expected


def test_y_limits():
    assert y_limits(["-u", "100", "-l", "0"]) == {"min": 0.0, "max": 100.0, "rigid": False, "log": False}
    assert y_limits(["--rigid", "--lower-limit=5"])["min"] == 5.0


# --- settings and requests ---

def test_settings_from_toml_and_environment(tmp_path):
    toml = tmp_path / "config.toml"
    toml.write_text('overview = ["load"]\n[time_range]\nload = 3600\n[cat]\nWeb = ["web1"]\n')
    s = Settings.load({"CGP_CONFIG": str(toml), "CGP_PERCENTILE": "95", "CGP_SHOWMEM": "false",
                       "CGP_DATADIR": "/srv/rrd/", "CGP_OVERVIEW": "load, cpu"})
    assert s.percentile == 95
    assert s.showmem is False
    assert s.datadir == Path("/srv/rrd")
    assert s.overview == ["load", "cpu"]
    assert s.time_range == {"default": 86400, "uptime": 31536000, "load": 3600}
    assert s.cat == {"Web": ["web1"]}
    assert s.max_width == 2000
    assert Settings.load({"CGP_CONFIG": str(toml), "CGP_PERCENTILE": "false"}).percentile is None


def test_toml_replaces_the_plugin_categories(tmp_path):
    toml = tmp_path / "config.toml"
    toml.write_text('[cat_by_plugin]\nrouters = ["conntrack"]\n')
    assert Settings.load({"CGP_CONFIG": str(toml)}).cat_by_plugin == {"routers": ["conntrack"]}


def test_request_parameters_are_validated():
    assert valid_params({"h": "mc", "p": "load", "t": "load", "s": "86400", "x": "500"}) == \
        {"h": "mc", "p": "load", "t": "load", "s": "86400", "x": "500"}
    assert valid_params({"h": "../etc", "p": "lo/ad", "s": "1d", "pi": "sda 1", "junk": "x"}) == {"pi": "sda 1"}
    assert valid_params({"h": "mc;rm", "t": ""}) == {}


def test_graph_ids_and_links():
    g = GraphId.from_query({"h": "my host", "p": "disk", "pi": "sda", "t": "disk_octets", "s": "60"})
    assert g == GraphId("my host", "disk", "disk_octets", plugin_instance="sda")
    assert g.query() == {"h": "my host", "p": "disk", "pi": "sda", "t": "disk_octets"}
    link = GraphLink(g, 3600, "Disk")
    assert link.query == "h=my+host&p=disk&pi=sda&t=disk_octets&s=3600"
    assert link.detail == "/host/my%20host/disk/disk_octets?pi=sda&s=3600"


# --- index page ---

def test_hosts_without_a_category_are_grouped_by_plugin(settings):
    plugins = {"web1": ["cpu", "load"], "web2": ["load"], "gw": ["cpu", "iwinfo"], "ap": ["iwinfo"], "db": ["df"]}
    assert categorize(settings, list(plugins), plugins.get) == [
        ("servers", ["web1", "web2", "db"]), ("network devices", ["gw", "ap"])]
    settings = dataclasses.replace(settings, cat={"Web": "^web"}, cat_by_plugin={"wifi": "iwinfo"}, cat_other="")
    assert categorize(settings, list(plugins), plugins.get) == [
        ("Web", ["web1", "web2"]), ("uncategorized", ["db"]), ("wifi", ["gw", "ap"])]


def test_cpu_used_skips_rows_still_unknown():
    # two CPUs' user and idle, 10s rows; the last row isn't written yet and
    # "steal" is never known
    x = rrd.Xport(start=0, end=90, step=10, timestamps=list(range(10, 100, 10)), columns={
        "u0": [50, 50, 50, 50, 10, 10, 30, 30, None],
        "i0": [50, 50, 50, 50, 90, 90, 70, 70, None],
        "u1": [0, 0, 0, 0, 20, 20, 20, 20, 20],
        "i1": [100, 100, 100, 100, 80, 80, 80, 80, None],
        "steal": [None] * 9,
    })
    # the minute ending at 80: rows 30 to 80
    used = (50 + 50 + 10 + 10 + 30 + 30) + (0 + 0 + 20 + 20 + 20 + 20)
    assert cpu_used(x, ["i0", "i1"]) == pytest.approx(100 * used / 1200)
    assert cpu_used(x, []) is None
    assert cpu_used(rrd.Xport(0, 10, 10, [10], {"u0": [None], "i0": [None]}), ["i0"]) is None


# --- rrdtool ---

def test_rrdtool_limits_from_environment(tmp_path):
    s = Settings.load({"CGP_CONFIG": str(tmp_path / "none.toml"), "CGP_RRDTOOL_MEMORY": "0",
                       "CGP_RRDTOOL_TIMEOUT": "10"})
    assert (s.rrdtool_memory, s.rrdtool_timeout, s.rrdtool_jobs) == (0, 10, 4)


def test_rrdtool_commands_are_described_for_logs():
    args = ["xport", "-s", "e-86400", "-e", "now", "-m", "500",
            r"DEF:avg_1=/rrd/r/ping/ping-2606\:4700\:\:1111.rrd:value:AVERAGE",
            r"DEF:min_1=/rrd/r/ping/ping-2606\:4700\:\:1111.rrd:value:MIN", "XPORT:avg_1:avg_1"]
    assert rrd.describe(args) == "xport -s e-86400 -e now -m 500 1 file(s): /rrd/r/ping/ping-2606:4700::1111.rrd"


def test_rrdtool_failures_raise(settings):
    with pytest.raises(rrd.RRDError, match="exited 1"):
        rrd.run(dataclasses.replace(settings, rrdtool="/bin/false"), ["info", "x.rrd"])
    with pytest.raises(rrd.RRDError):
        rrd.run(dataclasses.replace(settings, rrdtool="/no/such/rrdtool"), ["info", "x.rrd"])


def test_rrdtool_info_is_parsed():
    text = 'filename = "x.rrd"\nstep = 10\nlast_update = 1700000000\nds[value].last_ds = "0.5"\n' \
           'ds[other].last_ds = "U"\nrra[0].cf = "AVERAGE"\nrra[0].rows = 1200\nrra[0].pdp_per_row = 1\n' \
           'rra[1].cf = "MAX"\nrra[1].rows = 100\nrra[1].pdp_per_row = 6\n'
    info = rrd.RRDInfo.parse(text)
    assert (info.step, info.last_update) == (10, 1700000000)
    assert info.last_ds == {"value": 0.5, "other": None}
    assert info.rras == [rrd.RRA("AVERAGE", 1, 1200), rrd.RRA("MAX", 6, 100)]


# --- RRD files with different steps ---

def test_definitions_are_parsed_with_escaped_colons():
    d = rrd.Def.parse(r"DEF:avg_1=/rrd/r/ping/ping-2606\:4700\:\:1111.rrd:value:AVERAGE")
    assert d[:4] == ("avg_1", "/rrd/r/ping/ping-2606:4700::1111.rrd", "value", "AVERAGE")


def test_rpn_follows_rrdtool_for_unknown_values():
    cols = {"a": [1.0, None, 2.0, None], "b": [3.0, 4.0, None, None]}
    assert rrd.compile_rpn("a,b,ADDNAN")(cols, 4) == [4.0, 4.0, 2.0, None]
    assert rrd.compile_rpn("a,b,+")(cols, 4) == [4.0, None, None, None]
    assert rrd.compile_rpn("a,-8,*")(cols, 4) == [-8.0, None, -16.0, None]
    assert rrd.compile_rpn("a,86400,/")(cols, 1) == [1 / 86400]
    assert rrd.compile_rpn("a,0,/")(cols, 1) == [None]
    # the I/O graphs' overlap: the smaller of two values
    assert rrd.compile_rpn("a,b,LT,a,b,IF")(cols, 2) == [1.0, 4.0]
    # anything else makes xport fall back to rrdtool's own export
    with pytest.raises(rrd.Unsupported):
        rrd.compile_rpn("a,b,TREND")(cols, 1)
    with pytest.raises(rrd.Unsupported):
        rrd.compile_rpn("a,{b}")


def test_finer_rows_are_consolidated_into_coarser_ones():
    x = rrd.Xport(start=0, end=60, step=10, timestamps=[10, 20, 30, 40, 50, 60],
                  columns={"min_a": [5, 3, 4, 9, None, 8], "max_a": [5, 3, 4, 9, None, 8],
                           "avg_a": [1, 2, 3, None, None, None]})
    out = rrd.resample(x, [30, 60], 30, {"min_a": "MIN", "max_a": "MAX", "avg_a": "AVERAGE"})
    assert out.timestamps == [30, 60] and out.step == 30
    assert out.columns == {"min_a": [3, 8], "max_a": [5, 9], "avg_a": [2.0, None]}


def test_footer_revision_from_environment_or_file(monkeypatch, tmp_path):
    from cgp import web
    monkeypatch.setattr(web, "PACKAGE_DIR", tmp_path)
    monkeypatch.delenv("CGP_REVISION", raising=False)
    assert web._revision() == "dev"
    (tmp_path / "REVISION").write_text("0123456789abcdef0123456789abcdef01234567\n")
    assert web._revision() == "0123456789abcdef0123456789abcdef01234567"
    monkeypatch.setenv("CGP_REVISION", "abc1234")
    assert web._revision() == "abc1234"
