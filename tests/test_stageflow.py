"""Exercise staged publication using temporary directories and no vendor processes."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from hqbuddy import stageflow as sf


def _seed(path, tag):
    path.mkdir()
    (path / "board.bin").write_text(tag)


@pytest.mark.parametrize("failure", ["archive", "publish", "rollback", "busy"])
@pytest.mark.parametrize("name", ["hqins_impl", "hq_run"])
def test_publication_failure(tmp_path, monkeypatch, failure, name):
    build = tmp_path / ".build_id"
    target = tmp_path / name
    prev = tmp_path / ".build_prev"
    pending = tmp_path / ".publish_pending"
    for path, tag in [(build, "new"), (target, "current"), (prev, "older")]:
        _seed(path, tag)
    original = sf._check_destination(tmp_path, target)
    rename = os.rename

    def inject(src, dst):
        if src == target and failure == "archive":
            raise PermissionError("archive fault")
        if src == build:
            if failure == "busy":
                _seed(target, "external")
            raise PermissionError("publish fault")
        if src == prev and dst == target and failure == "rollback":
            raise PermissionError("restore fault")
        rename(src, dst)

    monkeypatch.setattr(os, "rename", inject)
    with pytest.raises(OSError, match="fault") as error:
        sf._publish_build(build, target, original)
    assert (build / "board.bin").read_text() == "new"
    if failure in ("rollback", "busy"):
        assert "Rollback failed" in str(error.value)
        assert str(prev) in str(error.value)
        assert (prev / "board.bin").read_text() == "current"
        assert (pending / "previous/board.bin").read_text() == "older"
        with pytest.raises(OSError, match="recovery required"):
            sf._publish_build(build, target, original)
        if failure == "busy":
            assert (target / "board.bin").read_text() == "external"
        else:
            assert not target.exists()
    else:
        assert not pending.exists()
        assert (prev / "board.bin").read_text() == "older"
        assert (target / "board.bin").read_text() == "current"


def test_changed_destination_and_successful_rotation(tmp_path):
    target = tmp_path / "out"
    build = tmp_path / ".build_id"
    prev = tmp_path / ".build_prev"
    _seed(build, "new")
    _seed(target, "old")
    _seed(prev, "previous")
    (prev / "build_stage.tcl").touch()
    (prev / "build.log").touch()
    original = sf._check_destination(tmp_path, target)
    target.rename(tmp_path / "elsewhere")
    _seed(target, "external")
    with pytest.raises(OSError, match="changed"):
        sf._publish_build(build, target, original)
    assert (target / "board.bin").read_text() == "external"
    assert (prev / "board.bin").read_text() == "previous"
    sf._publish_build(build, target, sf._check_destination(tmp_path, target))
    assert (target / "board.bin").read_text() == "new"
    assert (prev / "board.bin").read_text() == "external"
    assert not (tmp_path / ".publish_pending").exists()


@pytest.mark.parametrize("out", [".", "..", ".build_prev", ".build_id/sub"])
def test_reject_unsafe_output_before_staging(tmp_path, monkeypatch, capsys, out):
    project = dict(work_dir=str(tmp_path), hqprj="demo.hqprj")
    monkeypatch.setattr(sf, "parse_hqprj", lambda _: {"out_dir_abs": str(tmp_path / out)})
    with pytest.raises(SystemExit):
        sf.run_stage_build(project, "unused", "id", main_mode=True)
    assert "OUT_DIR" in capsys.readouterr().out
    assert not list(tmp_path.iterdir())


def test_repeated_failure_keeps_logs_and_interrupted_build(tmp_path, monkeypatch):
    root = tmp_path / "hq_import"
    root.mkdir()
    _seed(root / ".build_id", "interrupted")
    monkeypatch.setattr(sf, "write_derived_project", lambda *a, **kw: str(tmp_path / "test"))
    monkeypatch.setattr(
        sf.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=1, stdout="tool output", stderr=""),
    )
    for _ in range(2):
        with pytest.raises(SystemExit):
            sf.run_stage_build({"hqins_dir": str(tmp_path)}, "unused", "id")
    logs = list(root.glob("failed_build_id*/failure.txt"))
    assert len(logs) == 2
    assert all("tool output" in log.read_text(encoding="utf8") for log in logs)
    assert (root / ".build_id/board.bin").read_text() == "interrupted"


def test_cross_volume_output_is_rejected(tmp_path, monkeypatch):
    target = tmp_path / "external" / "out"
    target.parent.mkdir()
    stat = Path.stat

    def other_volume(path, *args, **kwargs):
        info = stat(path, *args, **kwargs)
        if path == target.parent:
            fields = list(info)
            fields[2] = info.st_dev + 1
            return os.stat_result(fields)
        return info

    monkeypatch.setattr(Path, "stat", other_volume)
    with pytest.raises(OSError, match="same volume"):
        sf._check_destination(tmp_path, target)


@pytest.mark.parametrize("joint", [True, False])
def test_joint_route_reports_setup_and_hold(tmp_path, joint):
    flow = tmp_path / "input.tcl"
    out = tmp_path / "output.tcl"
    flow.write_text(
        "design.analyze\ndesign.pack\ndesign.place\n"
        "ta.report -n 100 -o> pl_ta.rpt\ndesign.route\n"
        "ta.report -n 42 -o> final_ta.rpt\ndesign.bitgen output.bin\n"
    )
    sf.build_stage_tcl(str(flow), str(out), None, post_route_check=joint)
    script = out.read_text()
    assert "ta.report -n 100 -o> pl_ta.rpt" in script
    if joint:
        assert "ta.report -n 42 -o> final_setup.rpt" in script
        assert "ta.report -type hold -n 42 -o> final_hold.rpt" in script
        assert "foreach _hb_file {final_setup.rpt final_hold.rpt}" in script
        assert "open final_ta.rpt wb" in script
    else:
        assert "ta.report -n 42 -o> final_ta.rpt" in script
        assert "final_hold.rpt" not in script
