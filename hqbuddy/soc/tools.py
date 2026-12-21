# -*- coding: utf-8 -*-
"""Tool location rules and probes for the SoC subsystem (design R08/R13).

Location priority for every component:

1. explicit path from ``%APPDATA%/hqbuddy/config.json`` (``arm_gcc`` /
   ``riscv_gcc`` / ``make_path``) - if present it must be valid, otherwise an
   error is reported naming the configuration key (no silent fallback);
2. a verified managed version under ``%APPDATA%/hqbuddy/toolchains``;
3. the external ``PATH`` (never entries inside the current project/cwd).

Only local subprocess environments are modified; this module never mutates
``os.environ`` or the process cwd.
"""

from __future__ import annotations

import os
import re
import tempfile
from typing import Optional

from .. import config as config_mod
from . import runner as runner_mod

MANAGED_LAYOUT = {
    "arm": "arm-gcc",
    "riscv": "riscv-gcc",
    "make": "make",
    "openocd": "openocd",
}
MARKER_NAME = ".hqbuddy-component.json"

# Pinned xPack release versions and SHA-256 digests (verified when
# installing).  xPack packages are distributed over HTTPS with release .sha.
PACKAGES = {
    "arm": {
        "name": "arm-none-eabi-gcc",
        "version": "15.2.1-1.1",
        "stem": "xpack-arm-none-eabi-gcc-15.2.1-1.1-win32-x64",
        "sha256": "bae6a3d1667697ce750c3b13d6d26d80973ecedc2cc87bf04869e83447fd93ea",
        "url": "https://github.com/xpack-dev-tools/arm-none-eabi-gcc-xpack/releases/download/v15.2.1-1.1/xpack-arm-none-eabi-gcc-15.2.1-1.1-win32-x64.zip",
        "kind": "arm",
    },
    "riscv": {
        "name": "riscv-none-elf-gcc",
        "version": "15.2.0-1",
        "stem": "xpack-riscv-none-elf-gcc-15.2.0-1-win32-x64",
        "sha256": "85ef714dacd273b1dadf4af4892774520ac01915bfa6da816a56e7e41591e09e",
        "url": "https://github.com/xpack-dev-tools/riscv-none-elf-gcc-xpack/releases/download/v15.2.0-1/xpack-riscv-none-elf-gcc-15.2.0-1-win32-x64.zip",
        "kind": "riscv",
    },
    "make": {
        "name": "windows-build-tools",
        "version": "4.4.1-3",
        "stem": "xpack-windows-build-tools-4.4.1-3-win32-x64",
        "sha256": "113d4dfdbbc56dc9b865c9f75d38cd0da82f0d7094187e6f7a803fe6eef1d218",
        "url": "https://github.com/xpack-dev-tools/windows-build-tools-xpack/releases/download/v4.4.1-3/xpack-windows-build-tools-4.4.1-3-win32-x64.zip",
        "kind": "make",
    },
}

# Candidate GCC prefixes for each component kind.  RISC-V vendor packages may
# use riscv-none-embed-* while xPack releases use riscv-none-elf-*.
GCC_PREFIXES = {
    "arm": ("arm-none-eabi",),
    "riscv": ("riscv-none-elf", "riscv-none-embed", "riscv32-unknown-elf"),
}

COMPONENT_CONFIG_KEYS = {
    "arm": ("arm_gcc",),
    "riscv": ("riscv_gcc",),
    "make": ("make_path", "make"),
    "openocd": ("openocd",),
}


def get_managed_root(root: Optional[str] = None) -> str:
    if root:
        return os.path.abspath(os.path.expanduser(root))
    return os.path.join(config_mod.get_config_dir(), "toolchains")


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(path)))


def _is_inside(path: str, roots: list[str]) -> bool:
    if not roots:
        return False
    p = _norm(path)
    for root in roots:
        try:
            r = _norm(root)
            if os.path.commonpath([p, r]) == r:
                return True
        except ValueError:
            continue
    return False


def sanitized_path_entries(
    path_value: Optional[str] = None, avoid_roots: Optional[list[str]] = None
) -> list[str]:
    """Return PATH entries safe to use for tool discovery/child env.

    Empty/relative entries and entries inside the current project/cwd are
    dropped so a same-named trap executable in a project cannot run.
    """
    if path_value is None:
        path_value = os.environ.get("PATH", "")
    out: list[str] = []
    seen = set()
    for entry in path_value.split(os.pathsep):
        e = entry.strip().strip('"')
        if not e or not os.path.isabs(e):
            continue
        if avoid_roots and _is_inside(e, avoid_roots):
            continue
        key = _norm(e)
        if key in seen:
            continue
        seen.add(key)
        out.append(e)
    return out


def make_local_env(
    extra_bin_dirs: list[str],
    *,
    base_env: Optional[dict] = None,
    avoid_roots: Optional[list[str]] = None,
) -> dict:
    """Copy the environment and prepend tool bin dirs to PATH (local only)."""
    env = dict(os.environ if base_env is None else base_env)
    entries: list[str] = []
    seen = set()
    for d in extra_bin_dirs:
        if not d:
            continue
        key = _norm(d)
        if key in seen:
            continue
        seen.add(key)
        entries.append(os.path.abspath(d))
    for e in sanitized_path_entries(env.get("PATH", ""), avoid_roots):
        key = _norm(e)
        if key in seen:
            continue
        seen.add(key)
        entries.append(e)
    env["PATH"] = os.pathsep.join(entries)
    return env


_EXE_SUFFIXES = (".exe", ".cmd", ".bat", "")


def _strip_exe_suffix(base: str) -> str:
    low = base.lower()
    for suf in (".exe", ".cmd", ".bat"):
        if low.endswith(suf):
            return base[: -len(suf)]
    return base


def _candidate_gcc_names(kind: str) -> list[str]:
    names = []
    for prefix in GCC_PREFIXES.get(kind, ()):
        for suf in _EXE_SUFFIXES:
            names.append(prefix + "-gcc" + suf)
    return names


def find_gcc_in_dir(kind: str, directory: str) -> Optional[str]:
    """Find a matching GCC executable directly in *directory* (or its bin/)."""
    if not directory or not os.path.isdir(directory):
        return None
    search_dirs = [directory]
    bin_sub = os.path.join(directory, "bin")
    if os.path.isdir(bin_sub):
        search_dirs.append(bin_sub)
    for d in search_dirs:
        for name in _candidate_gcc_names(kind):
            p = os.path.join(d, name)
            if os.path.isfile(p):
                return p
    # generic riscv-*-gcc for vendor packages with a non-standard prefix
    if kind == "riscv":
        for d in search_dirs:
            try:
                for fn in sorted(os.listdir(d)):
                    stem = _strip_exe_suffix(fn)
                    if re.fullmatch(r"riscv[a-z0-9_]*-gcc", stem.lower()) and os.path.isfile(
                        os.path.join(d, fn)
                    ):
                        return os.path.join(d, fn)
            except OSError:
                pass
    return None


def find_exe_in_tree(kind: str, directory: str, max_depth: int = 4) -> Optional[str]:
    """Bounded search under an explicit toolchain directory."""
    direct = find_gcc_in_dir(kind, directory) if kind != "make" else find_make_in_dir(directory)
    if direct:
        return direct
    base = os.path.abspath(directory)
    base_depth = base.rstrip(os.sep).count(os.sep)
    for dirpath, dirnames, filenames in os.walk(base):
        depth = dirpath.rstrip(os.sep).count(os.sep) - base_depth
        if depth >= max_depth:
            dirnames[:] = []
            continue
        if kind == "make":
            for name in ("make.exe", "make.cmd", "make.bat", "make"):
                if name in filenames:
                    return os.path.join(dirpath, name)
        else:
            for name in _candidate_gcc_names(kind):
                if name in filenames:
                    return os.path.join(dirpath, name)
    return None


def find_make_in_dir(directory: str) -> Optional[str]:
    if not directory or not os.path.isdir(directory):
        return None
    for d in (directory, os.path.join(directory, "bin")):
        for name in ("make.exe", "make.cmd", "make.bat", "make"):
            p = os.path.join(d, name)
            if os.path.isfile(p):
                return p
    return None


def _prefix_of_exe(exe: str) -> str:
    base = _strip_exe_suffix(os.path.basename(exe))
    if base.lower().endswith("-gcc"):
        return base[:-4] + "-"
    return base + "-"


def probe_gcc(
    kind: str, exe: str, *, runner=None, compile_probe: bool = False, timeout: int = 60
) -> dict:
    """Validate a GCC executable (architecture, objcopy, optional build probe)."""
    runner = runner or runner_mod.get_runner()
    exe = os.path.abspath(exe)
    info = {
        "ok": False,
        "key": kind,
        "exe": exe,
        "bin_dir": os.path.dirname(exe),
        "prefix": "",
        "version": "",
        "dumpmachine": "",
        "objcopy": "",
        "objcopy_version": "",
        "probe_ok": False,
        "reason_code": "",
        "message": "",
    }
    if not os.path.isfile(exe):
        info["reason_code"] = "TOOL_MISSING"
        info["message"] = f"Compiler does not exist: {exe}"
        return info
    expected_prefixes = GCC_PREFIXES.get(kind, ())
    base = _strip_exe_suffix(os.path.basename(exe))
    matched = [p for p in expected_prefixes if base == p + "-gcc"]
    if not matched and kind == "riscv" and re.match(r"^riscv[a-z0-9_]*-gcc$", base.lower()):
        matched = [base[:-4]]
    if not matched:
        info["reason_code"] = "TOOL_ARCH_MISMATCH"
        info["message"] = (
            f"File is not {kind} GCC (expected {'/'.join(p + '-gcc' for p in expected_prefixes)}, "
            f"actual {base}): {exe}"
        )
        return info
    prefix = matched[0] + "-"
    info["prefix"] = prefix
    try:
        r = runner.run([exe, "-dumpmachine"], timeout=timeout)
    except Exception as exc:
        info["reason_code"] = "TOOL_FAILED"
        info["message"] = f"Cannot execute {exe}: {exc}"
        return info
    if r.timed_out:
        info["reason_code"] = "TIMEOUT"
        info["message"] = f"{exe} -dumpmachine timed out"
        return info
    dumpmachine = (
        (r.stdout or r.stderr or "").strip().splitlines()[0].strip()
        if (r.stdout or r.stderr or "").strip()
        else ""
    )
    info["dumpmachine"] = dumpmachine
    if r.returncode != 0 or not dumpmachine:
        info["reason_code"] = "TOOL_ARCH_MISMATCH"
        info["message"] = f"{exe} -dumpmachine failed (rc={r.returncode})"
        return info
    wanted = prefix.rstrip("-")
    if kind == "arm":
        if not dumpmachine.lower().startswith("arm-none-eabi"):
            info["reason_code"] = "TOOL_ARCH_MISMATCH"
            info["message"] = (
                f"Compiler target mismatch: {exe} reports '{dumpmachine}', expected arm-none-eabi"
            )
            return info
    else:
        if not (dumpmachine == wanted or dumpmachine.lower().startswith("riscv")):
            info["reason_code"] = "TOOL_ARCH_MISMATCH"
            info["message"] = (
                f"Compiler target mismatch: {exe} reports '{dumpmachine}', "
                f"expected RISC-V ({wanted})"
            )
            return info
    try:
        rv = runner.run([exe, "--version"], timeout=timeout)
        info["version"] = ((rv.stdout or rv.stderr or "").strip().splitlines() or [""])[0].strip()
    except Exception:
        pass
    objcopy = os.path.join(os.path.dirname(exe), prefix + "objcopy.exe")
    for suf in (".exe", ".cmd", ".bat", ""):
        cand = os.path.join(os.path.dirname(exe), prefix + "objcopy" + suf)
        if os.path.isfile(cand):
            objcopy = cand
            break
    if not os.path.isfile(objcopy):
        info["reason_code"] = "TOOL_MISSING"
        info["message"] = (
            f"Missing companion objcopy: {os.path.join(os.path.dirname(exe), prefix + 'objcopy.exe')}"
        )
        return info
    info["objcopy"] = objcopy
    try:
        ro = runner.run([objcopy, "--version"], timeout=timeout)
        if ro.returncode != 0 and not (ro.stdout or ro.stderr):
            info["reason_code"] = "TOOL_ARCH_MISMATCH"
            info["message"] = f"objcopy verification failed: {objcopy}"
            return info
        info["objcopy_version"] = ((ro.stdout or ro.stderr or "").strip().splitlines() or [""])[
            0
        ].strip()
    except Exception as exc:
        info["reason_code"] = "TOOL_FAILED"
        info["message"] = f"Cannot execute objcopy {objcopy}: {exc}"
        return info
    if compile_probe:
        flags = ["-mthumb", "-mcpu=cortex-m3"] if kind == "arm" else ["-march=rv32i", "-mabi=ilp32"]
        with tempfile.TemporaryDirectory(prefix="hqbuddy_gcc_probe_") as tmp:
            src = os.path.join(tmp, "probe.c")
            with open(src, "w", encoding="ascii") as fh:
                fh.write("void _start(void){for(;;){}}\n")
            elf = os.path.join(tmp, "probe.elf")
            binary = os.path.join(tmp, "probe.bin")
            r1 = runner.run(
                [exe] + flags + ["-nostdlib", "-Wl,-e,_start", src, "-o", elf], timeout=timeout
            )
            if r1.timed_out:
                info["reason_code"] = "TIMEOUT"
                info["message"] = "Minimal compile probe timed out"
                return info
            if r1.returncode != 0 or not os.path.isfile(elf):
                info["reason_code"] = "VERIFY_FAILED"
                info["message"] = (
                    "Minimal compile probe failed: " + (r1.output.strip().splitlines() or [""])[-1]
                )
                return info
            r2 = runner.run([objcopy, "-O", "binary", elf, binary], timeout=timeout)
            if r2.timed_out:
                info["reason_code"] = "TIMEOUT"
                info["message"] = "Minimal compile probe objcopy timed out"
                return info
            if r2.returncode != 0 or not os.path.isfile(binary) or os.path.getsize(binary) == 0:
                info["reason_code"] = "VERIFY_FAILED"
                info["message"] = "Minimal compile probe produced no non-empty BIN"
                return info
            info["probe_ok"] = True
    info["ok"] = True
    return info


