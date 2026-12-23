"""Offline tests for schematic validation and UPC safeguards."""

import json

import pytest

from hqbuddy import ddrcheck as ddr
from hqbuddy import ddrreport
from hqbuddy.ddrreport import run_ddrcheck


@pytest.fixture
def board(tmp_path, monkeypatch):
    def fake_pdf(html, target):
        assert "PIN REVIEW" in html and "DDR_DQS0N" in html
        target.write_bytes(b"%PDF-1.7")

    monkeypatch.setattr(ddrreport, "_write_pdf", fake_pdf)
    path = tmp_path / "board.csv"
    names = [f"D{i}" for i in range(8)] + ["DM0", "DQS0P", "DQS0N"]
    db = {}
    lines = ["Signal,Pin,Bank,Port"]
    for i, name in enumerate(names):
        pin = f"A{i + 1}"
        db[pin] = dict(
            bank="10", group=3, resource="BDQS0_0", polarity=name[-1] if "DQS" in name else None
        )
        lines.append(f"DDR_{name},{pin},B10," + (f"dq[{i}]" if i < 8 else ""))
    path.write_text("\n".join(lines), encoding="utf-8-sig")
    monkeypatch.setattr(ddr, "load_device", lambda _: db)
    return path, db


def test_export(board, tmp_path):
    path, db = board
    args = [str(path), "-device", ddr.PART, "-export_upc", "-o", str(tmp_path)]
    run_ddrcheck(args)
    assert (tmp_path / "ddr_check.pdf").exists()
    upc = tmp_path / "ddr_pins.upc"
    text = upc.read_text()
    assert text.count("phycst.pin.set") == 10
    assert "{dq[0]} A1" in text and "{DDR_DM0} A9" in text
    assert "DQS0N" not in text and "-attr" not in text
    assert "Download UPC" in (tmp_path / "ddr_check.html").read_text(encoding="utf-8")
    upc.write_text("preserve")
    with pytest.raises(SystemExit):
        run_ddrcheck(args)
    assert upc.read_text() == "preserve"


@pytest.mark.parametrize("pin", ["A1", "A9", "A10", "A11"])
def test_cross_group(board, tmp_path, pin):
    path, db = board
    db[pin].update(resource="BDQS0_1", group=2)
    with pytest.raises(SystemExit) as exc:
        run_ddrcheck([str(path), "-device", ddr.PART, "-export_upc", "-o", str(tmp_path)])
    assert exc.value.code == 1
    assert (tmp_path / "ddr_check.pdf").exists()
    assert not (tmp_path / "ddr_pins.upc").exists()
    assert "Download UPC" not in (tmp_path / "ddr_check.html").read_text(encoding="utf-8")
    assert json.loads((tmp_path / "ddr_check.json").read_text())["status"] == "FAIL"


def test_fail_closed(board):
    path, db = board
    rows = ddr.read_csv(path)
    for change in (dict(pin="A2"), dict(pin="X9"), dict(declared="9"), dict(signal="unknown")):
        assert ddr.check([dict(rows[0], **change), *rows[1:]], db)["status"] == "FAIL"
    for subset in ([], rows[:-1], rows[:8] + rows[9:]):
        assert ddr.check(subset, db)["status"] == "FAIL"
    db["A11"]["polarity"] = "P"
    assert ddr.check(rows, db)["status"] == "FAIL"


def test_unsafe_or_duplicate_port(board):
    path, db = board
    rows = ddr.read_csv(path)
    for port in ("dq[1]", "a};exit;#"):
        rows[0]["port"] = port
        result = ddr.check(rows, db)
        assert result["status"] == "PASS"
        with pytest.raises(ValueError):
            ddr.positions(result)


