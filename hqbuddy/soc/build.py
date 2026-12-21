# -*- coding: utf-8 -*-
"""SoC build orchestration: FPGA, MCU (GCC/Make) and merge stages.

R02/R06/R07: business layer takes explicit project/tools/stage arguments,
returns structured results, invokes external commands through the injectable
runner with argv/cwd/local env/timeout and never calls sys.exit or mutates
global cwd/PATH.  Stages execute in independent run logs and publish only
after artifact verification.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
from typing import Optional

from .. import config as config_mod
from . import artifacts
from . import merge as merge_mod
from . import preflight
from . import project as project_mod
from . import runner as runner_mod
from . import targets as targets_mod
from . import tools as tools_mod
from .errors import SocError


def _source_repo_root() -> str:
    # repo/hqbuddy/soc/build.py -> repo
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def cli_argv(args: list[str]) -> list[str]:
    """Argv prefix that re-invokes this hqbuddy (frozen exe or source)."""
    if getattr(sys, "frozen", False):
        return [sys.executable] + list(args)
    return [sys.executable, "-m", "hqbuddy"] + list(args)


def _child_env(project: Optional[project_mod.Project], extra_bin_dirs: list[str]) -> dict:
    avoid = []
    if project:
        avoid.extend([project.root, project.mcu_dir or "", project.fpga_dir or ""])
    avoid.append(os.getcwd())
    env = tools_mod.make_local_env(extra_bin_dirs, base_env=os.environ, avoid_roots=avoid)
    if not getattr(sys, "frozen", False):
        repo = _source_repo_root()
        old = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = repo + (os.pathsep + old if old else "")
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _stat_snapshot(path: Optional[str]) -> Optional[dict]:
    if not path or not os.path.isfile(path):
        return None
    try:
        st = os.stat(path)
        return {"mtime_ns": st.st_mtime_ns, "size": st.st_size,
                "sha256": artifacts.sha256_file(path)}
    except OSError:
        return None


def _backup_file(path: str, run_dir: str) -> Optional[str]:
    if not os.path.isfile(path):
        return None
    try:
        dst = os.path.join(run_dir, "backup", os.path.basename(path))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(path, dst)
        return dst
    except OSError:
        return None


def _restore_file(path: str, backup: Optional[str], pre: Optional[dict]) -> None:
    try:
        if backup and os.path.isfile(backup):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            shutil.copyfile(backup, path)
        elif pre is None and os.path.isfile(path):
            # No previous artifact existed; remove partial output of failed tool.
            os.remove(path)
    except OSError:
        pass


def _exe_stat(path: str) -> dict:
    if not path or not os.path.isfile(path):
        return {}
    try:
        st = os.stat(path)
        return {"size": st.st_size, "mtime_ns": st.st_mtime_ns}
    except OSError:
        return {}


def _tool_info_from_checks(stage: str, checks: list[dict]) -> dict:
    by_id = {c.get("id"): c for c in checks}
    if stage == "fpga":
        c = by_id.get("hqfpga_fpga") or {}
        exe = c.get("exe") or ""
        vd = c.get("version_dict") or {}
        return {
            "hqfpga": {
                "exe": exe.replace("\\", "/"),
                "root": (c.get("hqfpga_root") or vd.get("path") or "").replace("\\", "/"),
                "version": c.get("version") or "",
                "build": vd.get("build") or "",
                "semver": vd.get("semver") or "",
                **_exe_stat(exe),
            },
            "missing": [c.get("id") for c in checks if c.get("required") and not c.get("ok")],
        }
    if stage == "mcu":
        gcc_id = "arm" if by_id.get("arm") else "riscv"
        g = by_id.get(gcc_id) or {}
        m = by_id.get("make") or {}
        gexe = g.get("exe") or ""
        mexe = m.get("exe") or ""
        oexe = g.get("objcopy") or ""
        return {
            "gcc": {
                "component": gcc_id,
                "exe": gexe.replace("\\", "/"),
                "bin_dir": (g.get("bin_dir") or "").replace("\\", "/"),
                "prefix": g.get("prefix") or "",
                "version": g.get("version") or "",
                "objcopy": oexe.replace("\\", "/"),
                "objcopy_stat": _exe_stat(oexe),
                **_exe_stat(gexe),
            },
            "make": {
                "exe": mexe.replace("\\", "/"),
                "bin_dir": (m.get("bin_dir") or "").replace("\\", "/"),
                "path": os.path.dirname(mexe).replace("\\", "/") if mexe else "",
                "version": m.get("version") or "",
                **_exe_stat(mexe),
            },
            "missing": [c.get("id") for c in checks if c.get("required") and not c.get("ok")],
        }
    if stage == "tinysoc_fpga":
        fpga_info = _tool_info_from_checks("fpga", checks)
        mcu_info = _tool_info_from_checks("mcu", checks)
        return {"hqfpga": fpga_info.get("hqfpga", {}),
                "gcc": mcu_info.get("gcc", {}),
                "make": mcu_info.get("make", {}),
                "missing": [c.get("id") for c in checks if c.get("required") and not c.get("ok")]}
    return {"missing": []}


def _log_rel(project: project_mod.Project, log_path: str) -> str:
    try:
        if os.path.commonpath([os.path.normcase(os.path.abspath(log_path)),
                               os.path.normcase(os.path.abspath(project.root))]) == \
                os.path.normcase(os.path.abspath(project.root)):
            return os.path.relpath(log_path, project.root).replace("\\", "/")
    except ValueError:
        pass
    return log_path


def _make_record(project: project_mod.Project, stage: str, *, status: str,
                 exit_code: int, code: str, message: str,
                 input_digest: str, details: dict, tool_info: dict,
                 command: list, started: str, finished: str,
                 log_path: str, artifacts_list: list,
                 warnings: Optional[list] = None, extra: Optional[dict] = None) -> dict:
    rec = {
        "status": status,
        "ok": status == "ok",
        "stage": stage,
        "exit_code": exit_code,
        "code": code,
        "message": message,
        "target": project.target_id,
        "preset": project.preset,
        "input_digest": input_digest,
        "inputs": {"files": details.get("files", 0), "kind": details.get("kind", ""),
                   "tool": tool_info},
        "config": {"target": project.target_id, "preset": project.preset},
        "tool": tool_info,
        "command": [str(x) for x in command],
        "started_at": started,
        "finished_at": finished,
        "log": _log_rel(project, log_path),
        "artifacts": artifacts_list,
        "warnings": warnings or [],
    }
    if extra:
        rec.update(extra)
    return rec


def _run_stage_command(project: project_mod.Project, stage: str, *,
                       command: list, cwd: str, env: dict, timeout: int,
                       log_path: str, runner) -> runner_mod.RunResult:
    return runner.run(command, cwd=cwd, env=env, timeout=timeout, log_path=log_path)


def build_fpga_stage(project: project_mod.Project, *, checks=None,
                     cfg=None, root=None, runner=None,
                     purpose: str = "fpga",
                     stage_input_kind: Optional[str] = None,
                     timeout: int = 3600) -> dict:
    cfg = cfg if cfg is not None else config_mod.load_config()
    runner = runner or runner_mod.get_runner()
    if checks is None:
        checks = preflight.require_checks(project, purpose, command="build",
                                          mode="fpga", cfg=cfg, root=root,
                                          runner=runner)
    tool_info = _tool_info_from_checks("fpga", checks)
    kind = stage_input_kind or ("tinysoc_fpga" if project.target_id == "tinysoc" else "fpga")
    if kind == "tinysoc_fpga":
        # Include MCU tool versions too so status/build digests agree.
        tool_info = _tool_info_from_checks("tinysoc_fpga", checks)
        combined = artifacts.current_stage_inputs(project, "tinysoc_fpga", tool_info)
        input_digest = combined["digest"]
        details = combined["details"]
    else:
        combined = artifacts.current_stage_inputs(project, "fpga", tool_info)
        input_digest = combined["digest"]
        details = combined["details"]
    expected = project.fpga_bin_path()
    if not expected:
        raise SocError("PROJECT_INVALID", "工程缺少 FPGA .hqprj，无法构建位流", stage="fpga")
    run_id = artifacts.new_run_id()
    run_dir = os.path.join(project.state_dir, "runs", run_id)
    log_path = artifacts.stage_log_path(project, "fpga", run_id)
    os.makedirs(run_dir, exist_ok=True)
    started = artifacts.utc_now()
    pre = _stat_snapshot(expected)
    backup = _backup_file(expected, run_dir)
    cmd = cli_argv(["-build", project.hqprj])
    env = _child_env(project, [])
    r = _run_stage_command(project, "fpga", command=cmd, cwd=project.root, env=env,
                           timeout=timeout, log_path=log_path, runner=runner)
    finished = artifacts.utc_now()

    def _fail(code: str, exit_code: int, message: str, next_cmd: str):
        _restore_file(expected, backup, pre)
        try:
            with open(log_path, "a", encoding="utf-8") as lf:
                lf.write(f"\n[stage fpga] FAIL code={code}: {message}\n")
        except OSError:
            pass
        rec = _make_record(project, "fpga", status="failed", exit_code=exit_code,
                           code=code, message=message, input_digest=input_digest,
                           details=details, tool_info=tool_info, command=cmd,
                           started=started, finished=finished, log_path=log_path,
                           artifacts_list=[])
        artifacts.record_failure(project, "fpga", rec)
        raise SocError(code, message, exit_code=exit_code, stage="fpga",
                       target=project.target_id, mode="fpga", log=log_path,
                       next=next_cmd, tools=checks, artifacts=[])

    if r.timed_out:
        _fail("TIMEOUT", 6, f"FPGA 构建超时（{timeout}s），已终止进程树",
              "检查 hqfpga 是否卡住后重试")
    if r.returncode != 0:
        tail = " | ".join((r.output or "").strip().splitlines()[-2:])
        _fail("TOOL_FAILED", 4,
              f"FPGA 构建失败 (exit {r.returncode}){': ' + tail if tail else ''}",
              "查看日志定位 hqfpga 错误；修复工程后重试")
    post = _stat_snapshot(expected)
    if post is None:
        _fail("ARTIFACT_INVALID", 4,
              f"FPGA 工具返回 0 但未生成预期位流: {expected}",
              "检查 hqprj 的 PROJ_NAME 与 hq_tcl/<工程名>.bin 输出")
    if post["size"] == 0:
        _fail("ARTIFACT_INVALID", 4, f"FPGA 位流为空文件: {expected}",
              "检查 bitgen 日志")
    if pre is not None and pre == post:
        _fail("ARTIFACT_INVALID", 4,
              "FPGA 工具返回 0 但位流未被本次构建更新（拒绝复用旧/预置 BIN）",
              "确认构建实际执行且未被缓存跳过；重新运行构建")
    art_entry = artifacts.file_info(expected, project.root)
    rec = _make_record(project, "fpga", status="ok", exit_code=0, code="OK",
                       message=f"FPGA 实现成功: {os.path.basename(expected)}",
                       input_digest=input_digest, details=details,
                       tool_info=tool_info, command=cmd, started=started,
                       finished=finished, log_path=log_path,
                       artifacts_list=[art_entry])
    artifacts.record_success(project, "fpga", rec)
    shutil.rmtree(run_dir, ignore_errors=True)
    return {"ok": True, "exit_code": 0, "stage": "fpga", "code": "OK",
            "artifact": expected, "sha256": art_entry["sha256"],
            "size": art_entry["size"], "log": log_path,
            "record": rec, "input_digest": input_digest}


def build_mcu_stage(project: project_mod.Project, *, checks=None,
                    cfg=None, root=None, runner=None,
                    purpose: str = "mcu", timeout: int = 1800) -> dict:
    cfg = cfg if cfg is not None else config_mod.load_config()
    runner = runner or runner_mod.get_runner()
    if checks is None:
        checks = preflight.require_checks(project, purpose, command="build",
                                          mode="mcu", cfg=cfg, root=root,
                                          runner=runner)
    by_id = {c.get("id"): c for c in checks}
    gcc_id = "arm" if by_id.get("arm") else "riscv"
    g = by_id.get(gcc_id) or {}
    m = by_id.get("make") or {}
    gcc_exe = g.get("exe") or ""
    objcopy_exe = g.get("objcopy") or ""
    make_exe = m.get("exe") or ""
    if not (gcc_exe and objcopy_exe and make_exe):
        # Should already have been rejected by require_checks.
        raise SocError("TOOL_MISSING", "编译器或 GNU Make 未解析", stage="mcu",
                       target=project.target_id)
    tool_info = _tool_info_from_checks("mcu", checks)
    combined = artifacts.current_stage_inputs(project, "mcu", tool_info)
    input_digest = combined["digest"]
    details = combined["details"]
    mcu_dir = project.mcu_dir or os.path.join(project.root, "MCU_Prj")
    expected = project.mcu_bin_path()
    expected_elf = project.mcu_elf_path()
    os.makedirs(os.path.join(mcu_dir, "build"), exist_ok=True)
    run_id = artifacts.new_run_id()
    run_dir = os.path.join(project.state_dir, "runs", run_id)
    log_path = artifacts.stage_log_path(project, "mcu", run_id)
    os.makedirs(run_dir, exist_ok=True)
    started = artifacts.utc_now()
    pre = _stat_snapshot(expected)
    pre_elf = _stat_snapshot(expected_elf)
    backup = _backup_file(expected, run_dir)
    backup_elf = _backup_file(expected_elf, run_dir)
    # -B forces GNU Make to rebuild every target so a verified new artifact is
    # produced on every invocation (R07: never trust exit code / mtime alone).
    cmd = [make_exe, "-B", f"CC={gcc_exe}", f"OBJCOPY={objcopy_exe}", "all"]
    env = tools_mod.make_local_env([m.get("bin_dir") or os.path.dirname(make_exe),
                                    g.get("bin_dir") or os.path.dirname(gcc_exe)],
                                   base_env=os.environ,
                                   avoid_roots=[project.root, mcu_dir, os.getcwd()])
    r = _run_stage_command(project, "mcu", command=cmd, cwd=mcu_dir, env=env,
                           timeout=timeout, log_path=log_path, runner=runner)
    finished = artifacts.utc_now()

    def _fail(code: str, exit_code: int, message: str, next_cmd: str):
        _restore_file(expected, backup, pre)
        _restore_file(expected_elf, backup_elf, pre_elf)
        try:
            with open(log_path, "a", encoding="utf-8") as lf:
                lf.write(f"\n[stage mcu] FAIL code={code}: {message}\n")
        except OSError:
            pass
        rec = _make_record(project, "mcu", status="failed", exit_code=exit_code,
                           code=code, message=message, input_digest=input_digest,
                           details=details, tool_info=tool_info, command=cmd,
                           started=started, finished=finished, log_path=log_path,
                           artifacts_list=[])
        artifacts.record_failure(project, "mcu", rec)
        raise SocError(code, message, exit_code=exit_code, stage="mcu",
                       target=project.target_id, mode="mcu", log=log_path,
                       next=next_cmd, tools=checks, artifacts=[])

    if r.timed_out:
        _fail("TIMEOUT", 6, f"MCU 固件构建超时（{timeout}s），已终止进程树",
              "检查 make/gcc 是否卡住后重试")
    if r.returncode != 0:
        tail = " | ".join((r.output or "").strip().splitlines()[-3:])
        _fail("TOOL_FAILED", 4,
              f"MCU 固件构建失败 (make exit {r.returncode}){': ' + tail if tail else ''}",
              "查看日志中的 gcc/make 错误；修复源码或 Makefile 后重试")
    post = _stat_snapshot(expected)
    if post is None:
        _fail("ARTIFACT_INVALID", 4,
              f"make 返回 0 但未生成预期固件: {expected}",
              "检查 Makefile 产物路径是否为 build/fw.bin")
    if post["size"] == 0:
        _fail("ARTIFACT_INVALID", 4, f"MCU 固件为空文件: {expected}",
              "检查链接脚本与源码")
    if pre is not None and pre == post:
        _fail("ARTIFACT_INVALID", 4,
              "make 返回 0 但固件未被本次构建更新（拒绝复用旧/预置 BIN）",
              "确认目标确实重建（检查 Makefile 依赖与时间戳）")
    elf_post = _stat_snapshot(expected_elf)
    if elf_post is None or elf_post["size"] == 0:
        _fail("ARTIFACT_INVALID", 4, f"MCU ELF 产物缺失或为空: {expected_elf}",
              "检查 Makefile 是否保留 build/fw.elf")
    arts = [artifacts.file_info(expected, project.root),
            artifacts.file_info(expected_elf, project.root)]
    map_path = os.path.join(mcu_dir, "build", "fw.map")
    if os.path.isfile(map_path) and os.path.getsize(map_path) > 0:
        arts.append(artifacts.file_info(map_path, project.root))
    rec = _make_record(project, "mcu", status="ok", exit_code=0, code="OK",
                       message=f"MCU 固件构建成功: {os.path.basename(expected)}",
                       input_digest=input_digest, details=details,
                       tool_info=tool_info, command=cmd, started=started,
                       finished=finished, log_path=log_path, artifacts_list=arts)
    artifacts.record_success(project, "mcu", rec)
    shutil.rmtree(run_dir, ignore_errors=True)
    return {"ok": True, "exit_code": 0, "stage": "mcu", "code": "OK",
            "artifact": expected, "elf": expected_elf,
            "sha256": arts[0]["sha256"], "size": arts[0]["size"],
            "log": log_path, "record": rec, "input_digest": input_digest}


def _tinysoc_embed(project: project_mod.Project, *, checks=None,
                   cfg=None, root=None, runner=None) -> dict:
    """Split fw.bin into four readmemb lanes, update hqip, regenerate IP netlist."""
    from . import tiny as tiny_mod
    cfg = cfg if cfg is not None else config_mod.load_config()
    runner = runner or runner_mod.get_runner()
    if checks is None:
        checks = preflight.require_checks(project, "mcu", command="build",
                                          mode="all", cfg=cfg, root=root,
                                          runner=runner)
    tool_info = _tool_info_from_checks("mcu", checks)
    combined = artifacts.current_stage_inputs(project, "mcu", tool_info)
    input_digest = combined["digest"]
    details = combined["details"]
    fw = project.mcu_bin_path()
    if not os.path.isfile(fw) or os.path.getsize(fw) == 0:
        raise SocError("ARTIFACT_INVALID", f"Tiny_SoC 固件不存在或为空: {fw}",
                       stage="embed", target=project.target_id,
                       next="先运行 hqbuddy -soc build mcu")
    hqip = project.hqip
    if not hqip or not os.path.isfile(hqip):
        raise SocError("PROJECT_INVALID", f"Tiny_SoC .hqip 不存在: {hqip}",
                       stage="embed", target=project.target_id,
                       next="检查 soc.json 的 hqip 字段")
    ram_size = int(project.data.get("ram_size") or tiny_mod.read_hqip_value(hqip, "INPUT_PARAMS.RAM_SIZE") or 0)
    run_id = artifacts.new_run_id()
    run_dir = os.path.join(project.state_dir, "runs", run_id)
    log_path = artifacts.stage_log_path(project, "embed", run_id)
    os.makedirs(run_dir, exist_ok=True)
    started = artifacts.utc_now()
    backup_hqip = _backup_file(hqip, run_dir)
    netlist = os.path.splitext(hqip)[0] + ".v"
    pre_net = _stat_snapshot(netlist)
    backup_net = _backup_file(netlist, run_dir)

    def _fail(code: str, exit_code: int, message: str, next_cmd: str):
        _restore_file(hqip, backup_hqip, {"dummy": 1} if backup_hqip else None)
        _restore_file(netlist, backup_net, pre_net)
        rec = _make_record(project, "embed", status="failed", exit_code=exit_code,
                           code=code, message=message, input_digest=input_digest,
                           details=details, tool_info=tool_info, command=[],
                           started=started, finished=artifacts.utc_now(),
                           log_path=log_path, artifacts_list=[])
        artifacts.record_failure(project, "embed", rec)
        raise SocError(code, message, exit_code=exit_code, stage="embed",
                       target=project.target_id, mode="all", log=log_path,
                       next=next_cmd, tools=checks)

    try:
        data = open(fw, "rb").read()
        rom_dir = os.path.join(os.path.dirname(hqip), "rom")
        lanes = tiny_mod.split_fw_bin(data, ram_size, rom_dir)
    except SocError as exc:
        _fail(exc.code, exc.exit_code, exc.message, exc.next or "检查固件大小与 RAM_SIZE")
    except Exception as exc:
        _fail("ARTIFACT_INVALID", 4, f"固件切分失败: {exc}", "检查固件与 RAM_SIZE")
    try:
        updates = {f"INPUT_PARAMS.BIN{k}_PATH": lanes[k].replace("\\", "/")
                   for k in range(4)}
        for k, val in updates.items():
            if not tiny_mod.set_hqip_value(hqip, k, val):
                raise SocError("PROJECT_NOT_ADAPTED", f".hqip 缺少配置键: {k}",
                               stage="embed")
    except SocError as exc:
        _fail(exc.code, exc.exit_code, exc.message, exc.next or "检查 .hqip 格式")
    cmd = cli_argv(["-ipgen", hqip])
    env = _child_env(project, [])
    r = runner.run(cmd, cwd=os.path.dirname(hqip), env=env, timeout=1800,
                   log_path=log_path)
    finished = artifacts.utc_now()
    if r.timed_out:
        _fail("TIMEOUT", 6, "Tiny_SoC IP 重生成超时（1800s）", "检查 ipgen 是否卡住")
    if r.returncode != 0:
        tail = " | ".join((r.output or "").strip().splitlines()[-2:])
        _fail("TOOL_FAILED", 4, f"Tiny_SoC IP 重生成失败 (exit {r.returncode}){': ' + tail if tail else ''}",
              "查看 ipgen 日志检查 .hqip/BIN 路径")
    post_net = _stat_snapshot(netlist)
    if post_net is None or post_net["size"] == 0:
        _fail("ARTIFACT_INVALID", 4, f"ipgen 未生成非空网表: {netlist}",
              "检查 .hqip 与 ipgen 输出")
    if pre_net is not None and pre_net == post_net:
        _fail("ARTIFACT_INVALID", 4, "ipgen 返回 0 但网表未更新（拒绝陈旧产物）",
              "确认固件/Makefile 输出发生更新后重试")
    arts = [artifacts.file_info(netlist, project.root)]
    rec = _make_record(project, "embed", status="ok", exit_code=0, code="OK",
                       message="Tiny_SoC 固件四路切分并写入 IP 网表成功",
                       input_digest=input_digest, details=details,
                       tool_info=tool_info, command=cmd, started=started,
                       finished=finished, log_path=log_path, artifacts_list=arts)
    artifacts.record_success(project, "embed", rec)
    shutil.rmtree(run_dir, ignore_errors=True)
    return {"ok": True, "exit_code": 0, "stage": "embed", "code": "OK",
            "artifact": netlist, "sha256": arts[0]["sha256"], "size": arts[0]["size"],
            "log": log_path, "record": rec}


def collect_stage_status(project: project_mod.Project, *, cfg=None,
                         root=None, runner=None) -> dict:
    """Compute freshness/status for fpga, mcu and merge without writing state."""
    cfg = cfg if cfg is not None else config_mod.load_config()
    runner = runner or runner_mod.get_runner()
    state = artifacts.load_state(project)
    out: dict = {}
    # fpga
    if project.spec.capability("fpga") == "supported":
        checks = preflight.collect_checks(project, "fpga", cfg=cfg, root=root, runner=runner)
        tool_info = _tool_info_from_checks("fpga", checks)
        kind = "tinysoc_fpga" if project.target_id == "tinysoc" else "fpga"
        if kind == "tinysoc_fpga":
            # fpga digest combines mcu tree; include mcu tool info like build stage.
            mchecks = preflight.collect_checks(project, "mcu", cfg=cfg, root=root, runner=runner)
            combined_checks = list(checks) + list(mchecks)
            combined_tool = _tool_info_from_checks("tinysoc_fpga", combined_checks)
            cur = artifacts.current_stage_inputs(project, "tinysoc_fpga", combined_tool)["digest"]
        else:
            cur = artifacts.current_stage_inputs(project, "fpga", tool_info)["digest"]
        ev = artifacts.evaluate_stage(project, "fpga", state, cur)
        ev["capability"] = project.spec.capability("fpga")
        if tool_info.get("missing"):
            ev["tool_missing"] = tool_info.get("missing")
        out["fpga"] = ev
    else:
        out["fpga"] = {"stage": "fpga", "status": "unsupported", "fresh": False,
                       "reason": f"目标 {project.target_id} 的 FPGA 实现未开放",
                       "latest_ok": False, "last_success": None, "last_failure": None}
    # mcu
    if project.spec.capability("mcu") == "supported":
        checks = preflight.collect_checks(project, "mcu", cfg=cfg, root=root, runner=runner)
        tool_info = _tool_info_from_checks("mcu", checks)
        cur = artifacts.current_stage_inputs(project, "mcu", tool_info)["digest"]
        ev = artifacts.evaluate_stage(project, "mcu", state, cur)
        ev["capability"] = project.spec.capability("mcu")
        if tool_info.get("missing"):
            ev["tool_missing"] = tool_info.get("missing")
        out["mcu"] = ev
    else:
        out["mcu"] = {"stage": "mcu", "status": "unsupported", "fresh": False,
                      "reason": f"目标 {project.target_id} 的 MCU 构建未开放",
                      "latest_ok": False, "last_success": None, "last_failure": None}
    # embed (Tiny_SoC only, informational)
    if project.target_id == "tinysoc":
        embed = ((state.get("stages") or {}).get("embed") or {})
        latest = embed.get("latest")
        out["embed"] = {
            "stage": "embed", "status": (latest or {}).get("status", "unknown"),
            "fresh": bool(latest and latest.get("status") == "ok"),
            "reason": (latest or {}).get("message", "尚未切分/重生成 IP"),
            "latest_ok": bool(latest and latest.get("status") == "ok"),
            "last_success": embed.get("last_success"),
            "last_failure": embed.get("last_failure"), "latest": latest,
        }
    # merge
    if project.spec.capability("merge") == "supported":
        fpga_cur = None
        mcu_cur = None
        if out.get("fpga", {}).get("current_digest"):
            fpga_cur = out["fpga"]["current_digest"]
        else:
            # evaluate_stage didn't expose current_digest? ensure set below
            fpga_cur = None
        # evaluate_stage includes current_digest key
        fpga_cur = out.get("fpga", {}).get("current_digest")
        mcu_cur = out.get("mcu", {}).get("current_digest")
        cable_tool = None
        try:
            hq = tools_mod.hqfpga_component(cfg, purpose="merge")
            if hq.get("ok"):
                cable_tool = merge_mod._tool_info({
                    "exe": hq.get("exe", ""),
                    "version": hq.get("version", ""),
                    "hqfpga_root": hq.get("hqfpga_root", ""),
                }).get("cable")
            else:
                cable_tool = {"exe": "", "version": "", "missing": True}
        except Exception:
            cable_tool = None
        out["merge"] = merge_mod.evaluate_merge(
            project, state, fpga_cur, mcu_cur, cable_tool=cable_tool,
            fpga_status=out.get("fpga", {}).get("status"),
            mcu_status=out.get("mcu", {}).get("status"))
        out["merge"]["capability"] = project.spec.capability("merge")
    else:
        out["merge"] = {"stage": "merge", "status": "unsupported", "fresh": False,
                        "reason": f"目标 {project.target_id} 不支持 ARM cable 合并",
                        "latest_ok": False, "last_success": None, "last_failure": None}
    return out


def current_tool_digest_only(project: project_mod.Project, stage: str, *,
                             cfg=None, root=None, runner=None) -> str:
    cfg = cfg if cfg is not None else config_mod.load_config()
    runner = runner or runner_mod.get_runner()
    checks = preflight.collect_checks(project, stage if stage != "fpga" else "fpga",
                                      cfg=cfg, root=root, runner=runner)
    tool_info = _tool_info_from_checks(stage, checks)
    return artifacts.current_stage_inputs(project, stage, tool_info)["digest"]


def run_build(project: project_mod.Project, stage: str = "all", *,
              cfg: Optional[dict] = None,
              root: Optional[str] = None,
              runner=None,
              lock_timeout: float = 60.0) -> dict:
    if stage not in ("fpga", "mcu", "all"):
        raise SocError("BAD_ARGUMENT", f"未知 build 阶段 '{stage}'；可用 fpga|mcu|all",
                       stage="parse")
    cfg = cfg if cfg is not None else config_mod.load_config()
    runner = runner or runner_mod.get_runner()
    with artifacts.ProjectLock(project, timeout=lock_timeout):
        if stage == "fpga":
            checks = preflight.require_checks(project, "fpga", command="build",
                                              mode="fpga", cfg=cfg, root=root,
                                              runner=runner)
            res = build_fpga_stage(project, checks=checks, cfg=cfg, root=root,
                                   runner=runner)
            return {"ok": True, "exit_code": 0, "stage": "fpga",
                    "stages": [res], "artifact": res["artifact"],
                    "log": res["log"], "target": project.target_id}
        if stage == "mcu":
            checks = preflight.require_checks(project, "mcu", command="build",
                                              mode="mcu", cfg=cfg, root=root,
                                              runner=runner)
            res = build_mcu_stage(project, checks=checks, cfg=cfg, root=root,
                                  runner=runner)
            return {"ok": True, "exit_code": 0, "stage": "mcu",
                    "stages": [res], "artifact": res["artifact"],
                    "elf": res.get("elf"), "log": res["log"],
                    "target": project.target_id}
        # stage == "all": preflight entire chain before any execution
        checks = preflight.require_checks(project, "all", command="build",
                                          mode="all", cfg=cfg, root=root,
                                          runner=runner)
        stages_out: list[dict] = []
        if project.target_id == "tinysoc":
            mcu_res = build_mcu_stage(project, checks=checks, cfg=cfg, root=root,
                                      runner=runner, purpose="all")
            stages_out.append(mcu_res)
            embed_res = _tinysoc_embed(project, checks=checks, cfg=cfg, root=root,
                                       runner=runner)
            stages_out.append(embed_res)
            fpga_res = build_fpga_stage(project, checks=checks, cfg=cfg, root=root,
                                        runner=runner, purpose="all",
                                        stage_input_kind="tinysoc_fpga")
            stages_out.append(fpga_res)
            return {"ok": True, "exit_code": 0, "stage": "all",
                    "target": project.target_id, "stages": stages_out,
                    "artifact": fpga_res["artifact"], "log": fpga_res["log"],
                    "warnings": ["Tiny_SoC 固件已固化进 IP，未执行 ARM cable 合并"]}
        # ARM chain: FPGA -> MCU -> merge (once)
        fpga_res = build_fpga_stage(project, checks=checks, cfg=cfg, root=root,
                                    runner=runner, purpose="all")
        stages_out.append(fpga_res)
        mcu_res = build_mcu_stage(project, checks=checks, cfg=cfg, root=root,
                                  runner=runner, purpose="all")
        stages_out.append(mcu_res)
        merge_res = merge_mod.perform_merge(
            project, cfg=cfg, root=root, runner=runner, locked=True, auto=True,
            checks_override=checks,
            auto_artifacts={
                "fpga": {"record": fpga_res["record"], "digest": fpga_res["input_digest"]},
                "mcu": {"record": mcu_res["record"], "digest": mcu_res["input_digest"]},
            })
        stages_out.append({"ok": True, "exit_code": 0, "stage": "merge",
                           "code": "OK", "artifact": merge_res["output"],
                           "sha256": merge_res["sha256"], "size": merge_res["size"],
                           "log": merge_res["log"], "record": merge_res["record"]})
        return {"ok": True, "exit_code": 0, "stage": "all",
                "target": project.target_id, "stages": stages_out,
                "artifact": merge_res["output"], "log": merge_res["log"],
                "sha256": merge_res["sha256"], "size": merge_res["size"]}
