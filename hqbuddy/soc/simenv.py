# -*- coding: utf-8 -*-
"""ModelSim/QuestaSim and XiST simulation library resolution (R08/R09)."""

from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Optional

from .. import config as config_mod
from . import runner as runner_mod
from . import tools as tools_mod

MODELSIM_TOOLS = ("vlib", "vmap", "vlog", "vopt", "vsim")
SIMLIB_RECORD = "XiST_simlib.json"
FAMILY_MODEL_FILES = {
    "shark": "shark/xsSTAR.vp",
    "seal": "seal",
    "sealion": "sealion",
}


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _find_tools_in_dir(directory: str) -> dict:
    out = {}
    for name in MODELSIM_TOOLS:
        for d in (directory, os.path.join(directory, "win64"), os.path.join(directory, "bin")):
            for fn in (name + ".exe", name + ".cmd", name + ".bat", name):
                p = os.path.join(d, fn)
                if os.path.isfile(p):
                    out[name] = p
                    break
            if name in out:
                break
    return out


def resolve_modelsim(cfg: Optional[dict] = None, *, runner=None,
                     avoid_roots: Optional[list[str]] = None) -> dict:
    """Locate a complete ModelSim/QuestaSim installation.

    Optional config key ``modelsim`` may point to the install root, its
    ``win64`` directory or ``vsim.exe``.  PATH is searched only if config is
    absent; entries inside the current project/cwd are ignored.
    """
    cfg = cfg if cfg is not None else config_mod.load_config()
    info = {
        "key": "modelsim", "name": "ModelSim/QuestaSim", "ok": False,
        "status": "missing", "source": "none", "path": "", "exe": "",
        "bin_dir": "", "version": "", "prefix": "", "tools": {},
        "reason_code": "TOOL_MISSING", "message": "", "fix": "",
        "recheck": "hqbuddy -soc doctor --for smoke",
        "config_key": "",
    }
    raw = cfg.get("modelsim")
    candidates: list[dict] = []
    if isinstance(raw, str) and raw.strip():
        raw = raw.strip()
        p = os.path.abspath(os.path.expanduser(raw))
        if os.path.isfile(p):
            candidates.append({"vsim": p})
        elif os.path.isdir(p):
            candidates.append(_find_tools_in_dir(p))
        else:
            info.update({
                "status": "invalid", "source": "explicit", "config_key": "modelsim",
                "reason_code": "TOOL_CONFIG_INVALID",
                "message": f"配置键 \"modelsim\" 指向的路径不存在: {p}",
                "fix": "修正 config.json 的 \"modelsim\" 为 ModelSim 安装目录/win64/vsim.exe，或删除该键",
            })
            return info
    else:
        avoid = list(avoid_roots or [])
        cwd = os.getcwd()
        if cwd not in avoid:
            avoid.append(cwd)
        for entry in tools_mod.sanitized_path_entries(os.environ.get("PATH", ""), avoid):
            for exe_name in ("vsim.exe", "vsim.cmd", "vsim.bat", "vsim"):
                p = os.path.join(entry, exe_name)
                if os.path.isfile(p):
                    candidates.append(_find_tools_in_dir(entry))
                    break
    for cand in candidates:
        if not all(k in cand for k in MODELSIM_TOOLS):
            continue
        vsim = cand["vsim"]
        root = os.path.dirname(os.path.dirname(os.path.abspath(vsim)))
        version = ""
        vfile = os.path.join(root, ".version.txt")
        if os.path.isfile(vfile):
            try:
                version = open(vfile, "r", encoding="utf-8", errors="replace").read().strip().splitlines()[0]
            except Exception:
                version = ""
        if not version:
            try:
                r = runner.run([vsim, "-version"], timeout=20)
                version = (r.stdout or r.stderr or "").strip().splitlines()[0] if (r.stdout or r.stderr or "").strip() else ""
            except Exception:
                version = ""
        info.update({
            "ok": True, "status": "ok",
            "source": "explicit" if info.get("source") == "explicit" else "path",
            "path": root, "exe": vsim, "bin_dir": os.path.dirname(vsim),
            "version": version, "tools": cand,
        })
        return info
    if info["status"] != "invalid":
        info["message"] = "未找到完整的 ModelSim/QuestaSim（需要 vlib/vmap/vlog/vopt/vsim）"
        info["fix"] = ("安装具备授权和加密模型支持的 ModelSim/QuestaSim 并确保 vsim 在 PATH，"
                       "或在 config.json 设置 \"modelsim\"；商业仿真器不会自动安装")
    return info


def modelsim_root(modelsim: dict) -> str:
    return modelsim.get("path", "")


def resolve_simlib(model_root: str, family: str) -> dict:
    """Inspect modelsim.ini mapping and compiled family library."""
    lib = "XiST_" + family.upper()
    info = {
        "key": "simlib", "name": f"XiST 仿真库 ({lib})", "ok": False,
        "status": "missing", "source": "none", "path": "", "mapped": False,
        "mapping": "", "library": lib, "reason_code": "SIMLIB_MISSING",
        "message": "", "fix": "运行 hqbuddy -simlib 编译 XiST 仿真库",
        "record": None,
    }
    ini = os.path.join(model_root, "modelsim.ini")
    if not os.path.isfile(ini):
        info["message"] = f"modelsim.ini 不存在: {ini}"
        return info
    mapping = None
    try:
        text = open(ini, "r", encoding="utf-8", errors="replace").read()
        for line in text.splitlines():
            m = re.match(r"^\s*" + re.escape(lib) + r"\s*=\s*(.+?)\s*$", line)
            if m:
                mapping = m.group(1)
                break
    except OSError:
        pass
    if not mapping:
        info["message"] = f"modelsim.ini 缺少 {lib} 映射"
        return info
    info["mapped"] = True
    info["mapping"] = mapping
    # Parse $MODEL_TECH / relative mapped path
    tech = os.path.join(model_root, "win64")
    resolved = mapping.replace("$MODEL_TECH", tech).replace("${MODEL_TECH}", tech)
    resolved = os.path.expandvars(resolved)
    if not os.path.isabs(resolved):
        resolved = os.path.join(model_root, resolved)
    resolved = os.path.normpath(resolved)
    info["path"] = resolved
    if not os.path.isdir(resolved):
        info["message"] = f"{lib} 映射存在但目录不存在: {resolved}"
        return info
    # A vlib directory has _info/_idx files; accept if non-empty or _info present
    lib_files = os.listdir(resolved) if os.path.isdir(resolved) else []
    if not lib_files:
        info["message"] = f"{lib} 库目录为空: {resolved}"
        return info
    record_path = os.path.join(resolved, SIMLIB_RECORD)
    if not os.path.isfile(record_path):
        info["status"] = "unverified"
        info["reason_code"] = "SIMLIB_MISSING"
        info["message"] = f"{lib} 缺少编库记录 {SIMLIB_RECORD}；请重跑 hqbuddy -simlib 验证来源与新鲜度"
        return info
    try:
        rec = json.load(open(record_path, "r", encoding="utf-8"))
    except Exception as exc:
        info["message"] = f"{lib} 编库记录损坏: {exc}"
        return info
    info["record"] = rec
    if rec.get("library") != lib:
        info["message"] = f"{lib} 编库记录库名不符: {rec.get('library')}"
        return info
    info["source"] = rec.get("source", "modelsim")
    info["ok"] = True
    info["status"] = "ok"
    info["version"] = rec.get("family", {}).get(family, {}).get("models", {}).get("xsSTAR.vp", {}).get("sha256", "") if family == "shark" else ""
    return info


def model_info(hqfpga_root: str, family: str) -> dict:
    """Locate and hash the official encrypted model file(s) for a family."""
    info = {
        "ok": False, "path": "", "family": family, "size": 0, "sha256": "",
        "reason_code": "MODEL_MISSING", "message": "", "source": "modelsim",
        "models": {},
    }
    if family == "shark":
        rel = os.path.join("build", "common", "sim", "verilog", "XIST", "shark", "xsSTAR.vp")
        path = os.path.join(hqfpga_root, rel)
        if not os.path.isfile(path):
            info["message"] = f"缺少厂商加密模型 xsSTAR.vp: {path}"
            return info
        h = _sha256(path)
        info.update({"ok": True, "path": path, "size": os.path.getsize(path),
                     "sha256": h, "status": "ok",
                     "models": {"xsSTAR.vp": {"path": path.replace("\\", "/"),
                                              "size": os.path.getsize(path),
                                              "sha256": h}}})
        return info
    # seal / sealion libraries are compiled from directories; hash all v/vp files
    d = os.path.join(hqfpga_root, "build", "common", "sim", "verilog", "XIST", family)
    if not os.path.isdir(d):
        info["message"] = f"缺少 XIST 仿真模型目录: {d}"
        return info
    models = {}
    h = hashlib.sha256()
    for fn in sorted(os.listdir(d)):
        p = os.path.join(d, fn)
        if os.path.isfile(p) and fn.lower().endswith((".v", ".vp")):
            sha = _sha256(p)
            models[fn] = {"path": p.replace("\\", "/"), "size": os.path.getsize(p), "sha256": sha}
            h.update(fn.encode("utf-8"))
            h.update(sha.encode("ascii"))
    if not models:
        info["message"] = f"XIST 模型目录为空: {d}"
        return info
    info.update({"ok": True, "path": d, "sha256": h.hexdigest(), "status": "ok",
                 "models": models})
    return info
