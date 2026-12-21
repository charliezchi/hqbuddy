# -*- coding: utf-8 -*-
"""ARM FPGA+MCU image merge via cable.exe (design R04/R07).

* automatic merge consumes only verified project artifacts (fresh fpga/mcu
  stage records whose files still match recorded digests);
* manual inputs must be supplied as an explicit pair with a clear target and
  are marked ``external`` with a provenance warning;
* cable runs in an isolated directory with copied inputs; a reported output
  outside that directory is rejected and never moved;
* the merged file is atomically published only after verification; failures
  keep the previous successful output untouched and leave the state clearly
  marked as failed;
* no download is ever performed.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from typing import Optional

from .. import config as config_mod
from . import artifacts, preflight
from . import project as project_mod
from . import runner as runner_mod
from . import targets as targets_mod
from . import tools as tools_mod
from .errors import SocError

REMAP_RE = re.compile(r"^[0-7]{3}$")


def _validate_remap(remap: str) -> str:
    r = str(remap if remap is not None else "000")
    if not REMAP_RE.match(r):
        raise SocError(
            "BAD_REMAP",
            f"invalid remap '{remap}': expected 3 octal/binary digits, e.g. 000",
            stage="merge",
            next="use -remap 000 (default) or a 3-digit value supported by the tool",
        )
    return r


def _tool_info(cable_check: dict) -> dict:
    exe = cable_check.get("exe", "")
    stat = {}
    if exe and os.path.isfile(exe):
        try:
            st = os.stat(exe)
            stat = {"size": st.st_size, "mtime_ns": st.st_mtime_ns}
        except OSError:
            pass
    return {
        "cable": {
            "exe": exe.replace("\\", "/"),
            "path": exe.replace("\\", "/"),
            "version": cable_check.get("version", ""),
            "hqfpga_root": cable_check.get("hqfpga_root", ""),
            **stat,
        }
    }


def merge_input_digest(
    project: project_mod.Project,
    *,
    fpga_digest: str,
    mcu_digest: str,
    fpga_sha: str,
    fw_sha: str,
    remap: str,
    tool_info: dict,
) -> str:
    blob = {
        "target": project.target_id,
        "fpga_input_digest": fpga_digest,
        "fpga_bin_sha256": fpga_sha,
        "mcu_input_digest": mcu_digest,
        "fw_sha256": fw_sha,
        "remap": remap,
        "tool": tool_info,
    }
    return hashlib.sha256(json.dumps(blob, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def evaluate_merge(
    project: project_mod.Project,
    state: dict,
    fpga_digest: Optional[str],
    mcu_digest: Optional[str],
    cable_tool: Optional[dict] = None,
    fpga_status: Optional[str] = None,
    mcu_status: Optional[str] = None,
) -> dict:
    bucket = (state.get("stages") or {}).get("merge") or {}
    latest = bucket.get("latest")
    last_success = bucket.get("last_success")
    last_failure = bucket.get("last_failure")
    out = {
        "stage": "merge",
        "status": "unknown",
        "fresh": False,
        "reason": "",
        "latest_ok": bool(latest and latest.get("status") == "ok"),
        "last_success": last_success,
        "last_failure": last_failure,
        "latest": latest,
    }
    if not latest and not last_success:
        out["reason"] = "not merged yet"
        return out
    if latest and latest.get("status") != "ok":
        out["status"] = "failed"
        out["reason"] = latest.get("message") or "latest merge failed"
        return out
    rec = last_success or latest
    if rec.get("external"):
        out["status"] = "external"
        out["reason"] = (
            "manual external merge has unverified provenance and is excluded from automatic chain validation"
        )
        return out
    if not fpga_digest or not mcu_digest:
        out["status"] = "stale"
        out["reason"] = "prerequisite stage input unavailable; automatic merge result is stale"
        return out
    if fpga_status is not None and fpga_status != "ok":
        out["status"] = "stale"
        out["reason"] = f"FPGA stage status is {fpga_status}; merge artifact is stale"
        return out
    if mcu_status is not None and mcu_status != "ok":
        out["status"] = "stale"
        out["reason"] = f"MCU stage status is {mcu_status}; merge artifact is stale"
        return out
    if rec.get("fpga_input_digest") != fpga_digest:
        out["status"] = "stale"
        out["reason"] = "FPGA inputs (RTL/IP/constraints/tools) changed; rebuild and merge again"
        return out
    if rec.get("mcu_input_digest") != mcu_digest:
        out["status"] = "stale"
        out["reason"] = (
            "MCU inputs (sources/headers/linker script/tools) changed; rebuild and merge again"
        )
        return out
    if cable_tool is not None:
        rec_cable = (rec.get("tool") or {}).get("cable") or {}
        if (
            rec_cable.get("version") != cable_tool.get("version")
            or rec_cable.get("exe") != cable_tool.get("exe")
            or rec_cable.get("mtime_ns") != cable_tool.get("mtime_ns")
            or rec_cable.get("size") != cable_tool.get("size")
        ):
            out["status"] = "stale"
            out["reason"] = "merge tool cable.exe version/path changed; merge again"
            return out
    for art in rec.get("artifacts", []):
        rel = art.get("path")
        if not rel:
            continue
        p = rel if os.path.isabs(rel) else os.path.join(project.root, rel.replace("/", os.sep))
        if not os.path.isfile(p):
            out["status"] = "stale"
            out["reason"] = f"merge artifact missing: {rel}"
            return out
        try:
            if artifacts.sha256_file(p) != art.get("sha256"):
                out["status"] = "stale"
                out["reason"] = f"merge artifact content changed: {rel}"
                return out
        except OSError:
            out["status"] = "stale"
            out["reason"] = f"merge artifact unreadable: {rel}"
            return out
    out["status"] = "ok"
    out["fresh"] = True
    return out


def perform_merge(
    project: Optional[project_mod.Project],
    *,
    fpga_file: Optional[str] = None,
    fw_file: Optional[str] = None,
    output: Optional[str] = None,
    remap: str = "000",
    target_id: Optional[str] = None,
    cfg: Optional[dict] = None,
    root: Optional[str] = None,
    runner=None,
    locked: bool = False,
    auto: Optional[bool] = None,
    checks_override: Optional[list] = None,
    auto_artifacts: Optional[dict] = None,
) -> dict:
    cfg = cfg if cfg is not None else config_mod.load_config()
    runner = runner or runner_mod.get_runner()
    remap = _validate_remap(remap)
    explicit = bool(fpga_file or fw_file)
    if auto is None:
        auto = not explicit
    if explicit and auto:
        auto = False
    if explicit:
        if not (fpga_file and fw_file):
            raise SocError(
                "BAD_ARGUMENT",
                "manual merge requires --fpga and --fw together",
                stage="merge",
                next="pass both --fpga <file> and --fw <file>",
            )
        for p, label in ((fpga_file, "FPGA"), (fw_file, "firmware")):
            if not os.path.isfile(p):
                raise SocError("BAD_ARGUMENT", f"{label} file does not exist: {p}", stage="merge")
        if target_id:
            spec_target = target_id
        elif project:
            spec_target = project.target_id
        else:
            raise SocError(
                "BAD_ARGUMENT",
                "manual merge requires an explicit target: run inside a project or pass --target",
                stage="merge",
                next="use --target sa5z30|sa5z50 or --project <DIR>",
            )
        spec = targets_mod.get_target(spec_target)
        if project and spec.id != project.target_id:
            raise SocError(
                "TARGET_MISMATCH",
                f"--target {spec.id} conflicts with project target={project.target_id}",
                stage="merge",
            )
    else:
        if not project:
            raise SocError(
                "PROJECT_NOT_FOUND",
                "automatic merge requires a SoC project; for standalone merge pass --fpga, --fw and --target explicitly",
                stage="merge",
            )
        spec = project.spec
    if spec.capability("merge") != "supported":
        raise SocError(
            "UNSUPPORTED",
            f"target {spec.id} does not support ARM cable merge (no borrowing merge/model parameters from other families)",
            stage="merge",
            next="30K/50K use automatic merge; 80K/Tiny_SoC follow their own documented workflows",
        )
    if project is not None:
        if checks_override is not None:
            checks = checks_override
        else:
            checks = preflight.require_checks(
                project, "merge", command="merge", cfg=cfg, root=root, runner=runner
            )
        cable_check = next((c for c in checks if c.get("id") == "hqfpga_merge"), None)
        checks_ctx = checks
    else:
        cable_check, _info = preflight._hqfpga_check("merge", cfg=cfg)
        checks_ctx = [cable_check]
        if not cable_check.get("ok"):
            raise SocError(
                cable_check.get("code") or "TOOL_MISSING",
                cable_check.get("reason") or "no usable cable.exe found",
                stage="merge",
                next=cable_check.get("fix", ""),
                target=spec.id,
                tools=checks_ctx,
            )
    if not cable_check or not cable_check.get("ok"):
        raise SocError(
            "TOOL_MISSING",
            "no usable cable.exe found",
            stage="merge",
            target=spec.id,
            tools=checks_ctx,
        )
    tool_info = _tool_info(cable_check)
    cable_exe = cable_check.get("exe")

    state = artifacts.load_state(project) if project else None
    fpga_digest = mcu_digest = None
    fpga_sha = fw_sha = None
    warnings: list[str] = []
    from . import build as build_mod

    if not explicit:
        # Automatic path must consume verified fresh artifacts only.
        fpga_file = project.fpga_bin_path()
        fw_file = project.mcu_bin_path()
        if auto_artifacts:
            fpga_art = auto_artifacts.get("fpga") or {}
            mcu_art = auto_artifacts.get("mcu") or {}
            fpga_rec = fpga_art.get("record") or {}
            mcu_rec = mcu_art.get("record") or {}
            if fpga_rec.get("status") != "ok" or mcu_rec.get("status") != "ok":
                raise SocError(
                    "ARTIFACT_STALE",
                    "prerequisite stage did not succeed; refusing automatic merge",
                    stage="merge",
                    target=spec.id,
                )
            fpga_digest = fpga_art.get("digest") or fpga_rec.get("input_digest") or ""
            mcu_digest = mcu_art.get("digest") or mcu_rec.get("input_digest") or ""
            for path in (fpga_file, fw_file):
                if not path or not os.path.isfile(path):
                    raise SocError(
                        "ARTIFACT_STALE",
                        f"stage artifact does not exist: {path}",
                        stage="merge",
                        target=spec.id,
                    )
            rec_fpga_arts = {
                a.get("sha256") for a in fpga_rec.get("artifacts", []) if a.get("sha256")
            }
            rec_mcu_arts = {
                a.get("sha256") for a in mcu_rec.get("artifacts", []) if a.get("sha256")
            }
            if artifacts.sha256_file(fpga_file) not in rec_fpga_arts:
                raise SocError(
                    "ARTIFACT_STALE",
                    "FPGA bitstream does not match the stage record digest; refusing automatic merge",
                    stage="merge",
                    target=spec.id,
                )
            if artifacts.sha256_file(fw_file) not in rec_mcu_arts:
                raise SocError(
                    "ARTIFACT_STALE",
                    "MCU firmware does not match the stage record digest; refusing automatic merge",
                    stage="merge",
                    target=spec.id,
                )
        else:
            st_fpga = build_mod.collect_stage_status(project, cfg=cfg, root=root, runner=runner)
            fpga_eval = st_fpga.get("fpga") or {}
            mcu_eval = st_fpga.get("mcu") or {}
            if fpga_eval.get("status") != "ok":
                raise SocError(
                    "ARTIFACT_STALE",
                    f"FPGA artifact failed freshness validation; refusing automatic merge: {fpga_eval.get('reason') or fpga_eval.get('status')}",
                    stage="merge",
                    next="first run hqbuddy -soc build all --project <DIR>",
                    target=spec.id,
                )
            if mcu_eval.get("status") != "ok":
                raise SocError(
                    "ARTIFACT_STALE",
                    f"MCU artifact failed freshness validation; refusing automatic merge: {mcu_eval.get('reason') or mcu_eval.get('status')}",
                    stage="merge",
                    next="first run hqbuddy -soc build all --project <DIR>",
                    target=spec.id,
                )
            if not fpga_file or not os.path.isfile(fpga_file):
                raise SocError(
                    "ARTIFACT_STALE",
                    f"FPGA bitstream does not exist: {fpga_file}",
                    stage="merge",
                    target=spec.id,
                )
            if not os.path.isfile(fw_file):
                raise SocError(
                    "ARTIFACT_STALE",
                    f"MCU firmware does not exist: {fw_file}",
                    stage="merge",
                    target=spec.id,
                )
            fpga_digest = (fpga_eval.get("latest") or {}).get("input_digest") or ""
            mcu_digest = (mcu_eval.get("latest") or {}).get("input_digest") or ""
        if not fpga_digest or not mcu_digest:
            raise SocError(
                "ARTIFACT_STALE",
                "stage record lacks input digest; cannot prove artifact freshness",
                stage="merge",
                target=spec.id,
            )
    else:
        warnings.append(
            "manual merge: external inputs cannot be proven to come from the current project build; not marked verified"
        )
        if project:
            try:
                fpga_digest = build_mod.current_tool_digest_only(
                    project, "fpga", cfg=cfg, root=root, runner=runner
                )
                mcu_digest = build_mod.current_tool_digest_only(
                    project, "mcu", cfg=cfg, root=root, runner=runner
                )
            except Exception:
                fpga_digest = "external"
                mcu_digest = "external"
        else:
            fpga_digest = "external"
            mcu_digest = "external"

    fpga_abs = os.path.abspath(fpga_file)
    fw_abs = os.path.abspath(fw_file)
    if os.path.getsize(fpga_abs) == 0:
        raise SocError(
            "ARTIFACT_INVALID", f"FPGA input is an empty file: {fpga_abs}", stage="merge"
        )
    if os.path.getsize(fw_abs) == 0:
        raise SocError("ARTIFACT_INVALID", f"MCU input is an empty file: {fw_abs}", stage="merge")
    fpga_sha = artifacts.sha256_file(fpga_abs)
    fw_sha = artifacts.sha256_file(fw_abs)

    if output:
        out_path = os.path.abspath(output)
    elif project and project.hqprj:
        out_path = project.merged_bin_path()
    else:
        out_path = os.path.splitext(fpga_abs)[0] + "_merged.bin"

    run_id = artifacts.new_run_id()
    if project and project.hqprj:
        log_path = artifacts.stage_log_path(project, "merge", run_id)
    else:
        log_path = os.path.join(
            tempfile.gettempdir(), "hqbuddy", "merge_logs", f"merge_{run_id}.log"
        )
    os.makedirs(os.path.dirname(log_path), exist_ok=True)

    def _record(
        status: str,
        exit_code: int,
        code: str,
        message: str,
        artifacts_list: list,
        started: str,
        finished: str,
        warnings_list: list,
        extra: Optional[dict] = None,
    ) -> dict:
        rec = {
            "status": status,
            "ok": status == "ok",
            "stage": "merge",
            "exit_code": exit_code,
            "code": code,
            "message": message,
            "target": spec.id,
            "preset": project.preset if project else "",
            "input_digest": merge_input_digest(
                project,
                fpga_digest=fpga_digest,
                mcu_digest=mcu_digest,
                fpga_sha=fpga_sha,
                fw_sha=fw_sha,
                remap=remap,
                tool_info=tool_info,
            )
            if project
            else "",
            "fpga_input_digest": fpga_digest,
            "mcu_input_digest": mcu_digest,
            "fpga_bin_sha256": fpga_sha,
            "fw_sha256": fw_sha,
            "remap": remap,
            "external": bool(explicit),
            "verified": not explicit,
            "command": (extra or {}).get("command", []),
            "tool": tool_info,
            "started_at": started,
            "finished_at": finished,
            "log": (
                os.path.relpath(log_path, project.root).replace("\\", "/")
                if project
                and project.root
                and os.path.commonpath(
                    [
                        os.path.normcase(os.path.abspath(log_path)),
                        os.path.normcase(os.path.abspath(project.root)),
                    ]
                )
                == os.path.normcase(os.path.abspath(project.root))
                else log_path
            ),
            "artifacts": artifacts_list,
            "warnings": warnings_list,
        }
        if extra:
            for k, v in extra.items():
                if k != "command":
                    rec[k] = v
        return rec

    started = artifacts.utc_now()

    def _fail(exc: SocError, cmd: list = None) -> SocError:
        try:
            with open(log_path, "a", encoding="utf-8") as lf:
                lf.write(f"\n[merge] FAIL code={exc.code} message={exc.message}\n")
                lf.write(f"[merge] inputs: fpga_sha256={fpga_sha} fw_sha256={fw_sha}\n")
        except OSError:
            pass
        if project:
            rec = _record(
                "failed",
                exc.exit_code,
                exc.code,
                exc.message,
                [],
                started,
                artifacts.utc_now(),
                warnings,
                {"command": cmd or []},
            )
            artifacts.record_failure(project, "merge", rec)
            exc.log = log_path
            exc.warnings = list(warnings) + list(exc.warnings)
        return exc

    work_dir = tempfile.mkdtemp(prefix="hqbuddy_merge_")
    try:
        local_fpga = os.path.join(work_dir, "fpga.bin")
        local_fw = os.path.join(work_dir, "mcu.bin")
        shutil.copyfile(fpga_abs, local_fpga)
        shutil.copyfile(fw_abs, local_fw)
        cmd = [
            cable_exe,
            "--merge",
            os.path.abspath(local_fpga),
            "--cm3file",
            os.path.abspath(local_fw),
            "--remap",
            remap,
        ]
        r = runner.run(
            cmd,
            cwd=work_dir,
            env=tools_mod.make_local_env(
                [os.path.dirname(cable_exe)], avoid_roots=[project.root] if project else []
            ),
            timeout=120,
            log_path=log_path,
        )
        if r.timed_out:
            raise SocError(
                "TIMEOUT",
                "cable.exe merge timed out (120s); process tree terminated",
                stage="merge",
                next="check whether cable.exe is stuck and retry",
            )
        if r.returncode != 0:
            tail = " | ".join((r.output or "").strip().splitlines()[-3:])
            raise SocError(
                "MERGE_FAILED",
                f"cable.exe merge failed (exit {r.returncode}): {tail}",
                stage="merge",
                next="check that inputs are valid FPGA/MCU images for the same family",
            )
        m = re.search(r"output\s+bin\s+file\s*:\s*(.+)", r.output or "", re.I)
        if not m:
            raise SocError(
                "MERGE_FAILED",
                "cable.exe did not report output bin file; refusing to infer output",
                stage="merge",
                next="check cable.exe version and log",
            )
        reported = m.group(1).strip().strip('"').strip("'")
        reported_abs = os.path.abspath(
            reported if os.path.isabs(reported) else os.path.join(work_dir, reported)
        )
        work_real = os.path.realpath(work_dir)
        rep_real = os.path.realpath(reported_abs) if os.path.exists(reported_abs) else reported_abs
        try:
            inside = os.path.commonpath([work_real, rep_real]) == work_real
        except ValueError:
            inside = False
        if not inside:
            raise SocError(
                "MERGE_FAILED",
                f"cable.exe reported output path outside the isolated directory; refusing to move: {reported}",
                stage="merge",
                next="check cable.exe version/working directory; external files were left untouched",
            )
        if not os.path.isfile(reported_abs):
            raise SocError(
                "MERGE_FAILED",
                f"cable.exe reported output does not exist: {reported}",
                stage="merge",
            )
        merged_size = os.path.getsize(reported_abs)
        if merged_size == 0:
            raise SocError(
                "MERGE_FAILED", "merge output is an empty file; refusing to publish", stage="merge"
            )
        merged_sha = artifacts.sha256_file(reported_abs)
        artifacts.atomic_copy_file(reported_abs, out_path)
        final_sha = artifacts.sha256_file(out_path)
        if final_sha != merged_sha:
            raise SocError("MERGE_FAILED", "published output digest mismatch", stage="merge")
        with open(log_path, "a", encoding="utf-8") as lf:
            lf.write(
                f"\n[merge] fpga_sha256={fpga_sha}\n"
                f"[merge] fw_sha256={fw_sha}\n"
                f"[merge] output={out_path.replace(chr(92), '/')}\n"
                f"[merge] output_sha256={final_sha}\n"
                f"[merge] size={merged_size}\n"
                f"[merge] remap={remap}\n"
                f"[merge] target={spec.id}\n"
            )
        art_info = artifacts.file_info(out_path, project.root if project else None)
        artifacts_list = [art_info]
        finished = artifacts.utc_now()
        rec = _record(
            "ok",
            0,
            "OK",
            f"merge succeeded ({spec.id}, {merged_size} B)",
            artifacts_list,
            started,
            finished,
            warnings,
            {"command": cmd},
        )
        if project:
            artifacts.record_success(project, "merge", rec)
        return {
            "ok": True,
            "exit_code": 0,
            "code": "OK",
            "target": spec.id,
            "output": out_path,
            "size": merged_size,
            "sha256": final_sha,
            "fpga_sha256": fpga_sha,
            "fw_sha256": fw_sha,
            "remap": remap,
            "external": bool(explicit),
            "verified": not explicit,
            "warnings": warnings,
            "log": log_path,
            "command": cmd,
            "record": rec,
        }
    except SocError as exc:
        raise _fail(exc, locals().get("cmd"))
    except Exception as exc:
        raise _fail(SocError("MERGE_FAILED", f"merge error: {exc}", stage="merge"))
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
