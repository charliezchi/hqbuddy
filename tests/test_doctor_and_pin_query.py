import json
import subprocess
from pathlib import Path

import pytest

from hqbuddy import device, doctor, udev
from hqbuddy.__main__ import cmd_get_pin_bank, cmd_udev


def test_parse_verilog_io_ports_ansi_and_params(tmp_path):
    v = tmp_path / "top.v"
    v.write_text(
        "(* keep *) module top #(\n"
        "    parameter W = 4\n"
        ") (\n"
        "    input  wire [3:0] a, b, // shared range\n"
        "    output reg        clk,\n"
        "    input  wire [W-1:0] dyn,\n"
        "    output wire       done\n"
        ");\n"
        "endmodule\n",
        encoding="utf-8",
    )
    ports, unresolved = doctor._parse_verilog_io_ports([str(v)], "top")
    expected = sorted(
        ["a[0]", "a[1]", "a[2]", "a[3]", "b[0]", "b[1]", "b[2]", "b[3]", "clk", "done"]
    )
    assert ports == expected
    assert unresolved == 1


def test_parse_verilog_io_ports_non_ansi_and_comments(tmp_path):
    v = tmp_path / "top.v"
    v.write_text(
        "// input fake_comment;\n"
        "module top(a, b, c);\n"
        "  input [1:0] a;\n"
        "  /* output ghost; */ output b;\n"
        "  inout c;\n"
        "endmodule\n",
        encoding="utf-8",
    )
    ports, unresolved = doctor._parse_verilog_io_ports([str(v)], "top")
    assert ports == ["a[0]", "a[1]", "b", "c"]
    assert unresolved == 0


def test_duplicate_and_clock_complement_pure_checks():
    assert doctor._duplicate_ball_issues({"a": "A4", "b": "A4", "c": "B5"}) == [
        "multiple signals constrained to the same package ball: A4 (a, b)"
    ]
    assert doctor._duplicate_ball_issues({"a": "A4", "b": "B5"}) == []

    pins = {"clk": "J15", "spi": "H15", "ok": "G15"}
    pad = {"J15": "PT55A", "H15": "PT55B", "G15": "PT55C"}
    issues = doctor._clock_complement_issues(pins, {"clk"}, pad)
    assert len(issues) == 1
    assert "PHY-CHK-029" in issues[0] and "spi" in issues[0]
    assert doctor._clock_complement_issues(pins, {"clk", "spi"}, pad) == []


def _write_min_project(tmp_path: Path, top_v: str, upc_text: str, sdc_text: str) -> Path:
    (tmp_path / "top.v").write_text(top_v, encoding="utf-8")
    (tmp_path / "top.upc").write_text(upc_text, encoding="utf-8")
    (tmp_path / "top.sdc").write_text(sdc_text, encoding="utf-8")
    hqprj = tmp_path / "demo.hqprj"
    hqprj.write_text(
        "PROJ_NAME=demo\n"
        "TOP_MODULE=top\n"
        "FAMILY=SEAL\n"
        "DIE=SA5Z-50-D0\n"
        "SPEEDS=7\n"
        "PACKAGES=F484\n"
        "CONDITION=C\n"
        "DEVICE=7F484C\n"
        "FILE_TC=$WORK_DIR$top.sdc\n"
        "FILE_PC=$WORK_DIR$top.upc\n"
        "FILE_SRC=$WORK_DIR$top.v\n"
        "FILE_TIME=1\n"
        "FILE_TIME_CST=1\n"
        "FILE_TIME_CST=1\n",
        encoding="utf-8",
    )
    return hqprj


def _run_mocked_doctor(
    monkeypatch, capsys, tmp_path: Path, upc_entries: list, pad: dict
) -> tuple[int, dict]:
    hqprj = _write_min_project(
        tmp_path,
        "module top(input clk, input a, output b);\nendmodule\n",
        "placeholder\n",
        "create_clock -period 40 -waveform {0 20} [get_ports {clk}] -name {clk}\n",
    )
    monkeypatch.setattr(doctor.device_mod, "_get_valid_devices", lambda: ["SA5Z-50-D0-7F484C"])
    monkeypatch.setattr(doctor, "_clock_capable_balls", lambda *a, **k: pad)
    monkeypatch.setattr("hqbuddy.pincsv.parse_upc", lambda path: (upc_entries, []))
    monkeypatch.setattr("hqbuddy.launcher.require_hqfpga_version", lambda: {"hqfpga_path": "fake", "path": "fake"})
    monkeypatch.setattr("hqbuddy.launcher.side_session_cmd", lambda exe, tcl: ["fake", tcl])

    def fake_run(cmd, **kwargs):
        tcl_path = cmd[-1]
        content = Path(tcl_path).read_text(encoding="gbk", errors="replace")
        if "LOCCHK" in content:
            import re as _re

            m = _re.search(r"foreach b \{([^}]+)\}", content)
            balls = (m.group(1).split() if m else [])
            out = "".join(f"LOCCHK {b} 1\n" for b in balls).encode()
            return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr=b"")
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    code = 0
    try:
        doctor.run_doctor([str(hqprj), "--json"])
    except SystemExit as exc:
        code = int(exc.code or 0)
    out = capsys.readouterr().out
    return code, json.loads(out)


