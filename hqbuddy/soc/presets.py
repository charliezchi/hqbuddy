# -*- coding: utf-8 -*-
"""Preset catalog, project creation and safe vendor ZIP import (R05, R12)."""

from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import shutil
import tempfile
from typing import Optional
from zipfile import BadZipFile, ZipFile

from .. import config as config_mod
from . import project as project_mod
from . import targets as targets_mod
from . import tools as tools_mod
from .errors import SocError

TEMPLATES_ROOT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "templates"
)
SOC_TEMPLATES = os.path.join(TEMPLATES_ROOT, "soc")
GCC_TEMPLATES = os.path.join(SOC_TEMPLATES, "gcc")

TINY_RAM_SIZES = [4096, 8192, 16384, 32768, 65536, 73728, 81920, 98304, 131072, 262144, 524288]
TINY_PERIPHERALS = [
    "uart0",
    "uart1",
    "spi0",
    "spi1",
    "i2c0",
    "i2c1",
    "timer0",
    "timer1",
    "gpio",
    "plic",
    "clint",
    "usr_axi0",
    "usr_axi1",
    "apb0",
    "apb1",
    "apb2",
    "apb3",
    "apb4",
    "ddr_axi",
]
TINY_DEVICE_DEFAULTS = {
    "SL2S-25E": "SL2S-25E-8U213C",
    "SL2S-22E": "SL2S-22E-8U213C",
    "SL2-25E": "SL2-25E-8U213C",
    "SL2D-25E": "SL2D-25E-8U213C",
}
TINY_DEVICE_FAMILIES = ("SA5Z", "SA5T", "SL2S-22E", "SL2-25E", "SL2S-25E", "SL2D-25E")

BANNED_SUFFIXES = (
    ".uvprojx",
    ".uvoptx",
    ".uvguix",
    ".uvproj",
    ".bat",
    ".cmd",
    ".ps1",
    ".exe",
    ".dll",
    ".py",
    ".sh",
    ".vbs",
    ".js",
    ".lst",
    ".bin",
    ".hex",
    ".elf",
    ".map",
    ".axf",
    ".o",
    ".obj",
    ".log",
    ".scvd",
    ".ini",
)
BANNED_NAMES = {
    "clear.bat",
    "mergeBinFileAndProgram.bat",
    "JLinkSettings.ini",
    "EventRecorderStub.scvd",
    "hqprjUI.json",
    "core_src.dat",
    "xsSTAR.v",
    "xsSTAR.vp",
}
BANNED_DIRS = {
    "MDK",
    "Objects",
    "Listings",
    "hq_run",
    "hq_tcl",
    "hq_opt",
    "hqins_run",
    "hqins_impl",
    "analysis",
    "build",
    "__pycache__",
    ".git",
    "hq_tcl",
    "dist",
}
MAX_ZIP_TOTAL = 200 * 1024 * 1024
MAX_ZIP_ENTRY = 64 * 1024 * 1024
MAX_ZIP_ENTRIES = 20000


def _load_bundled_manifest(core: str) -> dict:
    path = os.path.join(SOC_TEMPLATES, "presets", f"{core}.manifest.json")
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def find_sk7z_demo(
    cfg: Optional[dict] = None, demo: Optional[str] = None, *, strict: bool = True
) -> tuple[Optional[str], str]:
    """Locate the SK7Z-80 vendor demo ZIP.

    Returns (path_or_None, status).  status is "provided", "found", "missing"
    or "ambiguous".  With strict=True ambiguous/missing raise SocError.
    """
    if demo:
        p = os.path.abspath(demo)
        if not os.path.isfile(p):
            raise SocError(
                "INVALID_PACKAGE",
                f"--demo ZIP does not exist: {p}",
                stage="preset",
                next="pass a valid SK7Z-80 demo ZIP",
            )
        return p, "provided"
    cfg = cfg if cfg is not None else config_mod.load_config()
    v = tools_mod.resolve_hqfpga(cfg)
    if not v:
        if strict:
            raise SocError(
                "TOOL_MISSING",
                "HqFpga installation not found; cannot locate the SK7Z-80 official demo ZIP; use --demo <ZIP> to specify one",
                stage="preset",
                next="install HqFpga or add --demo <valid SK7Z-80 ZIP> to the command",
            )
        return None, "missing"
    example_dir = os.path.join(
        v["path"],
        "build",
        "ipcreator",
        "sup_files",
        "ipdepot",
        "STAR_Processor",
        "STAR_Processor_SK7Z-80",
        "example",
    )
    candidates = sorted(glob.glob(os.path.join(example_dir, "SK7Z-80_XIST_STAR_demo_*.zip")))
    if not candidates:
        if strict:
            raise SocError(
                "TOOL_MISSING",
                f"SK7Z-80 demo ZIP not found in HqFpga installation: {example_dir}",
                stage="preset",
                next="confirm the HqFpga version includes STAR_Processor_SK7Z-80 example, or specify it with --demo",
            )
        return None, "missing"
    if len(candidates) > 1:
        if strict:
            raise SocError(
                "PROJECT_AMBIGUOUS",
                "multiple SK7Z-80 demo ZIPs found; refusing to pick blindly: "
                + "; ".join(candidates),
                stage="preset",
                next="use --demo <ZIP> to explicitly choose the target version",
            )
        return None, "ambiguous"
    return candidates[0], "found"