def probe_make(exe: str, *, runner=None, timeout: int = 30) -> dict:
    runner = runner or runner_mod.get_runner()
    exe = os.path.abspath(exe)
    info = {
        "ok": False,
        "key": "make",
        "exe": exe,
        "bin_dir": os.path.dirname(exe),
        "version": "",
        "prefix": "",
        "reason_code": "",
        "message": "",
    }
    if not os.path.isfile(exe):
        info["reason_code"] = "TOOL_MISSING"
        info["message"] = f"make does not exist: {exe}"
        return info
    try:
        r = runner.run([exe, "--version"], timeout=timeout)
    except Exception as exc:
        info["reason_code"] = "TOOL_FAILED"
        info["message"] = f"Cannot execute {exe}: {exc}"
        return info
    if r.timed_out:
        info["reason_code"] = "TIMEOUT"
        info["message"] = "make --version timed out"
        return info
    out = r.stdout or r.stderr or ""
    first = (out.strip().splitlines() or [""])[0].strip()
    if r.returncode != 0 or "GNU Make" not in out:
        info["reason_code"] = "TOOL_ARCH_MISMATCH"
        info["message"] = f"Not GNU Make: {exe} ({first})"
        return info
    info["version"] = first
    info["ok"] = True
    return info


def _probe_for_key(key: str, exe: str, runner, compile_probe: bool) -> dict:
    if key == "make":
        return probe_make(exe, runner=runner)
    if key == "openocd":
        # Minimal existence/version probe; vendor OpenOCD target is checked by ocd.
        runner = runner or runner_mod.get_runner()
        try:
            r = runner.run([exe, "--version"], timeout=20)
            ver = ((r.stdout or r.stderr or "").strip().splitlines() or [""])[0].strip()
            return {
                "ok": r.returncode == 0 or bool(ver),
                "key": "openocd",
                "exe": os.path.abspath(exe),
                "bin_dir": os.path.dirname(os.path.abspath(exe)),
                "version": ver,
                "prefix": "",
                "reason_code": "",
                "message": "",
            }
        except Exception as exc:
            return {
                "ok": False,
                "key": "openocd",
                "exe": exe,
                "version": "",
                "prefix": "",
                "reason_code": "TOOL_FAILED",
                "message": str(exc),
            }
    return probe_gcc(key, exe, runner=runner, compile_probe=compile_probe)


