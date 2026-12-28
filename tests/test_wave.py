import ast
import json
import os
import re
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


def test_split_decimal_timescale_is_normalized_to_integer_ticks(tmp_path):
    src = tmp_path / "signals.vcd"
    target = tmp_path / "display.vcd"
    src.write_bytes(
        b"$timescale 4 .285700204ns $end\n"
        b"$var wire 1 ! en $end\n"
        b"$enddefinitions $end\n#0\n0!\n#1\n1!\n"
    )
    period, unit, marker, label = viewer["prepare"](src, target)
    assert period == pytest.approx(4.285700204)
    assert unit == "ns"
    assert marker is None
    assert label == "Marker"
    assert b"$timescale 1 ns $end" in target.read_bytes()
    assert b"$timescale 4" not in target.read_bytes()


@pytest.mark.parametrize("with_summary", [True, False])
def test_legacy_fs_timestamps_are_compacted(tmp_path, with_summary):
    src = tmp_path / "signals.vcd"
    src.write_bytes(
        b"$timescale 1 fs $end\n"
        b"$var wire 1 ! trigger_event $end\n"
        b'$var wire 1 " re_dly $end\n'
        b"$enddefinitions $end\n"
        b"#0\n0!\n0\"\n"
        b"#4285700\n1!\n1\"\n"
        b"#8571400\n1!\n0\"\n"
        b"#12857101\n1!\n1\"\n"
    )
    if with_summary:
        (tmp_path / "summary.json").write_text('{"raw_tick_fs": 4285700.204}', encoding="utf8")
    target = tmp_path / "display.vcd"
    period, unit, marker, label = viewer["prepare"](src, target)
    expected_fs = 4285700.204 if with_summary else 12857101 / 3
    assert period == pytest.approx(expected_fs / 1e6)
    assert unit == "ns" and marker == 1 and label == "Marker"
    data = target.read_bytes()
    assert data.startswith(b"$timescale 1 ns $end\n")
    assert b"1 fs" not in data
    assert re.findall(rb"(?m)^#(\d+)", data) == [b"0", b"1", b"2", b"3"]
    assert b"#2\n1!\n0\"\n" in data


def test_new_export_metadata_sets_status_period(tmp_path):
    src = tmp_path / "signals.vcd"
    src.write_bytes(
        b"$timescale 1 ns $end\n"
        b"$comment hqbuddy raw_tick_fs=4285700.204 $end\n"
        b"$var wire 1 ! init_done $end\n"
        b"$enddefinitions $end\n#0\n0!\n#1\n1!\n#2\n1!\n"
    )
    target = tmp_path / "display.vcd"
    period, unit, marker, label = viewer["prepare"](src, target)
    assert period == pytest.approx(4.285700204)
    assert unit == "ns" and marker is None and label == "Marker"
    data = target.read_bytes()
    assert data.startswith(b"$timescale 1 ns $end")
    assert re.findall(rb"(?m)^#(\d+)", data) == [b"0", b"1", b"2"]


def test_display_end_tick_is_added_once(tmp_path):
    src = tmp_path / "signals.vcd"
    src.write_bytes(
        b"$timescale 1 ns $end\n"
        b"$comment hqbuddy raw_tick_fs=4285700.204 $end\n"
        b"$var wire 1 ! init_done $end\n"
        b"$enddefinitions $end\n#0\n0!\n#1\n1!\n#2\n1!\n"
    )
    target = tmp_path / "display.vcd"
    viewer["prepare"](src, target)
    viewer["finish_display_ticks"](src, target)
    assert re.findall(rb"(?m)^#(\d+)", target.read_bytes()) == [b"0", b"1", b"2", b"3"]
    viewer["finish_display_ticks"](src, target)
    assert re.findall(rb"(?m)^#(\d+)", target.read_bytes()) == [b"0", b"1", b"2", b"3"]
    existing = tmp_path / "raw.vcd"
    existing.write_bytes(
        b"$timescale 1 ns $end\n$var wire 1 ! init_done $end\n"
        b"$enddefinitions $end\n#0\n0!\n#1\n1!\n#2\n"
    )
    (tmp_path / "summary.json").write_text('{"raw_tick_fs": 1000}', encoding="utf8")
    display = tmp_path / "raw_display.vcd"
    viewer["prepare"](existing, display)
    viewer["finish_display_ticks"](existing, display)
    assert re.findall(rb"(?m)^#(\d+)", display.read_bytes()) == [b"0", b"1", b"2"]


def test_initial_load_records_only_successes(tmp_path):
    good = tmp_path / "good.vcd"
    bad = tmp_path / "bad.vcd"

    def loader(path):
        if path.name == "bad.vcd":
            raise ValueError("corrupt VCD")

    loaded, failures = viewer["load_initial"](loader, [bad, good])
    assert loaded == [str(good)]
    assert [str(path) for path, _ in failures] == [str(bad)]
    with pytest.raises(ValueError, match="corrupt VCD"):
        viewer["load_initial"](loader, [bad])
    assert viewer["load_initial"](loader, []) == ([], [])


