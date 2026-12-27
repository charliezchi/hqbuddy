import json
import os

import pytest

from hqbuddy import fsm, report
from hqbuddy.resources import parse_resources
from hqbuddy.rtl import options, setup

# Chinese vendor report labels (GBK-encoded in vendor output; exact characters preserved from hex).
VENDOR_PATH = bytes.fromhex("2a20c2b7beb620").decode("gbk")  # path header prefix
VENDOR_SLACK = bytes.fromhex("cab1bce4d3e0c1bf203a20").decode("gbk")  # timing slack label
VENDOR_START_LINE = bytes.fromhex("c6f0cabc203a2041205bcab1d6d33a20635d").decode(
    "gbk"
)  # start point line
VENDOR_END_LINE = bytes.fromhex("d6d5b5e3203a2042205bcab1d6d33a20635d").decode(
    "gbk"
)  # end point line
VENDOR_TYPE = bytes.fromhex("c0e0d0cd203a20").decode("gbk")  # path type label
VENDOR_SETUP = bytes.fromhex("bda8c1a228736574757029").decode("gbk")  # setup path kind
VENDOR_HOLD = bytes.fromhex("b1a3b3d628686f6c6429").decode("gbk")  # hold path kind


def slack(kind, value, number=1):
    return (
        f"*******\n{VENDOR_PATH}{number}\n*******\n{VENDOR_SLACK}{value} ps\n"
        f"{VENDOR_START_LINE}\n{VENDOR_END_LINE}\n{VENDOR_TYPE}{kind}\n"
    )


def test_gbk_partial_and_full(tmp_path):
    f = tmp_path / "top_slack.rpt"
    text = slack(VENDOR_SETUP, -2)
    f.write_text(text, encoding="gbk")
    d = report.report_digest(str(tmp_path), "top")
    assert d["status"] == {"setup": "FAIL", "hold": "UNKNOWN"}
    assert d["wns"]["hold_met"] is None
    f.write_text(text + slack(VENDOR_HOLD, 8, 2) + text, encoding="gbk")
    d = report.report_digest(str(tmp_path), "top")
    assert d["status"]["hold"] == "PASS" and d["wns"]["paths"] == 2
    assert d["wns"]["setup_ps"] == -2


def test_one_root_and_stale_input(tmp_path, capsys):
    project = tmp_path / "a.hqprj"
    project.write_text("TOP_MODULE=demo\nFILE_SRC=$WORK_DIR$demo.v\n")
    src = tmp_path / "demo.v"
    src.touch()
    old, new = tmp_path / "hq_tcl", tmp_path / "hq_run"
    old.mkdir()
    new.mkdir()
    freq = old / "fmax.rpt"
    freq.write_text("# FMAX Summary\n########\nSlowest clock : c\nMaximum frequency : 40 MHz\n")
    os.utime(freq, (1, 1))
    f = new / "demo_slack.rpt"
    f.write_text(slack(VENDOR_SETUP, 30))
    os.utime(f, (2, 2))
    report.run_report([str(project), "--json", "-paths", "1"])
    d = json.loads(capsys.readouterr().out)
    assert d["source"] == str(new) and d["files"]["fmax"] is None
    assert d["freshness"] == "stale" and str(src) in d["changed_files"]
    assert d["paths"][0]["type"] == "Setup"
    assert d["other_sources"] == [str(old)]


def test_per_clock_fmax_slowest_first(tmp_path):
    (tmp_path / "fmax.rpt").write_text("""# Clock  : a
# Minimum period : 4000 ps
# FMAX Summary
#############
Slowest clock : b
Minimum period : 10000 ps
Maximum frequency : 100 MHz
#############
a : 250.0 Mhz
b : 100.0 Mhz
""")
    rows = report._parse_fmax(str(tmp_path))
    assert [r["clock"] for r in rows] == ["b", "a"]
    assert rows[1]["period"] == "4000ps" and rows[1]["fmax"] == "250.0 MHz"


def test_fsm_order_and_different_widths(tmp_path, capsys):
    data = """.fromstates u/state[1] u/state[0]
.tostates u/state_0 u/state_1 u/state_2
.begin
01 100
11 010
.end
"""
    (tmp_path / "org_vs_imp.fsmap").write_text(data)
    fsm.run(["decode", "u", "100", "--project", str(tmp_path), "--json"])
    d = json.loads(capsys.readouterr().out)
    assert d["rtl"] == ["01"] and d["hardware_bits"][0] == "u/state_0"
    assert d["freshness"] == "unknown"
    with pytest.raises(ValueError):
        fsm.parse_fsm(data.replace("010", "10"))
    with pytest.raises(ValueError):
        fsm.parse_fsm(data.replace(".end", ""))