def _zip_digest(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _validate_zip_archive(zf: ZipFile, path: str) -> list:
    infos = zf.infolist()
    if len(infos) > MAX_ZIP_ENTRIES:
        raise SocError(
            "INVALID_PACKAGE",
            f"ZIP has too many entries ({len(infos)}): {os.path.basename(path)}",
            stage="import",
        )
    seen = {}
    total = 0
    for info in infos:
        name = info.filename.replace("\\", "/")
        if not name:
            continue
        if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
            raise SocError(
                "INVALID_PACKAGE",
                f"ZIP contains an absolute path entry: {info.filename}",
                stage="import",
            )
        parts = [p for p in name.split("/") if p not in ("", ".")]
        if any(p == ".." for p in parts):
            raise SocError(
                "INVALID_PACKAGE",
                f"ZIP contains path traversal entry: {info.filename}",
                stage="import",
            )
        mode = (info.external_attr >> 16) & 0o170000
        if mode == 0o120000:
            raise SocError(
                "INVALID_PACKAGE", f"ZIP contains symlink entry: {info.filename}", stage="import"
            )
        key = "/".join(parts).lower()
        if key in seen and not info.is_dir():
            raise SocError(
                "INVALID_PACKAGE",
                f"ZIP contains case-colliding/duplicate entry: {info.filename} and {seen[key]}",
                stage="import",
            )
        seen[key] = info.filename
        if not info.is_dir():
            if info.file_size > MAX_ZIP_ENTRY:
                raise SocError(
                    "INVALID_PACKAGE",
                    f"ZIP entry is abnormally large: {info.filename} ({info.file_size} B)",
                    stage="import",
                )
            total += info.file_size
            if total > MAX_ZIP_TOTAL:
                raise SocError(
                    "INVALID_PACKAGE",
                    f"ZIP total uncompressed size is abnormally large (> {MAX_ZIP_TOTAL // (1024 * 1024)} MiB)",
                    stage="import",
                )
            if (
                info.compress_size > 0
                and info.file_size > 1024 * 1024
                and info.file_size / info.compress_size > 200
            ):
                raise SocError(
                    "INVALID_PACKAGE",
                    f"ZIP entry has abnormal compression ratio: {info.filename}",
                    stage="import",
                )
    return infos


def _is_banned_rel(rel: str) -> bool:
    parts = rel.replace("\\", "/").split("/")
    if any(p in BANNED_DIRS for p in parts[:-1]):
        return True
    name = parts[-1]
    if name in BANNED_NAMES:
        return True
    low = name.lower()
    if ".uvguix." in low:
        return True
    if low.endswith(BANNED_SUFFIXES):
        return True
    if low.startswith(".hq_prj") and low.endswith(".save"):
        return True
    return False


def _copy_filtered(src: str, dst: str) -> int:
    count = 0
    for dirpath, dirnames, filenames in os.walk(src):
        rel_dir = os.path.relpath(dirpath, src)
        if rel_dir == ".":
            rel_dir = ""
        dirnames[:] = [d for d in dirnames if d not in BANNED_DIRS]
        for fn in filenames:
            rel = os.path.join(rel_dir, fn) if rel_dir else fn
            if _is_banned_rel(rel):
                continue
            target = os.path.join(dst, rel)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copyfile(os.path.join(dirpath, fn), target)
            count += 1
    return count


def _validate_hqprj_text(text: str, base_dir: str, context: str) -> None:
    """Check a .hqprj for hooks, unsafe fields and escaping source paths."""
    bad_keys = (
        "AFTER_BUILD",
        "PRE_BUILD",
        "POST_BUILD",
        "BEFORE_BUILD",
        "HOOK",
        "CMD",
        "SCRIPT",
        "TOOL_PATH",
    )
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        k = k.strip().upper()
        v = v.strip()
        if any(part in k for part in bad_keys):
            raise SocError(
                "INVALID_PACKAGE",
                f"{context}: project contains disallowed pre/post-build command/tool field {k}",
                stage="import",
            )
        if k in ("FILE_SRC", "FILE_TC", "FILE_PC") and v != "NONE":
            raw = v.replace("$WORK_DIR$", "")
            if os.path.isabs(raw) or re.match(r"^[A-Za-z]:", raw):
                raise SocError(
                    "PROJECT_PATH_ESCAPE",
                    f"{context}: {k} uses an absolute path; refusing to import: {v}",
                    stage="import",
                    next="change the project reference to a $WORK_DIR$ relative path",
                )
            norm = os.path.normpath(os.path.join(base_dir, raw.replace("/", os.sep)))
            rel = os.path.relpath(norm, base_dir)
            if rel.startswith(".."):
                raise SocError(
                    "PROJECT_PATH_ESCAPE",
                    f"{context}: {k} points outside the project: {v}",
                    stage="import",
                )
            if os.path.isfile(norm):
                pass
            # Missing netlist is expected only for Tiny_SoC before first IP regen.
            elif "Tiny_SoC" not in norm and "xsIP_Tiny_SoC" not in norm:
                raise SocError(
                    "INVALID_PACKAGE",
                    f"{context}: referenced file does not exist: {v}",
                    stage="import",
                )


def _validate_generated_project(root: str, deep_files: bool = True) -> None:
    """Validate generated project references/constraints/IP/startup and hooks."""
    hqprjs = glob.glob(os.path.join(root, "**", "*.hqprj"), recursive=True)
    if len(hqprjs) != 1:
        raise SocError(
            "PROJECT_INVALID",
            f"generated result must contain exactly 1 .hqprj, found {len(hqprjs)}: {root}",
            stage="create",
        )
    hqprj = hqprjs[0]
    with open(hqprj, "r", encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    base = os.path.dirname(hqprj)
    _validate_hqprj_text(text, base, os.path.basename(hqprj))
    # No old IDE/build hooks may remain anywhere in the output.
    for dirpath, dirnames, filenames in os.walk(root):
        for fn in filenames:
            rel = os.path.relpath(os.path.join(dirpath, fn), root)
            low = fn.lower()
            if (
                low.endswith((".uvprojx", ".uvoptx", ".uvguix"))
                or low == "clear.bat"
                or low == "mergebenefileandprogram.bat"
            ):
                raise SocError(
                    "PROJECT_INVALID",
                    f"generated project contains leftover old IDE/script files: {rel}",
                    stage="create",
                )
            if fn in ("xsSTAR.v", "core_src.dat"):
                raise SocError(
                    "PROJECT_INVALID",
                    f"generated project contains forbidden plaintext core/extraction files: {rel}",
                    stage="create",
                )


def _rename_hqprj(
    root: str, old_rel: str, new_name: str, *, create_path: Optional[str] = None
) -> str:
    old = os.path.join(root, old_rel.replace("/", os.sep))
    if not os.path.isfile(old):
        raise SocError(
            "PROJECT_INVALID",
            f"template is missing the FPGA project file: {old_rel}",
            stage="create",
        )
    target_rel = create_path or os.path.join(os.path.dirname(old_rel), f"{new_name}.hqprj")
    new_path = os.path.join(root, target_rel.replace("/", os.sep))
    with open(old, "r", encoding="utf-8", errors="replace") as fh:
        content = fh.read()
    content = re.sub(r"^PROJ_NAME=.*$", f"PROJ_NAME={new_name}", content, flags=re.M)
    os.makedirs(os.path.dirname(new_path), exist_ok=True)
    with open(new_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)
    if os.path.normcase(old) != os.path.normcase(new_path):
        os.remove(old)
    project_mod.refresh_hqprj_times(new_path)
    return new_path


def _install_gcc_scaffold(mcu_dir: str, target_id: str) -> None:
    src = os.path.join(GCC_TEMPLATES, target_id)
    if not os.path.isdir(src):
        raise SocError(
            "PROJECT_NOT_ADAPTED",
            f"missing GCC build template for {target_id}: {src}",
            stage="create",
        )
    os.makedirs(os.path.join(mcu_dir, "build"), exist_ok=True)
    for fn in os.listdir(src):
        p = os.path.join(src, fn)
        if os.path.isfile(p):
            shutil.copyfile(p, os.path.join(mcu_dir, fn))
    if target_id == "sk7z80":
        gcc_h = os.path.join(src, "cmsis_gcc.h")
        core_inc = os.path.join(mcu_dir, "Lib", "CMSIS", "Core", "Include")
        if os.path.isfile(gcc_h) and os.path.isdir(core_inc):
            shutil.copyfile(gcc_h, os.path.join(core_inc, "cmsis_gcc.h"))


def _create_arm_project(
    stage: str,
    name: str,
    spec: targets_mod.TargetSpec,
    preset: str,
    demo: Optional[str],
    cfg: Optional[dict],
) -> dict:
    if spec.id == "sk7z80":
        return _create_sk7z_project(stage, name, spec, preset, demo, cfg)
    core = "cm3" if spec.core == "cm3" else "star"
    manifest = _load_bundled_manifest(core)
    if preset not in manifest:
        raise SocError(
            "UNKNOWN_PRESET",
            f"target {spec.id} has no preset '{preset}'; available: {', '.join(sorted(manifest))}",
            stage="create",
            next="hqbuddy -soc list",
        )
    preset_dir = os.path.join(SOC_TEMPLATES, "presets", core, preset)
    if not os.path.isdir(preset_dir):
        raise SocError(
            "UNKNOWN_PRESET", f"preset template is missing: {preset_dir}", stage="create"
        )
    _copy_filtered(preset_dir, stage)
    lib_src = os.path.join(SOC_TEMPLATES, "lib", core, "Lib")
    shutil.copytree(lib_src, os.path.join(stage, "MCU_Prj", "Lib"), dirs_exist_ok=True)
    hqprj = _rename_hqprj(stage, "FPGA_Prj/hq_prj/hq_prj.hqprj", name)
    gcc_supported = preset in spec.gcc_supported_presets
    if gcc_supported:
        _install_gcc_scaffold(os.path.join(stage, "MCU_Prj"), spec.id)
    # Make sure no stale IDE dirs survived.
    for d in ("MDK",):
        shutil.rmtree(os.path.join(stage, "MCU_Prj", d), ignore_errors=True)
    rel_hqprj = os.path.relpath(hqprj, stage).replace("\\", "/")
    return {
        "schema": project_mod.SCHEMA,
        "target": spec.id,
        "preset": preset,
        "fpga": rel_hqprj,
        "mcu": "MCU_Prj",
        "device": manifest[preset].get("device", ""),
        "gcc_supported": bool(gcc_supported),
        "source": {"kind": "bundled", "manifest": f"{core}.manifest.json", "preset": preset},
    }


def _create_sk7z_project(
    stage: str,
    name: str,
    spec: targets_mod.TargetSpec,
    preset: str,
    demo: Optional[str],
    cfg: Optional[dict],
) -> dict:
    if preset != "ex4_uart":
        raise SocError(
            "UNKNOWN_PRESET",
            "target sk7z80 currently only imports ex4_uart; available: ex4_uart",
            stage="create",
            next="hqbuddy -soc list",
        )
    zip_path, _status = find_sk7z_demo(cfg, demo, strict=True)
    digest = _zip_digest(zip_path)
    try:
        zf = ZipFile(zip_path)
    except (BadZipFile, OSError) as exc:
        raise SocError(
            "INVALID_PACKAGE", f"cannot open demo ZIP: {zip_path}: {exc}", stage="import"
        )
    with zf:
        infos = _validate_zip_archive(zf, zip_path)
        # locate ex4_uart root
        roots = set()
        for info in infos:
            parts = [p for p in info.filename.replace("\\", "/").split("/") if p]
            if "ex4_uart" in parts:
                idx = parts.index("ex4_uart")
                roots.add("/".join(parts[: idx + 1]))
        if len(roots) != 1:
            raise SocError(
                "INVALID_PACKAGE",
                f"demo ZIP ex4_uart directory is not unique or is missing: {sorted(roots)}",
                stage="import",
            )
        ex4_root = next(iter(roots)) + "/"
        selected = 0
        for info in infos:
            if info.is_dir():
                continue
            full = info.filename.replace("\\", "/")
            if not full.startswith(ex4_root):
                continue
            rel = full[len(ex4_root) :]
            parts = [p for p in rel.split("/") if p not in ("", ".")]
            if len(parts) < 2:
                continue
            if parts[0] == "FPGA_Prj":
                pass
            elif parts[0] == "MCU_Prj":
                if parts[1] not in ("User", "Lib"):
                    continue
                if len(parts) > 1 and parts[1] == "MDK":
                    continue
            else:
                continue
            if _is_banned_rel(rel):
                continue
            # Strip MCU_Prj/Lib? keep full Lib content as vendor reference.
            dst = os.path.join(stage, *parts)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with zf.open(info) as src, open(dst, "wb") as out:
                shutil.copyfileobj(src, out, length=1024 * 1024)
            selected += 1
        if selected == 0:
            raise SocError(
                "INVALID_PACKAGE", "demo ZIP ex4_uart contains no importable files", stage="import"
            )
    # rename hqprj at FPGA_Prj/hq_prj.hqprj -> FPGA_Prj/<name>.hqprj
    hqprj = _rename_hqprj(stage, "FPGA_Prj/hq_prj.hqprj", name)
    with open(hqprj, "r", encoding="utf-8", errors="replace") as fh:
        hq_text = fh.read()
    _validate_hqprj_text(hq_text, os.path.dirname(hqprj), os.path.basename(hqprj))
    fields = project_mod.parse_hqprj_fields(hqprj)
    device = fields.get("DIE", "")
    if fields.get("SPEEDS") is not None and fields.get("PACKAGES") is not None:
        device = f"{fields.get('DIE', '')}-{fields.get('SPEEDS', '')}{fields.get('PACKAGES', '')}{fields.get('CONDITION', '')}"
    _install_gcc_scaffold(os.path.join(stage, "MCU_Prj"), "sk7z80")
    rel_hqprj = os.path.relpath(hqprj, stage).replace("\\", "/")
    return {
        "schema": project_mod.SCHEMA,
        "target": "sk7z80",
        "preset": "ex4_uart",
        "fpga": rel_hqprj,
        "mcu": "MCU_Prj",
        "device": device,
        "gcc_supported": True,
        "source": {
            "kind": "vendor-zip",
            "archive": os.path.basename(zip_path),
            "sha256": digest,
            "importer": "1",
            "selected_files": selected,
        },
    }


def _validate_tiny_device(device: Optional[str]) -> str:
    d = (device or "SL2S-25E").strip().upper()
    d = TINY_DEVICE_DEFAULTS.get(d, device or TINY_DEVICE_DEFAULTS["SL2S-25E"])
    if not any(d.upper().startswith(p) for p in TINY_DEVICE_FAMILIES):
        raise SocError(
            "BAD_ARGUMENT",
            f"unsupported Tiny_SoC device '{device}'; supported: Seal 5000 (SA5Z/SA5T) and "
            f"SL2S-22E/SL2-25E/SL2S-25E/SL2D-25E full part numbers",
            stage="create",
        )
    if not re.match(r"^[A-Za-z0-9-]+$", d):
        raise SocError("BAD_ARGUMENT", f"invalid device part number: {device}", stage="create")
    return d


def _tiny_device_fields(device: str) -> dict:
    m = re.match(
        r"^(?P<die>.+)-(?P<speed>\d)(?P<package>[A-Za-z]+\d+)(?P<condition>[A-Za-z]+)$", device
    )
    if not m:
        raise SocError(
            "BAD_ARGUMENT",
            f"device part number must be DIE-SPEEDPACKAGE-CONDITION, e.g. SL2S-25E-8U213C, got '{device}'",
            stage="create",
        )
    # P0 round 2: resolve the FPGA family through the shared Tiny_SoC family
    # resolver (device database first, explicit prefix map fallback) instead of
    # a hard-coded SL2->SEALION rule, so project creation, dv.setup, doctor and
    # simulation all agree on the family for every supported device.
    family = targets_mod.family_for_tiny_device(device)
    return {
        "FAMILY": family,
        "DIE": m.group("die"),
        "PACKAGES": m.group("package"),
        "SPEEDS": m.group("speed"),
        "CONDITION": m.group("condition"),
    }


def _create_tinysoc_project(
    stage: str,
    name: str,
    spec: targets_mod.TargetSpec,
    preset: str,
    device: Optional[str],
    ram_size: Optional[int],
    peripherals: Optional[list[str]],
    attach: Optional[str],
) -> dict:
    if preset not in ("ex4_uart", ""):
        raise SocError(
            "UNKNOWN_PRESET",
            f"tinysoc target preset is ex4_uart (RISC-V UART sample); unknown '{preset}'",
            stage="create",
        )
    preset = "ex4_uart"
    dev = _validate_tiny_device(device)
    dev_fields = _tiny_device_fields(dev)
    ram = int(ram_size or 65536)
    if ram not in TINY_RAM_SIZES:
        raise SocError(
            "BAD_ARGUMENT",
            f"--ram-size {ram} is not a valid Tiny_SoC size: {' '.join(map(str, TINY_RAM_SIZES))}",
            stage="create",
        )
    pers = list(peripherals or [])
    for p in pers:
        if p not in TINY_PERIPHERALS:
            raise SocError(
                "BAD_ARGUMENT", f"unknown Tiny_SoC peripheral switch: {p}", stage="create"
            )
    if "uart0" not in pers:
        pers.append("uart0")
    # MCU_Prj scaffolding (RISC-V bare-metal UART sample)
    mcu_dir = os.path.join(stage, "MCU_Prj")
    os.makedirs(os.path.join(mcu_dir, "build"), exist_ok=True)
    fw_src = os.path.join(TEMPLATES_ROOT, "tinysoc_fw")
    for fn in ("main.c", "link.ld", "Makefile"):
        shutil.copyfile(os.path.join(fw_src, fn), os.path.join(mcu_dir, fn))
    # FPGA project skeleton: hq_prj/<name>.hqprj + hqip + constraints template
    hq_dir = os.path.join(stage, "FPGA_Prj", "hq_prj")
    ip_dir = os.path.join(hq_dir, "ipcore_dir", "Tiny_SoC")
    constrain_dir = os.path.join(hq_dir, "constrain")
    os.makedirs(ip_dir, exist_ok=True)
    os.makedirs(constrain_dir, exist_ok=True)
    tpl = open(os.path.join(TEMPLATES_ROOT, "project.hqprj"), "r", encoding="utf-8").read()
    tpl = re.sub(r"^PROJ_NAME=.*$", f"PROJ_NAME={name}", tpl, flags=re.M)
    for k, v in dev_fields.items():
        tpl = re.sub(rf"^{k}=.*$", f"{k}={v}", tpl, flags=re.M)
    tpl = re.sub(r"^TOP_MODULE=.*$", "TOP_MODULE=xsIP_Tiny_SoC", tpl, flags=re.M)
    tpl = re.sub(r"^FILE_TC=.*$", "FILE_TC=$WORK_DIR$constrain/tinysoc.sdc", tpl, flags=re.M)
    tpl = re.sub(r"^FILE_PC=.*$", "FILE_PC=$WORK_DIR$constrain/tinysoc.upc", tpl, flags=re.M)
    # replace FILE_SRC=NONE / trailing entries with the generated IP netlist
    lines = [ln for ln in tpl.splitlines() if not ln.startswith("FILE_TIME")]
    out_lines = []
    inserted = False
    for ln in lines:
        if ln.startswith("FILE_SRC="):
            if not inserted:
                out_lines.append("FILE_SRC=$WORK_DIR$ipcore_dir/Tiny_SoC/xsIP_Tiny_SoC.v")
                inserted = True
            continue
        out_lines.append(ln)
    if not inserted:
        out_lines.append("FILE_SRC=$WORK_DIR$ipcore_dir/Tiny_SoC/xsIP_Tiny_SoC.v")
    hqprj = os.path.join(hq_dir, f"{name}.hqprj")
    with open(hqprj, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(out_lines) + "\n")
    project_mod.refresh_hqprj_times(hqprj)
    # .hqip template with device / RAM / peripherals
    hqip_tpl = open(
        os.path.join(TEMPLATES_ROOT, "tinysoc_default.hqip"), "r", encoding="utf-8"
    ).read()
    hqip_lines = []
    for ln in hqip_tpl.splitlines():
        s = ln.strip()
        m = re.match(r"INPUT_PARAMS\.RAM_SIZE=(.*)", s)
        if m:
            hqip_lines.append(f"INPUT_PARAMS.RAM_SIZE={ram}")
            continue
        m = re.match(r"USER_PORT_SEL\.(\w+)=(.*)", s)
        if m:
            flag = "TRUE" if m.group(1) in pers else "FALSE"
            hqip_lines.append(f"USER_PORT_SEL.{m.group(1)}={flag}")
            continue
        if s.startswith("device="):
            hqip_lines.append(f"device={dev}")
            continue
        if s.startswith("output_module="):
            hqip_lines.append("output_module=xsIP_Tiny_SoC")
            continue
        hqip_lines.append(ln)
    hqip_path = os.path.join(ip_dir, "xsIP_Tiny_SoC.hqip")
    with open(hqip_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(hqip_lines) + "\n")
    # constraint templates (based on wrapper/IP port names)
    sdc = os.path.join(constrain_dir, "tinysoc.sdc")
    with open(sdc, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(
            "# Tiny_SoC timing constraints template (generated by hqbuddy -soc new)\n"
            "# io_sys_clk: set to your board clock period (40 ns = 25 MHz example).\n"
            "# io_jtag_tck: must be <= 10 MHz (period >= 100 ns).\n"
            "create_clock -name sys_clk -period 40.0 [get_ports io_sys_clk]\n"
            "create_clock -name jtag_tck -period 1000.0 [get_ports io_jtag_tck]\n"
        )
    upc = os.path.join(constrain_dir, "tinysoc.upc")
    port_lines = []
    required_ports = [
        "io_sys_clk",
        "io_asyncReset",
        "io_uart0_rxd",
        "io_uart0_txd",
        "io_jtag_tms",
        "io_jtag_tdi",
        "io_jtag_tdo",
        "io_jtag_tck",
    ]
    for p in required_ports:
        port_lines.append(f'# phycst.pin.set {{{p}}} <PIN> -attr "IO_TYPE=LVCMOS33"')
    for p in sorted(pers):
        if p == "uart0":
            continue
        for suffix in ("_rxd", "_txd"):
            if p in ("gpio",):
                break
        port_lines.append(f'# phycst.pin.set {{io_{p}_*}} <PIN> -attr "IO_TYPE=LVCMOS33"')
    with open(upc, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(
            "# Tiny_SoC pin constraints template (fill real board pins before bitgen)\n"
            "# The pins are authoritative in the board reference UPC.\n"
            "phycst.start\n" + "\n".join(port_lines) + "\nphycst.end\n"
        )
    rel_hqprj = os.path.relpath(hqprj, stage).replace("\\", "/")
    rel_hqip = os.path.relpath(hqip_path, stage).replace("\\", "/")
    data = {
        "schema": project_mod.SCHEMA,
        "target": "tinysoc",
        "preset": preset,
        "fpga": rel_hqprj,
        "mcu": "MCU_Prj",
        "device": dev,
        "ram_size": ram,
        "peripherals": pers,
        "hqip": rel_hqip,
        "gcc_supported": True,
        "source": {
            "kind": "builtin",
            "template": "tinysoc_fw",
            "device_family": dev_fields["FAMILY"],
        },
    }
    return data


def _attach_tinysoc_to_project(
    published_root: str, stage_root: str, attach_hqprj: str, runner
) -> dict:
    """Copy generated IP/constraints into an existing project and add netlist."""
    from . import build as build_mod

    attach_abs = os.path.abspath(attach_hqprj)
    if not os.path.isfile(attach_abs) or not attach_abs.lower().endswith(".hqprj"):
        raise SocError(
            "BAD_ARGUMENT", f".hqprj to attach does not exist: {attach_abs}", stage="attach"
        )
    # Locate generated netlist/hqip in the published project.
    stage_hqip = os.path.join(
        stage_root, "FPGA_Prj", "hq_prj", "ipcore_dir", "Tiny_SoC", "xsIP_Tiny_SoC.hqip"
    )
    # Generate netlist inside the (still staged) project first if not already done.
    net_stage = os.path.splitext(stage_hqip)[0] + ".v"
    if not os.path.isfile(net_stage):
        cmd = build_mod.cli_argv(["-ipgen", stage_hqip])
        log = os.path.join(stage_root, ".hqbuddy_attach_ipgen.log")
        os.makedirs(os.path.dirname(log), exist_ok=True)
        r = runner.run(
            cmd,
            cwd=os.path.dirname(stage_hqip),
            env=build_mod._child_env(None, []),
            timeout=1800,
            log_path=log,
        )
        if r.timed_out:
            raise SocError(
                "TIMEOUT",
                "attach Tiny_SoC netlist generation timed out (1800s)",
                stage="attach",
                log=log,
            )
        if r.returncode != 0 or not os.path.isfile(net_stage) or os.path.getsize(net_stage) == 0:
            raise SocError(
                "TOOL_FAILED",
                "attach Tiny_SoC netlist generation failed (requires a usable HqFpga ipgen)",
                stage="attach",
                log=log,
                next="install/configure HqFpga and retry, or create the project without --prj first",
            )
    # Copy into attach project directory (relative layout), then add netlist.
    attach_dir = os.path.dirname(attach_abs)
    dst_ip_dir = os.path.join(attach_dir, "ipcore_dir", "Tiny_SoC")
    os.makedirs(dst_ip_dir, exist_ok=True)
    dst_net = os.path.join(dst_ip_dir, "xsIP_Tiny_SoC.v")
    dst_hqip = os.path.join(dst_ip_dir, "xsIP_Tiny_SoC.hqip")
    shutil.copyfile(net_stage, dst_net)
    shutil.copyfile(stage_hqip, dst_hqip)
    # update BIN paths in copied hqip to point at published project's rom
    rom_src = os.path.join(published_root, "FPGA_Prj", "hq_prj", "ipcore_dir", "Tiny_SoC", "rom")
    hqip_text = open(dst_hqip, "r", encoding="utf-8", errors="replace").read()
    for k in range(4):
        import re as _re

        hqip_text = _re.sub(
            rf"^INPUT_PARAMS\.BIN{k}_PATH=.*$",
            f"INPUT_PARAMS.BIN{k}_PATH={(rom_src + '/fw' + str(k) + '.bin').replace(chr(92), '/')}",
            hqip_text,
            flags=_re.M,
        )
    with open(dst_hqip, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(hqip_text)
    # Copy constraint templates without overwriting existing user constraints.
    src_constrain = os.path.join(stage_root, "FPGA_Prj", "hq_prj", "constrain")
    dst_constrain = os.path.join(attach_dir, "constrain")
    os.makedirs(dst_constrain, exist_ok=True)
    copied_constraints = []
    for fn in ("tinysoc.sdc", "tinysoc.upc"):
        sp = os.path.join(src_constrain, fn)
        dp = os.path.join(dst_constrain, fn)
        if os.path.isfile(sp) and not os.path.exists(dp):
            shutil.copyfile(sp, dp)
            copied_constraints.append(dp)
    cmd = build_mod.cli_argv(["-add", dst_net, attach_abs])
    log = os.path.join(published_root, ".hqbuddy", "logs", "attach_add.log")
    os.makedirs(os.path.dirname(log), exist_ok=True)
    r = runner.run(
        cmd, cwd=attach_dir, env=build_mod._child_env(None, []), timeout=120, log_path=log
    )
    if r.timed_out or r.returncode != 0:
        raise SocError(
            "TOOL_FAILED",
            "failed to attach Tiny_SoC netlist to the existing project",
            stage="attach",
            log=log,
            next="check whether the existing .hqprj is writable",
        )
    # Remove any machine-absolute path from final manifest; report attachment separately.
    return {
        "hqprj": attach_abs,
        "netlist": dst_net,
        "hqip": dst_hqip,
        "constraints": copied_constraints,
        "log": log,
    }


def list_presets(target_id: Optional[str] = None, cfg: Optional[dict] = None) -> dict:
    cfg = cfg if cfg is not None else config_mod.load_config()
    specs = (
        [targets_mod.get_target(target_id)]
        if target_id
        else [targets_mod.TARGETS[k] for k in targets_mod.TARGET_ORDER]
    )
    rows: list[dict] = []
    sources: list[dict] = []
    for spec in specs:
        if spec.id in ("sa5z30", "sa5z50"):
            core = "cm3" if spec.core == "cm3" else "star"
            manifest = _load_bundled_manifest(core)
            sources.append(
                {
                    "target": spec.id,
                    "source": "bundled",
                    "status": "available",
                    "detail": f"templates/soc/presets/{core}.manifest.json",
                }
            )
            for name in sorted(manifest):
                info = manifest[name]
                rows.append(
                    {
                        "target": spec.id,
                        "preset": name,
                        "device": info.get("device", ""),
                        "source": "bundled",
                        "status": "available",
                        "gcc_supported": name in spec.gcc_supported_presets,
                        "gcc_note": (
                            ""
                            if name in spec.gcc_supported_presets
                            else "GCC not adapted (missing Makefile/linker script/GNU startup file)"
                        ),
                        "capabilities": {
                            "fpga": spec.capability("fpga"),
                            "mcu": spec.capability("mcu")
                            if name in spec.gcc_supported_presets
                            else "needs-adaptation",
                            "merge": spec.capability("merge"),
                        },
                    }
                )
        elif spec.id == "sk7z80":
            zip_path, status = find_sk7z_demo(cfg, strict=False)
            if zip_path:
                # R05: only ex4_uart is required/imported from the vendor ZIP.
                presets = ["ex4_uart"]
                sources.append(
                    {
                        "target": spec.id,
                        "source": "vendor-zip",
                        "status": "needs-import",
                        "detail": zip_path,
                        "archive": os.path.basename(zip_path),
                    }
                )
                for name in presets:
                    rows.append(
                        {
                            "target": spec.id,
                            "preset": name,
                            "device": "SK7Z-80-D1-8U100CI",
                            "source": "vendor-zip",
                            "status": "needs-import",
                            "zip": zip_path,
                            "gcc_supported": name in spec.gcc_supported_presets,
                            "gcc_note": (
                                ""
                                if name in spec.gcc_supported_presets
                                else "GCC not adapted; currently only ex4_uart is imported"
                            ),
                            "capabilities": {
                                "fpga": spec.capability("fpga"),
                                "mcu": spec.capability("mcu")
                                if name in spec.gcc_supported_presets
                                else "unsupported",
                                "merge": spec.capability("merge"),
                            },
                        }
                    )
            else:
                reason = (
                    "multiple ZIPs found; use --demo to choose explicitly"
                    if status == "ambiguous"
                    else "HqFpga or SK7Z-80 demo ZIP not found; use --demo to specify one"
                )
                sources.append(
                    {
                        "target": spec.id,
                        "source": "vendor-zip",
                        "status": "missing-source",
                        "detail": reason,
                    }
                )
                rows.append(
                    {
                        "target": spec.id,
                        "preset": "ex4_uart",
                        "device": "SK7Z-80",
                        "source": "vendor-zip",
                        "status": "missing-source",
                        "gcc_supported": True,
                        "gcc_note": reason,
                        "capabilities": {
                            "fpga": spec.capability("fpga"),
                            "mcu": spec.capability("mcu"),
                            "merge": spec.capability("merge"),
                        },
                    }
                )
        else:  # tinysoc
            sources.append(
                {
                    "target": spec.id,
                    "source": "builtin",
                    "status": "available",
                    "detail": "templates/tinysoc_fw, tinysoc_default.hqip",
                }
            )
            rows.append(
                {
                    "target": spec.id,
                    "preset": "ex4_uart",
                    "device": "SL2S-25E",
                    "source": "builtin",
                    "status": "available",
                    "gcc_supported": True,
                    "gcc_note": "",
                    "capabilities": {
                        "fpga": spec.capability("fpga"),
                        "mcu": spec.capability("mcu"),
                        "merge": spec.capability("merge"),
                    },
                }
            )
    rows.sort(key=lambda r: (targets_mod.TARGET_ORDER.index(r["target"]), r["preset"]))
    return {
        "rows": rows,
        "sources": sources,
        "targets": [
            {
                "id": s.id,
                "display": s.display,
                "family": s.family,
                "core": s.core,
                "capabilities": s.capabilities,
            }
            for s in specs
        ],
    }


def _valid_project_name(name: str) -> str:
    if not isinstance(name, str) or not name or name.strip() != name:
        raise SocError(
            "BAD_ARGUMENT",
            "project name must not be empty or have leading/trailing whitespace",
            stage="parse",
        )
    if name in (".", "..") or re.search(r'[\\/:*?"<>|=\x00-\x1f]', name):
        raise SocError("BAD_ARGUMENT", f"invalid project name: {name!r}", stage="parse")
    return name


def create_project(
    name: str,
    target_id: str,
    preset: Optional[str],
    *,
    parent_dir: Optional[str] = None,
    demo: Optional[str] = None,
    device: Optional[str] = None,
    ram_size: Optional[int] = None,
    peripherals: Optional[list[str]] = None,
    attach: Optional[str] = None,
    cfg: Optional[dict] = None,
    runner=None,
) -> dict:
    name = _valid_project_name(name)
    spec = targets_mod.get_target(target_id)
    cfg = cfg if cfg is not None else config_mod.load_config()
    if spec.id == "tinysoc":
        preset = preset or "ex4_uart"
    elif spec.id == "sk7z80":
        preset = preset or "ex4_uart"
    else:
        preset = preset or "ex1_led_systick"
    parent = os.path.abspath(parent_dir or ".")
    os.makedirs(parent, exist_ok=True)
    target = os.path.join(parent, name)
    if os.path.exists(target):
        raise SocError(
            "ALREADY_EXISTS",
            f"target directory already exists; refusing to overwrite: {target}",
            stage="create",
            next="use a new project name or delete the target directory and retry",
        )
    stage = tempfile.mkdtemp(prefix=f".hq_soc_stage_{name}_", dir=parent)
    try:
        if spec.id == "tinysoc":
            data = _create_tinysoc_project(
                stage, name, spec, preset, device, ram_size, peripherals, attach
            )
        else:
            data = _create_arm_project(stage, name, spec, preset, demo, cfg)
        project_mod.save_manifest(stage, data)
        _validate_generated_project(stage)
        # If attaching to an existing project is requested, generate the IP
        # netlist while still in staging (before atomic publish).
        attach_info = None
        if spec.id == "tinysoc" and attach:
            from . import runner as _runner_mod

            r = runner or _runner_mod.get_runner()
            stage_hqip = os.path.join(
                stage, "FPGA_Prj", "hq_prj", "ipcore_dir", "Tiny_SoC", "xsIP_Tiny_SoC.hqip"
            )
            # Generate netlist in stage first (same helper invoked after publish)
            from . import build as build_mod

            cmd = build_mod.cli_argv(["-ipgen", stage_hqip])
            log = os.path.join(stage, ".attach_ipgen.log")
            rr = r.run(
                cmd,
                cwd=os.path.dirname(stage_hqip),
                env=build_mod._child_env(None, []),
                timeout=1800,
                log_path=log,
            )
            net_stage = os.path.splitext(stage_hqip)[0] + ".v"
            if rr.timed_out:
                raise SocError(
                    "TIMEOUT",
                    "attach Tiny_SoC netlist generation timed out (1800s)",
                    stage="attach",
                )
            if (
                rr.returncode != 0
                or not os.path.isfile(net_stage)
                or os.path.getsize(net_stage) == 0
            ):
                raise SocError(
                    "TOOL_FAILED",
                    "attach Tiny_SoC netlist generation failed (requires a usable HqFpga ipgen)",
                    stage="attach",
                    log=log,
                    next="install/configure HqFpga and retry, or create the project without --prj first",
                )
            try:
                os.remove(log)
            except OSError:
                pass
        # Atomic publish (rename directory)
        try:
            os.replace(stage, target)
        except OSError as exc:
            raise SocError(
                "INSTALL_FAILED", f"failed to publish project directory: {exc}", stage="create"
            )
        if spec.id == "tinysoc" and attach:
            from . import runner as _runner_mod

            r = runner or _runner_mod.get_runner()
            attach_info = _attach_tinysoc_to_project(target, target, attach, r)
        return {
            "root": target,
            "manifest": os.path.join(target, "soc.json"),
            "data": data,
            "target": spec.id,
            "preset": preset,
            "attach": attach_info,
        }
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise
