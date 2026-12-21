# -*- coding: utf-8 -*-
"""``hqbuddy -soc doctor``: optional read-only preflight diagnostics (R04/R08).

Reuses :mod:`hqbuddy.soc.preflight` checks so build/merge/sim report identical
missing-tool fix hints.  Doctor is optional; normal commands always run the
same checks automatically.
"""

from __future__ import annotations

from typing import Optional

from .. import config as config_mod
from . import preflight
from . import project as project_mod
from . import runner as runner_mod
from . import targets as targets_mod
from .errors import SocError

VALID_PURPOSES = ("new", "fpga", "mcu", "merge", "smoke", "firmware", "all")
PURPOSE_FOR_CAP = {
    "new": "new",
    "fpga": "fpga",
    "mcu": "mcu",
    "merge": "merge",
    "sim_smoke": "smoke",
    "sim_firmware": "firmware",
    "build_all": "all",
}


def _resolve(
    project_path: Optional[str], target_id: Optional[str], *, explicit_project: bool = False
) -> tuple[Optional[project_mod.Project], Optional[targets_mod.TargetSpec]]:
    project = None
    if explicit_project or project_path:
        project = project_mod.find_project(explicit=project_path)
    else:
        # Auto-discover when cwd is inside a project, but doctor without a
        # project remains fully usable in an empty directory.
        try:
            project = project_mod.find_project(required=False)
        except SocError:
            project = None
    spec = project.spec if project else (targets_mod.get_target(target_id) if target_id else None)
    if project and target_id and project.target_id != targets_mod.get_target(target_id).id:
        raise SocError(
            "TARGET_MISMATCH",
            f"--target {target_id} conflicts with project target={project.target_id}",
            stage="doctor",
            next="Remove the conflicting --target or use the correct project",
        )
    return project, spec