def test_hier_tables():
    simple = """| Name | LUT | Register |
| top | 12 | 9 |
|   gen.u(mod[1]) | 9 | 8 |
|     v(child) | 3 | 0 |
|   b(mod[2]) | 1 | 1 |
"""
    rows = parse_resources(simple)
    assert [r["path"] for r in rows] == ["top", "top.gen.u", "top.gen.u.v", "top.b"]
    detail = """| Hier Id | Name | LUT |
|  | device | 200 |
|  |        |     |
|  | top    | 12(3) |
| 0 |   u(mod) | 9(9) |
"""
    rows = parse_resources(detail)
    assert rows[0]["self_resources"] == {"LUT": 3}
    assert rows[0]["resources"] == {"LUT": 12}
    with pytest.raises(ValueError):
        parse_resources("")


def test_synthesis_input(tmp_path):
    p = tmp_path / "demo.hqprj"
    p.write_text(
        "FAMILY=SEAL\nDIE=SA5Z-30-D2\nPACKAGES=U256\nSPEEDS=8\nCONDITION=CI\n"
        "TOP_MODULE=top\nFILE_SRC=top.v\nRTL_3=false\nRTL_13=true\n"
    )
    (tmp_path / "top.v").touch()
    _, tcl = setup(options(["resources", str(p)]), synthesis=True)
    assert "SA5Z-30-D2-8U256CI" in tcl
    assert "rtl.set -fsm_opt off" in tcl
    assert tcl.endswith("design.tdomap -no_ioins")


def test_empty_report_unknown(tmp_path):
    data = report.report_digest(str(tmp_path), None)
    assert data["status"] == {"setup": "UNKNOWN", "hold": "UNKNOWN"}
    assert data["freshness"] == "unknown" and data["wns"] is None


def test_fsm_ambiguous_instance(tmp_path):
    block = ".fromstates u/{0}[0]\n.tostates u/{0}_0\n.begin\n0 1\n.end\n"
    (tmp_path / "org_vs_imp.fsmap").write_text(block.format("a") + block.format("b"))
    with pytest.raises(SystemExit):
        fsm.run(["decode", "u", "1", "--project", str(tmp_path)])


def test_path_details_units_and_chinese_endpoints():
    text = (
        slack(VENDOR_HOLD, 3)
        .replace(
            bytes.fromhex("c6f0cabc").decode("gbk"),  # start label
            bytes.fromhex("c6f0b5e3").decode("gbk"),  # origin label
        )
        .replace(
            bytes.fromhex("cab1d6d33a").decode("gbk"),  # clock label
            bytes.fromhex("bca4b7a2cab1d6d33a").decode("gbk"),  # launch clock label
        )
    )
    text += (
        "\n".join(
            [
                bytes.fromhex("cafdbeddc2b7beb6d1d3b3d9203d20312e32206e73").decode(
                    "gbk"
                ),  # data path delay = 1.2 ns
                bytes.fromhex("d7dcb5c4b5a5d4aad1d3b3d9203d20323030").decode(
                    "gbk"
                ),  # total cell delay = 200
                bytes.fromhex("d7dcb5c4c1accfdfd1d3b3d9203d20383430").decode(
                    "gbk"
                ),  # total wire delay = 840
                bytes.fromhex("c2dfbcadbcb6cafd203d2033").decode("gbk"),  # logic levels = 3
                bytes.fromhex("cab1d6d3c6abb2ee203d202d3130").decode("gbk"),  # clock skew = -10
            ]
        )
        + "\n"
    )
    r = report._slack_records(text, detail=True)[0]
    assert r["from"] == "A" and r["launch_clock"] == "c"
    assert r["wire_pct"] == 70 and r["data_ps"] == 1200
    assert r["logic_levels"] == 3 and r["clock_skew_ps"] == -10


def test_placement_fallback_and_empty_flags(tmp_path):
    from hqbuddy.ioreg import io_report

    rpt = tmp_path / "res_place.rpt"
    rpt.write_text("""| Port Name | Direction | Pin Location | IO Standard | Bank | VCCIO | DRIVE | SLEWRATE | PULLMODE | In | Out | Tri |
| spi | INPUT | B7 | LVCMOS33 | 1 | 3.3 | | | NONE | registered | | |
""")
    os.utime(rpt, (1, 1))
    xml = tmp_path / "_place.xml"
    xml.write_text("<rpt></broken>")
    data = io_report(tmp_path, None)
    assert data["skipped"] == [str(xml)]
    assert data["ports"][0]["ioreg"] == {"in": "registered", "out": None, "tri": None}
    header_cells = bytes.fromhex(
        "b6cbbfdac3fb20b7bdcff220cebbd6c320b1ead7bc2042616e6b20564343494f20496e204f757420547269"
    ).decode("gbk")  # vendor report header labels
    xml.write_text(
        "<rpt><sec><tbl><cols>"
        + "".join("<c>" + k + "</c>" for k in header_cells.split())
        + "</cols><r><v>tx</v><v>OUTPUT</v><v>A1</v><v>LVDS</v><v>3</v>"
        "<v>2.5</v><v/><v>registered</v><v/></r></tbl></sec></rpt>",
        encoding="gbk",
    )
    row = io_report(tmp_path, None)["ports"][0]
    assert row["port"] == "tx" and row["ioreg"]["out"] == "registered"


