# -*- coding: utf-8 -*-
"""Shared preflight checks for doctor and every execution stage.

The same checks drive ``hqbuddy -soc doctor`` and automatic preflight before
build / merge / simulation, so users never have to run doctor first and both
surfaces provide the same fix hints.
"""

from __future__ import annotations

import os
from typing import Optional

from .. import config as config_mod
from . import presets as presets_mod
from . import project as project_mod
from . import runner as runner_mod
from . import simenv as simenv_mod
from . import targets as targets_mod
from . import tools as tools_mod
from .errors import SocError, CODE_EXIT

PURPOSE_CAPABILITY = {
    "new": "new",
    "fpga": "fpga",
    "mcu": "mcu",
    "merge": "merge",
    "smoke": "sim_smoke",
    "firmware": "sim_firmware",
    "all": "build_all",
}


def _check(cid: str, name: str, ok: bool, *, required: bool = True,
           code: str = "", status: Optional[str] = None,
           source: str = "", path: str = "", version: str = "",
           reason: str = "", fix: str = "", recheck: str = "",
           **extra) -> dict:
    item = {
        "id": cid,
        "name": name,
        "required": bool(required),
        "ok": bool(ok),
        "status": status or ("ok" if ok else "missing"),
        "source": source,
        "path": path,
        "version": version,
        "reason": reason,
        "fix": fix,
        "recheck": recheck,
        "code": code,
    }
    item.update(extra)
    return item


def _component_check(key: str, *, cfg: dict, root: Optional[str], runner,
                     verify_compile: bool, target_id: Optional[str],
                     purpose: str, project: Optional[project_mod.Project]) -> dict:
    avoid = [project.root] if project else []
    info = tools_mod.resolve_component(
        key, cfg=cfg, root=root, runner=runner, avoid_roots=avoid,
        verify_compile=verify_compile, target_id=target_id, purpose=purpose)
    ok = bool(info.get("ok"))
    code = "" if ok else (info.get("reason_code") or "TOOL_MISSING")
    fix = info.get("fix", "")
    if not ok and fix and info.get("recheck"):
        fix = fix + f"；复检: {info.get('recheck')}"
    return _check(
        key, info.get("name") or key, ok, required=True, code=code,
        status=info.get("status", "ok" if ok else "missing"),
        source=info.get("source", ""), path=info.get("exe") or info.get("path", ""),
        version=info.get("version", ""), reason=info.get("message", ""),
        fix=fix, recheck=info.get("recheck", ""),
        exe=info.get("exe", ""), bin_dir=info.get("bin_dir", ""),
        prefix=info.get("prefix", ""), objcopy=info.get("objcopy", ""),
        config_key=info.get("config_key", ""), probe_ok=info.get("probe_ok", False),
        package_version=info.get("package_version", ""),
    )


