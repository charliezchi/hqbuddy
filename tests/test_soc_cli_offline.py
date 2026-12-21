import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

from soc_test_utils import REPO_ROOT, isolated_env, minimal_sk7z_zip, run_soc, write_fake_arm_tools


def _env(tmp_path, name="env", path_dirs=None):
    base = tmp_path / name
    return isolated_env(base / "appdata", base / "home", path_dirs=path_dirs)


def test_a01_legacy_commands_removed(tmp_path):
    env = _env(tmp_path)
    cwd = tmp_path / "work"
    cwd.mkdir()
    for old in (
        ["-list_soc"],
        ["-new_soc", "x"],
        ["-mcu_build"],
        ["-merge_bin", "a", "b"],
        ["-tinysoc", "bin"],
    ):
        r = subprocess.run(
            [sys.executable, "-m", "hqbuddy"] + old, cwd=str(cwd), env=env, capture_output=True
        )
        assert r.returncode != 0
        out = (r.stdout + r.stderr).decode("utf-8", "replace")
        assert "unknown option" in out or "Error" in out
        assert not list(cwd.iterdir())
    r = subprocess.run(
        [sys.executable, "-m", "hqbuddy", "-h"], cwd=str(REPO_ROOT), env=env, capture_output=True
    )
    text = r.stdout.decode("utf-8", "replace")
    for old in ("-new_soc", "-list_soc", "-mcu_build", "-merge_bin", "-tinysoc"):
        assert old not in text
    assert "-soc" in text
    rc, out, err, data = run_soc(["--help"], REPO_ROOT, env)
    assert rc == 0 and "list" in out and "build" in out


def test_a02_only_gcc_old_config_preserved(tmp_path):
    env = _env(tmp_path)
    cfg_dir = Path(env["APPDATA"]) / "hqbuddy"
    cfg_dir.mkdir(parents=True)
    cfg = {
        "scan_path": ["C:\\no_such_dir"],
        "selected_build": None,
        "mcu_toolchain": "keil",
        "keil_uv4": str(tmp_path / "UV4.exe"),
    }
    cfg_path = cfg_dir / "config.json"
    raw = json.dumps(cfg, indent=2) + "\n"
    cfg_path.write_text(raw, encoding="utf-8")
    # fake UV4 trap that would write a marker if launched
    marker = tmp_path / "uv4_ran.txt"
    trap = tmp_path / "UV4.cmd"
    trap.write_text(f'@echo ran> "{marker}"\r\n', encoding="ascii")
    # also a fake managed-like empty config test
    rc, out, err, data = run_soc(
        ["doctor", "--target", "sa5z50", "--for", "mcu"], tmp_path, env, json_mode=True
    )
    assert rc == 3 and data["ok"] is False and data["exit_code"] == 3
    assert cfg_path.read_text(encoding="utf-8") == raw
    assert not marker.exists()
    assert "gcc" in data["message"].lower() or "arm" in data["message"]
    # no Keil/winreg registry probing in new SoC modules
    soc_dir = REPO_ROOT / "hqbuddy" / "soc"
    for p in soc_dir.glob("*.py"):
        t = p.read_text(encoding="utf-8").lower()
        assert "keil" not in t and "winreg" not in t and "_uv4" not in t


def test_a03_cli_contract_and_json(tmp_path):
    env = _env(tmp_path)
    cwd = tmp_path / "work"
    cwd.mkdir()
    # all subcommands --help
    for sub in (
        "list",
        "doctor",
        "new",
        "status",
        "build",
        "merge",
        "sim",
        "setup",
        "bin",
        "fw",
        "ocd",
        "boardtest",
    ):
        rc, out, err, _ = run_soc([sub, "--help"], cwd, env)
        assert rc == 0, (sub, out, err)
        assert "--json" in out
    # unknown argument + JSON single object with required fields
    rc, out, err, data = run_soc(["list", "--bogus", "--json"], cwd, env, json_mode=True)
    assert rc == 2
    assert data["schema"] == 1 and data["ok"] is False and data["exit_code"] == rc
    for k in ("code", "stage", "next", "command"):
        assert k in data
    assert out.count("\n{") == 0
    # missing required arg
    rc, out, err, data = run_soc(["new", "--json"], cwd, env, json_mode=True)
    assert rc == 2 and data["ok"] is False
    # success JSON list
    rc, out, err, data = run_soc(["list", "--json"], cwd, env, json_mode=True)
    assert rc == 0 and data["ok"] is True and data["exit_code"] == 0
    assert data["details"]["rows"]
    # unknown subcommand
    rc, out, err, data = run_soc(["bogus", "--json"], cwd, env, json_mode=True)
    assert rc == 2 and data["code"] == "BAD_ARGUMENT" or data["code"] == "UNKNOWN_SUBCOMMAND"
    # missing tool env doctor --for mcu JSON exit3
    rc, out, err, data = run_soc(
        ["doctor", "--target", "sa5z50", "--for", "mcu", "--json"], cwd, env, json_mode=True
    )
    assert rc == 3 and data["ok"] is False and data["exit_code"] == 3
    # GBK/other-encoding tool output decoding helper
    from hqbuddy.soc.runner import decode_output

    chinese_text = bytes.fromhex("e4b8ade69687e5b7a5e585b7e8be93e587ba").decode(
        "utf-8"
    )  # Chinese tool output
    assert decode_output(chinese_text.encode("gbk")) == chinese_text
    assert decode_output(b"\xff\xfe broken")  # never raises


