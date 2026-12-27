# -*- coding: utf-8 -*-
"""XiST simulation library compilation and verification (design R08/R09).

Compiles ``seal`` / ``sealion`` / ``shark`` model directly into per-family
ModelSim/QuestaSim libraries (``XiST_SEAL`` / ``XiST_SEALION`` /
``XiST_SHARK``) in a clean temporary work directory with a copied local
``modelsim.ini``.  Any per-file compile failure is fatal (the vendor Tcl must
not silently swallow errors), existing libraries are only replaced after a
fully successful compile, and a ``XiST_simlib.json`` record with official
model digests/ModelSim version is written into each library for freshness
checks by doctor and simulation.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
from typing import Optional

from . import config as config_mod
from .soc import artifacts as soc_artifacts
from .soc import preflight as _preflight  # noqa: F401  (kept for API familiarity)
from .soc import runner as runner_mod
from .soc import simenv as simenv_mod
from .soc import tools as soc_tools
from .soc.errors import SocError

FAMILY_LIBS = {
    "seal": "XiST_SEAL",
    "sealion": "XiST_SEALION",
    "shark": "XiST_SHARK",
}
LEGACY_LIB = "XiST"


def _check_vsim() -> Optional[str]:
    ms = simenv_mod.resolve_modelsim()
    return ms.get("exe") if ms.get("ok") else None


def _get_hqfpga_root(user_root: Optional[str] = None) -> str:
    if user_root:
        root = os.path.abspath(user_root)
        if not os.path.isdir(root):
            raise SocError(
                "BAD_ARGUMENT", f"HqFpga directory does not exist: {root}", stage="simlib"
            )
        return root
    cfg = config_mod.load_config()
    v = soc_tools.resolve_hqfpga(cfg)
    if v:
        return os.path.abspath(v["path"])
    selection = soc_tools.resolve_hqfpga_selection(cfg)
    raise SocError(
        "TOOL_MISSING",
        selection.get("message") or "Cannot determine the HqFpga installation root",
        stage="simlib",
        next=selection.get("next") or "hqbuddy -cfg scan  (or hqbuddy -simlib <HqFpga root>)",
    )


def _get_xist_dir(hqfpga_root: str) -> str:
    d = os.path.join(hqfpga_root, "build", "common", "sim", "verilog", "XIST")
    if not os.path.isdir(d):
        raise SocError(
            "MODEL_MISSING",
            f"XIST simulation model directory does not exist: {d}",
            stage="simlib",
            next="Check the HqFpga installation integrity",
        )
    return d


def _ensure_writable(path: str) -> bool:
    try:
        with open(path, "a"):
            return True
    except OSError:
        pass
    if os.name == "nt":
        try:
            runner_mod.run(["attrib", "-R", path], timeout=20)
        except Exception:
            return False
        try:
            with open(path, "a"):
                return True
        except OSError:
            return False
    return False


def _mapping_lines() -> list:
    return [f"{lib} = $MODEL_TECH/../{lib}" for lib in FAMILY_LIBS.values()]


def _update_modelsim_ini(models_root: str) -> None:
    ini_path = os.path.join(models_root, "modelsim.ini")
    if not os.path.isfile(ini_path):
        raise SocError(
            "TOOL_FAILED",
            f"modelsim.ini does not exist: {ini_path}",
            stage="simlib",
            next="Check the ModelSim installation",
        )
    if not _ensure_writable(ini_path):
        raise SocError(
            "INSTALL_FAILED",
            f"modelsim.ini is not writable: {ini_path}",
            stage="simlib",
            next="Remove the read-only attribute or use a writable ModelSim installation (handle manually if admin rights are needed)",
        )
    with open(ini_path, "r", encoding="utf-8", errors="replace") as fh:
        content = fh.read()
    original = content
    mappings = {m.split(" = ")[0]: m for m in _mapping_lines()}
    lines = content.splitlines(keepends=True)
    out_lines = []
    seen = set()
    for ln in lines:
        stripped = ln.strip("\r\n")
        if re.match(r"^XiST\s*=", stripped):
            continue
        m = re.match(r"^\s*(XiST_\w+)\s*=", stripped)
        if m and m.group(1) in mappings and m.group(1) not in seen:
            out_lines.append(mappings[m.group(1)] + "\n")
            seen.add(m.group(1))
            continue
        out_lines.append(ln)
    # Insert any missing mappings right after [Library]
    missing = [m for k, m in mappings.items() if k not in seen]
    if missing:
        idx = None
        for i, ln in enumerate(out_lines):
            if ln.strip().lower() == "[library]":
                idx = i
                break
        if idx is None:
            if out_lines and not out_lines[-1].endswith("\n"):
                out_lines.append("\n")
            out_lines.append("[Library]\n")
            idx = len(out_lines) - 1
        for j, m in enumerate(missing):
            out_lines.insert(idx + 1 + j, m + "\n")
    new_content = "".join(out_lines)
    if new_content != original:
        with open(ini_path, "w", encoding="utf-8", newline="") as fh:
            fh.write(new_content)
    print(f"Updated modelsim.ini: {ini_path}")


def _tcl_path(p: str) -> str:
    return "{" + p.replace("\\", "/").replace("}", "\\}") + "}"


def _compile_tcl(xist_dir: str, families: list[str]) -> str:
    lines = [
        "onerror {quit -f}",
        f"set xist_dir {_tcl_path(xist_dir)}",
        "set failed_count 0",
        "set compiled_count 0",
        "foreach dir {" + " ".join(families) + "} {",
        '    set lib_name "XiST_[string toupper $dir]"',
        "    set abs_dir [file join $xist_dir $dir]",
        "    if {![file isdirectory $abs_dir]} {",
        '        puts "SIMLIB_WARNING missing source dir $abs_dir"',
        "        continue",
        "    }",
        "    vlib $lib_name",
        "    vmap $lib_name [file normalize $lib_name]",
        '    puts "Compiling library $lib_name from $abs_dir"',
        '    set vfiles [lsort [concat [glob -nocomplain "$abs_dir/*.v"] [glob -nocomplain "$abs_dir/*.vp"]]]',
        "    foreach vfile $vfiles {",
        '        puts "  vlog $vfile"',
        "        if {[catch {vlog +define+SIM -work $lib_name $vfile} err]} {",
        "            if {[catch {vlog +define+SIM -sv -work $lib_name $vfile} err2]} {",
        '                puts "SIMLIB_FAILED_FILE $vfile"',
        '                puts "  $err2"',
        "                incr failed_count",
        "            } else {",
        '                puts "  compiled with -sv"',
        "                incr compiled_count",
        "            }",
        "        } else {",
        "            incr compiled_count",
        "        }",
        "    }",
        "}",
        'puts "SIMLIB_COMPILED_COUNT $compiled_count"',
        'puts "SIMLIB_FAILED_COUNT $failed_count"',
        'puts "SIMLIB_DONE"',
        "quit",
    ]
    return "\n".join(lines) + "\n"


def compile_simlib(
    hqfpga_root: Optional[str] = None,
    *,
    cfg: Optional[dict] = None,
    runner=None,
    timeout: int = 1800,
) -> dict:
    """Compile XiST simulation libraries with strict error checking and a manifest."""
    cfg = cfg or config_mod.load_config()
    runner = runner or runner_mod.get_runner()
    ms = simenv_mod.resolve_modelsim(cfg, runner=runner)
    if not ms.get("ok"):
        raise SocError(
            ms.get("reason_code") or "TOOL_MISSING",
            ms.get("message") or "ModelSim/QuestaSim not found",
            stage="modelsim",
            next=ms.get("fix", ""),
        )
    root = _get_hqfpga_root(hqfpga_root)
    xist_dir = _get_xist_dir(root)
    ms_root = ms.get("path", "")
    ms_version = ms.get("version", "")
    families = list(FAMILY_LIBS)
    started = soc_artifacts.utc_now()
    run_id = soc_artifacts.new_run_id()
    keep_dir = os.path.join(tempfile.gettempdir(), "hqbuddy", "simlib")
    os.makedirs(keep_dir, exist_ok=True)
    log_path = os.path.join(keep_dir, f"simlib_{run_id}.log")
    work = tempfile.mkdtemp(prefix="hqbuddy_simlib_")
    try:
        # clean local modelsim.ini copy
        src_ini = os.path.join(ms_root, "modelsim.ini")
        local_ini = os.path.join(work, "modelsim.ini")
        if os.path.isfile(src_ini):
            shutil.copyfile(src_ini, local_ini)
        else:
            with open(local_ini, "w", encoding="utf-8") as fh:
                fh.write("[Library]\n")
        tcl_path = os.path.join(work, "compile_simlib.tcl")
        with open(tcl_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(_compile_tcl(xist_dir, families))
        env = soc_tools.make_local_env(
            [ms.get("bin_dir") or ""], base_env=os.environ, avoid_roots=[os.getcwd()]
        )
        env["MODELSIM"] = local_ini
        vsim = ms["exe"]
        r = runner.run(
            [vsim, "-c", "-do", "compile_simlib.tcl"],
            cwd=work,
            env=env,
            timeout=timeout,
            log_path=log_path,
        )
        if r.timed_out:
            raise SocError(
                "TIMEOUT",
                f"XiST simulation library compilation timed out ({timeout}s); process tree terminated",
                stage="simlib",
                log=log_path,
            )
        log_text = ""
        try:
            with open(log_path, "rb") as handle:
                log_data = handle.read()
            log_text = runner_mod.decode_output(log_data)
        except OSError:
            log_text = r.output or ""
        # Also analyze stdout/stderr in case runner log missing
        full = log_text + "\n" + (r.output or "")
        failed_files = re.findall(r"SIMLIB_FAILED_FILE (.+)", full)
        m_failed = re.search(r"SIMLIB_FAILED_COUNT\s+(\d+)", full)
        failed_count = int(m_failed.group(1)) if m_failed else (len(failed_files) or 1)
        if "SIMLIB_DONE" not in full or r.returncode != 0 or failed_count != 0:
            detail = ""
            if failed_files:
                detail = "; failed files: " + ", ".join(
                    os.path.basename(x.strip()) for x in failed_files[:5]
                )
            raise SocError(
                "VERIFY_FAILED",
                f"XiST simulation library compilation failed (vsim exit {r.returncode}, failed_files={failed_count}){detail}",
                stage="simlib",
                log=log_path,
                next="Check the compile log to locate failed models; on failure the existing working libraries are not replaced",
            )
        m_comp = re.search(r"SIMLIB_COMPILED_COUNT\s+(\d+)", full)
        compiled_count = int(m_comp.group(1)) if m_comp else 0
        # Build records per family from official model digests
        models = {fam: simenv_mod.model_info(root, fam) for fam in families}
        warnings = [ln.strip() for ln in full.splitlines() if re.search(r"\*\*\s*Warning", ln)]
        # Publish libraries: backup existing then replace, restore on failure
        backups = {}
        published = []
        try:
            for fam in families:
                lib = FAMILY_LIBS[fam]
                src_lib = os.path.join(work, lib)
                if not os.path.isdir(src_lib):
                    raise SocError(
                        "VERIFY_FAILED",
                        f"Library directory missing after compilation: {lib}",
                        stage="simlib",
                        log=log_path,
                    )
                rec = {
                    "schema": 1,
                    "library": lib,
                    "family": {fam: {"models": (models[fam].get("models") or {})}},
                    "modelsim": {"path": ms_root.replace("\\", "/"), "version": ms_version},
                    "modelsim_version": ms_version,
                    "hqfpga_root": root.replace("\\", "/"),
                    "xist_dir": xist_dir.replace("\\", "/"),
                    "source": "modelsim",
                    "compiled_at": soc_artifacts.utc_now(),
                    "compiled_files": compiled_count,
                    "failed_files": 0,
                    "warnings": warnings,
                    "log": log_path.replace("\\", "/"),
                }
                with open(
                    os.path.join(src_lib, simenv_mod.SIMLIB_RECORD), "w", encoding="utf-8"
                ) as fh:
                    json.dump(rec, fh, indent=2, ensure_ascii=False)
                    fh.write("\n")
                dst_lib = os.path.join(ms_root, lib)
                backup = None
                if os.path.exists(dst_lib):
                    backup = dst_lib + f".hqbuddy_bak_{int(time.time())}"
                    os.replace(dst_lib, backup)
                backups[dst_lib] = backup
                os.replace(src_lib, dst_lib)
                published.append(dst_lib)
            _update_modelsim_ini(ms_root)
        except Exception:
            # Roll back any libraries replaced so far
            for dst_lib, backup in backups.items():
                if os.path.exists(dst_lib) and backup:
                    shutil.rmtree(dst_lib, ignore_errors=True)
                    try:
                        os.replace(backup, dst_lib)
                    except OSError:
                        pass
            raise
        for backup in backups.values():
            if backup:
                shutil.rmtree(backup, ignore_errors=True)
        result = {
            "ok": True,
            "exit_code": 0,
            "code": "OK",
            "stage": "simlib",
            "message": "XiST simulation library compiled and verified",
            "hqfpga_root": root,
            "modelsim": {"path": ms_root, "version": ms_version, "exe": ms["exe"]},
            "xist_dir": xist_dir,
            "compiled_files": compiled_count,
            "libraries": {FAMILY_LIBS[f]: os.path.join(ms_root, FAMILY_LIBS[f]) for f in families},
            "records": {
                FAMILY_LIBS[f]: os.path.join(ms_root, FAMILY_LIBS[f], simenv_mod.SIMLIB_RECORD)
                for f in families
            },
            "warnings": warnings,
            "log": log_path,
            "started_at": started,
            "artifacts": [
                {"path": os.path.join(ms_root, FAMILY_LIBS[f]).replace("\\", "/")} for f in families
            ],
        }
        return result
    finally:
        shutil.rmtree(work, ignore_errors=True)


def run_simlib(hqfpga_root: Optional[str] = None) -> None:
    """Generic ``-simlib`` entry (kept for existing CLI)."""
    import sys

    try:
        res = compile_simlib(hqfpga_root)
    except SocError as exc:
        print(f"Error: {exc.message}")
        if exc.next:
            print(f"Next: {exc.next}")
        if exc.log:
            print(f"  [log] {exc.log}")
        sys.exit(exc.exit_code)
    print(f"[OK] {res['message']}")
    print(f"  HqFpga: {res['hqfpga_root']}")
    print(f"  ModelSim: {res['modelsim']['path']} ({res['modelsim']['version']})")
    for lib, path in res["libraries"].items():
        print(f"  {lib}: {path}")
    if res.get("warnings"):
        print(f"Warning: Kept {len(res['warnings'])} compilation warnings (see log for details)")
    print(f"  [log] {res['log']}")
