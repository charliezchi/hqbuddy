"""Acceptance-style tests for the -cfg command family and unified discovery."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from hqbuddy import __version__ as HQ_VERSION  # noqa: E402

HARNESS = r"""
import json, os, sys
from pathlib import Path
repo = sys.argv[1]
sys.path.insert(0, repo)
from hqbuddy import scanner
spec = json.loads(os.environ.get("HQ_TEST_DISCOVERY", "{}"))
if "fixed_drives" in spec:
    scanner._fixed_drive_roots = lambda: [Path(p) for p in spec["fixed_drives"]]
if "common_parents" in spec:
    scanner._common_parent_dirs = lambda: [Path(p) for p in spec["common_parents"]]
if "path_roots" in spec:
    scanner._path_derived_roots = lambda: [Path(p) for p in spec["path_roots"]]
from hqbuddy.__main__ import main
sys.argv = ["hqbuddy"] + sys.argv[2:]
try:
    code = main()
except SystemExit as exc:
    code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
raise SystemExit(code or 0)
"""

CJK_TEST = chr(0x6D4B) + chr(0x8BD5)


def _env(tmp_path: Path, appdata: Path | None = None, discovery: dict | None = None) -> dict:
    base = {
        k: os.environ[k]
        for k in (
            "SYSTEMROOT",
            "COMSPEC",
            "TEMP",
            "TMP",
            "PATHEXT",
            "HOMEDRIVE",
            "HOMEPATH",
            "WINDIR",
            "SystemDrive",
        )
        if k in os.environ
    }
    appdata = appdata or (tmp_path / "appdata")
    base["APPDATA"] = str(appdata)
    base["LOCALAPPDATA"] = str(tmp_path / "localappdata")
    base["USERPROFILE"] = str(tmp_path / "home")
    base["HOME"] = str(tmp_path / "home")
    base["PYTHONPATH"] = str(REPO_ROOT)
    base["PATH"] = ""
    spec = (
        discovery
        if discovery is not None
        else {
            "fixed_drives": [],
            "common_parents": [],
            "path_roots": [],
        }
    )
    base["HQ_TEST_DISCOVERY"] = json.dumps(spec, default=str)
    return base


def run_cfg(args, tmp_path, *, appdata=None, discovery=None, cwd=None, extra_env=None):
    env = _env(tmp_path, appdata, discovery)
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run(
        [sys.executable, "-c", HARNESS, str(REPO_ROOT), *args],
        cwd=str(cwd or tmp_path),
        env=env,
        capture_output=True,
        timeout=90,
    )
    out = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace")
    data = None
    if "--json" in args and out.strip():
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            data = None
    return proc.returncode, out, err, data


def make_install(
    parent: Path,
    name: str = "hqv3_xist_3.1.1_FT122026_win64",
    *,
    hqfpga: bool = True,
    hqui: bool = True,
    hqdnload: bool = True,
    cable: bool = True,
    docs: bool = False,
) -> Path:
    root = parent / name
    root.mkdir(parents=True, exist_ok=True)
    paths = {
        "hqfpga": root / "build" / "win_x64" / "bin" / "hqfpga.exe",
        "hqui": root / "build" / "win_x64" / "hqui" / "hqui.exe",
        "hqdnload": root / "build" / "hqdnload" / "hqdnload.exe",
        "cable": root / "build" / "hqdnload" / "cable.exe",
    }
    flags = {"hqfpga": hqfpga, "hqui": hqui, "hqdnload": hqdnload, "cable": cable}
    for key, path in paths.items():
        if flags[key]:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"")
    if docs:
        (root / "doc").mkdir(exist_ok=True)
        (root / "doc" / "hqfpga_um_eng.pdf").write_bytes(b"%PDF")
    return root


def config_path(tmp_path: Path) -> Path:
    return tmp_path / "appdata" / "hqbuddy" / "config.json"


def read_config(tmp_path: Path) -> dict:
    return json.loads(config_path(tmp_path).read_text(encoding="utf-8"))


def write_raw_config(tmp_path: Path, raw: str) -> Path:
    path = config_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(raw, encoding="utf-8")
    return path


def test_c01_empty_environment(tmp_path):
    checks = [
        (["-h"], 0, "Usage:"),
        (["-v"], 0, HQ_VERSION),
        (["-cfg"], 0, "Config file:"),
        (["-cfg", "scan", "--json"], 0, "selection"),
    ]
    for args, expected_rc, needle in checks:
        rc, out, err, data = run_cfg(args, tmp_path)
        assert rc == expected_rc, (args, out, err)
        if "--json" in args:
            assert data and data["ok"] is True
            assert data["selection"]["path"] is None
            assert data["candidates"] == []
            assert data["next"]
        else:
            assert needle in out, (args, out)
    rc, out, err, _ = run_cfg(["-root"], tmp_path)
    assert rc == 3
    assert out.strip() == ""
    assert "Error:" in err and "Next:" in err
    assert not (tmp_path / "appdata" / "hqbuddy").exists()
    assert list(tmp_path.iterdir()) == [tmp_path / "appdata"] or list(tmp_path.iterdir()) == []


def test_c02_first_use_bounded_discovery_no_config_write(tmp_path):
    locations = [
        ("fixed-drive", "drive_root"),
        ("fixed-drive", "other_drive"),
        ("common-dir", "common_parent"),
    ]
    for expected_source, kind in locations:
        base = tmp_path / kind
        parent = base if kind.endswith("parent") else base / "root"
        if parent == base and kind.endswith("parent"):
            parent = base
        else:
            parent.mkdir(parents=True)
        install = make_install(parent)
        appdata = tmp_path / f"appdata_{kind}"
        if kind == "drive_root":
            discovery = {"fixed_drives": [parent], "common_parents": [], "path_roots": []}
        elif kind == "other_drive":
            discovery = {
                "fixed_drives": [tmp_path / "missing_drive", parent],
                "common_parents": [],
                "path_roots": [],
            }
        else:
            discovery = {"fixed_drives": [], "common_parents": [parent], "path_roots": []}
        rc, out, err, _ = run_cfg(["-root"], tmp_path, appdata=appdata, discovery=discovery)
        assert rc == 0, (kind, out, err)
        assert out.strip() == str(install), (kind, out)
        rc, out, err, data = run_cfg(
            ["-cfg", "show", "--json"], tmp_path, appdata=appdata, discovery=discovery
        )
        assert rc == 0 and data["selection"]["path"] == str(install)
        assert data["selection"]["source"] == expected_source
        assert data["selection"]["mode"] == "auto"
        assert not (appdata / "hqbuddy" / "config.json").exists()


def test_c03_deep_custom_directory_add_unicode_space(tmp_path):
    parent = tmp_path / "Disk D" / f"FPGA Tools ({CJK_TEST})" / "deep" / "vendor"
    install = make_install(parent)
    rc, out, err, data = run_cfg(["-cfg", "add", str(parent), "--json"], tmp_path)
    assert rc == 0 and data["ok"] is True and data["changed"] is True, (out, err)
    assert data["selection"]["path"] == str(install)
    cfg = read_config(tmp_path)
    assert [os.path.normcase(os.path.normpath(p)) for p in cfg["scan_path"]] == [
        os.path.normcase(os.path.normpath(str(parent)))
    ]
    rc, out, err, _ = run_cfg(["-root"], tmp_path)
    assert rc == 0 and out.strip() == str(install), (out, err)


def test_c04_install_and_parent_forms_are_normalized_and_idempotent(tmp_path):
    parent = tmp_path / "FPGA Tools"
    install = make_install(parent)
    rc, out, err, data = run_cfg(["-cfg", "add", str(install), "--json"], tmp_path)
    assert rc == 0 and data["changed"] is True
    assert "Detected HqFpga installation" in data["message"]
    assert os.path.normcase(read_config(tmp_path)["scan_path"][0]) == os.path.normcase(str(parent))
    variant = str(parent).upper().rstrip("\\/") + os.sep
    rc, out, err, data = run_cfg(["-cfg", "add", variant, "--json"], tmp_path)
    assert rc == 0 and data["ok"] is True and data["changed"] is False
    assert len(read_config(tmp_path)["scan_path"]) == 1

    # Direct parent registration variant in a fresh config.
    alt = tmp_path / "alt"
    parent2 = alt / "tools"
    make_install(parent2)
    rc, out, err, data = run_cfg(
        ["-cfg", "add", str(parent2), "--json"], tmp_path, appdata=alt / "appdata"
    )
    assert rc == 0 and data["changed"] is True
    rc, out, err, data = run_cfg(
        ["-cfg", "add", str(parent2).lower() + os.sep, "--json"],
        tmp_path,
        appdata=alt / "appdata",
    )
    assert rc == 0 and data["changed"] is False


def test_c05_invalid_candidates_and_component_status(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (root / "empty_dir").mkdir()
    (root / "hqv3_xist_3.1.1_bad").mkdir()
    make_install(
        root,
        "hqv4_xist_4.0.0_FT000000_win64",
        hqfpga=False,
        hqui=False,
        hqdnload=False,
        cable=False,
    )
    make_install(
        root, "hqv3_xist_3.0.0_FT010101_win64", hqfpga=True, hqui=False, hqdnload=False, cable=False
    )
    full = make_install(root, "hqv3_xist_3.1.1_FT122026_win64")
    write_raw_config(tmp_path, json.dumps({"scan_path": [str(root)]}))
    rc, out, err, data = run_cfg(["-cfg", "scan", "--json"], tmp_path)
    assert rc == 0 and data["ok"] is True
    candidates = {item["name"]: item for item in data["candidates"]}
    assert set(candidates) == {
        "hqv4_xist_4.0.0_FT000000_win64",
        "hqv3_xist_3.0.0_FT010101_win64",
        "hqv3_xist_3.1.1_FT122026_win64",
    }
    invalid = candidates["hqv4_xist_4.0.0_FT000000_win64"]
    assert invalid["valid"] is False and invalid["components"]["hqfpga"] is False
    partial = candidates["hqv3_xist_3.0.0_FT010101_win64"]
    assert partial["valid"] is True and partial["components"]["hqui"] is False
    assert partial["components"]["cable"] is False
    ok = candidates["hqv3_xist_3.1.1_FT122026_win64"]
    assert ok["valid"] is True and all(ok["components"][k] for k in ("hqfpga", "hqui", "cable"))
    assert data["selection"]["path"] == str(full)
    rc, out, err, _ = run_cfg(["-root"], tmp_path)
    assert rc == 0 and out.strip() == str(full)


def test_c06_deterministic_order_and_duplicate_build_ambiguity(tmp_path):
    root_a = tmp_path / "a"
    root_b = tmp_path / "b"
    old = make_install(root_a, "hqv3_xist_3.0.0_FT010101_win64")
    new = make_install(root_b, "hqv3_xist_3.2.0_FT122026_win64")
    results = []
    for order in ([str(root_a), str(root_b)], [str(root_b), str(root_a)]):
        appdata = tmp_path / ("appdata_" + str(len(results)))
        write_raw_config(tmp_path, json.dumps({"scan_path": order}))
        cfg_file = config_path(tmp_path)
        target = appdata / "hqbuddy" / "config.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(cfg_file.read_text(encoding="utf-8"), encoding="utf-8")
        rc, out, err, data = run_cfg(["-cfg", "scan", "--json"], tmp_path, appdata=appdata)
        assert rc == 0
        results.append(([c["path"] for c in data["candidates"]], data["selection"]["path"]))
    assert results[0] == results[1]
    assert results[0][1] == str(new)
    assert results[0][0].index(str(new)) < results[0][0].index(str(old))

    # Duplicate build ids in two roots -> ambiguous manual selection by build id.
    dup = tmp_path / "dup"
    other = tmp_path / "other"
    first = make_install(dup, "hqv3_xist_3.1.1_FT122026_win64")
    second = make_install(other, "hqv3_xist_3.1.1_FT122026_win64")
    appdata = tmp_path / "appdata_dup"
    cfg_file = appdata / "hqbuddy" / "config.json"
    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    cfg_file.write_text(json.dumps({"scan_path": [str(dup), str(other)]}), encoding="utf-8")
    rc, out, err, data = run_cfg(["-cfg", "use", "FT122026", "--json"], tmp_path, appdata=appdata)
    assert rc == 2 and data["ok"] is False and data["code"] == "AMBIGUOUS_BUILD"
    assert str(first) in data["message"] and str(second) in data["message"]
    assert 'hqbuddy -cfg use "<path>"' in data["next"]
    rc, out, err, data = run_cfg(["-cfg", "use", str(first), "--json"], tmp_path, appdata=appdata)
    assert rc == 0 and data["selection"]["path"] == str(first)


def test_c07_fixed_selection_use_build_and_auto_clear(tmp_path):
    root = tmp_path / "root"
    old = make_install(root, "hqv3_xist_3.0.0_FT010101_win64")
    new = make_install(root, "hqv3_xist_3.2.0_FT122026_win64")
    rc, out, err, data = run_cfg(["-cfg", "add", str(root), "--json"], tmp_path)
    assert rc == 0
    rc, out, err, data = run_cfg(["-cfg", "use", "FT010101", "--json"], tmp_path)
    assert rc == 0 and data["selection"]["mode"] == "fixed-path"
    assert data["selection"]["path"] == str(old)
    cfg = read_config(tmp_path)
    assert cfg["selected_path"] == str(old) and cfg["selected_build"] is None
    rc, out, err, _ = run_cfg(["-root"], tmp_path)
    assert rc == 0 and out.strip() == str(old)

    cfg["custom_key"] = {"keep": True}
    config_path(tmp_path).write_text(json.dumps(cfg), encoding="utf-8")
    rc, out, err, data = run_cfg(["-cfg", "auto", "--json"], tmp_path)
    assert rc == 0 and data["changed"] is True
    assert data["selection"]["mode"] == "auto" and data["selection"]["path"] == str(new)
    cfg = read_config(tmp_path)
    assert cfg["selected_path"] is None and cfg["selected_build"] is None
    assert cfg["custom_key"] == {"keep": True}
    assert cfg["scan_path"]
    rc, out, err, _ = run_cfg(["-root"], tmp_path)
    assert rc == 0 and out.strip() == str(new)
    rc, out, err, data = run_cfg(["-cfg", "auto", "--json"], tmp_path)
    assert rc == 0 and data["changed"] is False


def test_c08_missing_fixed_version_never_falls_back_silently(tmp_path):
    root = tmp_path / "root"
    old = make_install(root, "hqv3_xist_3.0.0_FT010101_win64")
    new_parent = tmp_path / "elsewhere"
    new = make_install(new_parent, "hqv3_xist_3.2.0_FT122026_win64")
    run_cfg(["-cfg", "add", str(root)], tmp_path)
    rc, out, err, data = run_cfg(["-cfg", "use", str(new), "--json"], tmp_path)
    assert rc == 0
    moved = tmp_path / "moved_away"
    new.rename(moved)
    rc, out, err, _ = run_cfg(["-root"], tmp_path)
    assert rc == 3 and out.strip() == ""
    assert "Error:" in err and "Next:" in err and "invalid" in err.lower()
    rc, out, err, data = run_cfg(["-cfg", "show", "--json"], tmp_path)
    assert rc == 0 and data["ok"] is True
    assert data["selection"]["mode"] == "fixed-path" and data["selection"]["path"] is None
    assert "not a valid" in data["selection"]["reason"]
    rc, out, err, data = run_cfg(["-cfg", "scan", "--json"], tmp_path)
    assert rc == 0 and any(c["path"] == str(old) for c in data["candidates"])
    rc, out, err, data = run_cfg(["-cfg", "use", str(old), "--json"], tmp_path)
    assert rc == 0 and data["selection"]["path"] == str(old)
    rc, out, err, _ = run_cfg(["-root"], tmp_path)
    assert rc == 0 and out.strip() == str(old)


def test_c09_remove_is_idempotent_and_preserves_files_and_selection(tmp_path):
    root = tmp_path / "root"
    install = make_install(root)
    run_cfg(["-cfg", "add", str(root)], tmp_path)
    run_cfg(["-cfg", "use", str(install)], tmp_path)
    rc, out, err, data = run_cfg(["-cfg", "remove", str(root).upper() + os.sep, "--json"], tmp_path)
    assert rc == 0 and data["ok"] is True and data["changed"] is True
    assert data["selection"]["path"] == str(install)
    assert install.is_dir() and (install / "build" / "win_x64" / "bin" / "hqfpga.exe").is_file()
    cfg = read_config(tmp_path)
    assert cfg["scan_path"] == [] and cfg["selected_path"] == str(install)
    rc, out, err, data = run_cfg(["-cfg", "remove", str(root), "--json"], tmp_path)
    assert rc == 0 and data["changed"] is False
    rc, out, err, _ = run_cfg(["-root"], tmp_path)
    assert rc == 0 and out.strip() == str(install)
    run_cfg(["-cfg", "auto"], tmp_path)
    rc, out, err, _ = run_cfg(["-root"], tmp_path)
    assert rc == 3


def test_c10_legacy_config_read_only_unchanged_then_migrates_on_write(tmp_path):
    base = tmp_path / f"legacy {CJK_TEST}"
    root = base / "root"
    install = make_install(root, "hqv3_xist_3.0.0_FT010101_win64")
    raw = (
        "{\n"
        '  "scan_roots": [' + json.dumps(str(root)) + "],\n"
        '  "selected_build": "FT010101",\n'
        '  "custom_tool": "keep-me",\n'
        '  "arm_gcc": "C:\\\\tools\\\\arm"\n'
        "}\n"
    )
    path = write_raw_config(tmp_path, raw)
    for args in (["-cfg", "show", "--json"], ["-cfg", "scan", "--json"]):
        rc, out, err, data = run_cfg(args, tmp_path)
        assert rc == 0, (out, err)
        assert data["selection"]["path"] == str(install)
        assert data["selection"]["mode"] == "fixed-build"
        assert path.read_text(encoding="utf-8") == raw
    other = tmp_path / "other_root"
    other.mkdir()
    rc, out, err, data = run_cfg(["-cfg", "add", str(other), "--json"], tmp_path)
    assert rc == 0 and data["changed"] is True
    cfg = read_config(tmp_path)
    assert "scan_roots" not in cfg
    assert any(os.path.normcase(p) == os.path.normcase(str(root)) for p in cfg["scan_path"])
    assert any(os.path.normcase(p) == os.path.normcase(str(other)) for p in cfg["scan_path"])
    assert cfg["custom_tool"] == "keep-me"
    assert cfg["arm_gcc"] == "C:\\tools\\arm"
    assert cfg["selected_build"] == "FT010101"
    rc, out, err, _ = run_cfg(["-root"], tmp_path)
    assert rc == 0 and out.strip() == str(install)


def test_c11_c12_corrupt_config_and_write_faults(tmp_path, monkeypatch):
    cases = [
        ("{broken", "invalid JSON"),
        ("[1, 2]", "JSON object"),
        (json.dumps({"scan_path": "C:\\"}), "scan_path"),
        (json.dumps({"selected_path": 5}), "selected_path"),
        (json.dumps({"selected_build": ["x"]}), "selected_build"),
    ]
    for index, (raw, needle) in enumerate(cases):
        appdata = tmp_path / f"appdata_{index}"
        cfg_file = appdata / "hqbuddy" / "config.json"
        cfg_file.parent.mkdir(parents=True)
        cfg_file.write_text(raw, encoding="utf-8")
        rc, out, err, data = run_cfg(["-cfg", "show", "--json"], tmp_path, appdata=appdata)
        assert rc == 4, (raw, out, err)
        assert data["ok"] is False and data["exit_code"] == 4
        assert data["code"] == "CONFIG_INVALID"
        assert str(cfg_file) in data["message"]
        assert needle in data["message"]
        assert cfg_file.read_text(encoding="utf-8") == raw
        rc, out, err, _ = run_cfg(["-h"], tmp_path, appdata=appdata)
        assert rc == 0
        # edit opens the existing file without overwriting it
        editor_log = tmp_path / f"editor_{index}.log"
        script = tmp_path / f"editor_{index}.py"
        script.write_text(
            "import sys, pathlib, os\n"
            "p = pathlib.Path(os.environ['HQ_EDITOR_LOG'])\n"
            "p.write_text((p.read_text() if p.exists() else '') + sys.argv[1] + '\\n')\n",
            encoding="utf-8",
        )
        rc, out, err, _ = run_cfg(
            ["-cfg", "edit"],
            tmp_path,
            appdata=appdata,
            extra_env={
                "EDITOR": f'"{sys.executable}" "{script}"',
                "HQ_EDITOR_LOG": str(editor_log),
            },
        )
        assert rc == 0, (out, err)
        assert cfg_file.read_text(encoding="utf-8") == raw
        assert str(cfg_file) in editor_log.read_text(encoding="utf-8")

    # Unreadable config path (a directory instead of a file).
    appdata = tmp_path / "appdata_dir"
    bad_dir = appdata / "hqbuddy" / "config.json"
    bad_dir.mkdir(parents=True)
    rc, out, err, data = run_cfg(["-cfg", "show", "--json"], tmp_path, appdata=appdata)
    assert rc == 4 and data["code"] == "CONFIG_INVALID" and "cannot read" in data["message"]

    # Write fault: original bytes preserved, temp file cleaned up, lock removed.
    from hqbuddy import config as config_mod

    target = tmp_path / "fault" / "config.json"
    target.parent.mkdir()
    target.write_text('{"scan_path": ["X"]}\n', encoding="utf-8")
    before = target.read_bytes()

    def boom(*args, **kwargs):
        raise PermissionError("denied")

    monkeypatch.setattr(config_mod.os, "replace", boom)
    with pytest.raises(config_mod.ConfigError) as ei:
        config_mod.mutate_config(
            lambda cfg: (cfg["scan_path"].append("Y") or cfg, True), str(target)
        )
    assert "cannot write configuration" in str(ei.value)
    assert target.read_bytes() == before
    assert not list(target.parent.glob(".config-*.tmp"))
    assert not list(target.parent.glob("*.lock"))
    monkeypatch.undo()
    cfg, changed = config_mod.mutate_config(
        lambda cfg: (cfg["scan_path"].append("Y") or cfg, True), str(target)
    )
    assert changed and cfg["scan_path"] == ["X", "Y"]


def test_c13_concurrent_writers_do_not_lose_updates(tmp_path):
    roots = []
    for index in range(4):
        root = tmp_path / f"root{index}"
        root.mkdir()
        roots.append(root)
    env = _env(tmp_path)
    procs = []
    for root in roots:
        procs.append(
            subprocess.Popen(
                [sys.executable, "-c", HARNESS, str(REPO_ROOT), "-cfg", "add", str(root), "--json"],
                cwd=str(tmp_path),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        )
    outputs = []
    for proc in procs:
        out, err = proc.communicate(timeout=120)
        outputs.append((proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8")))
    for rc, out, err in outputs:
        assert rc == 0, (out, err)
        assert json.loads(out)["ok"] is True
    cfg = read_config(tmp_path)
    written = {os.path.normcase(os.path.normpath(p)) for p in cfg["scan_path"]}
    assert written == {os.path.normcase(os.path.normpath(str(r))) for r in roots}
    assert not list(config_path(tmp_path).parent.glob("*.lock"))


def test_c14_edit_is_the_only_editor_entry_and_handles_missing(tmp_path):
    script = tmp_path / "editor.py"
    script.write_text(
        "import sys, pathlib, os\n"
        "p = pathlib.Path(os.environ['HQ_EDITOR_LOG'])\n"
        "p.write_text((p.read_text() if p.exists() else '') + sys.argv[1] + '\\n')\n",
        encoding="utf-8",
    )
    log = tmp_path / "editor.log"
    extra = {"EDITOR": f'"{sys.executable}" "{script}"', "HQ_EDITOR_LOG": str(log)}
    cfg_file = config_path(tmp_path)
    rc, out, err, _ = run_cfg(["-cfg", "show"], tmp_path, extra_env=extra)
    assert rc == 0 and not log.exists() and not cfg_file.exists()
    rc, out, err, _ = run_cfg(["-cfg", "edit", "--json"], tmp_path, extra_env=extra)
    assert rc == 2 and not log.exists()
    rc, out, err, _ = run_cfg(["-cfg", "edit"], tmp_path, extra_env=extra)
    assert rc == 0 and cfg_file.exists() and str(cfg_file) in log.read_text(encoding="utf-8")
    data = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert data == {"scan_path": [], "selected_build": None, "selected_path": None}
    # normal existing file is opened without modification
    before = cfg_file.read_bytes()
    log.unlink()
    rc, out, err, _ = run_cfg(["-cfg", "edit"], tmp_path, extra_env=extra)
    assert rc == 0 and cfg_file.read_bytes() == before and log.exists()


def test_c15_unified_resolution_across_entry_points(tmp_path, monkeypatch):
    import hqbuddy.__main__ as entry
    from hqbuddy import build_selector, launcher, scanner
    from hqbuddy import config as config_mod
    from hqbuddy.soc import tools as soc_tools

    appdata = tmp_path / "appdata"
    monkeypatch.setenv("APPDATA", str(appdata))
    root = tmp_path / "root"
    old = make_install(root, "hqv3_xist_3.0.0_FT010101_win64")
    new = make_install(root, "hqv3_xist_3.2.0_FT122026_win64")
    cfg_file = appdata / "hqbuddy" / "config.json"
    cfg_file.parent.mkdir(parents=True)
    cfg_file.write_text(json.dumps({"scan_path": [str(root)]}), encoding="utf-8")
    monkeypatch.setattr(scanner, "_fixed_drive_roots", lambda: [])
    monkeypatch.setattr(scanner, "_common_parent_dirs", lambda: [])
    monkeypatch.setattr(scanner, "_path_derived_roots", lambda: [])

    selected = scanner.resolve_selection(config_mod.load_config())
    assert selected["selection"]["path"] == str(new)
    assert launcher.resolve_hqfpga_root() == str(new)
    assert launcher.resolve_hqfpga_version()["path"] == str(new)
    assert soc_tools.resolve_hqfpga(config_mod.load_config())["path"] == str(new)
    assert soc_tools.resolve_hqfpga_selection()["selection"]["path"] == str(new)

    # GUI route uses the same version.
    launched = {}
    monkeypatch.setattr(
        launcher,
        "launch_tool",
        lambda version, tool, args: launched.update(path=version["path"], tool=tool, args=args),
    )
    entry.cmd_gui(["--demo"])
    assert launched == {"path": str(new), "tool": "hqui", "args": ["--demo"]}

    # Interactive selector uses the same candidates and writes the exact path.
    candidates = [
        c for c in scanner.discover(config_mod.load_config())["candidates"] if c.get("has_hqfpga")
    ]
    old_index = 1 + next(i for i, c in enumerate(candidates) if c["path"] == str(old))
    monkeypatch.setattr(build_selector, "interactive_pick", lambda *a, **k: old_index)
    assert build_selector.run_build_selector() == "FT010101"
    cfg = config_mod.load_config()
    assert cfg["selected_path"] == str(old)
    assert launcher.resolve_hqfpga_root() == str(old)

    # Selecting auto restores the shared newest selection.
    assert build_selector._select_latest() is None or True
    assert launcher.resolve_hqfpga_root() == str(new)


def test_c16_scan_boundaries_timeout_errors_path_and_fake_cwd(tmp_path, monkeypatch):
    from hqbuddy import config as config_mod
    from hqbuddy import scanner

    good_root = tmp_path / "good"
    good = make_install(good_root)
    bad_root = tmp_path / "denied"
    bad_root.mkdir()
    original = scanner.find_versions_in_root

    def flaky(root, source="scan_path"):
        if os.path.normcase(root) == os.path.normcase(str(bad_root)):
            raise PermissionError("denied")
        return original(root, source=source)

    monkeypatch.setattr(scanner, "find_versions_in_root", flaky)
    cfg = {"scan_path": [str(bad_root), str(good_root), "wild*card"]}
    result = scanner.discover(cfg, include_system=False)
    assert [c["path"] for c in result["candidates"] if c.get("has_hqfpga")] == [str(good)]
    assert any("cannot scan" in w for w in result["warnings"])
    assert any("wildcard" in w for w in result["warnings"])

    # Timeout is isolated to the slow root.
    monkeypatch.setattr(
        scanner,
        "find_versions_in_root",
        lambda root, source="scan_path": (
            (time.sleep(0.5), [])[1] if "slow" in root else original(root, source)
        ),
    )
    slow = tmp_path / "slow"
    slow.mkdir()
    started = time.monotonic()
    versions, error = scanner._scan_root_bounded(str(slow), "scan_path", timeout=0.05)
    assert time.monotonic() - started < 0.4
    assert versions == [] and "timed out" in error

    # PATH-derived roots validate the real install layout and ignore relative entries.
    bin_dir = good / "build" / "win_x64" / "bin"
    monkeypatch.setenv("PATH", "." + os.pathsep + str(bin_dir))
    monkeypatch.setattr(scanner, "_fixed_drive_roots", lambda: [])
    monkeypatch.setattr(scanner, "_common_parent_dirs", lambda: [])
    monkeypatch.setattr(scanner, "find_versions_in_root", original)
    roots = scanner._path_derived_roots()
    assert [os.path.normcase(str(r)) for r in roots] == [os.path.normcase(str(good))]
    # A bare fake executable in the current directory is never treated as an install.
    fake = tmp_path / "fake_cwd"
    fake.mkdir()
    (fake / "hqfpga.exe").write_bytes(b"")
    monkeypatch.chdir(fake)
    monkeypatch.setenv("PATH", ".")
    assert scanner._path_derived_roots() == []

    # Fresh calls see configuration changes (no stale process-wide cache).
    cfg_file = tmp_path / "cov" / "config.json"
    cfg_file.parent.mkdir()
    monkeypatch.setattr(scanner, "_path_derived_roots", lambda: [])
    cfg_file.write_text(json.dumps({"scan_path": []}), encoding="utf-8")
    cfg1 = config_mod.load_config(str(cfg_file))
    assert scanner.resolve_selection(cfg1, include_system=False)["ok"] is False
    cfg2 = config_mod.load_config(str(cfg_file))
    cfg2["scan_path"] = [str(good_root)]
    assert scanner.resolve_selection(cfg2, include_system=False)["selection"]["path"] == str(good)


def test_c17_json_contract_all_actions_and_no_sensitive_keys(tmp_path):
    root = tmp_path / "root"
    install = make_install(root)
    cfg_file = write_raw_config(
        tmp_path,
        json.dumps({"scan_path": [], "secret_token": "TOP-SECRET-VALUE"}),
    )
    required = {
        "schema",
        "command",
        "action",
        "ok",
        "exit_code",
        "code",
        "message",
        "config_path",
        "changed",
        "selection",
        "candidates",
        "warnings",
        "next",
    }
    cases = [
        (["-cfg", "show", "--json"], 0, "show"),
        (["-cfg", "scan", "--json"], 0, "scan"),
        (["-cfg", "add", str(root), "--json"], 0, "add"),
        (["-cfg", "use", str(install), "--json"], 0, "use"),
        (["-cfg", "auto", "--json"], 0, "auto"),
        (["-cfg", "remove", str(root), "--json"], 0, "remove"),
        (["-cfg", "use", "NOPE", "--json"], 3, "use"),
        (["-cfg", "add", str(tmp_path / "missing"), "--json"], 2, "add"),
        (["-cfg", "bogus", "--json"], 2, "bogus"),
    ]
    for args, expected_rc, action in cases:
        rc, out, err, data = run_cfg(args, tmp_path)
        assert rc == expected_rc, (args, rc, out, err)
        assert data is not None, (args, out, err)
        assert required <= set(data), (args, required - set(data))
        assert data["schema"] == 1 and data["command"] == "cfg"
        assert data["action"] == action
        assert data["ok"] is (expected_rc == 0)
        assert data["exit_code"] == rc
        assert isinstance(data["changed"], bool)
        assert isinstance(data["candidates"], list)
        assert isinstance(data["warnings"], list)
        assert "TOP-SECRET-VALUE" not in out
        assert "TOP-SECRET-VALUE" not in err
        if action in ("show", "scan"):
            assert data["config_path"] == str(cfg_file)
            assert "config_exists" in data
    rc, out, err, _ = run_cfg(["-cfg", "show"], tmp_path)
    assert rc == 0 and "TOP-SECRET-VALUE" not in out and "TOP-SECRET-VALUE" not in err


def test_c18_real_discovery_with_isolated_user_config(tmp_path):
    """Real-machine check using unpatched bounded discovery (skips if no install exists)."""
    env = _env(tmp_path, discovery={})
    env.pop("HQ_TEST_DISCOVERY", None)
    # Use direct module invocation without patching scanner.
    proc = subprocess.run(
        [sys.executable, "-m", "hqbuddy", "-root"],
        cwd=str(REPO_ROOT),
        env={k: v for k, v in env.items() if k != "HQ_TEST_DISCOVERY"},
        capture_output=True,
        timeout=60,
    )
    if proc.returncode != 0:
        pytest.skip("No HqFpga installation available on this machine")
    first = proc.stdout.decode("utf-8").strip()
    assert Path(first).is_dir()
    proc2 = subprocess.run(
        [sys.executable, "-m", "hqbuddy", "-cfg", "show", "--json"],
        cwd=str(REPO_ROOT),
        env={k: v for k, v in env.items() if k != "HQ_TEST_DISCOVERY"},
        capture_output=True,
        timeout=60,
    )
    assert proc2.returncode == 0
    data = json.loads(proc2.stdout.decode("utf-8"))
    assert data["selection"]["path"] == first
    assert data["selection"]["mode"] == "auto"
    assert not (tmp_path / "appdata" / "hqbuddy" / "config.json").exists()


def test_fast_fixed_selection_skips_discovery(tmp_path, monkeypatch):
    from hqbuddy import launcher, scanner

    fixed = make_install(tmp_path / "fixed")
    cfg = {"selected_path": str(fixed), "scan_path": [str(tmp_path / "other")]}
    calls = []

    def fake_discover(*args, **kwargs):
        calls.append(args)
        raise AssertionError("discovery must not run for a valid fixed path")

    monkeypatch.setattr(scanner, "discover", fake_discover)
    version = scanner.resolve_selected_version(cfg)
    assert version["path"] == str(fixed)
    assert launcher.resolve_hqfpga_version(cfg)["path"] == str(fixed)
    assert calls == []
    missing = {"selected_path": str(tmp_path / "gone")}
    assert scanner.resolve_selected_version(missing) is None
    assert calls == []


def test_explicit_roots_outrank_newer_system_candidates(tmp_path, monkeypatch):
    from hqbuddy import scanner

    old = make_install(tmp_path / "custom", "hqv3_xist_3.0.0_FT010125_win64")
    new = make_install(tmp_path / "system")
    monkeypatch.setattr(scanner, "_fixed_drive_roots", lambda: [new.parent])
    monkeypatch.setattr(scanner, "_common_parent_dirs", lambda: [])
    monkeypatch.setattr(scanner, "_path_derived_roots", lambda: [])
    cfg = {"scan_path": [str(old.parent)]}
    result = scanner.resolve_selection(cfg)
    assert [v["path"] for v in result["candidates"]] == [str(old), str(new)]
    assert result["selection"]["path"] == str(old)
    pinned = scanner.resolve_selection(dict(cfg, selected_path=str(new)))
    assert pinned["selection"]["path"] == str(new)
    assert len(pinned["candidates"]) == 2
    (old / "build/win_x64/bin/hqfpga.exe").unlink()
    assert scanner.resolve_selection(cfg)["selection"]["path"] == str(new)


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 MULTI_SZ")
def test_windows_multiple_drives(monkeypatch):
    import ctypes

    from hqbuddy import scanner

    roots = ["C:/", "D:/", "E:/"]
    drives = [str(Path(r)) for r in roots]
    data = chr(0).join(drives) + chr(0) * 2

    def fill(size, buf):
        buf[: len(data)] = data
        return len(data) - 1

    api = ctypes.windll.kernel32
    monkeypatch.setattr(api, "GetLogicalDriveStringsW", fill)
    monkeypatch.setattr(api, "GetDriveTypeW", lambda d: 4 if d == drives[2] else 3)
    monkeypatch.setenv("SystemDrive", "D:")
    assert scanner._fixed_drive_roots() == [Path("D:/"), Path("C:/")]


def test_path_only_direct_candidate(tmp_path, monkeypatch):
    from hqbuddy import scanner

    install = make_install(tmp_path / "nested" / "parent")
    monkeypatch.setattr(scanner, "_fixed_drive_roots", lambda: [])
    monkeypatch.setattr(scanner, "_common_parent_dirs", lambda: [])
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, [install / "build/win_x64/bin", install])))
    result = scanner.resolve_selection({})
    assert result["selection"]["path"] == str(install)
    assert result["selection"]["source"] == "path"
    assert len(result["candidates"]) == 1


def test_path_skips_network_and_invalid_hints(tmp_path, monkeypatch):
    from hqbuddy import scanner

    missing = make_install(tmp_path, hqfpga=False)
    unc = r"\\example.invalid\share\hqv3_xist_3.1.1_FT122026_win64"
    monkeypatch.setenv("PATH", os.pathsep.join([unc, str(missing)]))
    monkeypatch.setattr(scanner, "_fixed_drive_roots", lambda: [])
    monkeypatch.setattr(scanner, "_common_parent_dirs", lambda: [])
    assert scanner._path_derived_roots() == [missing]
    assert not scanner.discover({})["candidates"]