def test_a04_project_discovery_move_and_errors(tmp_path):
    env = _env(tmp_path)
    base = tmp_path / bytes.fromhex("70726f6a20706172656e742028e6b58be8af9529").decode(
        "utf-8"
    )  # Chinese path suffix in parentheses
    base.mkdir()
    rc, out, err, data = run_soc(
        [
            "new",
            "demo30",
            "--target",
            "sa5z30",
            "--preset",
            "ex4_uart",
            "--dir",
            str(base),
            "--json",
        ],
        REPO_ROOT,
        env,
        json_mode=True,
    )
    assert rc == 0
    root = Path(data["details"]["root"])
    # from root and subdirectory without --project
    for cwd in (root, root / "MCU_Prj", root / "FPGA_Prj"):
        rc, out, err, d = run_soc(["status", "--json"], cwd, env, json_mode=True)
        assert rc == 0 and d["ok"] and d["target"] == "sa5z30"
        assert Path(d["details"]["root"]).resolve() == root.resolve()
    # move project directory: manifest relative paths still work
    moved = tmp_path / bytes.fromhex("6d6f7665642070726f6a6563742028e68bace58fb729").decode(
        "utf-8"
    )  # Chinese parentheses
    shutil.move(str(root), str(moved))
    rc, out, err, d = run_soc(
        ["status", "--project", str(moved), "--json"], tmp_path, env, json_mode=True
    )
    assert rc == 0 and d["ok"]
    # legacy double hqprj -> ambiguity error 2
    legacy = tmp_path / "legacy"
    (legacy / "FPGA_Prj" / "hq_prj").mkdir(parents=True)
    (legacy / "MCU_Prj").mkdir()
    h = legacy / "FPGA_Prj" / "hq_prj"
    for n in ("a.hqprj", "b.hqprj"):
        (h / n).write_text("PROJ_NAME=a\nDIE=SA5Z-30-D1\nTOP_MODULE=top\n", encoding="utf-8")
    rc, out, err, d = run_soc(
        ["status", "--project", str(legacy), "--json"], tmp_path, env, json_mode=True
    )
    assert rc == 2 and d["code"] == "PROJECT_AMBIGUOUS"
    assert "a.hqprj" in d["message"] and "b.hqprj" in d["message"]
    # unknown schema
    manifest = moved / "soc.json"
    good = json.loads(manifest.read_text(encoding="utf-8"))
    bad = dict(good)
    bad["schema"] = 9
    manifest.write_text(json.dumps(bad), encoding="utf-8")
    rc, out, err, d = run_soc(
        ["status", "--project", str(moved), "--json"], tmp_path, env, json_mode=True
    )
    assert rc == 2 and d["code"] == "UNKNOWN_SCHEMA"
    # path escape
    bad = dict(good)
    bad["fpga"] = "../../outside.hqprj"
    manifest.write_text(json.dumps(bad), encoding="utf-8")
    rc, out, err, d = run_soc(
        ["status", "--project", str(moved), "--json"], tmp_path, env, json_mode=True
    )
    assert rc == 2 and d["code"] == "PROJECT_PATH_ESCAPE"
    # DIE conflict
    bad = dict(good)
    bad["target"] = "sa5z50"
    manifest.write_text(json.dumps(bad), encoding="utf-8")
    rc, out, err, d = run_soc(
        ["status", "--project", str(moved), "--json"], tmp_path, env, json_mode=True
    )
    assert rc == 2 and d["code"] == "PROJECT_CONFLICT"


