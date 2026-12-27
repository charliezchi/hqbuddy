import json
import os

import pytest

from hqbuddy import report

# Chinese filenames for compatibility fixtures (exact characters built from code points).
HEADER_NAME = chr(0x53C2) + chr(0x6570) + ".vh"  # parameter.vh
DESIGN_FILE = "C:/my rtl/" + chr(0x8BBE) + chr(0x8BA1) + ".v"  # design.v


def test_status_gui_header_and_scope(tmp_path, capsys):
    project = tmp_path / "test.hqprj"
    project.write_text("TOP_MODULE=top\nFILE_SRC=$WORK_DIR$top.v\n")
    (tmp_path / "top.v").touch()
    run = tmp_path / "hq_run"
    run.mkdir()
    header = tmp_path / HEADER_NAME
    header.touch()
    (run / ".dep_inc_V3.flist").write_text(f"$WORK_DIR${HEADER_NAME}\n1723345678\n", encoding="gbk")
    timing = run / "top_slack.rpt"
    timing.write_text("#  Analyze/report cross clock domain paths : No\n")
    os.utime(header, (2000000000, 2000000000))
    report.run_report(["status", str(project), "--json"])
    d = json.loads(capsys.readouterr().out)
    assert d["changed_files"] == [str(header)]
    assert d["valid_for_current_design"] is False
    assert d["missing_inputs"] == []
    assert d["latest_log"] is None and d["routing"] is None
    assert d["constraint_scope"] == dict(timing_files=[], cross_clock=False, unconstrained_io=None)


def test_native_route_and_newer_error(tmp_path, capsys):
    native = tmp_path / "hq_run" / ".hqbuddy"
    native.mkdir(parents=True)
    route = native / "route-123.log"
    route.write_text("Info: Round  0 : unrouted nets 0 , overused pins 0 .\nInfo: Done routing.\n")
    os.utime(route, (100, 100))
    log = tmp_path / "hqfpga.log"
    log.write_text(
        f"# Design Analysis\nERROR(SFE-E-21): {DESIGN_FILE}(2), syntax error.\n", encoding="gbk"
    )
    report.run_report(["errors", str(tmp_path), "--json"])
    d = json.loads(capsys.readouterr().out)
    assert d["errors"] == [
        dict(
            stage="analysis",
            code="SFE-E-21",
            file=DESIGN_FILE,
            line=2,
            log_line=2,
            message="syntax error.",
        )
    ]
    assert report.routing_report(tmp_path, None)["log"] == str(route)
    log.write_text("# Routing\n")
    with pytest.raises(ValueError):
        report.routing_report(tmp_path, None)


def test_incomplete_status(tmp_path, capsys):
    report.run_report(["status", str(tmp_path), "--json"])
    d = json.loads(capsys.readouterr().out)
    assert d["valid_for_current_design"] is None
    assert d["timing"] == dict(setup="UNKNOWN", hold="UNKNOWN")
    assert d["device"] is None
    with pytest.raises(SystemExit):
        report.run_report(["errors", str(tmp_path)])


@pytest.mark.parametrize("other", ["hq_run", "hq_tcl"])
def test_tied_log_evidence(tmp_path, capsys, other):
    native = tmp_path / other / ".hqbuddy"
    native.mkdir(parents=True)
    route = native / "route-12.log"
    route.write_text("Round 0: unrouted nets 6, overused pins 2\nERROR(E): top.v(12) abort\n")
    main = tmp_path / "hq_run/hqfpga.log"
    main.parent.mkdir(exist_ok=True)
    main.write_text("Round 0: unrouted nets 0, overused pins 0\nDone routing.\n")
    for path in (route, main):
        os.utime(path, (100, 100))
    report.run_report(["status", str(tmp_path), "--json"])
    data = json.loads(capsys.readouterr().out)
    assert data["routing"]["status"] == "unconfirmed"
    assert set(data["routing"]["ambiguous_logs"]) == {str(main), str(route)}
    assert data["latest_log"]["error_count"] == 1
    report.run_report(["errors", str(tmp_path), "--json"])
    error = json.loads(capsys.readouterr().out)["errors"][0]
    assert error["log"] == str(route) and error["line"] == 12
    report.run_report(["routing", str(tmp_path)])
    assert "Tied latest logs" in capsys.readouterr().out


def test_history_and_routing_fallback(tmp_path, capsys):
    native = tmp_path / ".hqbuddy"
    native.mkdir()
    route = native / "route-12.log"
    route.write_text("Round 0: unrouted nets 0, overused pins 0\nDone routing.\n")
    main = tmp_path / "hqfpga.log"
    main.write_text("FATAL(SYN): top.v(9) failed\n")
    os.utime(main, (100, 100))
    report.run_report(["status", str(tmp_path), "--json"])
    log = json.loads(capsys.readouterr().out)["latest_log"]
    assert log["error_count"] == 0 and log["older_error"]["log"] == str(main)
    assert log["older_error"]["error"]["line"] == 9
    os.utime(route, (90, 90))
    report.run_report(["status", str(tmp_path), "--json"])
    data = json.loads(capsys.readouterr().out)
    assert data["routing"]["status"] == "converged"
    assert data["routing"]["newer_logs"] == [str(main)]
    assert data["routing"]["freshness"] == "unknown"
    assert data["latest_log"]["error_count"] == 1
    for n in range(4):
        log = native / f"syn-{n}.log"
        log.touch()
        os.utime(log, (200 + n, 200 + n))
    report.run_report(["errors", str(tmp_path), "--json"])
    data = json.loads(capsys.readouterr().out)
    assert data["history_limited"] and data["older_error"] is None
