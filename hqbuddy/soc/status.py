# -*- coding: utf-8 -*-
"""Read-only ``hqbuddy -soc status`` summary (design R04)."""

from __future__ import annotations

from typing import Optional

from .. import config as config_mod
from . import build as build_mod
from . import project as project_mod
from . import runner as runner_mod
from . import tiny as tiny_mod


def _brief_record(rec: Optional[dict]) -> Optional[dict]:
    if not rec:
        return None
    return {
        "status": rec.get("status"),
        "ok": rec.get("ok"),
        "exit_code": rec.get("exit_code"),
        "code": rec.get("code"),
        "message": rec.get("message"),
        "started_at": rec.get("started_at"),
        "finished_at": rec.get("finished_at"),
        "log": rec.get("log"),
        "input_digest": rec.get("input_digest"),
        "artifacts": rec.get("artifacts", []),
        "external": rec.get("external", False),
        "verified": rec.get("verified"),
    }


def run_status(
    project: project_mod.Project,
    *,
    cfg: Optional[dict] = None,
    root: Optional[str] = None,
    runner=None,
) -> dict:
    cfg = cfg if cfg is not None else config_mod.load_config()
    runner = runner or runner_mod.get_runner()
    raw_stages = build_mod.collect_stage_status(project, cfg=cfg, root=root, runner=runner)
    stage_order = ["fpga", "mcu"]
    if project.target_id == "tinysoc":
        stage_order = ["mcu", "embed", "fpga"]
    else:
        stage_order.append("merge")
    stages: dict = {}
    for name in stage_order:
        ev = raw_stages.get(name) or {
            "stage": name,
            "status": "unknown",
            "fresh": False,
            "reason": "Not run yet",
        }
        stages[name] = {
            "stage": name,
            "capability": project.spec.capabilities.get(
                {"embed": "mcu"}.get(name, name), "supported"
            ),
            "status": ev.get("status", "unknown"),
            "fresh": bool(ev.get("fresh")),
            "reason": ev.get("reason", ""),
            "latest": _brief_record(ev.get("latest")),
            "last_success": _brief_record(ev.get("last_success")),
            "last_failure": _brief_record(ev.get("last_failure")),
            "tool_missing": ev.get("tool_missing", []),
        }
    # Determine next command
    root_arg = f'"{project.root}"'
    next_cmd = None
    if project.target_id == "tinysoc":
        mcu_ok = stages["mcu"]["status"] == "ok"
        embed_ok = stages["embed"]["status"] == "ok"
        fpga_ok = stages["fpga"]["status"] == "ok"
        if not mcu_ok:
            next_cmd = f"hqbuddy -soc build mcu --project {root_arg}"
        elif not embed_ok or not fpga_ok:
            next_cmd = f"hqbuddy -soc build all --project {root_arg}"
    else:
        fpga_ok = stages["fpga"]["status"] == "ok"
        mcu_ok = stages["mcu"]["status"] == "ok"
        merge_ok = stages["merge"]["status"] == "ok"
        if not fpga_ok and not mcu_ok:
            next_cmd = f"hqbuddy -soc build all --project {root_arg}"
        elif not fpga_ok:
            next_cmd = f"hqbuddy -soc build fpga --project {root_arg}"
        elif not mcu_ok:
            next_cmd = f"hqbuddy -soc build mcu --project {root_arg}"
        elif stages["merge"]["capability"] == "supported" and not merge_ok:
            next_cmd = f"hqbuddy -soc merge --project {root_arg}"
    hqip = (
        tiny_mod.hqip_summary(project.hqip)
        if project.target_id == "tinysoc"
        and project.hqip
        and __import__("os").path.isfile(project.hqip)
        else None
    )
    info = {
        "root": project.root,
        "manifest": project.manifest_path,
        "source": project.root_source,
        "legacy": project.legacy,
        "target": project.target_id,
        "preset": project.preset,
        "device": project.data.get("device", ""),
        "hqprj": project.hqprj,
        "mcu": project.mcu_dir,
        "gcc_supported": project.data.get("gcc_supported"),
        "ram_size": project.data.get("ram_size"),
        "peripherals": project.data.get("peripherals"),
        "hqip": hqip,
        "stages": stages,
        "next": next_cmd,
        "warnings": list(project.warnings),
        "project_issues": [],
    }
    if project.legacy:
        info["project_issues"].append(
            "Legacy project discovered read-only: no automatic changes; legacy build scripts will not run"
        )
    if project.data.get("gcc_supported") is False:
        info["project_issues"].append(
            "Current preset is not adapted for GCC build (only ex4_uart is adapted)"
        )
    if next_cmd is None:
        info["next"] = None
        info["message"] = "Project status OK; all stage artifacts are up to date"
    else:
        info["message"] = "Project status summarized"
    return info