def test_a05_target_boundaries_and_80k_merge_unsupported(tmp_path):
    env = _env(tmp_path)

    def make_legacy(name, die):
        root = tmp_path / name
        (root / "FPGA_Prj").mkdir(parents=True)
        (root / "MCU_Prj").mkdir()
        hq = root / "FPGA_Prj" / "hq_prj.hqprj"
        hq.write_text(
            f"PROJ_NAME={name}\nFAMILY=SEAL\nDIE={die}\n"
            "PACKAGES=F484\nSPEEDS=7\nCONDITION=C\nTOP_MODULE=top\n",
            encoding="utf-8",
        )
        return root

    r50 = make_legacy("legacy50", "SA5Z-50-D0")
    r80 = make_legacy("legacy80", "SK7Z-80-D1")
    runk = make_legacy("legacyunk", "XX1-0")
    rc, out, err, d = run_soc(
        ["status", "--project", str(r50), "--json"], tmp_path, env, json_mode=True
    )
    assert rc == 0 and d["target"] == "sa5z50"
    rc, out, err, d = run_soc(
        ["status", "--project", str(r80), "--json"], tmp_path, env, json_mode=True
    )
    assert rc == 0 and d["target"] == "sk7z80"
    rc, out, err, d = run_soc(
        ["status", "--project", str(runk), "--json"], tmp_path, env, json_mode=True
    )
    assert rc == 2 and d["code"] == "UNKNOWN_TARGET"
    # 80K merge must be unsupported and must not start cable
    rc, out, err, d = run_soc(
        ["merge", "--project", str(r80), "--json"], tmp_path, env, json_mode=True
    )
    assert rc == 3 and d["code"] == "UNSUPPORTED"
    assert "cable" not in (d.get("log") or "")


def test_a06_all_presets_create_and_no_old_ide(tmp_path):
    env = _env(tmp_path)
    from hqbuddy.soc import presets

    base = tmp_path / "presets"
    manifests = {
        "sa5z30": presets._load_bundled_manifest("cm3"),
        "sa5z50": presets._load_bundled_manifest("star"),
    }
    assert len(manifests["sa5z30"]) == 19
    assert len(manifests["sa5z50"]) == 20
    for target, manifest in manifests.items():
        for preset in sorted(manifest):
            pname = f"{target}_{preset}"
            rc, out, err, d = run_soc(
                [
                    "new",
                    pname,
                    "--target",
                    target,
                    "--preset",
                    preset,
                    "--dir",
                    str(base),
                    "--json",
                ],
                REPO_ROOT,
                env,
                json_mode=True,
            )
            assert rc == 0, (target, preset, out, err)
            root = Path(d["details"]["root"])
            hq = root / "FPGA_Prj" / "hq_prj" / f"{pname}.hqprj"
            assert hq.is_file()
            text = hq.read_text(encoding="utf-8", errors="replace")
            assert f"PROJ_NAME={pname}" in text
            assert "$WORK_DIR$" in text
            assert "D:/" not in text and "C:/Users" not in text
            assert (root / "MCU_Prj" / "Lib" / "CMSIS").is_dir()
            assert list((root / "FPGA_Prj" / "hq_prj" / "constrain").glob("*.upc"))
            assert not list(root.rglob("*.uvprojx"))
            assert not list(root.rglob("MDK"))
            assert not list(root.rglob("*.bat"))
            if preset == "ex4_uart":
                assert (root / "MCU_Prj" / "Makefile").is_file()
                assert (root / "MCU_Prj" / "startup_gcc.s").is_file()
            else:
                assert d["details"]["data"]["gcc_supported"] is False
    # duplicate creation refused without overwrite
    root0 = base / "sa5z30_ex4_uart"
    marker = root0 / "keep.txt"
    marker.write_text("keep", encoding="utf-8")
    rc, out, err, d = run_soc(
        [
            "new",
            "sa5z30_ex4_uart",
            "--target",
            "sa5z30",
            "--preset",
            "ex4_uart",
            "--dir",
            str(base),
            "--json",
        ],
        REPO_ROOT,
        env,
        json_mode=True,
    )
    assert rc == 2 and d["code"] == "ALREADY_EXISTS"
    assert marker.read_text(encoding="utf-8") == "keep"