def test_view_resources_opt_in(tmp_path):
    from hqbuddy.rtl import query

    p = tmp_path / "test.hqprj"
    p.write_text("TOP_MODULE=design\n")
    report_file = tmp_path / "hier.rpt"
    report_file.write_text("| Name | LUT |\n| design | 12 |\n")
    data = dict(top="design", modules={"design": dict(children={}, params={})}, warnings=[])
    a = options(
        ["view", "--from-report", str(report_file), "-o", str(tmp_path / "view.html"), str(p)]
    )
    query(data, a)
    assert data["resource_report"]["rows"][0]["resources"] == {"LUT": 12}
    report_file.write_text("| Name | LUT |\n| different | 12 |\n")
    with pytest.raises(ValueError):
        query(data, a)
    assert not options(["view"]).resources


def test_newest_timing_files_and_units(tmp_path):
    old = tmp_path / "top_slack.rpt"
    old.write_text(slack(VENDOR_SETUP, 20))
    freq = tmp_path / "fmax.rpt"
    freq.touch()
    for path in (old, freq):
        os.utime(path, (1, 1))
    (tmp_path / "final_ta.rpt").write_text(slack(VENDOR_SETUP, -10))
    (tmp_path / "pl_ta.rpt").write_text(
        "# FMAX Summary\n########\nSlowest clock : c\nMinimum period : 2.5 ns\n"
        "Maximum frequency : 0.4 GHz\nd : 500000 KHz\n"
    )
    d = report.report_digest(str(tmp_path), "top", n_paths=1)
    assert d["status"]["setup"] == "FAIL" and d["paths"][0]["slack_ps"] == -10
    assert d["fmax"][0]["fmax_mhz"] == "0.4 GHz"
    assert [(r["frequency_mhz"], r["period_ps"]) for r in d["fmax"]] == [(400, 2500), (500, None)]


def test_incomplete_paths_and_equal_inputs(tmp_path):
    project = tmp_path / "a.hqprj"
    project.write_text("TOP_MODULE=top\n")
    f = tmp_path / "top_slack.rpt"
    f.write_text("*******\n* Path 1\n*******\nSlack : 50 ps\nType : Setup\nFrom :\nTo : b\n")
    for path in (f, project):
        os.utime(path, (10, 10))
    d = report.report_digest(str(tmp_path), "top", n_paths=1)
    assert d["wns"] is None and not d["paths"] and d["incomplete_paths"] == 1
    assert d["freshness"] == "unknown" and not d["changed_files"]
    assert d["artifacts"]["slack"]["equal_mtime_inputs"] == [str(project)]


def test_tied_roots_withhold_results(tmp_path):
    roots = [tmp_path / "hq_tcl", tmp_path / "hq_run"]
    for root, value in zip(roots, [25, -5]):
        root.mkdir()
        f = root / "top_slack.rpt"
        f.write_text(slack(VENDOR_SETUP, value))
        os.utime(f, (10, 10))
    d = report.report_digest(str(tmp_path), "top", n_paths=1)
    assert d["ambiguous_sources"] == list(map(str, roots))
    assert d["status"]["setup"] == "UNKNOWN" and d["wns"] is None
    assert not d["paths"] and not any(d["files"].values())


def test_same_directory_ties_are_scoped_to_family(tmp_path, capsys):
    paths = [tmp_path / name for name in ("top_slack.rpt", "final_ta.rpt", "fmax.rpt")]
    paths[0].write_text(slack(VENDOR_SETUP, 25))
    paths[1].write_text(slack(VENDOR_HOLD, -5))
    paths[2].write_text("# FMAX Summary\n########\nSlowest clock : c\nMaximum frequency : 40 MHz\n")
    for path in paths:
        os.utime(path, (10, 10))
    d = report.report_digest(str(tmp_path), "top", n_paths=2)
    assert d["ambiguous_files"] == {"slack": list(map(str, paths[:2]))}
    assert d["freshness"] == "unknown" and d["ambiguous_sources"] == []
    assert d["files"]["slack"] is None and not d["paths"] and d["wns"] is None
    assert d["status"] == {"setup": "UNKNOWN", "hold": "UNKNOWN"}
    assert d["fmax"][0]["frequency_mhz"] == 40
    report.run_report([str(tmp_path)])
    assert "Tied latest slack reports" in capsys.readouterr().out
    for name in ("pl_ta.rpt", "res_place.rpt", "ratio.rpt"):
        path = tmp_path / name
        path.touch()
        os.utime(path, (10, 10))
    os.utime(paths[1], (11, 11))
    d = report.report_digest(str(tmp_path), "top")
    assert set(d["ambiguous_files"]) == {"fmax", "util"}
    assert not d["fmax"] and d["util"] is None and d["status"]["hold"] == "FAIL"
    report.run_report(["clocks", str(tmp_path), "--json"])
    assert json.loads(capsys.readouterr().out)["ambiguous_files"] == d["ambiguous_files"]