def run_soc_doctor(
    *,
    target_id: Optional[str] = None,
    purpose: Optional[str] = None,
    project_path: Optional[str] = None,
    explicit_project: bool = False,
    cfg: Optional[dict] = None,
    root: Optional[str] = None,
    runner=None,
    verify_compile: bool = False,
) -> dict:
    cfg = cfg if cfg is not None else config_mod.load_config()
    runner = runner or runner_mod.get_runner()
    if purpose is not None and purpose not in VALID_PURPOSES:
        raise SocError(
            "BAD_ARGUMENT",
            f"Unknown --for '{purpose}'; available: {'|'.join(VALID_PURPOSES)}",
            stage="doctor",
            next="hqbuddy -soc doctor --help",
        )
    project, spec = _resolve(project_path, target_id, explicit_project=explicit_project)
    checks: list[dict] = []
    capability_rows: list[dict] = []
    not_checked = False
    if purpose is not None:
        if spec is not None:
            checks = preflight.collect_checks(
                project,
                purpose,
                cfg=cfg,
                root=root,
                runner=runner,
                verify_compile=verify_compile,
                target_id=spec.id,
            )
        elif project is None:
            # No target/project: environment-only union of available targets,
            # skipping target-capability gates.
            seen = set()
            for tid in targets_mod.TARGET_ORDER:
                for c in preflight.collect_checks(
                    None,
                    purpose,
                    cfg=cfg,
                    root=root,
                    runner=runner,
                    verify_compile=verify_compile,
                    target_id=tid,
                ):
                    if c.get("id", "").startswith("capability_"):
                        continue
                    key = (c.get("id"), c.get("name"))
                    if key in seen:
                        continue
                    seen.add(key)
                    checks.append(c)
        if project is None:
            not_checked = True
            checks.append(
                {
                    "id": "project",
                    "name": "Project items",
                    "required": False,
                    "ok": True,
                    "status": "not-checked",
                    "source": "",
                    "path": "",
                    "version": "",
                    "reason": "No project specified; project items (project Makefile/CMSIS/wrapper, etc.) not checked",
                    "fix": "",
                    "recheck": "--project <DIR>",
                    "code": "",
                }
            )
            not_checked = True
    else:
        # Default: list capabilities with local readiness for the selected target(s)
        specs = [spec] if spec else [targets_mod.TARGETS[t] for t in targets_mod.TARGET_ORDER]
        cache: dict = {}
        seen = set()
        for s in specs:
            for stage in ("new", "fpga", "mcu", "build_all", "merge", "sim_smoke", "sim_firmware"):
                cap = s.capability(stage)
                row = {
                    "target": s.id,
                    "stage": stage,
                    "capability": cap,
                    "ready": cap in ("supported", "experimental")
                    if cap != "unsupported"
                    else False,
                    "missing": [],
                }
                if cap == "unsupported":
                    row["ready"] = False
                    row["note"] = "Not enabled/unsupported"
                else:
                    p = PURPOSE_FOR_CAP.get(stage)
                    key = (s.id, p)
                    if key not in cache:
                        cache[key] = (
                            preflight.collect_checks(
                                project,
                                p,
                                cfg=cfg,
                                root=root,
                                runner=runner,
                                verify_compile=verify_compile,
                                target_id=s.id,
                            )
                            if project is None or p
                            else []
                        )
                    for c in cache[key]:
                        cid = c.get("id")
                        if cid and cid not in seen and not cid.startswith("capability_"):
                            seen.add(cid)
                            checks.append(c)
                    missing = [
                        c
                        for c in cache[key]
                        if c.get("required")
                        and not c.get("ok")
                        and not c.get("id", "").startswith("capability_")
                    ]
                    row["ready"] = len(missing) == 0 and cap != "unsupported"
                    row["missing"] = [c.get("id") for c in missing]
                capability_rows.append(row)
        if project is None:
            not_checked = True
            checks.append(
                {
                    "id": "project",
                    "name": "Project items",
                    "required": False,
                    "ok": True,
                    "status": "not-checked",
                    "source": "",
                    "path": "",
                    "version": "",
                    "reason": "No project specified; project items (project Makefile/CMSIS/wrapper, etc.) not checked",
                    "fix": "",
                    "recheck": "--project <DIR>",
                    "code": "",
                }
            )
    # Deduplicate checks by id+name
    dedup = []
    seen = set()
    for c in checks:
        key = (c.get("id"), c.get("name"))
        if key in seen:
            continue
        seen.add(key)
        dedup.append(c)
    checks = dedup
    required_failures = [c for c in checks if c.get("required") and not c.get("ok")]
    invalid_explicit = [
        c for c in checks if c.get("source") == "explicit" and c.get("status") == "invalid"
    ]
    ok = True
    exit_code = 0
    code = "OK"
    message = (
        "Environment check passed" if purpose else "Capability and environment check completed"
    )
    stage_out = "doctor"
    next_cmd = None
    if purpose is not None and required_failures:
        ok = False
        exit_code = 3
        first = required_failures[0]
        code = first.get("code") or "TOOL_MISSING"
        message = first.get("reason") or f"{first.get('name')} unavailable"
        if len(required_failures) > 1:
            message += f" ({len(required_failures) - 1} additional required checks failed)"
        next_cmd = first.get("fix") or None
        stage_out = first.get("id") or "doctor"
    elif invalid_explicit:
        ok = False
        exit_code = 3
        first = invalid_explicit[0]
        code = first.get("code") or "TOOL_CONFIG_INVALID"
        message = first.get("reason") or first.get("message") or "Explicit config path is invalid"
        next_cmd = first.get("fix") or None
        stage_out = first.get("id") or "doctor"
    return {
        "ok": ok,
        "exit_code": exit_code,
        "code": code,
        "stage": stage_out,
        "message": message,
        "next": next_cmd,
        "target": spec.id if spec else (target_id or None),
        "project": project.root if project else None,
        "project_checked": not not_checked and project is not None,
        "project_legacy": bool(project.legacy) if project else False,
        "purpose": purpose,
        "capabilities": capability_rows,
        "checks": checks,
        "tools": checks,
        "warnings": [c.get("reason") for c in checks if not c.get("ok") and not c.get("required")],
        "artifacts": [],
    }