def _locate_in_explicit(raw: str, key: str) -> tuple[Optional[str], str]:
    """Return (exe, error_message) for a configured path (dir or exe)."""
    p = os.path.abspath(os.path.expanduser(str(raw)))
    if os.path.isfile(p):
        return p, ""
    if os.path.isdir(p):
        if key == "make":
            exe = find_make_in_dir(p) or find_exe_in_tree("make", p)
        elif key == "openocd":
            cand = None
            for d in (p, os.path.join(p, "bin")):
                for fn in ("openocd.exe", "openocd.cmd", "openocd.bat", "openocd"):
                    c = os.path.join(d, fn)
                    if os.path.isfile(c):
                        cand = c
                        break
                if cand:
                    break
            exe = cand
        else:
            exe = find_gcc_in_dir(key, p) or find_exe_in_tree(key, p)
        if exe:
            return exe, ""
        return None, f"Executable for {key} not found in configured directory: {p}"
    return None, f"Configured path does not exist: {p}"


def _managed_candidates(root: str, key: str) -> list[tuple[str, dict]]:
    """Return [(version_dir, marker_dict)] for verified managed installs."""
    import json

    base = os.path.join(root, MANAGED_LAYOUT[key])
    out: list[tuple[str, dict]] = []
    if not os.path.isdir(base):
        return out
    try:
        names = sorted(os.listdir(base), reverse=True)
    except OSError:
        return out
    for name in names:
        vdir = os.path.join(base, name)
        marker = os.path.join(vdir, MARKER_NAME)
        if not os.path.isdir(vdir) or not os.path.isfile(marker):
            continue
        try:
            with open(marker, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:
            continue
        if not isinstance(data, dict) or data.get("component") != key:
            continue
        out.append((vdir, data))
    # Prefer exact expected version first, then newest installed version.
    expected = PACKAGES.get(key, {}).get("version")
    out.sort(
        key=lambda item: (item[1].get("version") != expected, item[1].get("version") or item[0]),
        reverse=False,
    )
    # reverse version order within equal preference is already handled by names;
    # final stable sort by expected-first only.
    out.sort(key=lambda item: 0 if item[1].get("version") == expected else 1)
    return out


def _resolve_marker_exe(vdir: str, marker: dict, key: str) -> Optional[str]:
    rel = marker.get("exe")
    cands = []
    if isinstance(rel, str) and rel:
        cands.append(os.path.join(vdir, rel.replace("/", os.sep)))
    # Also search the managed version directory directly.
    for c in cands:
        if os.path.isfile(c):
            return c
    if key == "make":
        exe = find_make_in_dir(vdir) or find_exe_in_tree("make", vdir)
    elif key == "openocd":
        exe = None
        for dirpath, _dn, fns in os.walk(vdir):
            if "openocd.exe" in fns:
                exe = os.path.join(dirpath, "openocd.exe")
                break
    else:
        exe = find_exe_in_tree(key, vdir)
    return exe


def _config_key_value(cfg: dict, key: str) -> tuple[Optional[str], Optional[str]]:
    for ck in COMPONENT_CONFIG_KEYS.get(key, ()):
        val = cfg.get(ck)
        if isinstance(val, str) and val.strip():
            return ck, val.strip()
    return None, None


def resolve_component(
    key: str,
    *,
    cfg: Optional[dict] = None,
    root: Optional[str] = None,
    runner=None,
    avoid_roots: Optional[list[str]] = None,
    verify_compile: bool = False,
    detect_path: bool = True,
    target_id: Optional[str] = None,
    purpose: Optional[str] = None,
) -> dict:
    """Locate and validate one component according to the R13 priority."""
    cfg = cfg if cfg is not None else config_mod.load_config()
    managed_root = get_managed_root(root)
    r = runner or runner_mod.get_runner()
    result = {
        "key": key,
        "name": PACKAGES.get(key, {}).get("name", key),
        "ok": False,
        "status": "missing",
        "source": "none",
        "exe": "",
        "bin_dir": "",
        "prefix": "",
        "version": "",
        "objcopy": "",
        "path": "",
        "config_key": "",
        "reason_code": "",
        "message": "",
        "fix": "",
        "recheck": "",
        "managed_root": managed_root,
    }
    recheck_cmd = "hqbuddy -soc doctor"
    if target_id:
        recheck_cmd += f" --target {target_id}"
    if purpose:
        recheck_cmd += f" --for {purpose}"
    result["recheck"] = recheck_cmd

    def fail_config(ck: str, path_raw: str, code: str, msg: str):
        result.update(
            {
                "ok": False,
                "status": "invalid",
                "source": "explicit",
                "config_key": ck,
                "path": path_raw,
                "reason_code": code,
                "message": msg,
                "fix": (
                    f'Fix "{ck}" in config.json ({path_raw}) to a valid tool directory/executable, '
                    f"or remove the key to use managed tools/PATH; do not rely on a same-named program inside the current project"
                ),
            }
        )
        return result

    # 1. Explicit configuration
    ck, raw = _config_key_value(cfg, key)
    if ck:
        exe, emsg = _locate_in_explicit(raw, key)
        if not exe:
            return fail_config(
                ck, raw, "TOOL_CONFIG_INVALID", f'Config key "{ck}" is invalid: {emsg}'
            )
        info = _probe_for_key(key, exe, r, verify_compile)
        if not info.get("ok"):
            code = info.get("reason_code") or "TOOL_CONFIG_INVALID"
            if code == "TOOL_MISSING":
                code = "TOOL_CONFIG_INVALID"
            return fail_config(
                ck,
                raw,
                code,
                f'Tool pointed to by config key "{ck}" is unusable: {info.get("message", "")}',
            )
        result.update(
            {
                "ok": True,
                "status": "ok",
                "source": "explicit",
                "config_key": ck,
                "path": raw,
                "exe": info["exe"],
                "bin_dir": info["bin_dir"],
                "prefix": info.get("prefix", ""),
                "version": info.get("version", ""),
                "objcopy": info.get("objcopy", ""),
                "detail": info.get("message", ""),
                "probe_ok": info.get("probe_ok", False),
            }
        )
        return result

    # 2. Managed verified versions (reuse), preferring expected version.
    managed_errors = []
    for vdir, marker in _managed_candidates(managed_root, key):
        exe = _resolve_marker_exe(vdir, marker, key)
        if not exe:
            managed_errors.append(f"Managed version is missing executable: {vdir}")
            continue
        info = _probe_for_key(key, exe, r, verify_compile)
        if info.get("ok"):
            result.update(
                {
                    "ok": True,
                    "status": "ok",
                    "source": "managed",
                    "path": vdir,
                    "exe": info["exe"],
                    "bin_dir": info["bin_dir"],
                    "prefix": info.get("prefix", ""),
                    "version": info.get("version", "") or marker.get("version", ""),
                    "objcopy": info.get("objcopy", ""),
                    "package_version": marker.get("version", ""),
                    "sha256": marker.get("sha256", ""),
                    "probe_ok": info.get("probe_ok", False),
                }
            )
            return result
        managed_errors.append(
            f"Managed version verification failed: {vdir}: {info.get('message', '')}"
        )

    # 3. External PATH (sanitised: never current project / cwd entries)
    path_error = ""
    if detect_path:
        avoid = list(avoid_roots or [])
        cwd = os.getcwd()
        if cwd not in avoid:
            avoid.append(cwd)
        entries = sanitized_path_entries(os.environ.get("PATH", ""), avoid)
        candidates: list[str] = []
        if key == "make":
            names = ("make.exe", "make.cmd", "make.bat", "make")
        elif key == "openocd":
            names = ("openocd.exe", "openocd.cmd", "openocd.bat", "openocd")
        else:
            names = tuple(_candidate_gcc_names(key))
        for d in entries:
            for name in names:
                p = os.path.join(d, name)
                if os.path.isfile(p) and not _is_inside(p, avoid):
                    candidates.append(p)
        for exe in candidates:
            info = _probe_for_key(key, exe, r, verify_compile)
            if info.get("ok"):
                result.update(
                    {
                        "ok": True,
                        "status": "ok",
                        "source": "path",
                        "path": os.path.dirname(exe),
                        "exe": info["exe"],
                        "bin_dir": info["bin_dir"],
                        "prefix": info.get("prefix", ""),
                        "version": info.get("version", ""),
                        "objcopy": info.get("objcopy", ""),
                        "probe_ok": info.get("probe_ok", False),
                    }
                )
                if managed_errors:
                    result["warning"] = "; ".join(managed_errors)
                return result
            path_error = info.get("message", "")
    result["status"] = "missing"
    result["reason_code"] = "TOOL_MISSING"
    if key == "arm":
        result["message"] = "No usable arm-none-eabi-gcc / GNU Make found (or config is invalid)"
        result["fix"] = "Run hqbuddy -soc setup arm --install, or set arm_gcc in config.json"
    elif key == "riscv":
        result["message"] = (
            "No usable RISC-V GCC found (expected riscv-none-elf-gcc or riscv-none-embed-gcc)"
        )
        result["fix"] = "Run hqbuddy -soc setup tinysoc --install, or set riscv_gcc in config.json"
    elif key == "make":
        result["message"] = "No usable GNU Make found"
        result["fix"] = "Run hqbuddy -soc setup all --install (installs shared GNU Make)"
    else:
        result["message"] = f"No usable {key} found"
        result["fix"] = "Configure per the installation guide"
    if managed_errors:
        result["message"] += "; " + "; ".join(managed_errors[:2])
    if path_error:
        result["message"] += f"; PATH candidate failed: {path_error}"
    return result


def resolve_tools(
    keys: list[str],
    *,
    cfg: Optional[dict] = None,
    root: Optional[str] = None,
    runner=None,
    avoid_roots: Optional[list[str]] = None,
    verify_compile: bool = False,
    target_id: Optional[str] = None,
    purpose: Optional[str] = None,
) -> dict:
    return {
        k: resolve_component(
            k,
            cfg=cfg,
            root=root,
            runner=runner,
            avoid_roots=avoid_roots,
            verify_compile=verify_compile,
            target_id=target_id,
            purpose=purpose,
        )
        for k in keys
    }


def resolve_hqfpga(cfg: Optional[dict] = None) -> Optional[dict]:
    """Resolve the selected HqFpga version using the unified selection rules."""
    from .. import scanner

    cfg = cfg if cfg is not None else config_mod.load_config()
    try:
        return scanner.resolve_selection(cfg).get("version")
    except Exception:
        return None


def resolve_hqfpga_selection(cfg: Optional[dict] = None) -> dict:
    """Return the full unified selection result for diagnostics and fix hints."""
    from .. import scanner

    cfg = cfg if cfg is not None else config_mod.load_config()
    try:
        return scanner.resolve_selection(cfg)
    except config_mod.ConfigError as exc:
        return {
            "ok": False,
            "code": "CONFIG_INVALID",
            "message": str(exc),
            "next": "hqbuddy -cfg edit",
            "selection": None,
            "candidates": [],
            "version": None,
            "warnings": [],
        }


def hqfpga_component(cfg: Optional[dict] = None, purpose: str = "fpga") -> dict:
    """Return a probe-style dict for the HqFpga installation / cable tool."""
    cfg = cfg if cfg is not None else config_mod.load_config()
    v = resolve_hqfpga(cfg)
    info = {
        "key": "hqfpga",
        "name": "hqfpga" if purpose == "fpga" else "cable",
        "ok": False,
        "status": "missing",
        "source": "managed",
        "exe": "",
        "bin_dir": "",
        "prefix": "",
        "version": "",
        "path": "",
        "reason_code": "TOOL_MISSING",
        "message": "",
        "fix": "Install vendor HqFpga, run hqbuddy -cfg add <dir> or hqbuddy -cfg scan, then verify with hqbuddy -root",
        "recheck": "hqbuddy -root",
    }
    if not v:
        selection = resolve_hqfpga_selection(cfg)
        info["message"] = selection.get("message") or "No HqFpga installation found."
        if selection.get("next"):
            info["fix"] = selection["next"]
        return info
    exe = v.get("hqfpga_path") if purpose == "fpga" else v.get("cable_path")
    if purpose == "fpga" and not v.get("has_hqfpga"):
        exe = ""
    if purpose == "merge" and not v.get("has_cable"):
        exe = ""
    if not exe or not os.path.isfile(exe):
        info["path"] = v.get("path", "")
        info["reason_code"] = "TOOL_MISSING"
        info["message"] = (
            f"HqFpga {v.get('semver', '?')} ({v.get('build', '?')}) exists, "
            f"but is missing {'hqfpga.exe' if purpose == 'fpga' else 'cable.exe'}: {v.get('path')}"
        )
        return info
    info.update(
        {
            "ok": True,
            "status": "ok",
            "source": "managed",
            "exe": exe,
            "bin_dir": os.path.dirname(exe),
            "version": f"{v.get('semver', '')} ({v.get('build', '')})",
            "path": v.get("path", ""),
            "hqfpga_root": v.get("path", ""),
            "version_dict": v,
        }
    )
    return info


def managed_records(root: Optional[str] = None) -> list[dict]:
    """Enumerate verified managed component records (for setup/status)."""
    import json

    root = get_managed_root(root)
    records = []
    for key, layout in MANAGED_LAYOUT.items():
        base = os.path.join(root, layout)
        if not os.path.isdir(base):
            continue
        for name in sorted(os.listdir(base)):
            vdir = os.path.join(base, name)
            marker = os.path.join(vdir, MARKER_NAME)
            if not os.path.isfile(marker):
                continue
            try:
                with open(marker, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
            except Exception:
                continue
            if isinstance(data, dict):
                rec = dict(data)
                rec["dir"] = vdir
                records.append(rec)
    return records