def test_a07_safe_zip_import_cases(tmp_path):
    env = _env(tmp_path)
    good = minimal_sk7z_zip(tmp_path / "good.zip")
    base = tmp_path / "imports"
    base.mkdir()
    rc, out, err, d = run_soc(
        [
            "new",
            "demo80",
            "--target",
            "sk7z80",
            "--preset",
            "ex4_uart",
            "--dir",
            str(base),
            "--demo",
            str(good),
            "--json",
        ],
        REPO_ROOT,
        env,
        json_mode=True,
    )
    assert rc == 0, (out, err)
    root = Path(d["details"]["root"])
    src = d["details"]["data"]["source"]
    assert src["kind"] == "vendor-zip"
    assert src["sha256"] == hashlib.sha256(good.read_bytes()).hexdigest()
    assert src["importer"] == "1" and src["archive"] == "good.zip"
    assert not list(root.rglob("*.bat")) and not list(root.rglob("MDK"))
    assert (root / "MCU_Prj" / "Makefile").is_file()
    assert (root / "FPGA_Prj" / "rtl" / "demo_top.v").is_file()
    # missing wrapper rejected, no half project
    bad_wrap = minimal_sk7z_zip(tmp_path / "bad_wrap.zip", include_wrapper=False)
    rc, out, err, d = run_soc(
        [
            "new",
            "badwrap",
            "--target",
            "sk7z80",
            "--preset",
            "ex4_uart",
            "--dir",
            str(base),
            "--demo",
            str(bad_wrap),
            "--json",
        ],
        REPO_ROOT,
        env,
        json_mode=True,
    )
    assert rc != 0 and not (base / "badwrap").exists()
    # traversal entry rejected
    trav = minimal_sk7z_zip(tmp_path / "trav.zip", extra_entries={"../evil.txt": "x"})
    rc, out, err, d = run_soc(
        [
            "new",
            "trav",
            "--target",
            "sk7z80",
            "--preset",
            "ex4_uart",
            "--dir",
            str(base),
            "--demo",
            str(trav),
            "--json",
        ],
        REPO_ROOT,
        env,
        json_mode=True,
    )
    assert rc != 0 and d["code"] == "INVALID_PACKAGE"
    # absolute entry rejected
    absz = minimal_sk7z_zip(tmp_path / "abs.zip", extra_entries={"C:/evil.txt": "x"})
    rc, out, err, d = run_soc(
        [
            "new",
            "abs",
            "--target",
            "sk7z80",
            "--preset",
            "ex4_uart",
            "--dir",
            str(base),
            "--demo",
            str(absz),
            "--json",
        ],
        REPO_ROOT,
        env,
        json_mode=True,
    )
    assert rc != 0 and d["code"] == "INVALID_PACKAGE"
    # case-insensitive collision rejected
    casez = minimal_sk7z_zip(
        tmp_path / "case.zip",
        extra_entries={
            "ROOT/ex4_uart/FPGA_Prj/RTL/dupe.v": "x",
            "ROOT/ex4_uart/FPGA_Prj/rtl/dupe.v": "y",
        },
    )
    rc, out, err, d = run_soc(
        [
            "new",
            "case",
            "--target",
            "sk7z80",
            "--preset",
            "ex4_uart",
            "--dir",
            str(base),
            "--demo",
            str(casez),
            "--json",
        ],
        REPO_ROOT,
        env,
        json_mode=True,
    )
    assert rc != 0 and d["code"] == "INVALID_PACKAGE"
    # symlink entry rejected
    from zipfile import ZipFile, ZipInfo

    sym = tmp_path / "sym.zip"
    minimal_sk7z_zip(sym)
    with ZipFile(sym, "a") as zf:
        zi = ZipInfo("SK7Z-80_XIST_STAR_demo_2026_1217/ex4_uart/link.v")
        zi.external_attr = 0o120777 << 16
        zf.writestr(zi, "target")
    rc, out, err, d = run_soc(
        [
            "new",
            "sym",
            "--target",
            "sk7z80",
            "--preset",
            "ex4_uart",
            "--dir",
            str(base),
            "--demo",
            str(sym),
            "--json",
        ],
        REPO_ROOT,
        env,
        json_mode=True,
    )
    assert rc != 0 and d["code"] == "INVALID_PACKAGE"
    # oversized/abnormal-expansion entry rejected
    big = minimal_sk7z_zip(
        tmp_path / "big.zip",
        extra_entries={"ROOT/ex4_uart/FPGA_Prj/big.v": b"\x00" * (2 * 1024 * 1024)},
    )
    rc, out, err, d = run_soc(
        [
            "new",
            "big",
            "--target",
            "sk7z80",
            "--preset",
            "ex4_uart",
            "--dir",
            str(base),
            "--demo",
            str(big),
            "--json",
        ],
        REPO_ROOT,
        env,
        json_mode=True,
    )
    assert rc != 0 and d["code"] == "INVALID_PACKAGE"
    # old hook in hqprj rejected
    hook = minimal_sk7z_zip(tmp_path / "hook.zip", hqprj_extra="AFTER_BUILD=evil.bat\n")
    rc, out, err, d = run_soc(
        [
            "new",
            "hook",
            "--target",
            "sk7z80",
            "--preset",
            "ex4_uart",
            "--dir",
            str(base),
            "--demo",
            str(hook),
            "--json",
        ],
        REPO_ROOT,
        env,
        json_mode=True,
    )
    assert rc != 0 and d["code"] == "INVALID_PACKAGE"
    assert not any(
        p.exists()
        for p in (
            base / "trav",
            base / "abs",
            base / "case",
            base / "sym",
            base / "big",
            base / "hook",
        )
    )