def test_headers(tmp_path):
    run_ddrcheck(["-template", "-o", str(tmp_path)])
    path = tmp_path / "ddr_template.csv"
    assert path.read_text().strip() == "Signal,Pin,Bank,Port"
    path.write_text("Signal_or_Pin_Function,FPGA_Pin,IO_Bank,FPGA_Unit\nDDR_D0,v4,10,U1")
    assert ddr.read_csv(path)[0]["pin"] == "V4"
    path.write_text("Signal,Pin\nDDR_D0,V4")
    assert ddr.read_csv(path)[0]["declared"] == ""
    with pytest.raises(ValueError):
        ddr.load_device("unverified")


def test_pinlist_numbering():
    pins = []
    pkg = {"pad": {}, "bank": {}}
    diff = {}
    io = []
    links = []
    for bank in range(3, 11):
        k = str(bank)
        pkg["bank"][k] = []
        for index in range(4):
            q = (f"TDQS{bank - 1}" if bank < 8 else f"BDQS{10 - bank}") + f"_{index}"
            for j in range(13 if index in (0, 3) else 12):
                site = f"{q}_{j}"
                pkg["pad"][site] = site
                pkg["bank"][k].append(site)
                io.append([site, site])
                links.append([q, site])
                tag = "IO" if j == 12 else "IO|DIFFM" if j % 2 == 0 else "IO|DIFFS"
                if j == 0:
                    diff[site] = q + "_1"
                    tag += "|" + q
                if j == 1:
                    tag += "|" + q.replace("DQS", "DQSN")
                pins.append(dict(IO=site, tile=site, bank=k, desc=tag, site="PIO"))
    conn = [
        dict(src_cell="DQS", src_pin=name, sink_cell="IOLOGIC", sink_pin=name, site=links)
        for name in ("DQSR90", "DQSW", "DQSW270")
    ]
    conn.append(dict(src_cell="PIO", src_pin="PADDI", sink_cell="IOLOGIC", sink_pin="DI", site=io))
    data = dict(package={"D0-H676": pkg}, conn=conn, diffn=diff)
    db = ddr._device(data, pins)
    assert db["BDQS0_0_2"]["group"] == 3
    assert db["TDQS2_0_2"]["group"] == 0
    assert sum(p["group"] is None for p in db.values()) == 16
    conn[1]["site"] = links[:-1]
    with pytest.raises(ValueError):
        ddr._device(data, pins)


def test_pdf_atomic(tmp_path, monkeypatch):
    from pathlib import Path

    target = tmp_path / "ddr_check.pdf"
    target.write_bytes(b"old")
    monkeypatch.setattr(ddrreport, "_browser", lambda: "browser")
    content = b"partial"

    def run(args, **kwargs):
        assert "--headless" in args and kwargs["timeout"]
        output = next(arg.split("=", 1)[1] for arg in args if arg.startswith("--print-to-pdf="))
        Path(output).write_bytes(content)

    monkeypatch.setattr(ddrreport.subprocess, "run", run)
    output = tmp_path / "partial.pdf"
    output.write_bytes(content)
    with pytest.raises(ValueError):
        ddrreport._publish_pdf(output, target, timeout=0)
    assert target.read_bytes() == b"old"
    content = b"%PDF-1.7\n%%EOF\n"
    ddrreport._write_pdf("report", target)
    assert target.read_bytes() == content
    delayed = tmp_path / "delayed.pdf"
    monkeypatch.setattr(ddrreport.time, "sleep", lambda _: delayed.write_bytes(content))
    ddrreport._publish_pdf(delayed, target)
    assert not delayed.exists()


def test_no_browser(board, tmp_path, monkeypatch, capsys):
    def unavailable(*args):
        raise FileNotFoundError("missing browser")

    monkeypatch.setattr(ddrreport, "_write_pdf", unavailable)
    run_ddrcheck([str(board[0]), "-device", ddr.PART, "-o", str(tmp_path), "-export_upc"])
    assert "PDF not updated" in capsys.readouterr().err
    assert (tmp_path / "ddr_pins.upc").exists()