def _project_mcu_checks(project: project_mod.Project, *, required: bool = True) -> list[dict]:
    checks: list[dict] = []
    mcu_dir = project.mcu_dir
    makefile = os.path.join(mcu_dir, "Makefile") if mcu_dir else ""
    if project.legacy and not (mcu_dir and os.path.isfile(makefile)):
        checks.append(_check(
            "project_mcu", "工程 MCU GCC 适配", False, required=required,
            code="PROJECT_NOT_ADAPTED", status="invalid",
            reason="旧版 SoC 工程（无 soc.json/Makefile）不得运行旧构建脚本，仅只读发现",
            fix="使用 hqbuddy -soc new 创建 GCC 工程，或在工程副本中按迁移文档添加 Makefile/链接脚本",
            recheck="hqbuddy -soc status --project <DIR>"))
        return checks
    if not mcu_dir or not os.path.isdir(mcu_dir):
        checks.append(_check(
            "project_mcu", "MCU 工程目录", False, required=required,
            code="PROJECT_NOT_ADAPTED", status="missing",
            reason=f"MCU 目录不存在: {mcu_dir or '(未声明)'}",
            fix="检查 soc.json 的 mcu 字段或重新创建工程"))
        return checks
    if project.legacy:
        checks.append(_check(
            "project_mcu_legacy", "旧工程迁移副本", True, required=False,
            status="experimental", source="legacy",
            reason="旧工程只读发现并已提供 GCC Makefile/脚手架；构建不会改写工程清单"))
    makefile = os.path.join(mcu_dir, "Makefile")
    if not os.path.isfile(makefile):
        checks.append(_check(
            "project_mcu", "MCU Makefile", False, required=required,
            code="PROJECT_NOT_ADAPTED", status="missing",
            path=makefile,
            reason="MCU_Prj 缺少 GNU Makefile，工程尚未适配 GCC",
            fix="重新运行 hqbuddy -soc new 并使用已适配预设（ex4_uart），或按迁移文档添加 Makefile",
            recheck="hqbuddy -soc doctor --project <DIR> --for mcu"))
        return checks
    if not project.data.get("gcc_supported", True) and not project.legacy:
        checks.append(_check(
            "project_mcu", "预设 GCC 适配", False, required=required,
            code="PROJECT_NOT_ADAPTED", status="invalid",
            reason=f"预设 {project.preset or '?'} 未适配 GCC 构建（当前仅 ex4_uart 已适配）",
            fix="改用 --preset ex4_uart 重建工程，或按迁移文档补充 Makefile/启动文件/链接脚本"))
        return checks
    # Required source/header/linker closure
    missing = []
    for fn in ("main.c",):
        if project.target_id != "tinysoc":
            # user files may live in User/main.c
            if not os.path.isfile(os.path.join(mcu_dir, "User", fn)) and \
               not os.path.isfile(os.path.join(mcu_dir, fn)):
                missing.append(os.path.join("User", fn))
    if project.target_id == "tinysoc":
        for fn in ("main.c", "link.ld", "Makefile"):
            if not os.path.isfile(os.path.join(mcu_dir, fn)):
                missing.append(fn)
    else:
        if not os.path.isfile(os.path.join(mcu_dir, "linker.ld")):
            missing.append("linker.ld")
        if not os.path.isfile(os.path.join(mcu_dir, "startup_gcc.s")):
            missing.append("startup_gcc.s")
        if not os.path.isfile(os.path.join(mcu_dir, "syscalls_gcc.c")):
            missing.append("syscalls_gcc.c")
        if project.target_id in ("sa5z30", "sa5z50"):
            core_hdr = "core_cm3.h" if project.target_id == "sa5z30" else "cmsis_gcc.h"
            for rel in (os.path.join("Lib", "CMSIS", "Core", "Include", core_hdr),
                        os.path.join("Lib", "CMSIS", "Device", "Include",
                                     "CM3DS_MPS2.h" if project.target_id == "sa5z30" else "STAR.h")):
                if not os.path.isfile(os.path.join(mcu_dir, rel)):
                    missing.append(rel)
        else:  # sk7z80
            for rel in (os.path.join("Lib", "CMSIS", "Core", "Include", "cmsis_gcc.h"),
                        os.path.join("Lib", "CMSIS", "Core", "Include", "ARMv8MML_SP.h"),
                        os.path.join("Lib", "CMSIS", "Device", "Include", "system_ARMCM33.h")):
                if not os.path.isfile(os.path.join(mcu_dir, rel)):
                    missing.append(rel)
    if missing:
        checks.append(_check(
            "project_mcu", "MCU 工程依赖闭包", False, required=required,
            code="PROJECT_NOT_ADAPTED", status="missing",
            path=mcu_dir,
            reason="工程缺少 GCC 构建必需文件: " + ", ".join(missing),
            fix="重新运行 hqbuddy -soc new 创建完整工程，或补全缺失的 Makefile/链接脚本/启动文件/CMSIS 头",
            recheck="hqbuddy -soc doctor --project <DIR> --for mcu"))
    else:
        checks.append(_check(
            "project_mcu", "MCU 工程依赖闭包", True, required=required,
            source="project", path=mcu_dir,
            reason="Makefile、启动文件、链接脚本与 CMSIS 头齐备"))
    return checks


def _hqfpga_check(purpose: str, *, cfg: dict) -> tuple[dict, Optional[dict]]:
    info = tools_mod.hqfpga_component(cfg, purpose=purpose)
    label = "HqFpga 实现工具" if purpose == "fpga" else "HqFpga cable.exe"
    ok = bool(info.get("ok"))
    fix = info.get("fix", "") + "；复检: hqbuddy -root" if not ok else ""
    item = _check(
        f"hqfpga_{purpose}", label, ok, required=True,
        code="" if ok else "TOOL_MISSING", status=info.get("status", "ok" if ok else "missing"),
        source=info.get("source", ""), path=info.get("exe") or info.get("path", ""),
        version=info.get("version", ""), reason=info.get("message", ""),
        fix=fix, recheck="hqbuddy -root", exe=info.get("exe", ""),
        hqfpga_root=info.get("hqfpga_root", ""), version_dict=info.get("version_dict"))
    return item, info


def collect_checks(project: Optional[project_mod.Project], purpose: str = "all", *,
                   cfg: Optional[dict] = None,
                   root: Optional[str] = None,
                   runner=None,
                   verify_compile: bool = False,
                   target_id: Optional[str] = None) -> list[dict]:
    """Return a list of check dicts for a purpose / target / project."""
    cfg = cfg if cfg is not None else config_mod.load_config()
    runner = runner or runner_mod.get_runner()
    spec = project.spec if project else (
        targets_mod.get_target(target_id) if target_id else None)
    target_id = spec.id if spec else None
    checks: list[dict] = []
    if purpose not in PURPOSE_CAPABILITY and purpose != "doctor":
        raise SocError("BAD_ARGUMENT",
                       f"未知 --for 阶段 '{purpose}'；可用 new|fpga|mcu|merge|smoke|firmware|all",
                       stage="parse")
    if spec is not None:
        cap_stage = PURPOSE_CAPABILITY.get(purpose)
        if cap_stage:
            status = spec.capability(cap_stage)
            if status == "unsupported":
                checks.append(_check(
                    f"capability_{cap_stage}", f"能力 {cap_stage} ({spec.id})", False,
                    required=True, code="UNSUPPORTED", status="unsupported",
                    reason=f"目标 {spec.id} 的 {cap_stage} 能力未开放或不受支持",
                    fix="请查看 README 的 SoC 工程章节，选择该器件支持的操作",
                    recheck=f"hqbuddy -soc list --target {spec.id}"))
                return checks
            if status == "experimental":
                checks.append(_check(
                    f"capability_{cap_stage}", f"能力 {cap_stage} ({spec.id})", True,
                    required=False, status="experimental",
                    reason="实验性能力，需按文档完成环境证据"))

    stages = [purpose]
    if purpose == "all":
        if spec and spec.id == "tinysoc":
            stages = ["mcu", "fpga"]
        elif spec and spec.id == "sk7z80":
            stages = ["mcu", "fpga", "merge"]
        else:
            stages = ["fpga", "mcu", "merge"]
    elif purpose == "firmware":
        stages = ["smoke", "mcu_if"]
    elif purpose == "smoke":
        stages = ["smoke"]
    elif purpose == "new":
        stages = ["new"]
    elif purpose == "doctor":
        stages = []

    if purpose == "new" or purpose == "doctor":
        if target_id == "sk7z80" and purpose == "new":
            try:
                zip_path, st = presets_mod.find_sk7z_demo(cfg, strict=True)
                checks.append(_check(
                    "sk7z_demo", "SK7Z-80 官方 demo ZIP", True, required=True,
                    source="vendor-zip", path=zip_path, version=os.path.basename(zip_path),
                    reason="可从 HqFpga 安装导入 ex4_uart"))
            except SocError as exc:
                checks.append(_check(
                    "sk7z_demo", "SK7Z-80 官方 demo ZIP", False, required=True,
                    code=exc.code, reason=exc.message, fix=exc.next or ""))
        elif target_id != "sk7z80":
            checks.append(_check(
                "new_builtin", "内置模板/预设", True, required=True,
                source="bundled", reason="无需 MCU 编译器或 HqFpga 即可查看内置模板/创建 30K/50K 工程"))
        if purpose == "new":
            return checks

    if "mcu" in stages or "mcu_if" in stages:
        if spec:
            comp = spec.gcc_component
            if comp and "mcu" in stages:
                checks.append(_component_check(
                    comp, cfg=cfg, root=root, runner=runner,
                    verify_compile=verify_compile, target_id=target_id,
                    purpose=purpose, project=project))
                checks.append(_component_check(
                    "make", cfg=cfg, root=root, runner=runner,
                    verify_compile=False, target_id=target_id,
                    purpose=purpose, project=project))
            if project and ("mcu" in stages):
                checks.extend(_project_mcu_checks(project, required=True))
            elif "mcu" in stages and project is None:
                checks.append(_check(
                    "project_mcu", "工程项（MCU）", True, required=False,
                    status="not-checked", reason="未指定工程，未检查工程项（项目 Makefile/CMSIS）"))
        elif purpose == "doctor":
            # doctor without target: list environment components indicator
            pass

    if "fpga" in stages:
        if spec and ("mcu_if" not in stages):
            item, info = _hqfpga_check("fpga", cfg=cfg)
            checks.append(item)
            if project and project.legacy:
                checks.append(_check(
                    "project_fpga", "工程 FPGA 目录", False, required=True,
                    code="PROJECT_NOT_ADAPTED", status="invalid",
                    reason="旧工程只读发现，不自动运行旧脚本/修改工程",
                    fix="使用 -soc new 重建或迁移"))
            elif project and not project.hqprj:
                checks.append(_check(
                    "project_fpga", "FPGA 工程文件", False, required=True,
                    code="PROJECT_INVALID", reason="清单未指定可用的 .hqprj",
                    fix="检查 soc.json 的 fpga 字段"))

    if "merge" in stages:
        if spec and ("mcu_if" not in stages):
            item, info = _hqfpga_check("merge", cfg=cfg)
            checks.append(item)

    if "smoke" in stages:
        ms = simenv_mod.resolve_modelsim(cfg, runner=runner,
                                         avoid_roots=[project.root] if project else [])
        checks.append(_check(
            "modelsim", ms.get("name"), bool(ms.get("ok")), required=True,
            code="" if ms.get("ok") else (ms.get("reason_code") or "TOOL_MISSING"),
            status=ms.get("status", "ok" if ms.get("ok") else "missing"),
            source=ms.get("source", ""), path=ms.get("exe") or ms.get("path", ""),
            version=ms.get("version", ""), reason=ms.get("message", ""),
            fix=(ms.get("fix", "") + "；复检: " + ms.get("recheck", "") if not ms.get("ok") else ""),
            recheck=ms.get("recheck", ""),
            modelsim=ms))
        hq = tools_mod.hqfpga_component(cfg, purpose="fpga")
        # For model source we need the HqFpga root even if hqfpga.exe check failed.
        hq_root = hq.get("hqfpga_root") or ""
        if not hq_root:
            v = tools_mod.resolve_hqfpga(cfg)
            hq_root = v.get("path", "") if v else ""
        checks.append(_check(
            "hqfpga_sim", "HqFpga 加密仿真模型来源", bool(hq_root and os.path.isdir(hq_root)),
            required=True, code="" if hq_root else "MODEL_MISSING",
            source="managed", path=hq_root,
            reason="已定位 HqFpga 安装根（仿真模型来源）" if hq_root else "未找到 HqFpga 安装，无法定位官方加密模型",
            fix="" if hq_root else "安装 HqFpga 并配置 scan_path，或用 -soc doctor 检查",
            recheck="hqbuddy -root"))
        if spec and spec.id == "tinysoc" and not project:
            checks.append(_check("simlib", "Tiny_SoC 仿真库", True, required=False,
                                 status="not-checked", reason="需指定工程才能确定器件对应的仿真库"))
            return checks
        if spec:
            if project and spec.id == "tinysoc":
                lib = project.tiny_sim_library()
                if not lib:
                    raise SocError("PROJECT_INVALID", "无法确定 Tiny_SoC 工程的器件家族", stage="sim")
            else:
                lib = spec.sim_library or ("XiST_SHARK" if spec.family == "SHARK" else "XiST_SEAL")
            fam = lib.replace("XiST_", "").lower()
        else:
            fam = ""
        model = None
        if hq_root and fam:
            model = simenv_mod.model_info(hq_root, fam)
            checks.append(_check(
                "model", "官方加密模型", bool(model.get("ok")), required=True,
                code="" if model.get("ok") else model.get("reason_code", "MODEL_MISSING"),
                source="modelsim", path=model.get("path", ""),
                version=model.get("sha256", "")[:16],
                reason=("已校验官方模型来源: " + model.get("path", "")) if model.get("ok")
                       else model.get("message", ""),
                fix="" if model.get("ok") else "安装/修复 HqFpga 官方安装树后重跑 hqbuddy -simlib",
                recheck="hqbuddy -simlib"))
        ms_root = ms.get("path", "")
        lib = None
        if ms_root and spec:
            libname = "XiST_" + fam.upper()
            lib = simenv_mod.resolve_simlib(ms_root, libname.replace("XiST_", "").lower())
            fresh = False
            reason = lib.get("message", "")
            if lib.get("ok") and model and model.get("ok"):
                rec = lib.get("record") or {}
                rf = (rec.get("family") or {}).get(fam) or {}
                rec_models = rf.get("models") or {}
                cur_models = model.get("models") or {}
                if not rec_models:
                    reason = "编库记录缺少当前系列模型来源信息，请重跑 hqbuddy -simlib"
                elif set(rec_models) != set(cur_models):
                    reason = "编库记录模型集合与当前安装不一致，请重跑 hqbuddy -simlib"
                elif any((rec_models.get(k) or {}).get("sha256") != (cur_models.get(k) or {}).get("sha256")
                         for k in cur_models):
                    reason = "已编仿真库与当前安装模型摘要不一致（库过期），请重跑 hqbuddy -simlib"
                elif rec.get("modelsim_version") and ms.get("version") and \
                        rec.get("modelsim_version") != ms.get("version"):
                    reason = (f"仿真库编译时 ModelSim 版本({rec.get('modelsim_version')})与当前"
                              f"({ms.get('version')})不一致，请重跑 hqbuddy -simlib")
                else:
                    fresh = True
                    reason = f"XiST {libname} 映射、记录与官方模型摘要一致"
            ok_lib = bool(lib.get("ok") and fresh)
            checks.append(_check(
                "simlib", f"XiST 仿真库 ({libname})", ok_lib, required=True,
                code="" if ok_lib else "SIMLIB_MISSING",
                source="modelsim", path=lib.get("path", ""),
                version=(lib.get("record") or {}).get("compiled_at", "") if lib else "",
                reason=("" if ok_lib else reason) or lib.get("message", ""),
                fix="" if ok_lib else "运行 hqbuddy -simlib 重新编译并校验 XiST 仿真库",
                recheck="hqbuddy -simlib"))
        if project:
            wrapper = project.data.get("wrapper")
            if not wrapper and spec:
                wrapper = spec.wrapper_relpath
            wpath = None
            if wrapper:
                try:
                    wpath = project_mod._contained(project.root, wrapper)
                except SocError as exc:
                    checks.append(_check("project_wrapper", "STAR 包装器", False, required=True,
                                         code=exc.code, reason=exc.message, fix=exc.next or ""))
            if wpath is not None:
                checks.append(_check(
                    "project_wrapper", "STAR 包装器", os.path.isfile(wpath), required=True,
                    code="" if os.path.isfile(wpath) else "PROJECT_INVALID",
                    source="project", path=wpath,
                    reason="包装器存在，将在临时目录适配" if os.path.isfile(wpath)
                           else f"缺少 STAR 包装器: {wpath}",
                    fix="" if os.path.isfile(wpath) else "恢复工程中的 xsIP_STAR_Processor.v 或重新导入 demo"))
        elif purpose == "smoke":
            checks.append(_check(
                "project_wrapper", "工程项（仿真）", True, required=False,
                status="not-checked", reason="未指定工程，未检查工程项（包装器/固件）"))

    if purpose == "firmware" and spec and spec.id == "sk7z80":
        # The preload interface availability is surfaced here (same result as sim).
        try:
            from . import sim_arm
            pre = sim_arm.preload_capability(cfg=cfg, runner=runner)
        except Exception as exc:
            pre = {"available": False, "code": "PRELOAD_UNAVAILABLE", "message": str(exc)}
        if not pre.get("available"):
            checks.append(_check(
                "preload", "固件预载接口", False, required=True,
                code=pre.get("code") or "PRELOAD_UNAVAILABLE", status="unsupported",
                source="modelsim", path=pre.get("model", ""),
                reason=pre.get("message", "当前加密模型未提供可验证的预载接口"),
                fix=pre.get("fix", "模型冒烟/仿真仍可用；固件执行需厂商提供公开内存初始化接口与地址映射"),
                recheck="hqbuddy -soc sim --project <DIR> --mode smoke"))
        else:
            checks.append(_check(
                "preload", "固件预载接口", True, required=True,
                source="modelsim", path=pre.get("model", ""),
                reason=pre.get("message", "已确认公开预载接口")))
    return checks


def require_checks(project: Optional[project_mod.Project], purpose: str, *,
                   command: str = "sim", mode: Optional[str] = None,
                   cfg: Optional[dict] = None,
                   root: Optional[str] = None,
                   runner=None,
                   verify_compile: bool = False) -> list[dict]:
    """Run :func:`collect_checks` and raise SocError on required failures."""
    checks = collect_checks(project, purpose, cfg=cfg, root=root, runner=runner,
                            verify_compile=verify_compile)
    failures = [c for c in checks if c.get("required") and not c.get("ok")]
    if failures:
        first = failures[0]
        code = first.get("code") or "TOOL_MISSING"
        if code not in CODE_EXIT:
            code = "TOOL_MISSING"
        msg = first.get("reason") or f"{first.get('name')} 不可用"
        if len(failures) > 1:
            msg += f"（另有 {len(failures)-1} 项必需检查未通过）"
        nxt = first.get("fix") or ""
        raise SocError(
            code, msg, stage=first.get("id") or purpose, next=nxt,
            target=project.target_id if project else None, mode=mode,
            tools=checks,
            details={"checks": checks},
        )
    return checks