def test_a08_isolated_tools_list_new_diagnose(tmp_path):
    env = _env(tmp_path)
    rc, out, err, d = run_soc(["list", "--json"], REPO_ROOT, env, json_mode=True)
    assert rc == 0 and d["details"]["rows"]
    rc, out, err, d = run_soc(
        [
            "new",
            "demo30",
            "--target",
            "sa5z30",
            "--preset",
            "ex4_uart",
            "--dir",
            str(tmp_path),
            "--json",
        ],
        REPO_ROOT,
        env,
        json_mode=True,
    )
    assert rc == 0
    root = Path(d["details"]["root"])
    cfg_file = Path(env["APPDATA"]) / "hqbuddy" / "config.json"
    assert not cfg_file.exists()
    rc, out, err, d = run_soc(
        ["doctor", "--target", "sa5z30", "--for", "mcu", "--json"], tmp_path, env, json_mode=True
    )
    assert rc == 3 and d["code"] == "TOOL_MISSING"
    fixes = [c.get("fix", "") for c in d.get("tools", []) if not c.get("ok")]
    assert any("--install" in f for f in fixes)
    assert not cfg_file.exists()
    rc, out, err, d = run_soc(
        ["build", "mcu", "--project", str(root), "--json"], tmp_path, env, json_mode=True
    )
    assert rc == 3 and d["code"] == "TOOL_MISSING"
    assert not cfg_file.exists()


