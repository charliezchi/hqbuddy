"""Rebuild a project without committing any GUI-owned state."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from hqbuddy import manifest
from hqbuddy import projectedit as edit
from hqbuddy import projectfile as pf

PART = "SA5T-100-D0-7F676CI"
# Chinese filename and directory name fixtures (exact UTF-8 bytes preserved).
LIB_SV = bytes.fromhex("e5ba932e7376").decode("utf-8")  # library.sv
CLONE_NAME = bytes.fromhex("e696b020e6a380e587ba").decode("utf-8")  # new checkout


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        edit.device, "get_family_for_device", lambda part: "SEAL" if part == PART else None
    )
    monkeypatch.setattr(edit.launcher, "resolve_hqfpga_version", lambda: None)
    edit.create("board", PART)
    for name in ["top.v", LIB_SV, "header.svh", "a.sdc", "pins.upc"]:
        Path(name).write_text("// fixture")
    edit.edit(["top.v", LIB_SV, "header.svh", "a.sdc", "pins.upc"], "add")
    edit.edit(["top"], "top")
    edit.edit([LIB_SV], "disable")
    return tmp_path / "board.hqprj"


def test_portable_reconstruction(project, monkeypatch):
    lines = edit.update(
        pf.read_lines(project),
        dict(PLACE_6="42", RTL_1="false", STEP_STATUS="DONE", STEP_CURR="stateRunAllBegin"),
    )
    project.write_bytes("".join(lines).encode("gbk"))
    manifest.command(["export"])
    config = Path("hqbuddy.toml")
    body = config.read_text(encoding="utf8")
    assert all(x not in body for x in ("STEP_", "FILE_TIME", "WORK_DIR", str(project.parent)))
    assert "seed = 42" in body and "enabled = false" in body and '"RTL_1" = "false"' in body
    clone = project.parent / CLONE_NAME
    clone.mkdir()
    for file in ("top.v", LIB_SV, "header.svh", "a.sdc", "pins.upc", "hqbuddy.toml"):
        shutil.copyfile(file, clone / file)
    monkeypatch.chdir(clone)
    manifest.command(["apply"])
    restored = clone / project.name
    lines = pf.read_lines(restored)
    assert manifest.render(restored, lines) == body
    assert pf.validate(lines, str(clone))[0]
    assert "STEP_CURR=stateRunSynthesisBeginNeed\n" in lines
    assert b"\r\n" in restored.read_bytes()
    groups = pf.parse(lines, str(clone))
    assert [(Path(e.path).name, e.disabled) for e in groups["src"]] == [
        ("top.v", False),
        (LIB_SV, True),
        ("header.svh", False),
    ]


def test_git_and_gui_state_noop(project):
    manifest.command(["export"])
    manifest.command(["gitignore"])
    manifest.command(["gitignore"])
    assert Path(".gitignore").read_text().count("# HqBuddy") == 1
    config = Path("hqbuddy.toml")
    config.write_bytes(b"# hand edited\n" + config.read_bytes())
    before = config.read_bytes()
    ui = Path("hqprjUI.json")
    ui.write_text('{"runtimeStatus":{"bitgenWarn":true}}')
    old = project.read_bytes().replace(b"STEP_STATUS=\r", b"STEP_STATUS=DONE\r")
    project.write_bytes(old)
    manifest.command(["diff"])
    manifest.command(["apply"])
    manifest.command(["export"])
    assert project.read_bytes() == old and config.read_bytes() == before
    assert json.loads(ui.read_bytes())["runtimeStatus"]["bitgenWarn"]
    if shutil.which("git"):
        subprocess.run(["git", "init", "-q"], check=True)
        subprocess.run(["git", "add", "."], check=True)
        tracked = subprocess.check_output(["git", "ls-files"]).decode().splitlines()
        assert "hqbuddy.toml" in tracked and "board.hqprj" not in tracked
        assert ui.name not in tracked and "board.hqprj.hqibak" not in tracked


def test_diff_apply_and_backup(project):
    manifest.command(["export"])
    edit.edit([LIB_SV], "add")
    old = project.read_bytes()
    with pytest.raises(SystemExit) as status:
        manifest.command(["diff"])
    assert status.value.code == 1 and project.read_bytes() == old
    manifest.command(["apply"])
    assert Path("board.hqprj.hqibak").read_bytes() == old
    assert b"FILE_SRC_DISABLED=" in project.read_bytes()
    manifest.command(["diff"])


def test_atomic_batch_and_lock(project):
    old = project.read_bytes()
    Path("files.f").write_text("top.v\nmissing.v\n")
    with pytest.raises(ValueError):
        edit.edit(["files.f"], "add")
    with pytest.raises(ValueError):
        edit.edit(["pins.upc", "missing.v"], "remove")
    with edit.exclusive(project.parent / "hq_run"), pytest.raises(ValueError):
        edit.edit(["top.v"], "disable")
    assert project.read_bytes() == old


def test_readback_failure(project, monkeypatch):
    old = project.read_bytes()

    def fail(*args):
        raise ValueError("readback failed")

    monkeypatch.setattr(edit, "verify", fail)
    with pytest.raises(ValueError, match="readback"):
        edit.edit(["top.v"], "remove")
    assert project.read_bytes() == old
    assert not list(project.parent.glob("*.tmp"))
    assert not Path("hq_run/single.lock").exists()


def test_disabled_placeholders_and_no_deletion(project):
    edit.edit(["a.sdc", "pins.upc", "header.svh", "top.v"], "disable")
    lines = pf.read_lines(project)
    assert all(f"FILE_{k}=NONE\n" in lines for k in ("TC", "PC", "SRC"))
    assert "TOP_MODULE=\n" in lines
    edit.edit(["a.sdc", "pins.upc"], "remove")
    assert Path("a.sdc").is_file() and Path("pins.upc").is_file()
    edit.edit(["top.v"], "enable")
    assert "FILE_SRC=NONE\n" not in pf.read_lines(project)


@pytest.mark.parametrize(
    "change",
    [
        ('name = "board"', 'name = "../bad"'),
        ("schema = 1", "schema = 2"),
        ("enabled = false", 'enabled = "false"'),
        ('"top.v",', '"top.v", "top.v",'),
        ('"top.v",', '"missing.v",'),
        ('"top.v",', '"a.sdc",'),
        ('"top.v",', '"/absolute.v",'),
    ],
)
def test_reject_invalid_manifest(project, change):
    manifest.command(["export"])
    config = Path("hqbuddy.toml")
    config.write_text(config.read_text(encoding="utf8").replace(*change), encoding="utf8")
    old = project.read_bytes()
    with pytest.raises(ValueError):
        manifest.command(["apply"])
    assert project.read_bytes() == old


def test_sibling_prefix_and_encoding(project):
    other = project.parent.with_name(project.parent.name + "-other")
    assert not pf._to_entry(str(other / "a.v"), str(project.parent)).startswith("$WORK_DIR$")
    assert pf.encoding(project.read_bytes()) == "gbk"
    project.write_bytes(project.read_bytes().decode("gbk").encode("utf-8-sig"))
    edit.edit(["pins.upc"], "disable")
    assert project.read_bytes().startswith(b"\xef\xbb\xbf")
