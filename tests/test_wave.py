import os
import runpy
from pathlib import Path

import pytest

from hqbuddy import wave

viewer = runpy.run_path(str(Path(__file__).resolve().parents[1] / "templates/hqwave.py"))


def test_latest_scoped_to_project(tmp_path):
    project = tmp_path / bytes.fromhex("e8aebee8aea12e687170726a").decode(
        "utf-8"
    )  # Chinese project filename
    project.touch()
    files = [
        "a.vcd",
        "hqins_run/hq_import/top_insight_0_ww.vcd",
        "hqins_x/run_a/capture_b/signals.vcd",
        "hqins_x/run_a/capture_b/raw.vcd",
        "hqins_run/hq_import/a_flat.vcd",
        "old/hqins_run/hq_import/backup.vcd",
    ]
    for i, name in enumerate(files, 1):
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.touch()
        os.utime(p, (i, i))
    options = wave.selection([project])
    assert options["root"] == str(tmp_path)
    assert viewer["recent"](tmp_path, options["patterns"]) == [tmp_path / f for f in files[2::-1]]
    assert wave.selection([tmp_path], True)["pick"]


def test_explicit_paths(tmp_path):
    paths = [
        tmp_path / "a b.vcd",
        tmp_path / bytes.fromhex("e695b0e68dae27242e564344").decode("utf-8"),
    ]  # Chinese VCD filename
    for path in paths:
        path.touch()
    assert wave.selection(paths)["files"] == list(map(str, paths))
    with pytest.raises(ValueError):
        wave.selection(paths, True)
    with pytest.raises(ValueError):
        wave.selection([tmp_path / "absent.vcd"])


@pytest.mark.parametrize("period", ["40", "2.5", "10"])
def test_capture_copy_retains_ticks_and_hierarchy(tmp_path, period):
    src = tmp_path / "signals.vcd"
    target = tmp_path / "display.vcd"
    src.write_bytes(
        (
            "$timescale " + period + " ns $end\r\n"
            "$var wire 1 * trigger_event $end\r\n"
            "$var wire 1 ! top/a/en $end\r\n"
            "$var wire 1 # top/b/en $end\r\n"
            "$enddefinitions $end\r\n#0\r\n0*\r\n#128\r\n1*\r\n#129\r\n1!\r\n"
        ).encode()
    )
    (tmp_path / "summary.json").write_text('{"marker":"writer-synthesized (overflow tail window)"}')
    before = src.read_bytes()
    value, unit, marker, label = viewer["prepare"](src, target)
    assert (value, unit, marker) == (float(period), "ns", 128)
    assert "synthesized" in label
    assert src.read_bytes() == before
    assert target.read_bytes() == (
        before if period == "10" else before.replace((period + " ns").encode(), b"1 ns")
    )


def test_simulation_and_invalid_files(tmp_path):
    src = tmp_path / "sim.vcd"
    target = tmp_path / "view.vcd"
    src.write_bytes(
        b"$timescale 1ps $end\n$var wire 1 ! en $end\n$enddefinitions $end\n#0\n0!\n#2\n1!\n"
    )
    assert viewer["prepare"](src, target)[:3] == (1, "ps", None)
    src.write_bytes(b"bad")
    with pytest.raises(ValueError):
        viewer["prepare"](src, target)


def test_help_and_bad_option_do_not_launch(capsys):
    wave.run(["--help"])
    assert capsys.readouterr().out.startswith("Usage:")
    with pytest.raises(SystemExit, match="Error:"):
        wave.run(["--unknown"])