def test_a09_tool_diagnostics_and_project_adaptation(tmp_path):
    app = tmp_path / "env"
    tools = write_fake_arm_tools(tmp_path / "tools")
    env = isolated_env(app / "appdata", app / "home", path_dirs=[tools["dir"]])
    cfg_dir = Path(env["APPDATA"]) / "hqbuddy"
    cfg_dir.mkdir(parents=True)
    cfg = {
        "scan_path": [str(tmp_path / "no_hq")],
        "selected_build": None,
        "arm_gcc": tools["dir"],
        "make_path": tools["dir"],
    }
    (cfg_dir / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
    # create a project (no HqFpga needed)
    rc, out, err, d = run_soc(
        [
            "new",
            "demo",
            "--target",
            "sa5z30",
            "--preset",
            "ex4_uart",
            "--dir",
            str(tmp_path),
            "--json",
        ],
        REPO_ROOT,
        env,
        json_mode=True,
    )
    assert rc == 0
    root = Path(d["details"]["root"])
    # doctor ok and build mcu works without HqFpga
    rc, out, err, d = run_soc(
        ["doctor", "--project", str(root), "--target", "sa5z30", "--for", "mcu", "--json"],
        tmp_path,
        env,
        json_mode=True,
    )
    assert rc == 0, d
    rc, out, err, d = run_soc(
        ["build", "mcu", "--project", str(root), "--json"], tmp_path, env, json_mode=True
    )
    assert rc == 0 and d["ok"], d
    assert (root / "MCU_Prj" / "build" / "fw.bin").is_file()
    # missing gcc in explicit config -> config invalid naming key
    gcc = Path(tools["gcc"])
    gcc_saved = gcc.read_bytes()
    gcc.unlink()
    rc, out, err, d = run_soc(
        ["build", "mcu", "--project", str(root), "--json"], tmp_path, env, json_mode=True
    )
    assert rc == 3 and d["code"] in ("TOOL_CONFIG_INVALID", "TOOL_MISSING")
    assert "arm_gcc" in d["message"]
    gcc.write_bytes(gcc_saved)
    # wrong architecture compiler (explicit config)
    gcc.write_text("@echo off\r\necho x86_64-w64-mingw32\r\nexit /b 0\r\n", encoding="ascii")
    rc, out, err, d = run_soc(
        ["doctor", "--project", str(root), "--target", "sa5z30", "--for", "mcu", "--json"],
        tmp_path,
        env,
        json_mode=True,
    )
    assert rc == 3 and d["code"] == "TOOL_ARCH_MISMATCH"
    assert "arm_gcc" in d["message"]
    gcc.write_bytes(gcc_saved)
    # missing objcopy
    obj = Path(tools["objcopy"])
    obj_saved = obj.read_bytes()
    obj.unlink()
    rc, out, err, d = run_soc(
        ["build", "mcu", "--project", str(root), "--json"], tmp_path, env, json_mode=True
    )
    assert rc == 3 and "objcopy" in d["message"]
    obj.write_bytes(obj_saved)
    # invalid explicit config path -> error names config key, no fallback
    bad_cfg = dict(cfg)
    bad_cfg["arm_gcc"] = str(tmp_path / "missing_dir")
    (cfg_dir / "config.json").write_text(json.dumps(bad_cfg), encoding="utf-8")
    rc, out, err, d = run_soc(
        ["build", "mcu", "--project", str(root), "--json"], tmp_path, env, json_mode=True
    )
    assert rc == 3 and d["code"] == "TOOL_CONFIG_INVALID" and "arm_gcc" in d["message"]
    (cfg_dir / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
    # missing make
    make = Path(tools["make"])
    make_saved = make.read_bytes()
    make.unlink()
    rc, out, err, d = run_soc(
        ["build", "mcu", "--project", str(root), "--json"], tmp_path, env, json_mode=True
    )
    assert rc == 3 and ("make" in d["message"].lower() or "Make" in d["message"])
    make.write_bytes(make_saved)
    # no shell needed: build still works with PATH containing no sh
    rc, out, err, d = run_soc(
        ["build", "mcu", "--project", str(root), "--json"], tmp_path, env, json_mode=True
    )
    assert rc == 0
    # project not adapted: remove CMSIS header / Makefile
    hdr = root / "MCU_Prj" / "Lib" / "CMSIS" / "Core" / "Include" / "core_cm3.h"
    hdr_saved = hdr.read_bytes()
    hdr.unlink()
    rc, out, err, d = run_soc(
        ["doctor", "--project", str(root), "--target", "sa5z30", "--for", "mcu", "--json"],
        tmp_path,
        env,
        json_mode=True,
    )
    assert rc == 3 and d["code"] == "PROJECT_NOT_ADAPTED"
    hdr.write_bytes(hdr_saved)
    mk = root / "MCU_Prj" / "Makefile"
    mk_saved = mk.read_bytes()
    mk.unlink()
    rc, out, err, d = run_soc(
        ["build", "mcu", "--project", str(root), "--json"], tmp_path, env, json_mode=True
    )
    assert rc == 3 and d["code"] == "PROJECT_NOT_ADAPTED"
    mk.write_bytes(mk_saved)
    # missing compiler on PATH (no explicit config) -> TOOL_MISSING with fix
    cfg2 = {"scan_path": [str(tmp_path / "no_hq")], "selected_build": None}
    (cfg_dir / "config.json").write_text(json.dumps(cfg2), encoding="utf-8")
    rc, out, err, d = run_soc(
        ["build", "mcu", "--project", str(root), "--json"],
        tmp_path,
        isolated_env(app / "appdata2", app / "home2"),
        json_mode=True,
    )
    assert rc == 3 and d["code"] == "TOOL_MISSING"
    fixes = [c.get("fix", "") for c in d.get("tools", []) if not c.get("ok")]
    assert any("--install" in f or "config.json" in f for f in fixes)
