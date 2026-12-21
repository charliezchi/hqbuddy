# -*- coding: utf-8 -*-
"""Project state, input digests, freshness tracking, locking and atomic IO.

R07: every stage records input dependency digests (sources, headers, linker
script, constraints, IP, options, tool versions), command, exit code, times,
log path and output digests.  Freshness is proven by comparing recorded input
digests with the current inputs; it is never inferred from mtimes or from an
exit code alone.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
import uuid
from datetime import datetime, timezone
from typing import Optional

from .errors import SocError
from .project import Project

STATE_SCHEMA = 1
FPGA_OUTPUT_DIRS = {
    "hq_run",
    "hq_tcl",
    "hq_opt",
    "hqins_run",
    "hqins_impl",
    "analysis",
    "ooc_synth",
    "sim",
    ".hqbuddy",
    ".ipcr",
    "__pycache__",
}
MCU_OUTPUT_DIRS = {
    "build",
    "Objects",
    "Listings",
    "MDK",
    ".hqbuddy",
    "__pycache__",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def file_info(path: str, project_root: Optional[str] = None) -> dict:
    info = {
        "path": os.path.relpath(path, project_root).replace("\\", "/")
        if project_root and _inside(path, project_root)
        else os.path.abspath(path).replace("\\", "/"),
        "size": os.path.getsize(path),
        "sha256": sha256_file(path),
    }
    return info


def _inside(path: str, root: str) -> bool:
    try:
        p = os.path.normcase(os.path.abspath(path))
        r = os.path.normcase(os.path.abspath(root))
        return os.path.commonpath([p, r]) == r
    except ValueError:
        return False


def tree_digest(
    root: str, *, exclude_dirs: set[str], extra_exclude_names: Optional[set[str]] = None
) -> tuple[str, dict]:
    """Hash a project subtree deterministically (relative path + content)."""
    extra = extra_exclude_names or set()
    entries: list[dict] = []
    h = hashlib.sha256()
    if not os.path.isdir(root):
        return "", {"files": 0, "entries": []}
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root)
        if rel_dir == ".":
            rel_dir = ""
        # prune output/runtime dirs anywhere (they are never source inputs)
        dirnames[:] = sorted(
            d for d in dirnames if d not in exclude_dirs and d not in ("__pycache__",)
        )
        for fn in sorted(filenames):
            if fn in extra or fn.startswith(".") and fn.endswith(".tmp"):
                continue
            # Merge outputs are published next to the .hqprj and are outputs,
            # never source inputs (R07).
            if fn.lower().endswith("_merged.bin"):
                continue
            full = os.path.join(dirpath, fn)
            rel = (os.path.join(rel_dir, fn) if rel_dir else fn).replace("\\", "/")
            if os.path.islink(full):
                continue
            try:
                with open(full, "rb") as fh:
                    data = fh.read()
            except OSError:
                continue
            digest = hashlib.sha256(data).hexdigest()
            entries.append({"path": rel, "size": len(data), "sha256": digest})
            h.update(rel.encode("utf-8", "replace"))
            h.update(b"\0")
            h.update(digest.encode("ascii"))
            h.update(b"\n")
    return h.hexdigest(), {"files": len(entries), "entries": entries}


def current_stage_inputs(project: Project, stage: str, tool_info: Optional[dict] = None) -> dict:
    """Compute the current transitive input digest for ``fpga`` / ``mcu``."""
    tool_info = tool_info or {}
    if stage == "mcu":
        root = project.mcu_dir or os.path.join(project.root, "MCU_Prj")
        digest, tree = tree_digest(root, exclude_dirs=MCU_OUTPUT_DIRS)
        details = {
            "kind": "mcu-tree",
            "root": os.path.relpath(root, project.root).replace("\\", "/"),
            "files": tree["files"],
            "tool": tool_info,
            "target": project.target_id,
            "preset": project.preset,
        }
        h = hashlib.sha256()
        h.update(digest.encode())
        h.update(
            json.dumps(
                {"tool": tool_info, "target": project.target_id, "preset": project.preset},
                sort_keys=True,
                ensure_ascii=False,
            ).encode()
        )
        return {"digest": h.hexdigest(), "details": details}
    if stage == "fpga":
        fpga_dir = project.fpga_dir or os.path.join(project.root, "FPGA_Prj")
        # Hash the source tree but exclude generated/run directories.
        digest, tree = tree_digest(
            fpga_dir, exclude_dirs=FPGA_OUTPUT_DIRS, extra_exclude_names={"hqfpga.log"}
        )
        details = {
            "kind": "fpga-tree",
            "root": os.path.relpath(fpga_dir, project.root).replace("\\", "/"),
            "files": tree["files"],
            "tool": tool_info,
            "target": project.target_id,
            "preset": project.preset,
        }
        h = hashlib.sha256()
        h.update(digest.encode())
        h.update(
            json.dumps(
                {"tool": tool_info, "target": project.target_id, "preset": project.preset},
                sort_keys=True,
                ensure_ascii=False,
            ).encode()
        )
        return {"digest": h.hexdigest(), "details": details}
    if stage == "tinysoc_fpga":
        # Firmware lanes embedded into the IP affect the generated netlist.
        fpga_dir = project.fpga_dir or os.path.join(project.root, "FPGA_Prj")
        digest, tree = tree_digest(
            fpga_dir, exclude_dirs=FPGA_OUTPUT_DIRS, extra_exclude_names={"hqfpga.log"}
        )
        mcu_root = project.mcu_dir or os.path.join(project.root, "MCU_Prj")
        mdigest, mtree = tree_digest(mcu_root, exclude_dirs=MCU_OUTPUT_DIRS)
        h = hashlib.sha256()
        h.update(digest.encode())
        h.update(mdigest.encode())
        h.update(
            json.dumps(
                {"tool": tool_info, "target": project.target_id, "preset": project.preset},
                sort_keys=True,
                ensure_ascii=False,
            ).encode()
        )
        return {
            "digest": h.hexdigest(),
            "details": {
                "kind": "tinysoc-fpga",
                "fpga_files": tree["files"],
                "mcu_files": mtree["files"],
                "tool": tool_info,
                "target": project.target_id,
                "preset": project.preset,
            },
        }
    return {"digest": "", "details": {}}


class ProjectLock:
    """Per-project exclusive lock with stale-owner recovery."""

    def __init__(self, project: Project, timeout: float = 60.0):
        self.lock_dir = os.path.join(project.state_dir, ".lock")
        self.timeout = timeout

    @staticmethod
    def _pid_alive(pid: int) -> bool:
        if not pid or pid <= 0:
            return False
        if os.name == "nt":
            try:
                import ctypes
                from ctypes import wintypes

                k32 = ctypes.windll.kernel32
                handle = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
                if not handle:
                    return False
                try:
                    code = wintypes.DWORD()
                    if not k32.GetExitCodeProcess(handle, ctypes.byref(code)):
                        return False
                    return code.value == 259  # STILL_ACTIVE
                finally:
                    k32.CloseHandle(handle)
            except Exception:
                return False
        try:
            os.kill(pid, 0)
            return True
        except Exception:
            return False

    def _stale(self) -> bool:
        owner = os.path.join(self.lock_dir, "owner.json")
        try:
            with open(owner, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            pid = int(data.get("pid", 0))
            started = float(data.get("time", 0))
        except Exception:
            try:
                age = time.time() - os.path.getmtime(self.lock_dir)
            except OSError:
                return True
            return age > 6 * 3600
        if not self._pid_alive(pid):
            return True
        if started and time.time() - started > 12 * 3600:
            return True
        return False

    def acquire(self):
        os.makedirs(os.path.dirname(self.lock_dir), exist_ok=True)
        deadline = time.time() + self.timeout
        while True:
            try:
                os.mkdir(self.lock_dir)
                with open(os.path.join(self.lock_dir, "owner.json"), "w", encoding="utf-8") as fh:
                    json.dump({"pid": os.getpid(), "time": time.time()}, fh)
                return self
            except FileExistsError:
                if self._stale():
                    shutil.rmtree(self.lock_dir, ignore_errors=True)
                    continue
                if time.time() >= deadline:
                    raise SocError(
                        "TIMEOUT",
                        f"Timed out waiting for project write lock ({self.timeout:.0f}s): another build/merge task is using this project",
                        stage="lock",
                        next="Wait for the process using this project to finish and retry; verify no stale process remains",
                    )
                time.sleep(0.2)
            except OSError as exc:
                raise SocError(
                    "INSTALL_FAILED",
                    f"Cannot create project lock: {exc}",
                    stage="lock",
                    next="Check project directory permissions and lock contention",
                )

    def __enter__(self):
        return self.acquire()

    def __exit__(self, exc_type, exc, tb):
        shutil.rmtree(self.lock_dir, ignore_errors=True)
        return False


def state_path(project: Project) -> str:
    return os.path.join(project.state_dir, "state.json")


def load_state(project: Project) -> dict:
    path = state_path(project)
    if not os.path.isfile(path):
        return {"schema": STATE_SCHEMA, "target": project.target_id, "stages": {}}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict) or not isinstance(data.get("stages"), dict):
            return {"schema": STATE_SCHEMA, "target": project.target_id, "stages": {}}
        return data
    except Exception:
        return {"schema": STATE_SCHEMA, "target": project.target_id, "stages": {}}


def save_state(project: Project, state: dict) -> None:
    os.makedirs(project.state_dir, exist_ok=True)
    path = state_path(project)
    fd, tmp = tempfile.mkstemp(prefix=".state_", suffix=".json", dir=project.state_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def stage_bucket(state: dict, stage: str) -> dict:
    stages = state.setdefault("stages", {})
    bucket = stages.setdefault(stage, {})
    bucket.setdefault("latest", None)
    bucket.setdefault("last_success", None)
    bucket.setdefault("last_failure", None)
    return bucket


def record_success(project: Project, stage: str, record: dict) -> dict:
    state = load_state(project)
    bucket = stage_bucket(state, stage)
    bucket["latest"] = record
    bucket["last_success"] = record
    state["target"] = project.target_id
    save_state(project, state)
    return state


def record_failure(project: Project, stage: str, record: dict) -> dict:
    state = load_state(project)
    bucket = stage_bucket(state, stage)
    bucket["latest"] = record
    bucket["last_failure"] = record
    state["target"] = project.target_id
    save_state(project, state)
    return state


def evaluate_stage(
    project: Project, stage: str, state: Optional[dict], current_digest: Optional[str]
) -> dict:
    """Return freshness/status info for one stage record."""
    state = state or load_state(project)
    bucket = (state.get("stages") or {}).get(stage) or {}
    latest = bucket.get("latest")
    last_success = bucket.get("last_success")
    last_failure = bucket.get("last_failure")
    out = {
        "stage": stage,
        "status": "unknown",
        "fresh": False,
        "reason": "",
        "latest_ok": bool(latest and latest.get("status") == "ok"),
        "last_success": last_success,
        "last_failure": last_failure,
        "latest": latest,
        "current_digest": current_digest,
    }
    if not latest and not last_success:
        out["reason"] = "Not built yet"
        return out
    if latest and latest.get("status") != "ok":
        out["status"] = "failed"
        out["reason"] = (
            latest.get("message") or f"Last build failed (exit {latest.get('exit_code')})"
        )
        return out
    rec = last_success or latest
    if last_success is None:
        out["status"] = "failed"
        return out
    if not current_digest:
        out["status"] = "unknown"
        out["reason"] = "Cannot compute current input digest (tools or project state unavailable)"
        return out
    if rec.get("input_digest") != current_digest:
        out["status"] = "stale"
        out["reason"] = "Input files/config/tool versions changed; rebuild required"
        return out
    # Verify recorded artifacts still exist and match digests.
    root = project.root
    for art in rec.get("artifacts", []):
        rel = art.get("path")
        if not rel:
            continue
        p = rel if os.path.isabs(rel) else os.path.join(root, rel.replace("/", os.sep))
        if not os.path.isfile(p):
            out["status"] = "stale"
            out["reason"] = f"Recorded artifact missing: {rel}"
            return out
        try:
            actual = sha256_file(p)
        except OSError:
            out["status"] = "stale"
            out["reason"] = f"Recorded artifact unreadable: {rel}"
            return out
        if art.get("sha256") and actual != art["sha256"]:
            out["status"] = "stale"
            out["reason"] = f"Recorded artifact content changed: {rel}"
            return out
    out["status"] = "ok"
    out["fresh"] = True
    out["reason"] = ""
    return out


def atomic_write_bytes(path: str, data: bytes, *, project_root: Optional[str] = None) -> None:
    """Write via temp file in the destination directory then os.replace."""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".hq_atomic_", dir=parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def atomic_copy_file(src: str, dst: str) -> None:
    parent = os.path.dirname(os.path.abspath(dst))
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".hq_atomic_", dir=parent)
    os.close(fd)
    try:
        shutil.copyfile(src, tmp)
        os.replace(tmp, dst)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def new_run_id() -> str:
    return time.strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:8]


def stage_log_path(project: Project, stage: str, run_id: str) -> str:
    return os.path.join(project.state_dir, "logs", f"{stage}_{run_id}.log")