def test_launch_reports_viewer_error_and_ready_paths(tmp_path, monkeypatch):
    home = tmp_path / "version/build/HqInsight/instrumentor"
    for name in ("python36.dll", "lib/hqwave2/hqwave_manager.pyc", "lib/library.zip"):
        path = home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    host = tmp_path / "host"
    host.mkdir()
    state = {"mode": "error", "options": None}

    class FixedTemp:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return str(host)

        def __exit__(self, *args):
            return False

    class FakeProc:
        returncode = 0

        def __init__(self, *args, **kwargs):
            outer = self

            class Stdin:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def write(self, data):
                    text = data.decode()
                    match = re.search(r"'ready': '((?:[^'\\]|\\.)*)'", text)
                    ready = Path(ast.literal_eval("'" + match.group(1) + "'"))
                    outer.ready = ready
                    if state["mode"] == "error":
                        ready.with_name("error").write_text(
                            "Traceback\nValueError: VCD is missing signal declarations or timestamps\n",
                            encoding="utf8",
                        )
                    else:
                        ready.write_text(json.dumps(["/opened.vcd"]), encoding="utf8")

            self.stdin = Stdin()

        def poll(self):
            return 0

    monkeypatch.setattr(wave.tempfile, "TemporaryDirectory", FixedTemp)
    monkeypatch.setattr(wave.subprocess, "Popen", FakeProc)
    version = {"path": str(tmp_path / "version")}
    options = dict(root=str(tmp_path), files=["/bad.vcd"], pick=False, patterns=wave.PATTERNS)
    with pytest.raises(ValueError, match="HQWave failed to start") as failure:
        wave.launch(version, dict(options))
    assert "missing signal declarations" in str(failure.value)
    state["mode"] = "ready"
    assert wave.launch(version, dict(options)) == ["/opened.vcd"]


def test_wave_failure_is_nonzero_and_reports_only_opened(tmp_path, monkeypatch, capsys):
    a = tmp_path / "a.vcd"
    b = tmp_path / "b.vcd"
    a.touch()
    b.touch()
    monkeypatch.setattr(wave.launcher, "require_hqfpga_version", lambda: {})

    def fail(version, options):
        raise ValueError("HQWave failed to open VCD")

    monkeypatch.setattr(wave, "launch", fail)
    with pytest.raises(SystemExit) as failure:
        wave.run([str(a)])
    assert failure.value.code != 0
    assert "HQWave failed to open VCD" in str(failure.value.code)
    assert "[OK]" not in capsys.readouterr().out

    monkeypatch.setattr(wave, "launch", lambda version, options: [str(a)])
    wave.run([str(a), str(b)])
    out = capsys.readouterr().out
    assert out.strip() == f"[OK] HQWave launched {a}"
    assert str(b) not in out

    monkeypatch.setattr(wave, "launch", lambda version, options: [])
    with pytest.raises(SystemExit) as failure:
        wave.run([str(a)])
    assert failure.value.code != 0 and "did not open" in str(failure.value.code)

    with pytest.raises(SystemExit) as failure:
        wave.run([str(tmp_path / "missing.vcd")])
    assert failure.value.code != 0 and "existing VCD" in str(failure.value.code)


def test_help_and_bad_option_do_not_launch(capsys):
    wave.run(["--help"])
    assert capsys.readouterr().out.startswith("Usage:")
    with pytest.raises(SystemExit, match="Error:"):
        wave.run(["--unknown"])


def test_preload_new_rtl_data_breaks_circular_import(tmp_path, monkeypatch):
    import py_compile
    import sys

    pkg_dir = tmp_path / "insight_sample_data"
    pkg_dir.mkdir()
    st_src = tmp_path / "sample_type_src.py"
    st_src.write_text("class SampleType:\n    LA = 'la'\n", encoding="utf8")
    py_compile.compile(str(st_src), cfile=str(pkg_dir / "sample_type.pyc"), doraise=True)
    nr_src = tmp_path / "new_rtl_data.py"
    nr_src.write_text(
        "from insight_sample_data import SampleType\n"
        "class OneLaFinalData:\n"
        "    kind = SampleType.LA\n",
        encoding="utf8",
    )

    monkeypatch.syspath_prepend(str(tmp_path))
    for name in ("new_rtl_data", "insight_sample_data", "insight_sample_data.sample_type"):
        sys.modules.pop(name, None)
    try:
        assert viewer["preload_new_rtl_data"]() is True
        import new_rtl_data

        assert new_rtl_data.OneLaFinalData.kind == "la"
        assert "insight_sample_data" not in sys.modules
        assert "insight_sample_data.sample_type" not in sys.modules
        assert viewer["preload_new_rtl_data"]() is False
    finally:
        for name in ("new_rtl_data", "insight_sample_data", "insight_sample_data.sample_type"):
            sys.modules.pop(name, None)
