"""Exercise both flow layouts with no vendor installation or GUI."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from hqbuddy import __main__ as cli
from hqbuddy import flow, native, report


@pytest.fixture
def project(tmp_path):
    p = tmp_path / "design.hqprj"
    p.write_text(
        "PROJ_NAME=design\nOUT_DIR=hq_run\nFILE_TC=NONE\nFILE_PC=NONE\n"
        "TOP_MODULE=top\nSTEP_CURR=stateRunSynthesisBeginNeed\nSTEP_STATUS=\n"
        "UNKNOWN=keep\nPLACE_1=std\nBGEN_1=true\nFILE_SRC=$WORK_DIR$top.v\n"
        "FILE_TIME=1\n",
        encoding="utf8",
    )
    (tmp_path / "top.v").write_text("module top; endmodule")
    return p


@pytest.fixture
def engine(project):
    root = project.parent / "install"
    tcl = root / "build/win_x64/hqui/resources/app/public/tcl"
    tcl.mkdir(parents=True)
    for name in native.SOURCES:
        (tcl / (name + ".tcl")).write_text(
            "".join(f"proc run{proc}CmdPublic {{}} {{}}\n" for proc in native.PROCS)
        )
    exe = root / "hqfpga.exe"
    exe.write_bytes(b"engine")
    tool = native.Native(
        project, dict(path=root, hqfpga_path=exe, semver="3.1.1", build="FT121326")
    )

    def invoke(i):
        for name in native.outputs(i, tool.cfg):
            f = tool.run / name
            f.parent.mkdir(exist_ok=True)
            f.write_text(name + " validated")
        return (
            "".join(
                f"logSeg:{key}:Begin\nWARN(test)\nlogSeg:{key}:End\nFLAG:{flag}\n"
                for key, flag in zip(native.SEGMENTS[i], native.FLAGS[i])
            )
            + "HQBUDDY_RETURNED"
        )

    tool.invoke = Mock(side_effect=invoke)
    return tool


def test_resume_and_handoff(engine):
    engine.ui.write_text('{"other":42,"runtimeStatus":{"bitgenClass":"old"}}')
    engine.build("syn", False)
    ui = json.loads(engine.ui.read_bytes())
    assert ui["other"] == 42
    assert "bitgenClass" not in ui["runtimeStatus"]
    engine.build("status", False)
    engine.build("route", False)
    assert "STEP_CURR=stateRunPlaceRouteBegin" in engine.project.read_text()
    engine.build("bit", False)
    engine.build("bit", False)
    assert [c.args[0] for c in engine.invoke.call_args_list] == [0, 1, 2]
    data = engine.project.read_bytes()
    assert b"STEP_CURR=stateRunBitgenBegin\r\nSTEP_STATUS=WARN" in data
    assert b"UNKNOWN=keep" in data
    assert json.loads(engine.ui.read_bytes())["runtimeStatus"]["palcerouteWarn"]
    assert not (engine.run / "single.lock").exists()


@pytest.mark.parametrize(
    "change",
    [
        "top.v",
        "design.hqprj",
        "hqprjUI.json",
        "hq_run/hq_temp/_step_run_mapping.dump",
        "hq_run/hq_temp/_step_run_mapping.dumpValidation",
        "hq_run/_route.rpt",
    ],
)
def test_refuse_stale(engine, change):
    engine.build("syn", False)
    path = engine.folder / change
    path.write_text("{}")
    with pytest.raises(ValueError):
        engine.build("route", False)
    assert engine.invoke.call_count == 1


def test_failure_preserves_completed_stage(engine):
    engine.build("route", False)
    before = engine.project.read_bytes()
    original = engine.invoke.side_effect
    engine.invoke.side_effect = lambda i: "ERROR(BIT-11)\n" + original(i)
    with pytest.raises(ValueError):
        engine.build("bit", False)
    assert engine.project.read_bytes() == before
    assert json.loads(engine.meta.read_bytes())["completed"] == 2
    assert not (engine.run / "single.lock").exists()


def test_lock_and_archive(engine):
    engine.run.mkdir()
    old = engine.run / "old.bin"
    old.write_bytes(b"old")
    with native.exclusive(engine.run), pytest.raises(ValueError):
        engine.build("syn", True)
    with pytest.raises(ValueError):
        engine.build("syn", False)
    engine.build("syn", True)
    assert (
        next((engine.folder / ".hqbuddy-backups").glob("*/hq_run/old.bin")).read_bytes() == b"old"
    )


def test_include_dependency(engine):
    header = engine.folder / "defs.vh"
    header.write_bytes(b"one")
    original = engine.invoke.side_effect

    def syn(i):
        (engine.run / ".dep_inc_V3.flist").write_text("$WORK_DIR$defs.vh\n1234\n")
        return original(i)

    engine.invoke.side_effect = syn
    engine.build("syn", False)
    header.write_bytes(b"two")
    with pytest.raises(ValueError):
        engine.build("route", False)


def test_missing_done_or_artifact(tmp_path):
    with pytest.raises(ValueError):
        native.validate(2, "HQBUDDY_RETURNED", [])
    with pytest.raises(ValueError):
        native.validate(
            2,
            "logSeg:bitGen:Begin\nlogSeg:bitGen:End\nFLAG:bitGenDone\nHQBUDDY_RETURNED",
            [tmp_path / "new.bin"],
        )


def test_tcl_layout_and_lookup(project, monkeypatch):
    root = project.parent
    monkeypatch.chdir(root)
    legacy = root / "run_hqprj.tcl"
    legacy.write_text("old")
    assert Path(flow.existing_script(str(root))) == legacy
    folder = root / "hq_tcl"
    script = folder / legacy.name

    def convert(exe, temp, cwd):
        assert Path(cwd) == Path(temp).parent == folder
        assert project.as_posix() in Path(temp).read_text(encoding="gbk")
        script.write_text("#[hqprj2tcl]\nset DEV_FAMILY SEAL\n")

    monkeypatch.setattr(flow, "_resolve_hqfpga", lambda: "engine")
    monkeypatch.setattr(flow, "_run_hqfpga", convert)
    cli.cmd_flow([])
    assert legacy.read_text() == "old"
    assert Path(flow.existing_script(str(root))) == script
    run = Mock()
    monkeypatch.setattr(flow, "_run_hqfpga", run)
    monkeypatch.setattr(cli.launcher, "require_hqfpga_version", lambda: {"hqfpga_path": "engine"})
    cli.cmd_launch_cmd(["run_hqprj.tcl"])
    assert Path(run.call_args.args[2]) == folder
    assert report._find_report(str(root), [legacy.name]) == str(script)
    (folder / "test.bin").write_bytes(b"new")
    assert str(folder / "test.bin") in report._bit_files(str(root))


def test_invalid_modes(monkeypatch, project):
    monkeypatch.chdir(project.parent)
    for args in (["syn", "route"], ["status", "-rebuild"], ["-unknown"]):
        with pytest.raises(SystemExit, match="Usage:"):
            native.command(args)
    (project.parent / "second.hqprj").touch()
    with pytest.raises(SystemExit, match="Error:"):
        native.command([])
    assert not (project.parent / "hq_run").exists()


def test_old_script_fallback_and_isolation(project, monkeypatch):
    root = project.parent
    monkeypatch.chdir(root)
    (root / "run_hqprj.tcl").write_text("legacy")
    (root / "hq_tcl").mkdir()
    (root / "hq_run").mkdir()
    for folder in [root, root / "hq_run"]:
        (folder / "old.bin").write_bytes(b"old")
    assert not flow._fresh_bitstream(str(root / "hq_tcl"), 0)
    assert Path(flow.existing_script(str(root))) == root / "run_hqprj.tcl"


def test_status_does_not_create_output(engine):
    engine.build("status", False)
    assert not engine.run.exists()
    engine.invoke.assert_not_called()