def test_doctor_flags_complement_duplicate_and_partial_upc(monkeypatch, capsys, tmp_path):
    entries = [
        {"signal": "clk", "ball": "J15"},
        {"signal": "a", "ball": "H15"},
        {"signal": "dup1", "ball": "G15"},
        {"signal": "dup2", "ball": "G15"},
    ]
    pad = {"J15": "PT55A", "H15": "PT55B", "G15": "PT55C"}
    code, report = _run_mocked_doctor(monkeypatch, capsys, tmp_path, entries, pad)
    assert code == 1 and report["pass"] is False
    fails = "\n".join(report["fail"])
    assert "PHY-CHK-029" in fails
    assert "same package ball: G15" in fails
    # b (output) is unconstrained -> BIT-11 warning
    warns = "\n".join(report["warn"])
    assert "BIT-11" in warns and "b" in warns


def test_doctor_clean_pins_pass(monkeypatch, capsys, tmp_path):
    entries = [
        {"signal": "clk", "ball": "J15"},
        {"signal": "a", "ball": "J16"},
        {"signal": "b", "ball": "G15"},
    ]
    pad = {"J15": "PT55A", "H15": "PT55B", "J16": "PT54D", "G15": "PT55C"}
    code, report = _run_mocked_doctor(monkeypatch, capsys, tmp_path, entries, pad)
    assert code == 0 and report["pass"] is True, report
    assert any("all 3 resolved top-level IO ports" in m for m in report["ok"])


def test_get_pin_banks_single_session_and_validation(monkeypatch):
    calls = []

    def fake_run(cmd, **kwargs):
        tcl_path = cmd[-1]
        calls.append(Path(tcl_path).read_text(encoding="gbk"))
        return subprocess.CompletedProcess(cmd, 0, stdout="BANK_ITEM A4 3\nBANK_ITEM J15 2\n", stderr="")

    monkeypatch.setattr("hqbuddy.launcher.require_hqfpga_version", lambda: {"hqfpga_path": "fake"})
    monkeypatch.setattr("hqbuddy.launcher.side_session_cmd", lambda exe, tcl: ["fake", tcl])
    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(device, "get_family_for_device", lambda part: "SEAL")

    out = device.get_pin_banks("SA5Z-50-D0-7F484C", ["A4", "J15", "A4"])
    assert out == {"A4": "3", "J15": "2"}
    assert len(calls) == 1 and "A4 J15" in calls[0]

    with pytest.raises(ValueError):
        device.get_pin_banks("SA5Z-50-D0-7F484C", ["A4; exit"])


def test_cmd_get_pin_bank_batch_json_and_legacy(monkeypatch, capsys):
    monkeypatch.setattr(device, "get_pin_banks", lambda part, pins: {p: "2" for p in pins})

    cmd_get_pin_bank(["A4", "J15", "-device", "SA5Z-50-D0-7F484C", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert data == {"device": "SA5Z-50-D0-7F484C", "banks": {"A4": "2", "J15": "2"}}

    cmd_get_pin_bank(["A4", "-device", "SA5Z-50-D0-7F484C"])
    assert capsys.readouterr().out.strip() == "Bank: 2"


def test_cmd_get_pin_bank_missing_pin_exits_nonzero_json(monkeypatch, capsys):
    monkeypatch.setattr(device, "get_pin_banks", lambda part, pins: {p: None for p in pins})
    with pytest.raises(SystemExit) as exc:
        cmd_get_pin_bank(["ZZ", "-device", "SA5Z-50-D0-7F484C", "--json"])
    assert exc.value.code == 1
    assert json.loads(capsys.readouterr().out)["banks"] == {"ZZ": None}


def test_udev_json_mode_writes_files_and_clean_stdout(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(udev.device, "get_family_for_device", lambda part: "SEAL")
    def fake_sections(family, part, sections, base):
        Path(base + "_pkg.txt").write_text("native text", encoding="utf-8")
        return {"pkg": "ignored native text"}

    monkeypatch.setattr(udev, "_run_hqfpga_sections", fake_sections)
    monkeypatch.setattr(udev, "_pkg_csv", lambda text: "IO,site,tile,bank,desc\nJ15,PIO,PT55A,2,IO\n")

    cmd_udev(["SA5Z-50-D0-7F484C", "--pkg", "-o", str(tmp_path), "--json"])
    out = capsys.readouterr().out
    data = json.loads(out)
    assert data["device"] == "SA5Z-50-D0-7F484C"
    assert data["pkg_pins"] == [
        {"pin": "J15", "site": "PIO", "tile": "PT55A", "bank": "2", "desc": "IO"}
    ]
    assert all(Path(p).is_file() and str(tmp_path) in p for p in data["files"])
