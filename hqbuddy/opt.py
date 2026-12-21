"""Unified seed-sweep and looptdo workspace (hq_opt/).

Both search strategies share one project-local workspace:

    hq_opt/
      summary.csv / summary.json      latest completed batch
      best/                           selected & accepted main-flow candidate
      best_insight/ best_insight_x/   isolated Insight / Insight X selections
      .work/runs/<run_id>/
        manifest.json
        logs/
        seed/seed1/...  or  looptdo/t0/...

A project lock serializes run/publish/clean.  Every artifact is accepted only
from the current run/task directory; stale files elsewhere are never used as
fallback.
"""

import contextlib
import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import time
import uuid

from . import launcher
from .downloader import read_bitstream_header
from .hqprj_parser import parse_hqprj
from .native import require, write
from .physical import Index

OPT_DIR = "hq_opt"
SUMMARY_JSON = "summary.json"
SUMMARY_CSV = "summary.csv"
DEFAULT_JOBS = 2
DEFAULT_SEED_COUNT = 3
DEFAULT_LOOPTDO_COUNT = 1
DEFAULT_LOOPTDO_TIMEOUT = 1800
DEFAULT_LOOPTDO_MAX_TIME = 3600
DEFAULT_KEEP_RUNS = 5
FLOWS = ("main", "insight", "insight_x")
STATUSES = ("qualified", "timing_violation", "timing_unknown", "incomplete", "tool_failed")
_FAIL_STATUSES = ("timing_unknown", "incomplete", "tool_failed")
_LOCK_NAME = "opt.lock"
_OWNER_NAME = "owner.json"
_VENDOR_ERROR_RE = re.compile(r"(?m)^\s*(?:ERROR(?:\(|\b)|FATAL\b|Error\s*:)")
_VENDOR_DONE_RE = re.compile(r"(?:Info:\s*Program terminating|HQBUDDY_RETURNED)")
_NOTES_FILE = ".hqbuddy_dl_notes.json"


class OptError(Exception):
    """Structured error for CLI/JSON and tests."""

    def __init__(self, message, code="opt_error", result=None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.result = result


# ---------------------------------------------------------------------------
# small helpers


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _sha_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _load_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _dump_json_bytes(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")


def _atomic_bytes(path, data):
    path = os.fspath(path)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    write(__import__("pathlib").Path(path), data)


def _resolve_project(arg):
    """Resolve a .hqprj path or a directory containing one."""
    if not arg:
        matches = sorted(__import__("glob").glob("*.hqprj"))
        if not matches:
            raise OptError("no .hqprj project in current directory", "invalid_args")
        arg = matches[0]
    if os.path.isdir(arg):
        matches = sorted(__import__("glob").glob(os.path.join(arg, "*.hqprj")))
        if not matches:
            raise OptError(f"no .hqprj project in directory: {arg}", "invalid_args")
        arg = matches[0]
    path = os.path.abspath(arg)
    if not os.path.isfile(path) or not path.lower().endswith(".hqprj"):
        raise OptError(f"project does not exist or is not a .hqprj: {arg}", "invalid_args")
    return path


def _project_meta(project):
    prj = parse_hqprj(project)
    part = ""
    if prj["die"] and prj["fields"].get("SPEEDS") and prj["fields"].get("PACKAGES"):
        part = f"{prj['die']}-{prj['fields'].get('SPEEDS')}{prj['fields'].get('PACKAGES')}{prj['fields'].get('CONDITION', '')}"
    return {
        "project": os.path.abspath(project),
        "project_dir": os.path.dirname(os.path.abspath(project)),
        "proj_name": prj["proj_name"] or os.path.splitext(os.path.basename(project))[0],
        "top": prj["top"],
        "die": prj["die"],
        "family": prj["family"],
        "part": part,
        "fields": {
            k: prj["fields"].get(k, "")
            for k in ("DIE", "SPEEDS", "PACKAGES", "CONDITION", "TOP_MODULE", "PROJ_NAME")
        },
        "tc": prj["tc"],
        "pc": prj["pc"],
        "sources": prj["sources"],
        "missing": prj["missing"],
    }


def _opt_root(project):
    root = os.path.join(os.path.dirname(os.path.abspath(project)), OPT_DIR)
    if os.path.exists(root):
        real = os.path.realpath(root)
        if os.path.normcase(real) != os.path.normcase(os.path.abspath(root)):
            raise OptError("hq_opt does not support links or redirection", "unsafe_path")
    return root


def _runs_root(opt_root):
    return os.path.join(opt_root, ".work", "runs")


def _best_dir(opt_root, flow):
    if flow == "main":
        return os.path.join(opt_root, "best")
    return os.path.join(opt_root, f"best_{flow}")


def _is_within(base, path):
    try:
        base_abs = os.path.abspath(base)
        path_abs = os.path.abspath(path)
        if os.path.normcase(os.path.commonpath([base_abs, path_abs])) != os.path.normcase(base_abs):
            return False
        return True
    except (ValueError, OSError):
        return False


def _rel(path, base):
    return os.path.relpath(path, base).replace("\\", "/")


def _natural_key(text):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", str(text))]


def _load_owner(opt_root):
    return _load_json(os.path.join(opt_root, ".work", _OWNER_NAME), None)


def _ensure_owner(opt_root, project):
    work = os.path.join(opt_root, ".work")
    os.makedirs(work, exist_ok=True)
    owner_path = os.path.join(work, _OWNER_NAME)
    owner = _load_owner(opt_root)
    if owner is not None:
        if os.path.normcase(os.path.abspath(owner.get("project", ""))) != os.path.normcase(
            os.path.abspath(project)
        ):
            raise OptError(
                "hq_opt owner does not match current project; refusing operation",
                "ownership_mismatch",
            )
        return owner
    owner = {"schema": 1, "project": os.path.abspath(project), "created": _now()}
    _atomic_bytes(owner_path, _dump_json_bytes(owner))
    return owner


class _ProjectLock:
    """Exclusive lock for one project's hq_opt workspace (run/publish/clean)."""

    def __init__(self, opt_root, op):
        self.path = os.path.join(opt_root, ".work", _LOCK_NAME)
        self.op = op
        self.acquired = False
        self.payload = None

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        payload = json.dumps(
            {"pid": os.getpid(), "op": self.op, "time": time.time()}, ensure_ascii=False
        ).encode("utf-8")
        for _ in range(10):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(fd, payload)
                finally:
                    os.close(fd)
                self.acquired = True
                self.payload = payload
                return self
            except FileExistsError:
                holder = _load_json(self.path, {}) or {}
                try:
                    from .jtag import _pid_alive

                    alive = bool(holder.get("pid")) and _pid_alive(int(holder["pid"]))
                except Exception:
                    alive = True
                if alive:
                    raise OptError(
                        f"hq_opt lock is held (pid={holder.get('pid')}, op={holder.get('op')})",
                        "busy",
                        {"lock": self.path, "holder": holder},
                    ) from None
                try:
                    os.unlink(self.path)
                except OSError:
                    pass
            except OSError as exc:
                raise OptError(f"cannot create hq_opt lock: {exc}", "lock_error") from None
        raise OptError("cannot recover stale hq_opt lock", "busy")

    def __exit__(self, *exc):
        if self.acquired:
            try:
                with open(self.path, "rb") as f:
                    current = f.read()
                if current == self.payload:
                    os.unlink(self.path)
            except OSError:
                pass
        return False


def _process_alive(proc):
    return proc is not None and proc.poll() is None


def _terminate_tree(proc, grace=3.0):
    """Stop a vendor process and its children (looptdo spawns job children)."""
    if proc is None or proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:
            pass
    try:
        proc.terminate()
    except Exception:
        pass
    try:
        proc.wait(timeout=grace)
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=grace)
        except Exception:
            pass


def _read_tool_log(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _log_has_error(text):
    return bool(_VENDOR_ERROR_RE.search(text or ""))


def _log_has_done(text):
    return bool(_VENDOR_DONE_RE.search(text or ""))


# ---------------------------------------------------------------------------
# TCL helpers


def _split_tcl_words(line):
    words = []
    i, n = 0, len(line)
    while i < n:
        while i < n and line[i].isspace():
            i += 1
        if i >= n:
            break
        ch = line[i]
        if ch == "{":
            depth, start = 1, i + 1
            i += 1
            while i < n and depth:
                if line[i] == "{":
                    depth += 1
                elif line[i] == "}":
                    depth -= 1
                i += 1
            words.append(line[start : i - 1])
        elif ch == '"':
            i += 1
            start = i
            buf = []
            while i < n and line[i] != '"':
                if line[i] == "\\" and i + 1 < n:
                    buf.append(line[i + 1])
                    i += 2
                else:
                    buf.append(line[i])
                    i += 1
            if i < n:
                i += 1
            words.append("".join(buf))
        else:
            start = i
            while i < n and not line[i].isspace():
                i += 1
            words.append(line[start:i])
    return words


def _tcl_vars(lines):
    values = {}
    for line in lines:
        m = re.match(r"^\s*set\s+(\w+)\s+(.+?)\s*$", line)
        if not m:
            continue
        val = m.group(2)
        if len(val) >= 2 and (
            (val[0] == "{" and val[-1] == "}") or (val[0] == '"' and val[-1] == '"')
        ):
            val = val[1:-1]
        values[m.group(1)] = val
    return values


def _expand_vars(text, variables):
    prev = None
    out = text
    while out != prev:
        prev = out
        out = re.sub(
            r"\$\{(\w+)\}|\$(\w+)",
            lambda m: variables.get(m.group(1) or m.group(2), m.group(0)),
            out,
        )
    return out


def _expected_outputs(tcl_text, top, base_dir):
    """Expected final-routed XPN and BIN targets from a flow/seed TCL."""
    lines = tcl_text.splitlines()
    variables = _tcl_vars(lines)
    variables.setdefault("TOP_MODULE", top)
    xpn_targets = []
    bin_targets = []
    for line in lines:
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("xpn.write"):
            words = _split_tcl_words(s)
            if len(words) >= 2:
                xpn_targets.append(_expand_vars(words[1], variables))
        elif s.startswith(("design.bitgen", "impl.bitgen")):
            words = _split_tcl_words(s)
            target = next((w for w in words[1:] if not w.startswith("-")), None)
            if target:
                bin_targets.append(_expand_vars(target, variables))
    final_xpn = None
    for t in xpn_targets:
        if os.path.basename(t).lower() not in ("aft_pack.xpn", "aft_place.xpn"):
            final_xpn = t
    final_bin = bin_targets[-1] if bin_targets else None

    def resolve(target):
        if not target:
            return None
        path = target if os.path.isabs(target) else os.path.join(base_dir, target)
        path = os.path.abspath(path)
        if not _is_within(base_dir, path):
            raise OptError(
                f"generated TCL output path escapes this task directory: {target}", "unsafe_output"
            )
        if os.path.basename(path).lower() in ("aft_pack.xpn", "aft_place.xpn"):
            raise OptError(
                f"final artifact cannot be an intermediate XPN: {target}", "invalid_artifact"
            )
        return path

    return {"xpn": resolve(final_xpn), "bin": resolve(final_bin)}


def _count_seed_options(tcl_text):
    values = []
    for line in tcl_text.splitlines():
        s = line.strip()
        if not s.startswith(("design.place", "impl.place")):
            continue
        for m in re.finditer(r"(?<!\S)-seed\s+(\{[^{}]*\}|\S+)", s):
            values.append(m.group(1).strip("{}"))
    return values


def _validate_seed_tcl(tcl_text, seed):
    values = _count_seed_options(tcl_text)
    if len(values) != 1 or values[0] != str(seed):
        raise OptError(
            f"seed TCL must contain exactly one valid -seed {seed}, got: {values}", "invalid_tcl"
        )
    if re.search(r"(?m)^\s*design\.save\b", tcl_text):
        raise OptError("seed TCL must not contain synthesis or shared UDB writes", "invalid_tcl")


def _brace(path):
    return "{" + os.path.abspath(path).replace("\\", "/") + "}"


# ---------------------------------------------------------------------------
# acceptance / parsing


def _parse_timing(task_dir, top, since=None):
    candidates = []
    if top:
        candidates.append(os.path.join(task_dir, f"{top}_slack.rpt"))
    candidates.append(os.path.join(task_dir, "final_ta.rpt"))
    chosen = None
    for path in candidates:
        if not os.path.isfile(path) or os.path.getsize(path) == 0:
            continue
        if since is not None and os.path.getmtime(path) < since - 1.0:
            continue
        chosen = path
        break
    if chosen is None:
        return None
    from .report import _read, _slack_records

    records = _slack_records(_read(chosen))
    if not records:
        return None
    worst = {}
    counts = {}
    for rec in records:
        kind = rec["type"]
        val = rec["slack_ps"]
        cur = worst.get(kind)
        if cur is None or val < cur:
            worst[kind] = val
        counts[kind] = counts.get(kind, 0) + 1
    setup = worst.get("Setup")
    hold = worst.get("Hold")
    if setup is None and hold is None:
        return None
    return {
        "setup_ps": setup,
        "hold_ps": hold,
        "src": os.path.basename(chosen),
        "paths": sum(counts.values()),
    }


def _parse_fmax(task_dir, since=None):
    from .report import _parse_fmax

    for name in ("fmax.rpt", "pl_ta.rpt", "hq_temp/_reportClk_after_route_detail.log"):
        path = os.path.join(task_dir, name)
        if not os.path.isfile(path) or os.path.getsize(path) == 0:
            continue
        if since is not None and os.path.getmtime(path) < since - 1.0:
            continue
        # reuse the shared parser by pointing it at a task root where fmax
        # exists; it searches task_dir directly before any subdirs
        entries = _parse_fmax(task_dir)
        if not entries:
            return None
        txt = entries[0].get("fmax", "")
        m = re.match(r"([\d.]+)\s*(MHz|GHz|kHz)", txt)
        if not m:
            return None
        val = float(m.group(1))
        return {"GHz": val * 1000.0, "kHz": val / 1000.0}.get(m.group(2), val)
    return None


def _parse_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_vendor_list(path, kind):
    """Parse _qor.csv (comma) or _ok.list (whitespace / comma) with optional header."""
    result = {}
    if not os.path.isfile(path):
        return result
    try:
        text = open(path, "r", encoding="utf-8-sig", errors="replace").read()
    except OSError:
        return result
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split(",")] if "," in line else line.split()
        parts = [p for p in parts if p != ""]
        if len(parts) < 3 or not re.fullmatch(r"[A-Za-z_]+\d+", parts[0]):
            continue
        setup = _parse_float(parts[1])
        hold = _parse_float(parts[2])
        if setup is None or hold is None:
            continue
        item = {"setup_ps": setup, "hold_ps": hold}
        if len(parts) > 3:
            wl = _parse_float(parts[3])
            if wl is not None:
                item["wirelength"] = wl
        result[parts[0]] = item
    return result


def _check_bin(path, meta, since=None):
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        return False, "bitstream missing or empty", None
    if since is not None and os.path.getmtime(path) < since - 1.0:
        return (
            False,
            "bitstream was not generated by this task (timestamp older than task start)",
            None,
        )
    hdr = read_bitstream_header(path)
    if not hdr or not hdr.get("design"):
        return False, "cannot parse bitstream header", None
    if hdr["design"] != meta["top"]:
        return False, f"bitstream header design {hdr['design']} != project top {meta['top']}", hdr
    dev = hdr.get("device", "")
    die = meta["die"]
    if die and die not in dev and dev not in die:
        return (
            False,
            f"bitstream header device {dev} does not match project device {meta['part']}",
            hdr,
        )
    if (
        meta.get("part")
        and dev
        and not (
            dev == meta["part"] or meta["part"].startswith(dev) or dev.startswith(meta["part"])
        )
    ):
        # Older headers may omit the condition suffix; accept when die/speed/package match.
        if not (dev in meta["part"] or meta["part"] in dev):
            return (
                False,
                f"bitstream header device {dev} does not match project device {meta['part']}",
                hdr,
            )
    return True, "", hdr


def _check_xpn(path, meta, since=None):
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        return False, "final routed XPN missing or empty", None
    if os.path.getmtime(path) < since - 1.0 if since is not None else False:
        return False, "XPN was not generated by this task (timestamp older than task start)", None
    if os.path.basename(path).lower() in ("aft_pack.xpn", "aft_place.xpn"):
        return False, "intermediate XPN (aft_pack/aft_place) cannot be used", None
    try:
        idx = Index(open(path, "rb").read())
    except Exception as exc:
        return False, f"XPN parse failed: {exc}", None
    if idx.info.get("design") != meta["top"]:
        return False, f"XPN design {idx.info.get('design')} != project top {meta['top']}", idx
    if meta["die"] and idx.info.get("device") != meta["die"]:
        return (
            False,
            f"XPN device {idx.info.get('device')} does not match project device {meta['die']}",
            idx,
        )
    fields = meta.get("fields", {})
    for key, xkey in (("PACKAGES", "package"), ("SPEEDS", "speed")):
        want = fields.get(key)
        got = str(idx.info.get(xkey, ""))
        if want and got and str(want) != got:
            return False, f"XPN {xkey}={got} does not match project {key}={want}", idx
    routed = sum(1 for n in idx.nets.values() if n.get("routed"))
    if routed <= 0:
        return False, "XPN has no routed nets (not a final routing result)", idx
    return (
        True,
        "",
        {
            "routed_nets": routed,
            "components": len(idx.cells),
            "nets": len(idx.nets),
            "design": idx.info.get("design"),
            "device": idx.info.get("device"),
        },
    )


def _artifact(path, base, since=None, kind="file"):
    entry = {"path": _rel(path, base), "exists": os.path.isfile(path)}
    if entry["exists"]:
        entry["size"] = os.path.getsize(path)
        entry["sha256"] = _sha256(path)
        entry["mtime"] = os.path.getmtime(path)
    return entry


def _record_candidate(
    meta,
    run_id,
    flow,
    strategy,
    candidate_id,
    task_id,
    seed,
    task_dir,
    run_dir,
    since,
    *,
    process_rc=None,
    log_path=None,
    outer_error=None,
    status=None,
    reason="",
    extra_paths=None,
    elapsed_s=None,
    precomputed=None,
):
    """Evaluate one task directory and build its candidate record."""
    precomputed = precomputed or {}
    paths = {}
    hashes = {}
    artifacts = {}
    metrics = {
        "setup_ps": None,
        "hold_ps": None,
        "fmax_mhz": None,
        "timing_src": None,
        "paths": None,
    }
    # report location
    task_log = precomputed.get("log_path") or log_path
    if task_log:
        artifacts["log"] = _artifact(task_log, run_dir)
    if extra_paths:
        for key, path in extra_paths.items():
            if path and os.path.isfile(path):
                artifacts[key] = _artifact(path, run_dir)
    preset_status = status
    reason = reason or ""
    xinfo = None

    if outer_error:
        preset_status, reason = "tool_failed", outer_error

    # timing report (always read when present, for diagnostics / violation ranking)
    timing = _parse_timing(task_dir, meta["top"], since)
    if timing:
        metrics.update(
            setup_ps=timing["setup_ps"],
            hold_ps=timing["hold_ps"],
            timing_src=timing["src"],
            paths=timing["paths"],
        )
        if timing["src"]:
            report_path = os.path.join(task_dir, timing["src"])
            if os.path.isfile(report_path):
                artifacts["timing_report"] = _artifact(report_path, run_dir)
    fmax = _parse_fmax(task_dir, since)
    metrics["fmax_mhz"] = fmax

    xpn_path = precomputed.get("xpn_path") or precomputed.get("default_xpn")
    bin_path = precomputed.get("bin_path") or precomputed.get("default_bin")
    if bin_path and os.path.isfile(bin_path):
        artifacts["bin"] = _artifact(bin_path, run_dir)
    if xpn_path and os.path.isfile(xpn_path):
        artifacts["xpn"] = _artifact(xpn_path, run_dir)

    if preset_status in ("tool_failed", "incomplete"):
        status, reason = (
            preset_status,
            reason or precomputed.get("missing_reason") or "incomplete result",
        )
    else:
        # normal acceptance path: process result first, then artifacts, then timing
        if process_rc is not None and process_rc != 0:
            status, reason = "tool_failed", f"process exit code {process_rc}"
        elif precomputed.get("vendor_error"):
            status, reason = "tool_failed", precomputed["vendor_error"]
        else:
            ok_bin, why_bin, _ = (
                _check_bin(bin_path, meta, since)
                if bin_path
                else (False, "bitstream missing", None)
            )
            ok_xpn, why_xpn, xinfo = (
                _check_xpn(xpn_path, meta, since)
                if xpn_path
                else (False, "final routed XPN missing", None)
            )
            if not ok_bin:
                status, reason = "incomplete", why_bin
            elif not ok_xpn:
                status, reason = "incomplete", why_xpn
            elif precomputed.get("missing_reason"):
                status, reason = "incomplete", precomputed["missing_reason"]
            else:
                status, reason = None, ""
                if timing is None or timing["setup_ps"] is None or timing["hold_ps"] is None:
                    status, reason = "timing_unknown", _missing_timing_reason(timing)
                elif timing["setup_ps"] < 0 or timing["hold_ps"] < 0:
                    status, reason = "timing_violation", "setup/hold timing violation"
                else:
                    status, reason = "qualified", ""
    if xinfo:
        artifacts["xpn_info"] = xinfo
    # re-evaluate timing if status was tool_failed but timing present (keep record)
    for key in ("bin", "xpn", "log", "timing_report", "task_tcl"):
        if key in artifacts and artifacts[key].get("sha256"):
            hashes[key] = artifacts[key]["sha256"]
    paths = {k: v["path"] for k, v in artifacts.items() if isinstance(v, dict) and "path" in v}
    return {
        "candidate_id": candidate_id,
        "task_id": task_id,
        "seed": seed,
        "run_id": run_id,
        "flow": flow,
        "strategy": strategy,
        "synthesis": "hqprj2tcl",
        "setup_ps": metrics["setup_ps"],
        "hold_ps": metrics["hold_ps"],
        "fmax_mhz": metrics["fmax_mhz"],
        "timing_src": metrics["timing_src"],
        "timing_paths": metrics["paths"],
        "elapsed_s": elapsed_s,
        "status": status,
        "reason": reason,
        "paths": paths,
        "hashes": hashes,
        "artifacts": artifacts,
        "vendor_qor": precomputed.get("vendor_qor"),
        "log": paths.get("log"),
        "bin": paths.get("bin"),
        "xpn": paths.get("xpn"),
    }


def _missing_timing_reason(timing):
    if timing is None:
        return "no parseable timing report"
    if timing.get("setup_ps") is None and timing.get("hold_ps") is None:
        return "timing report contains no setup/hold paths"
    if timing.get("setup_ps") is None:
        return "timing report is missing setup"
    return "timing report is missing hold"


def _rank_candidates(candidates):
    qualified = [c for c in candidates if c.get("status") == "qualified"]
    return sorted(
        qualified,
        key=lambda c: (
            -(c.get("setup_ps") if c.get("setup_ps") is not None else float("-inf")),
            -(c.get("hold_ps") if c.get("hold_ps") is not None else float("-inf")),
            _natural_key(c.get("candidate_id", "")),
        ),
    )


def _count_statuses(candidates):
    counts = {s: 0 for s in STATUSES}
    for c in candidates:
        counts[c.get("status", "tool_failed")] = counts.get(c.get("status", "tool_failed"), 0) + 1
    counts["total"] = len(candidates)
    return counts


def _run_summary_status(candidates, extra_failure=None, cancelled=False, limit_reason=None):
    counts = _count_statuses(candidates)
    qualified = counts.get("qualified", 0)
    bad = sum(counts.get(s, 0) for s in _FAIL_STATUSES)
    if cancelled:
        return "cancelled", counts
    if extra_failure:
        return "failed", counts
    if limit_reason:
        return "partial_failure", counts
    if bad:
        return (
            "failed" if bad == counts["total"] and qualified == 0 else "partial_failure"
        ), counts
    return ("ok" if qualified else "no_qualified"), counts


# ---------------------------------------------------------------------------
# fingerprints / source preparation


def _gui_state_snapshot(project):
    """Cheap snapshot of GUI-owned state (project file, UI json, hq_run)."""
    proj = os.path.abspath(project)
    root = os.path.dirname(proj)
    snap = {
        "project_sha256": _sha256(proj) if os.path.isfile(proj) else None,
        "ui_sha256": None,
        "hq_run": [],
    }
    ui = os.path.join(root, "hqprjUI.json")
    if os.path.isfile(ui):
        snap["ui_sha256"] = _sha256(ui)
    run_dir = os.path.join(root, "hq_run")
    if os.path.isdir(run_dir):
        entries = []
        for base, dirs, files in os.walk(run_dir):
            dirs[:] = [d for d in dirs if d not in (".hqbuddy",)]
            for f in files:
                p = os.path.join(base, f)
                try:
                    st = os.stat(p)
                    entries.append(
                        [os.path.relpath(p, run_dir).replace("\\", "/"), st.st_size, st.st_mtime_ns]
                    )
                except OSError:
                    continue
        entries.sort()
        snap["hq_run"] = entries[:5000]
    return snap


def _compute_fingerprint(project, version, flow, context_info=None):
    from . import buildman

    proj = {"hqprj": project, "work_dir": os.path.dirname(project), "ddf": None}
    inputs = buildman.compute_inputs(proj, version, [], {})
    if flow == "insight":
        from . import insight

        ctx = insight.resolve_insight_project(project, require_hqins=True)
        storage = insight._storage_params(ctx)
        probes = insight._probe_fp_list(ctx)
        inputs = buildman.compute_inputs(ctx, version, probes, storage)
    elif flow == "insight_x":
        if context_info:
            inputs = dict(inputs)
            inputs["insight_x"] = context_info.get("fingerprint_payload")
    payload = {"inputs": inputs, "flow": flow, "context": (context_info or {}).get("summary")}
    return _sha_bytes(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ), inputs


def _preflight_flow(project, flow):
    """Reject missing backend prerequisites before creating any run state."""
    if flow == "main":
        return
    meta = _project_meta(project)
    root = meta["project_dir"]
    if flow == "insight":
        hq_import = os.path.join(root, "hqins_run", "hq_import")
        required = [
            os.path.join(root, "hqins_run", "hq_import.hqins"),
            os.path.join(hq_import, ".build_manifest.json"),
            os.path.join(hq_import, "hq_import_with_bscan.v"),
            os.path.join(hq_import, "insight_ip.v"),
            os.path.join(hq_import, "probe_map.json"),
            os.path.join(hq_import, f"{meta['top']}_insight.ddf"),
        ]
        if not all(os.path.isfile(p) for p in required):
            raise OptError(
                "missing accepted HqInsight build (hqins_run); run -insight -run first",
                "invalid_input",
            )
        return
    if flow == "insight_x":
        required = [
            os.path.join(root, "hqins_x", "current.json"),
            os.path.join(root, "hqins_x", "config.json"),
        ]
        if not all(os.path.isfile(p) for p in required):
            raise OptError(
                "no accepted Insight X build yet; run -insight_x build first", "invalid_input"
            )
        return


def _prepare_context(project, flow, version, run_dir):
    """Validate/resolve source project for main / insight / insight_x flows.

    Returns (source_hqprj, context_info).  The original project is never
    modified; Insight / Insight X inputs are reused only after freshness and
    consistency checks (no unconditional refresh/rebuild)."""
    meta = _project_meta(project)
    if flow == "main":
        return project, {"flow": "main"}
    if flow == "insight":
        from . import buildman, insight

        try:
            ctx = insight.resolve_insight_project(project, require_hqins=True)
        except SystemExit:
            raise OptError(
                "HqInsight project does not exist or hqins_run/hq_import.hqins is missing",
                "invalid_input",
            )
        manifest = buildman.load(ctx)
        if not manifest or "inputs" not in manifest:
            raise OptError(
                "accepted Insight build manifest missing; run -insight -run first", "invalid_input"
            )
        inputs = buildman.compute_inputs(
            ctx, version, insight._probe_fp_list(ctx), insight._storage_params(ctx)
        )
        fresh, diffs = buildman.inputs_match(manifest, inputs)
        if not fresh:
            raise OptError(
                "Insight instrumentation inputs are stale or probes/constraints changed; re-run -insight -run first: "
                + "; ".join(diffs[:4]),
                "input_mismatch",
            )
        hq_import = os.path.join(ctx["hqins_dir"], "hq_import")
        netlist = os.path.join(hq_import, "hq_import_with_bscan.v")
        insight_ip = os.path.join(hq_import, "insight_ip.v")
        probe_map_path = os.path.join(hq_import, "probe_map.json")
        ddf = ctx["ddf"]
        for path, name in (
            (netlist, "instrumented netlist"),
            (insight_ip, "insight_ip.v"),
            (probe_map_path, "probe_map.json"),
            (ddf, "DDF"),
        ):
            if not os.path.isfile(path) or os.path.getsize(path) == 0:
                raise OptError(f"Insight {name} missing: {path}", "invalid_input")
        pmap = _load_json(probe_map_path, {}) or {}
        if not pmap.get("probes"):
            raise OptError("probe_map.json has no probe mapping", "invalid_input")
        if pmap.get("top") and pmap.get("top") != ctx["top"]:
            raise OptError("probe_map.json top does not match project", "input_mismatch")
        if (
            pmap.get("build_id")
            and manifest.get("build_id")
            and pmap["build_id"] != manifest.get("build_id")
        ):
            raise OptError(
                "probe_map.json build_id does not match build manifest", "input_mismatch"
            )
        if manifest["inputs"].get("ddf") and _sha256(ddf) != manifest["inputs"]["ddf"]:
            raise OptError("DDF content does not match accepted build manifest", "input_mismatch")
        refresh_fp = _load_json(os.path.join(hq_import, ".refresh_fingerprint.json"), None)
        if refresh_fp and "sources" in refresh_fp:
            for entry in refresh_fp["sources"]:
                p = entry.get("path", "")
                if not p or not os.path.isfile(p) or _sha256(p) != entry.get("sha256"):
                    raise OptError(
                        "source files in instrumentation refresh fingerprint have changed; re-run -insight -run first",
                        "input_mismatch",
                    )
        source_root = os.path.join(run_dir, "seed_source")
        os.makedirs(source_root, exist_ok=True)
        derived = os.path.join(source_root, "hqins_impl.hqprj")
        # write a private derived project (read-only reuse of instrumented netlists)
        from . import stageflow

        try:
            derived = stageflow.write_derived_project(ctx, source_root, main_mode=False)
        except SystemExit:
            raise OptError("cannot generate private Insight sweep project", "invalid_input")
        context = {
            "flow": "insight",
            "hqins_dir": ctx["hqins_dir"],
            "build_id": manifest.get("build_id"),
            "probe_map": {"path": probe_map_path, "sha256": _sha256(probe_map_path)},
            "ddf": {"path": ddf, "sha256": _sha256(ddf)},
            "netlist": {"path": netlist, "sha256": _sha256(netlist)},
            "insight_ip": {"path": insight_ip, "sha256": _sha256(insight_ip)},
            "build_manifest": {
                "path": buildman.manifest_path(ctx),
                "sha256": _sha256(buildman.manifest_path(ctx)),
            },
            "probes": len(pmap.get("probes", [])),
            "handoff": "export_only",
            "handoff_reason": "candidate bitstream is not bound to an Insight build manifest/probe map; only export is allowed, not direct program/capture",
        }
        context["summary"] = {
            "flow": "insight",
            "build_id": context["build_id"],
            "probe_map_sha256": context["probe_map"]["sha256"],
            "ddf_sha256": context["ddf"]["sha256"],
            "netlist_sha256": context["netlist"]["sha256"],
            "insight_ip_sha256": context["insight_ip"]["sha256"],
            "build_manifest_sha256": context["build_manifest"]["sha256"],
        }
        return derived, context
    if flow == "insight_x":
        from pathlib import Path

        from . import insight_x, xhardware

        root = os.path.join(meta["project_dir"], "hqins_x")
        cfg_path = os.path.join(root, "config.json")
        if not os.path.isfile(os.path.join(root, "current.json")):
            raise OptError(
                "no accepted Insight X build yet; run -insight_x build first", "invalid_input"
            )
        try:
            folder, m = insight_x.current(Path(root))
            config = insight_x.load(Path(cfg_path))
            if not insight_x.fresh_build(Path(project), version, config, m):
                raise OptError(
                    "current Insight X build is stale (inputs/probes/tool changed); rebuild first",
                    "input_mismatch",
                )
            xhardware.verify(folder, m)
        except OptError:
            raise
        except (ValueError, OSError, KeyError, TypeError) as exc:
            raise OptError(f"Insight X build verification failed: {exc}", "input_mismatch")
        build_prj = Path(folder) / "hq_run" / "build.hqprj"
        if not build_prj.is_file():
            raise OptError(
                f"Insight X accepted build is missing build.hqprj: {build_prj}", "invalid_input"
            )
        source_root = os.path.join(run_dir, "seed_source")
        os.makedirs(source_root, exist_ok=True)
        copied = os.path.join(source_root, "hqins_x_impl.hqprj")
        shutil.copyfile(build_prj, copied)
        prj_x = parse_hqprj(copied)
        missing = [p for p in prj_x["sources"] + prj_x["tc"] + prj_x["pc"] if not os.path.isfile(p)]
        if missing:
            raise OptError(
                f"source/constraint files referenced by Insight X build are missing: {missing[:3]}",
                "input_mismatch",
            )
        if not (m.get("spec", {}).get("probes")):
            raise OptError("Insight X build manifest is missing the probe plan", "invalid_input")
        if not isinstance(m.get("tag"), int) or not (0 <= m["tag"] < 65536):
            raise OptError(
                "Insight X build manifest is missing a valid hardware ID tag", "invalid_input"
            )
        contract = Path(folder) / "hbix_debug.hqip"
        fp_payload = {
            "build_id": folder.name,
            "project": m.get("project"),
            "fingerprint": m.get("fingerprint"),
            "tag": m.get("tag"),
            "spec": m.get("spec"),
            "contract_sha256": m.get("outputs", {}).get("vla", {}).get("contract_sha256"),
            "build_hqprj_sha256": _sha256(str(copied)),
            "bin_sha256": m.get("outputs", {}).get("bin_sha256"),
        }
        context = {
            "flow": "insight_x",
            "build": folder.name,
            "root": str(root),
            "spec": m.get("spec"),
            "tag": m.get("tag"),
            "contract": {"path": str(contract), "sha256": _sha256(str(contract))},
            "build_manifest": {
                "path": str(Path(folder) / "hq_run/.build_manifest.json"),
                "sha256": _sha256(str(Path(folder) / "hq_run/.build_manifest.json")),
            },
            "build_hqprj": {"path": copied, "sha256": _sha256(copied)},
            "bin_sha256": m.get("outputs", {}).get("bin_sha256"),
            "handoff": "export_only",
            "handoff_reason": "candidate bitstream is not bound to the current accepted build's download hash/probe map; only export is allowed, not direct program/read/capture/release",
            "fingerprint_payload": fp_payload,
            "summary": {
                "flow": "insight_x",
                "build_id": folder.name,
                "spec_sha256": _sha_bytes(json.dumps(m.get("spec"), sort_keys=True).encode()),
                "contract_sha256": m.get("outputs", {}).get("vla", {}).get("contract_sha256"),
                "build_hqprj_sha256": _sha256(copied),
            },
        }
        return copied, context
    raise OptError(f"unsupported backend combination: {flow}", "invalid_args")


# ---------------------------------------------------------------------------
# manifest / summary / publish


def _candidate_public(c):
    """Strip bulky/non-serializable fields while keeping all contract keys."""
    return dict(c)


def _make_summary(run_manifest, previous_best_run_id=None, retained_best=None):
    candidates = run_manifest.get("candidates", [])
    counts = _count_statuses(candidates)
    ranked = _rank_candidates(candidates)
    best = None
    if ranked:
        top = ranked[0]
        best = {
            "run_id": run_manifest.get("run_id"),
            "candidate_id": top.get("candidate_id"),
            "task_id": top.get("task_id"),
            "seed": top.get("seed"),
            "flow": top.get("flow"),
            "strategy": top.get("strategy"),
            "setup_ps": top.get("setup_ps"),
            "hold_ps": top.get("hold_ps"),
            "fmax_mhz": top.get("fmax_mhz"),
            "status": top.get("status"),
            "reason": top.get("reason"),
            "bin": top.get("bin"),
            "xpn": top.get("xpn"),
            "hashes": top.get("hashes"),
        }
    return {
        "schema": 1,
        "run_id": run_manifest.get("run_id"),
        "project": run_manifest.get("project"),
        "top": run_manifest.get("top"),
        "die": run_manifest.get("die"),
        "device": run_manifest.get("part"),
        "flow": run_manifest.get("flow"),
        "strategy": run_manifest.get("strategy") or run_manifest.get("source"),
        "status": run_manifest.get("status"),
        "started": run_manifest.get("started"),
        "finished": run_manifest.get("finished"),
        "duration_s": run_manifest.get("duration_s"),
        "tool": run_manifest.get("tool"),
        "synthesis": run_manifest.get("synthesis"),
        "native_checkpoint": run_manifest.get("native_checkpoint"),
        "gui_state_unchanged": (run_manifest.get("gui_state") or {}).get("unchanged"),
        "argv": run_manifest.get("argv"),
        "parameters": run_manifest.get("parameters"),
        "fingerprint": run_manifest.get("fingerprint"),
        "handoff": (run_manifest.get("context") or {}).get("handoff"),
        "handoff_reason": (run_manifest.get("context") or {}).get("handoff_reason"),
        "counts": counts,
        "best": best,
        "previous_best_run_id": previous_best_run_id,
        "retained_best_run_id": (retained_best or {}).get("run_id") if retained_best else None,
        "best_selected_from_run_id": previous_best_run_id
        if best is None
        else run_manifest.get("run_id"),
        "definitions": {
            "setup_ps": "worst setup slack across all reported paths, in ps; >= 0 means met; takes the minimum across clocks/paths",
            "hold_ps": "worst hold slack across all reported paths, in ps; >= 0 means met; takes the minimum across clocks/paths",
            "fmax_mhz": "reference value in MHz; from fmax.rpt summary (slowest-clock minimum period), null if missing",
            "paths": "relative paths in candidate artifacts are relative to hq_opt/.work/runs/<run_id>/",
            "ranking": "qualified candidates sorted by setup_ps descending, hold_ps descending, candidate_id ascending",
            "statuses": "qualified / timing_violation / timing_unknown / incomplete / tool_failed",
            "affinity": "main, Insight and Insight X results are stored separately and do not overwrite each other",
        },
        "candidates": [_candidate_public(c) for c in candidates],
        "error": run_manifest.get("error"),
        "limit_reason": run_manifest.get("limit_reason"),
    }


_SUMMARY_CSV_COLUMNS = (
    "run_id",
    "candidate_id",
    "task_id",
    "seed",
    "flow",
    "strategy",
    "status",
    "reason",
    "setup_ps",
    "hold_ps",
    "fmax_mhz",
    "elapsed_s",
    "timing_src",
    "bin",
    "xpn",
    "bin_sha256",
    "xpn_sha256",
    "log",
)


def _summary_csv_bytes(summary):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(_SUMMARY_CSV_COLUMNS)
    for c in summary.get("candidates", []):
        row = []
        for col in _SUMMARY_CSV_COLUMNS:
            if col == "bin_sha256":
                val = (c.get("hashes") or {}).get("bin", "")
            elif col == "xpn_sha256":
                val = (c.get("hashes") or {}).get("xpn", "")
            else:
                val = c.get(col)
            if val is None:
                val = ""
            row.append(val)
        writer.writerow(row)
    return ("\ufeff" + out.getvalue()).encode("utf-8")


def _stage_publish(opt_root, summary, best_candidate=None, meta=None):
    token = f"{time.strftime('%Y%m%d_%H%M%S')}_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    staging = os.path.join(opt_root, ".work", "staging", token)
    os.makedirs(staging, exist_ok=True)
    _atomic_bytes(os.path.join(staging, SUMMARY_JSON), _dump_json_bytes(summary))
    _atomic_bytes(os.path.join(staging, SUMMARY_CSV), _summary_csv_bytes(summary))
    best_stage = None
    if best_candidate:
        flow = best_candidate.get("flow") or "main"
        best_stage = os.path.join(staging, "best")
        os.makedirs(best_stage, exist_ok=True)
        bin_src = best_candidate.get("_bin_abs")
        xpn_src = best_candidate.get("_xpn_abs")
        if not bin_src or not xpn_src or not os.path.isfile(bin_src) or not os.path.isfile(xpn_src):
            raise OptError("candidate is missing BIN/XPN; cannot publish best", "invalid_artifact")
        meta = meta or {}
        proj_name = meta.get("proj_name") or "candidate"
        top = meta.get("top") or "top"
        bin_name = f"{proj_name}.bin"
        xpn_name = f"{top}.xpn"
        shutil.copyfile(bin_src, os.path.join(best_stage, bin_name))
        shutil.copyfile(xpn_src, os.path.join(best_stage, xpn_name))
        manifest = {
            "schema": 1,
            "run_id": best_candidate.get("run_id"),
            "candidate_id": best_candidate.get("candidate_id"),
            "task_id": best_candidate.get("task_id"),
            "seed": best_candidate.get("seed"),
            "flow": flow,
            "strategy": best_candidate.get("strategy"),
            "project": meta.get("project"),
            "top": top,
            "device": meta.get("part"),
            "die": meta.get("die"),
            "fingerprint": meta.get("fingerprint"),
            "setup_ps": best_candidate.get("setup_ps"),
            "hold_ps": best_candidate.get("hold_ps"),
            "fmax_mhz": best_candidate.get("fmax_mhz"),
            "ranked": best_candidate.get("status") == "qualified",
            "bin": {
                "file": bin_name,
                "sha256": _sha256(os.path.join(best_stage, bin_name)),
                "source": best_candidate.get("bin"),
                "source_sha256": (best_candidate.get("hashes") or {}).get("bin"),
            },
            "xpn": {
                "file": xpn_name,
                "sha256": _sha256(os.path.join(best_stage, xpn_name)),
                "source": best_candidate.get("xpn"),
                "source_sha256": (best_candidate.get("hashes") or {}).get("xpn"),
            },
            "selected_at": _now(),
            "handoff": meta.get("handoff", "native_candidate"),
            "handoff_reason": meta.get("handoff_reason"),
        }
        _atomic_bytes(os.path.join(best_stage, "manifest.json"), _dump_json_bytes(manifest))
    return staging, best_stage, token


def _publish_staged(opt_root, staging, best_stage, flow, best_dir=None):
    """Atomically swap best and publish summary; rollback on any failure."""
    target_best = best_dir or _best_dir(opt_root, flow)
    backup = os.path.join(staging, "old_best")
    best_swapped = False
    had_old = os.path.isdir(target_best)
    try:
        if best_stage and os.path.isdir(best_stage):
            if had_old:
                os.replace(target_best, backup)
            try:
                os.replace(best_stage, target_best)
                best_swapped = True
            except BaseException:
                if had_old and os.path.isdir(backup) and not os.path.isdir(target_best):
                    os.replace(backup, target_best)
                raise
        summary_json = open(os.path.join(staging, SUMMARY_JSON), "rb").read()
        summary_csv = open(os.path.join(staging, SUMMARY_CSV), "rb").read()
        _commit_summary(
            opt_root,
            {
                os.path.join(opt_root, SUMMARY_JSON): summary_json,
                os.path.join(opt_root, SUMMARY_CSV): summary_csv,
            },
        )
    except BaseException:
        if best_swapped:
            try:
                if os.path.isdir(target_best):
                    shutil.rmtree(target_best, ignore_errors=True)
                if had_old and os.path.isdir(backup):
                    os.replace(backup, target_best)
            except Exception:
                pass
        raise
    return target_best


def _commit_summary(opt_root, changes):
    """Write several summary files with rollback on failure."""
    old = {}
    try:
        for path, data in changes.items():
            require(not os.path.islink(path), f"refusing to write to link {path}")
            previous = open(path, "rb").read() if os.path.exists(path) else None
            _atomic_bytes(path, data)
            old[path] = previous
    except BaseException:
        for path, data in reversed(list(old.items())):
            try:
                if data is None:
                    if os.path.exists(path):
                        os.unlink(path)
                else:
                    _atomic_bytes(path, data)
            except Exception:
                pass
        raise


def _publish_run(opt_root, run_manifest, meta, previous_best_run_id=None):
    """Publish best + summaries for a completed run, pruning old history."""
    flow = run_manifest.get("flow") or "main"
    best_manifest_path = os.path.join(_best_dir(opt_root, flow), "manifest.json")
    prev_best = _load_json(best_manifest_path, None) if os.path.isfile(best_manifest_path) else None
    previous_best_run_id = (prev_best or {}).get("run_id") or previous_best_run_id
    summary = _make_summary(
        run_manifest, previous_best_run_id=previous_best_run_id, retained_best=prev_best
    )
    ranked = _rank_candidates(run_manifest.get("candidates", []))
    best_candidate = None
    if ranked:
        c = dict(ranked[0])
        run_dir = os.path.join(_runs_root(opt_root), run_manifest["run_id"])
        c["_run_dir"] = run_dir
        c["_bin_abs"] = os.path.join(run_dir, c["bin"]) if c.get("bin") else None
        c["_xpn_abs"] = os.path.join(run_dir, c["xpn"]) if c.get("xpn") else None
        best_candidate = c
        summary["best"]["bin"] = c.get("bin")
        summary["best"]["xpn"] = c.get("xpn")
        summary["best"]["hashes"] = c.get("hashes")
    publish_meta = dict(meta or {})
    publish_meta["fingerprint"] = run_manifest.get("fingerprint")
    staging, best_stage, _token = _stage_publish(opt_root, summary, best_candidate, publish_meta)
    try:
        _publish_staged(
            opt_root,
            staging,
            best_stage,
            flow,
            best_dir=_best_dir(opt_root, flow) if best_stage else None,
        )
    except BaseException as exc:
        # leave old best/summary untouched; clean staging best-effort
        shutil.rmtree(staging, ignore_errors=True)
        raise OptError(
            f"failed to publish results; previous results retained: {exc}", "publish_failed"
        ) from None
    shutil.rmtree(staging, ignore_errors=True)
    # prune after successful publish (errors there must not lose published result)
    try:
        prune_history(opt_root, keep=DEFAULT_KEEP_RUNS, dry_run=False)
    except Exception:
        pass
    return summary


def _write_run_manifest(run_dir, manifest):
    _atomic_bytes(os.path.join(run_dir, "manifest.json"), _dump_json_bytes(manifest))


# ---------------------------------------------------------------------------
# history cleanup


def _read_run_manifest(run_dir):
    path = os.path.join(run_dir, "manifest.json")
    if not os.path.isfile(path):
        return None
    data = _load_json(path, None)
    if not isinstance(data, dict):
        return None
    return data


def _protected_run_ids(opt_root):
    protected = set()
    for flow in FLOWS:
        bm = _load_json(os.path.join(_best_dir(opt_root, flow), "manifest.json"), None)
        if bm and bm.get("run_id"):
            protected.add(bm["run_id"])
    return protected


def prune_history(opt_root, keep=DEFAULT_KEEP_RUNS, dry_run=True, project=None):
    """Preview/remove old owned run directories.

    Only directories directly under hq_opt/.work/runs with a readable
    manifest.json whose run_id matches the directory and whose project matches
    (when known) are candidates.  Protected: selected best runs, running /
    interrupted runs (unless old? running protected), and user notes files are
    never touched."""
    runs_root = _runs_root(opt_root)
    result = {
        "keep": int(keep),
        "dry_run": bool(dry_run),
        "runs": [],
        "deleted": [],
        "protected": [],
    }
    if not os.path.isdir(runs_root):
        return result
    owner = _load_owner(opt_root) or {}
    expected_project = project or owner.get("project")
    protected_ids = _protected_run_ids(opt_root)
    entries = []
    for name in os.listdir(runs_root):
        path = os.path.join(runs_root, name)
        if not os.path.isdir(path):
            continue
        manifest = _read_run_manifest(path)
        if manifest is None:
            result["runs"].append(
                {
                    "run_id": name,
                    "action": "skip",
                    "reason": "no readable manifest.json; ownership unconfirmed",
                }
            )
            continue
        rid = manifest.get("run_id")
        proj = manifest.get("project")
        if rid != name:
            result["runs"].append(
                {
                    "run_id": name,
                    "action": "skip",
                    "reason": "manifest run_id does not match directory",
                }
            )
            continue
        if (
            expected_project
            and proj
            and os.path.normcase(os.path.abspath(proj))
            != os.path.normcase(os.path.abspath(expected_project))
        ):
            result["runs"].append(
                {"run_id": name, "action": "skip", "reason": "owner project mismatch"}
            )
            continue
        if os.path.exists(os.path.join(path, _NOTES_FILE)):
            protected_ids.add(rid)
        if manifest.get("status") in ("running",):
            protected_ids.add(rid)
        entries.append((os.path.getmtime(path), name, manifest))

    def _order(item):
        mtime, name, manifest = item
        return (manifest.get("started_ts") or mtime, name)

    entries.sort(key=_order, reverse=True)  # newest first
    for idx, (mtime, name, manifest) in enumerate(entries):
        reason = None
        if name in protected_ids or manifest.get("status") in ("running",):
            reason = "selected result or active task is protected"
        elif idx < keep:
            reason = "keeping most recent batches"
        action = "keep" if reason else ("delete" if dry_run else "deleted")
        info = {
            "run_id": name,
            "status": manifest.get("status"),
            "flow": manifest.get("flow"),
            "mtime": mtime,
            "action": action,
            "reason": reason or "exceeds retention count",
        }
        result["runs"].append(info)
        if reason:
            if name in protected_ids:
                result["protected"].append(name)
        elif dry_run:
            continue
        else:
            # safety: only delete an owned run dir with confirmed manifest
            if not _is_within(
                runs_root, os.path.abspath(path_of_run := os.path.join(runs_root, name))
            ) or os.path.dirname(os.path.abspath(path_of_run)) != os.path.abspath(runs_root):
                continue
            shutil.rmtree(path_of_run)
            result["deleted"].append(name)
    return result


# ---------------------------------------------------------------------------
# seed sweep backend


def _resolve_hqfpga():
    try:
        version = launcher.require_hqfpga_version()
    except SystemExit:
        raise OptError("HqFPGA version not found; configure -cfg first", "tool_missing")
    exe = version.get("hqfpga_path")
    if not exe or not os.path.isfile(exe):
        raise OptError(f"hqfpga.exe unavailable: {exe}", "tool_missing")
    return version, exe


def _run_process(cmd, cwd, log_path, timeout=None, interrupt_check=None):
    """Run a command capturing output to log_path; returns (rc, elapsed, timed_out)."""
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    started = time.time()
    timed_out = False
    with open(log_path, "wb") as logfh:
        try:
            proc = subprocess.Popen(cmd, cwd=cwd, stdout=logfh, stderr=subprocess.STDOUT)
        except OSError as exc:
            return None, time.time() - started, False, str(exc)
        try:
            while proc.poll() is None:
                if timeout is not None and time.time() - started > timeout:
                    timed_out = True
                    _terminate_tree(proc)
                    break
                if interrupt_check and interrupt_check():
                    _terminate_tree(proc)
                    break
                time.sleep(0.1)
            if proc.poll() is None:
                _terminate_tree(proc)
            rc = proc.returncode
        except KeyboardInterrupt:
            _terminate_tree(proc)
            raise
    return rc, time.time() - started, timed_out, ""


def _generate_flow_tcl(version, exe, hqprj, out_dir, script_name="base.tcl"):
    """Generate base flow TCL from hqprj in an isolated private directory."""
    os.makedirs(out_dir, exist_ok=True)
    temp_tcl = os.path.join(out_dir, f"_hqbuddy_opt_{os.getpid()}_{uuid.uuid4().hex[:6]}.tcl")
    out_tcl = os.path.join(out_dir, script_name)
    if os.path.isfile(out_tcl):
        os.remove(out_tcl)
    hqprj_tcl = os.path.abspath(hqprj).replace("\\", "/")
    with open(temp_tcl, "w", encoding="gbk", errors="replace") as f:
        f.write(f"hqprj2tcl {{{hqprj_tcl}}} {{{script_name}}}\n")
    log_path = os.path.join(out_dir, "_gen.log")
    try:
        rc, _elapsed, _to, err = _run_process(
            [exe, "-cmd", os.path.basename(temp_tcl)], out_dir, log_path
        )
    finally:
        try:
            os.remove(temp_tcl)
        except OSError:
            pass
    if err:
        raise OptError(f"cannot start hqfpga: {err}", "tool_missing")
    if rc != 0 or not os.path.isfile(out_tcl):
        raise OptError(f"hqprj2tcl did not generate flow TCL (exit {rc})", "conversion_failed")
    from .flow import _inject_synopt_if_present

    try:
        with open(out_tcl, "r", encoding="gbk", errors="replace") as f:
            head = f.read(4096)
        if not head.startswith("#[hqprj2tcl]"):
            raise OptError("hqprj2tcl output is missing its marker", "conversion_failed")
        # Keep hqprj2tcl's double-braced path values intact: they are Tcl list
        # quoting so `foreach f $SDC_FILE` yields a single path with spaces.
        _inject_synopt_if_present(out_tcl, hqprj)
    except OptError:
        raise
    except Exception as exc:
        raise OptError(f"failed to process flow TCL: {exc}", "conversion_failed")
    return out_tcl


def _run_seed_sweep_inner(
    project, n, j, flow, version, exe, run_dir, run_manifest, no_dl=False, json_mode=False
):
    from .flow import _build_seed_tcl, _build_synth_tcl, _extract_sweep_parts

    meta = run_manifest["meta"]
    seed_root = os.path.join(run_dir, "seed")
    logs_root = os.path.join(run_dir, "logs")
    os.makedirs(seed_root, exist_ok=True)
    os.makedirs(logs_root, exist_ok=True)
    started = time.time()
    run_manifest["started"] = _now()
    run_manifest["started_ts"] = started
    run_manifest["status"] = "running"
    _write_run_manifest(run_dir, run_manifest)

    try:
        source_hqprj, context = _prepare_context(project, flow, version, run_dir)
        run_manifest["context"] = context
        meta["handoff"] = context.get("handoff", "native_candidate")
        meta["handoff_reason"] = context.get("handoff_reason")
        # fingerprint after context prep so derived files included
        fp, inputs = _compute_fingerprint(project, version, flow, context)
        run_manifest["fingerprint"] = fp
        run_manifest["inputs"] = inputs
    except OptError as exc:
        run_manifest["status"] = "failed"
        run_manifest["error"] = exc.message
        run_manifest["finished"] = _now()
        run_manifest["duration_s"] = round(time.time() - started, 1)
        _write_run_manifest(run_dir, run_manifest)
        raise

    candidates = []
    udb_path = os.path.join(seed_root, "_sweep_base.udb")
    try:
        # 1. base flow TCL
        base_tcl = _generate_flow_tcl(version, exe, source_hqprj, seed_root, "base.tcl")
        with open(base_tcl, "r", encoding="gbk", errors="replace") as f:
            lines = f.readlines()
        if any("_sweep_base.udb" in ln for ln in lines):
            raise OptError("generated TCL is a stale sweep file", "stale_tcl")
        parts = _extract_sweep_parts(lines)
        parts["place_cmd"] = re.sub(r"\s+-seed\s+\S+", "", parts["place_cmd"])
        # validate outputs / write seed TCLs
        synth_tcl = os.path.join(seed_root, "run_synth.tcl")
        with open(synth_tcl, "w", encoding="gbk", newline="") as f:
            f.write(_build_synth_tcl(parts, udb_path))
        seed_expected = {}
        for seed in range(1, n + 1):
            seed_dir = os.path.join(seed_root, f"seed{seed}")
            os.makedirs(seed_dir, exist_ok=False)
            seed_tcl_text = _build_seed_tcl(parts, seed, udb_path)
            try:
                _validate_seed_tcl(seed_tcl_text, seed)
                expected = _expected_outputs(seed_tcl_text, meta["top"], seed_dir)
            except OptError as exc:
                raise OptError(f"seed{seed} TCL validation failed: {exc.message}", exc.code)
            if not expected["xpn"] or not expected["bin"]:
                raise OptError(f"seed{seed} TCL is missing final XPN/BIN outputs", "invalid_tcl")
            seed_expected[seed] = expected
            with open(
                os.path.join(seed_dir, "run_hqprj.tcl"),
                "w",
                encoding="gbk",
                errors="replace",
                newline="",
            ) as f:
                f.write(seed_tcl_text)

        # 2. synthesis once
        synth_cmd = [exe, "-cmd", "run_synth.tcl"]
        run_manifest["command"] = {
            "exe": exe,
            "cwd": seed_root,
            "synth": synth_cmd,
            "seeds": [f"seed{k}/run_hqprj.tcl" for k in range(1, n + 1)],
        }
        run_manifest["parameters"] = {"n": n, "j": j, "attempts": n}
        _write_run_manifest(run_dir, run_manifest)
        synth_log = os.path.join(logs_root, "synth.log")
        rc, elapsed, timed_out, err = _run_process(synth_cmd, seed_root, synth_log)
        if err:
            raise OptError(f"cannot start synthesis process: {err}", "tool_missing")
        synth_text = _read_tool_log(synth_log)
        synth_err = ""
        if rc != 0:
            synth_err = f"synthesis process exit code {rc}"
        elif _log_has_error(synth_text):
            synth_err = "synthesis log contains vendor error"
        elif not _log_has_done(synth_text):
            synth_err = "synthesis log is missing completion marker"
        elif not os.path.isfile(udb_path) or os.path.getsize(udb_path) == 0:
            synth_err = "synthesis did not generate shared UDB"
        if synth_err:
            for seed in range(1, n + 1):
                seed_dir = os.path.join(seed_root, f"seed{seed}")
                c = _record_candidate(
                    meta,
                    run_manifest["run_id"],
                    flow,
                    "seed_sweep",
                    f"seed{seed}",
                    f"seed{seed}",
                    seed,
                    seed_dir,
                    run_dir,
                    started,
                    process_rc=rc if rc not in (None, 0) else None,
                    log_path=synth_log,
                    outer_error=synth_err,
                    extra_paths={"task_tcl": os.path.join(seed_dir, "run_hqprj.tcl")},
                    elapsed_s=round(elapsed, 2),
                )
                candidates.append(c)
            run_manifest["candidates"] = candidates
            run_manifest["status"] = "failed"
            run_manifest["error"] = synth_err
            run_manifest["error_code"] = "synthesis_failed"
            run_manifest["finished"] = _now()
            run_manifest["duration_s"] = round(time.time() - started, 1)
            run_manifest["counts"] = _count_statuses(candidates)
            _write_run_manifest(run_dir, run_manifest)
            return candidates

        # 3. parallel seed P&R
        workers = max(1, min(j, n))
        perf = {}
        queue = list(range(1, n + 1))
        running = []  # [seed, proc, logfh, started]
        interrupted = False
        try:
            while queue or running:
                while queue and len(running) < workers:
                    seed = queue.pop(0)
                    seed_dir = os.path.join(seed_root, f"seed{seed}")
                    log_path = os.path.join(logs_root, f"seed{seed}.log")
                    logfh = open(log_path, "wb")
                    proc = subprocess.Popen(
                        [exe, "-cmd", "run_hqprj.tcl"],
                        cwd=seed_dir,
                        stdout=logfh,
                        stderr=subprocess.STDOUT,
                    )
                    running.append([seed, proc, logfh, time.time(), log_path])
                if not running:
                    break
                time.sleep(0.2)
                for item in running[:]:
                    seed, proc, logfh, t0, log_path = item
                    rc = proc.poll()
                    if rc is None:
                        continue
                    running.remove(item)
                    try:
                        logfh.close()
                    except OSError:
                        pass
                    perf[seed] = {"rc": rc, "elapsed": time.time() - t0, "log": log_path}
        except KeyboardInterrupt:
            interrupted = True
            for seed, proc, logfh, t0, log_path in running:
                _terminate_tree(proc)
                try:
                    logfh.close()
                except OSError:
                    pass
                perf[seed] = {
                    "rc": proc.returncode,
                    "elapsed": time.time() - t0,
                    "log": log_path,
                    "interrupted": True,
                }
            running.clear()
            for seed in queue:
                # record unfinished attempts as interrupted incomplete later
                perf.setdefault(
                    seed,
                    {
                        "rc": None,
                        "elapsed": None,
                        "log": None,
                        "interrupted": True,
                        "not_started": True,
                    },
                )
            raise

        # 4. accept per seed
        for seed in range(1, n + 1):
            seed_dir = os.path.join(seed_root, f"seed{seed}")
            info = perf.get(seed, {"rc": None, "elapsed": None})
            log_path = info.get("log") or os.path.join(logs_root, f"seed{seed}.log")
            log_text = _read_tool_log(log_path) if info.get("log") else ""
            expected = seed_expected[seed]
            pre = {
                "xpn_path": expected["xpn"],
                "bin_path": expected["bin"],
                "log_path": log_path if os.path.isfile(log_path) else None,
            }
            if info.get("rc") is None:
                pre["missing_reason"] = "task interrupted or not started"
            elif info.get("rc") != 0:
                pre["vendor_error"] = None
            if info.get("rc") == 0:
                if _log_has_error(log_text):
                    pre["vendor_error"] = "seed log contains vendor error"
                elif not _log_has_done(log_text):
                    pre["missing_reason"] = "seed log is missing completion marker"
            task_tcl = os.path.join(seed_dir, "run_hqprj.tcl")
            c = _record_candidate(
                meta,
                run_manifest["run_id"],
                flow,
                "seed_sweep",
                f"seed{seed}",
                f"seed{seed}",
                seed,
                seed_dir,
                run_dir,
                started,
                process_rc=info.get("rc"),
                log_path=log_path if os.path.isfile(log_path) else None,
                elapsed_s=round(info["elapsed"], 2) if info.get("elapsed") is not None else None,
                precomputed=pre,
                extra_paths={"task_tcl": task_tcl if os.path.isfile(task_tcl) else None},
            )
            candidates.append(c)
        if interrupted:
            raise KeyboardInterrupt
    finally:
        # shared UDB is removed only after all seed children stopped
        try:
            if os.path.exists(udb_path):
                os.remove(udb_path)
        except OSError:
            pass

    run_manifest["candidates"] = candidates
    run_manifest["finished"] = _now()
    run_manifest["duration_s"] = round(time.time() - started, 1)
    # detect external input changes during run
    fp_now, _ = _compute_fingerprint(project, version, flow, run_manifest.get("context"))
    if fp_now != run_manifest.get("fingerprint"):
        run_manifest["status"] = "failed"
        run_manifest["error"] = (
            "project inputs changed during run; results from this round were not published"
        )
        _write_run_manifest(run_dir, run_manifest)
        raise OptError(run_manifest["error"], "input_mismatch")
    status, counts = _run_summary_status(candidates)
    run_manifest["status"] = status
    run_manifest["counts"] = counts
    _write_run_manifest(run_dir, run_manifest)
    return candidates


def run_seed_sweep(
    project,
    n=DEFAULT_SEED_COUNT,
    j=DEFAULT_JOBS,
    flow="main",
    no_dl=False,
    json_mode=False,
    argv=None,
    version=None,
):
    """Run a seed sweep into hq_opt/.work/runs/<run_id>/seed/."""
    if flow not in FLOWS:
        raise OptError(f"unsupported source flow: {flow}", "invalid_args")
    if n < 1 or j < 1:
        raise OptError("-n and -j must be >= 1", "invalid_args")
    if flow not in ("main", "insight", "insight_x"):
        raise OptError(f"unsupported backend combination: seed_sweep + {flow}", "invalid_args")
    project = os.path.abspath(project)
    meta = _project_meta(project)
    if not meta["tc"]:
        raise OptError(
            ".hqprj has no FILE_TC (timing constraints); cannot run seed_sweep", "invalid_input"
        )
    missing_c = [p for p in meta["tc"] + meta["pc"] if not os.path.isfile(p)]
    if missing_c:
        raise OptError(f"constraint file missing: {missing_c[0]}", "invalid_input")
    if meta["missing"]:
        raise OptError(f"source file missing: {meta['missing'][0]}", "invalid_input")
    _preflight_flow(project, flow)
    version_obj, exe = version if version else _resolve_hqfpga()
    opt_root = _opt_root(project)
    os.makedirs(opt_root, exist_ok=True)
    _ensure_owner(opt_root, project)
    with _ProjectLock(opt_root, "seed_sweep"):
        run_id = f"{time.strftime('%Y%m%d_%H%M%S')}_{os.getpid()}_{uuid.uuid4().hex[:6]}"
        run_dir = os.path.join(_runs_root(opt_root), run_id)
        os.makedirs(run_dir, exist_ok=False)
        os.makedirs(os.path.join(run_dir, "logs"), exist_ok=True)
        meta_with_fp = dict(meta)
        run_manifest = {
            "schema": 1,
            "run_id": run_id,
            "source": "seed_sweep",
            "strategy": "seed_sweep",
            "flow": flow,
            "project": project,
            "project_dir": meta["project_dir"],
            "top": meta["top"],
            "die": meta["die"],
            "part": meta["part"],
            "device": meta["part"],
            "meta": meta_with_fp,
            "synthesis": "hqprj2tcl",
            "native_checkpoint": False,
            "note": "This sweep uses the hqprj2tcl synthesis section; results are not -native GUI checkpoints and do not write hq_run/hqprjUI",
            "argv": argv or [],
            "tool": {
                "name": version_obj.get("name"),
                "semver": version_obj.get("semver"),
                "build": version_obj.get("build"),
                "hqfpga": exe,
            },
            "parameters": {
                "n": n,
                "j": j,
                "n_meaning": "number of seeds to try",
                "seed_range": [1, n],
            },
            "created": _now(),
            "status": "running",
            "candidates": [],
        }
        gui_before = _gui_state_snapshot(project)
        run_manifest["gui_state"] = {"before": gui_before, "after": None, "unchanged": None}
        try:
            _run_seed_sweep_inner(
                project, n, j, flow, version_obj, exe, run_dir, run_manifest, no_dl, json_mode
            )
        except KeyboardInterrupt:
            run_manifest["status"] = "cancelled"
            run_manifest["finished"] = _now()
            run_manifest["duration_s"] = round(
                time.time() - run_manifest.get("started_ts", time.time()), 1
            )
            run_manifest["error"] = (
                "interrupted by user; terminated child processes and preserved state"
            )
            run_manifest.setdefault("candidates", [])
            _write_run_manifest(run_dir, run_manifest)
            raise OptError("run cancelled", "cancelled", _manifest_public(run_manifest, opt_root))
        except OptError as exc:
            run_manifest["finished"] = run_manifest.get("finished") or _now()
            run_manifest["duration_s"] = round(
                time.time() - run_manifest.get("started_ts", time.time()), 1
            )
            if run_manifest.get("status") == "running":
                run_manifest["status"] = "failed"
            run_manifest["error"] = run_manifest.get("error") or exc.message
            _write_run_manifest(run_dir, run_manifest)
            if exc.code in ("input_mismatch", "cancelled"):
                raise OptError(exc.message, exc.code, _manifest_public(run_manifest, opt_root))
            error_code = exc.code
        else:
            error_code = None
        if run_manifest.get("status") == "failed" and not run_manifest.get("error"):
            run_manifest["error"] = "run failed"
        if error_code is None and run_manifest.get("status") == "failed":
            error_code = run_manifest.get("error_code")
        gui_after = _gui_state_snapshot(project)
        run_manifest["gui_state"] = {
            "before": gui_before,
            "after": gui_after,
            "unchanged": gui_before == gui_after,
        }
        _write_run_manifest(run_dir, run_manifest)
        try:
            summary = _publish_run(opt_root, run_manifest, meta_with_fp)
        except OptError as exc:
            run_manifest["status"] = "publish_failed"
            run_manifest["error"] = exc.message
            _write_run_manifest(run_dir, run_manifest)
            raise
        status = summary["status"]
        run_log = os.path.join(run_dir, "logs", "opt.log")
        result = {
            "run_id": run_id,
            "summary": summary,
            "run_dir": run_dir,
            "manifest": os.path.join(run_dir, "manifest.json"),
            "opt_root": opt_root,
            "log": run_log,
        }
        if flow != "main":
            result["handoff"] = run_manifest.get("context", {}).get("handoff", "export_only")
            result["handoff_reason"] = run_manifest.get("context", {}).get("handoff_reason")
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                _human_run(result)
            _write_log_lines(run_log, buf.getvalue().splitlines())
        except Exception:
            _write_log_lines(run_log, [summary.get("error") or "seed_sweep finished"])
        ok = status in ("ok", "no_qualified") and not run_manifest.get("error")
        if error_code and error_code != "ok":
            code = error_code
        elif status == "ok":
            code = "ok"
        elif status == "no_qualified":
            code = "no_qualified"
        elif status == "failed":
            code = "failed"
        else:
            code = "partial_failure"
        result.update(
            {"ok": ok, "code": code, "error": run_manifest.get("error") if not ok else None}
        )
        return result


def _manifest_public(manifest, opt_root):
    result = {k: v for k, v in manifest.items() if k not in ("meta",)}
    return result


# ---------------------------------------------------------------------------
# looptdo backend


def _looptdo_parse_results(
    rundir,
    meta,
    run_id,
    flow,
    strategy,
    run_dir,
    since,
    outer_error=None,
    killed_reason=None,
    elapsed_outer=None,
):
    qor = _parse_vendor_list(os.path.join(rundir, "_qor.csv"), "qor")
    ok = _parse_vendor_list(os.path.join(rundir, "_ok.list"), "ok")
    task_ids = set(qor) | set(ok)
    crashed = {}
    if os.path.isdir(rundir):
        for name in os.listdir(rundir):
            full = os.path.join(rundir, name)
            if not os.path.isdir(full):
                continue
            m = re.fullmatch(r"CRASH\.(.+)", name)
            if m:
                crashed[m.group(1)] = full
                task_ids.add(m.group(1))
                continue
            if os.path.isfile(os.path.join(full, "t.tcl")) or re.fullmatch(r"[A-Za-z_]+\d+", name):
                task_ids.add(name)
    rundir_names = set(os.listdir(rundir)) if os.path.isdir(rundir) else set()
    candidates = []
    for tid in sorted(task_ids, key=_natural_key):
        task_dir = os.path.join(rundir, tid)
        if tid in crashed:
            task_dir = crashed[tid]
        job_tcl = os.path.join(task_dir, "t.tcl")
        log_path = os.path.join(task_dir, "hqfpga.log")
        if not os.path.isfile(log_path):
            log_path = os.path.join(task_dir, "_tmp_run_.log")
        # elapsed from job.info/job.done if available
        elapsed = None
        try:
            info = [int(x) for x in open(os.path.join(task_dir, "job.info")).read().split()]
            done = [int(x) for x in open(os.path.join(task_dir, "job.done")).read().split()]
            if info and done and done[0] >= info[-1]:
                elapsed = float(done[0] - info[-1])
        except (OSError, ValueError, IndexError):
            pass
        pre = {
            "default_xpn": os.path.join(task_dir, f"{tid}.xpn"),
            "default_bin": os.path.join(task_dir, f"{tid}.bin"),
            "vendor_qor": qor.get(tid) or ok.get(tid),
        }
        status = None
        reason = ""
        outer_for_task = outer_error
        if outer_for_task:
            status = "tool_failed"
            reason = outer_for_task
        if tid in crashed:
            status, reason = "tool_failed", "vendor marked task crashed/aborted (CRASH)"
            outer_for_task = None
        if status is None and tid not in rundir_names and tid not in crashed:
            pre["missing_reason"] = "task directory missing"
            status, reason = "incomplete", "task directory missing"
        if status is None:
            job_end = os.path.isfile(os.path.join(task_dir, "job.end"))
            job_done = os.path.isfile(os.path.join(task_dir, "job.done"))
            task_log = _read_tool_log(log_path)
            if not job_end or not job_done:
                status, reason = "incomplete", "task incomplete (missing job.done/job.end)"
                pre["missing_reason"] = reason
            elif _log_has_error(task_log):
                status, reason = "tool_failed", "task log contains vendor error"
            elif not _log_has_done(task_log):
                status, reason = "incomplete", "task log is missing completion marker"
                pre["missing_reason"] = reason
        c = _record_candidate(
            meta,
            run_id,
            flow,
            strategy,
            tid,
            tid,
            None,
            task_dir,
            run_dir,
            since,
            process_rc=None,
            log_path=log_path if os.path.isfile(log_path) else None,
            status=status,
            reason=reason,
            extra_paths={"task_tcl": job_tcl if os.path.isfile(job_tcl) else None},
            elapsed_s=elapsed,
            precomputed=pre,
        )
        # attach vendor list metrics when report absent already done; record qor source
        if tid in qor or tid in ok:
            c["vendor_qor"] = qor.get(tid) or ok.get(tid)
        candidates.append(c)
    return candidates


def _stage_looptdo_constraints(files, dest_dir, prefix="c"):
    """Copy SDC/UPC files to ASCII-safe relative names for design.looptdo.

    The vendor design.looptdo argument parser mangles non-ASCII/space paths;
    staging copies next to the working directory keeps the original paths
    untouched while the relative argument stays ASCII-only."""
    os.makedirs(dest_dir, exist_ok=True)
    result = {}
    for key, ext in (("SDC_FILE", ".sdc"), ("UPC_FILE", ".upc")):
        src_list = files.get(key) or []
        names = []
        for idx, src in enumerate(src_list):
            name = f"{prefix}_{key.lower()}_{idx}{ext}"
            rel = os.path.join(os.path.basename(dest_dir), name)
            shutil.copyfile(src, os.path.join(dest_dir, name))
            names.append(rel.replace("\\", "/"))
        if names:
            if len(names) == 1:
                result[key] = "{" + names[0] + "}"
            else:
                result[key] = "{" + " ".join("{" + n + "}" for n in names) + "}"
    return result


def _make_looptdo_script(
    version, exe, source_hqprj, run_dir, logs_root, params, script_name="run.tcl"
):
    meta = _project_meta(source_hqprj)
    looptdo_dir = os.path.join(run_dir, "looptdo")
    os.makedirs(looptdo_dir, exist_ok=True)
    base_tcl = _generate_flow_tcl(version, exe, source_hqprj, looptdo_dir, script_name)
    with open(base_tcl, "r", encoding="gbk", errors="replace") as f:
        text = f.read()
    # keep synthesis section through design.flatten and append looptdo
    lines = text.splitlines(keepends=True)
    kept = []
    found = False
    for ln in lines:
        kept.append(ln)
        if ln.strip().startswith("design.flatten"):
            found = True
            break
    if not found:
        raise OptError(
            "cannot locate end of synthesis section (design.flatten); cannot generate looptdo flow",
            "conversion_failed",
        )
    staged = _stage_looptdo_constraints(
        {"SDC_FILE": meta["tc"], "UPC_FILE": meta["pc"]},
        os.path.join(looptdo_dir, "constraints"),
        prefix="ltd",
    )
    rundir_arg = "."
    cmd = (
        f"design.looptdo -sdc $SDC_FILE -upc $UPC_FILE "
        f"-slack {params['slack']:g} -hold_slack {params['hold_slack']:g} "
        f"-j {params['j']} -n {params['n']} -timeout {params['timeout']} "
        f"-rundir {{{rundir_arg}}}"
    )
    kept.append("\n# Staged ASCII-safe constraint copies for the vendor search\n")
    for key, value in staged.items():
        kept.append(f"set {key} {value}\n")
    kept.append("# Looptdo (randomized packing/placement/routing optimization)\n")
    kept.append(cmd + "\n")
    with open(base_tcl, "w", encoding="gbk", newline="") as f:
        f.writelines(kept)
    return base_tcl, looptdo_dir, cmd


def run_looptdo(
    project,
    n=1,
    j=DEFAULT_JOBS,
    timeout=DEFAULT_LOOPTDO_TIMEOUT,
    max_time=DEFAULT_LOOPTDO_MAX_TIME,
    max_attempts=None,
    slack=0.0,
    hold_slack=0.0,
    flow="main",
    no_dl=False,
    json_mode=False,
    argv=None,
    version=None,
    script_name="run.tcl",
):
    """Run vendor design.looptdo in hq_opt/.work/runs/<run_id>/looptdo/."""
    if n < 1 or j < 1:
        raise OptError("-n and -j must be >= 1", "invalid_args")
    if timeout < 1 or max_time < 1:
        raise OptError("-timeout and -max_time must be positive integers", "invalid_args")
    if max_attempts is not None and max_attempts < 1:
        raise OptError("-max_attempts must be >= 1", "invalid_args")
    if flow not in ("main", "insight", "insight_x"):
        raise OptError(f"unsupported backend combination: looptdo + {flow}", "invalid_args")
    project = os.path.abspath(project)
    meta = _project_meta(project)
    if not meta["tc"]:
        raise OptError(
            ".hqprj has no FILE_TC (timing constraints); cannot run looptdo", "invalid_input"
        )
    missing_c = [p for p in meta["tc"] + meta["pc"] if not os.path.isfile(p)]
    if missing_c:
        raise OptError(f"constraint file missing: {missing_c[0]}", "invalid_output")
    if meta["missing"]:
        raise OptError(f"source file missing: {meta['missing'][0]}", "invalid_input")
    _preflight_flow(project, flow)
    version_obj, exe = version if version else _resolve_hqfpga()
    opt_root = _opt_root(project)
    os.makedirs(opt_root, exist_ok=True)
    _ensure_owner(opt_root, project)
    with _ProjectLock(opt_root, "looptdo"):
        run_id = f"{time.strftime('%Y%m%d_%H%M%S')}_{os.getpid()}_{uuid.uuid4().hex[:6]}"
        run_dir = os.path.join(_runs_root(opt_root), run_id)
        os.makedirs(run_dir, exist_ok=False)
        logs_root = os.path.join(run_dir, "logs")
        os.makedirs(logs_root, exist_ok=True)
        meta_with_fp = dict(meta)
        params = {
            "n": n,
            "j": j,
            "timeout": timeout,
            "max_time": max_time,
            "max_attempts": max_attempts,
            "slack": slack,
            "hold_slack": hold_slack,
            "n_meaning": "number of qualified results to collect",
            "global_limit": max_time,
        }
        run_manifest = {
            "schema": 1,
            "run_id": run_id,
            "source": "looptdo",
            "strategy": "looptdo",
            "flow": flow,
            "project": project,
            "project_dir": meta["project_dir"],
            "top": meta["top"],
            "die": meta["die"],
            "part": meta["part"],
            "device": meta["part"],
            "meta": meta_with_fp,
            "synthesis": "hqprj2tcl",
            "native_checkpoint": False,
            "note": "This search uses the hqprj2tcl synthesis section; results are not -native GUI checkpoints and do not write hq_run/hqprjUI",
            "argv": argv or [],
            "tool": {
                "name": version_obj.get("name"),
                "semver": version_obj.get("semver"),
                "build": version_obj.get("build"),
                "hqfpga": exe,
            },
            "parameters": params,
            "created": _now(),
            "status": "running",
            "candidates": [],
        }
        gui_before = _gui_state_snapshot(project)
        run_manifest["gui_state"] = {"before": gui_before, "after": None, "unchanged": None}
        started = time.time()
        run_manifest["started"] = _now()
        run_manifest["started_ts"] = started
        _write_run_manifest(run_dir, run_manifest)
        outer_log = os.path.join(logs_root, "looptdo.log")
        killed_reason = None
        outer_rc = None
        outer_error = None
        candidates = []
        context = {}
        error_code = None
        skip_publish = False
        try:
            source_hqprj, context = _prepare_context(project, flow, version_obj, run_dir)
            run_manifest["context"] = context
            meta["handoff"] = context.get("handoff", "native_candidate")
            meta["handoff_reason"] = context.get("handoff_reason")
            fp, inputs = _compute_fingerprint(project, version_obj, flow, context)
            run_manifest["fingerprint"] = fp
            run_manifest["inputs"] = inputs
            script, looptdo_dir, looptdo_cmd = _make_looptdo_script(
                version_obj, exe, source_hqprj, run_dir, logs_root, params, script_name=script_name
            )
            run_manifest["command"] = {
                "exe": exe,
                "cwd": looptdo_dir,
                "script": os.path.basename(script),
                "looptdo": looptdo_cmd,
            }
            _write_run_manifest(run_dir, run_manifest)
            # run vendor with wall/attempt cap
            logfh = open(outer_log, "wb")
            try:
                try:
                    proc = subprocess.Popen(
                        [exe, "-cmd", os.path.basename(script)],
                        cwd=looptdo_dir,
                        stdout=logfh,
                        stderr=subprocess.STDOUT,
                    )
                except OSError as exc:
                    raise OptError(f"cannot start hqfpga: {exc}", "tool_missing")
                try:
                    while proc.poll() is None:
                        now = time.time()
                        if now - started > max_time:
                            killed_reason = f"exceeded global runtime limit {max_time}s"
                            _terminate_tree(proc)
                            break
                        if max_attempts is not None:
                            attempts = sum(
                                1
                                for x in os.listdir(looptdo_dir)
                                if os.path.isdir(os.path.join(looptdo_dir, x))
                                and re.fullmatch(r"(?:CRASH\.)?[A-Za-z_]+\d+", x)
                            )
                            if attempts >= max_attempts:
                                killed_reason = f"reached attempt limit {max_attempts}"
                                _terminate_tree(proc)
                                break
                        time.sleep(0.25)
                except KeyboardInterrupt:
                    _terminate_tree(proc)
                    killed_reason = "interrupted by user"
                    raise
                outer_rc = proc.returncode
            finally:
                try:
                    logfh.close()
                except OSError:
                    pass
            outer_text = _read_tool_log(outer_log)
            if killed_reason and killed_reason != "interrupted by user":
                pass  # not a vendor failure; classified via limit_reason
            elif outer_rc != 0:
                outer_error = f"looptdo process exit code {outer_rc}"
            elif _log_has_error(outer_text):
                outer_error = "looptdo log contains vendor error"
            elif not _log_has_done(outer_text):
                outer_error = "looptdo log is missing completion marker"
            candidates = _looptdo_parse_results(
                looptdo_dir,
                meta,
                run_id,
                flow,
                "looptdo",
                run_dir,
                started,
                outer_error=outer_error,
                killed_reason=killed_reason,
            )
            run_manifest["candidates"] = candidates
            run_manifest["finished"] = _now()
            run_manifest["duration_s"] = round(time.time() - started, 1)
            run_manifest["limit_reason"] = killed_reason
            if outer_error:
                run_manifest["status"] = "failed"
                run_manifest["error"] = outer_error
                error_code = "tool_failed"
            else:
                # input change during run
                fp_now, _ = _compute_fingerprint(project, version_obj, flow, context)
                if fp_now != fp:
                    run_manifest["status"] = "failed"
                    run_manifest["error"] = (
                        "project inputs changed during run; results from this round were not published"
                    )
                    error_code = "input_mismatch"
                    skip_publish = True
                else:
                    qualified = [c for c in candidates if c["status"] == "qualified"]
                    if killed_reason:
                        run_manifest["status"] = "partial_failure"
                        run_manifest["error"] = killed_reason
                        error_code = "partial_failure"
                    elif len(qualified) < n:
                        run_manifest["status"] = "partial_failure"
                        run_manifest["error"] = (
                            f"Vendor exited zero but did not complete: expected {n} qualified results, "
                            f"got {len(qualified)}"
                        )
                        error_code = "incomplete"
                    else:
                        counts = _count_statuses(candidates)
                        bad = sum(counts.get(s, 0) for s in _FAIL_STATUSES)
                        total = counts.get("total", 0)
                        if bad:
                            run_manifest["status"] = "failed" if bad == total else "partial_failure"
                            run_manifest["error"] = (
                                "some tasks failed or results are incomplete"
                                if run_manifest["status"] == "partial_failure"
                                else "all tasks failed or results are incomplete"
                            )
                            error_code = (
                                "partial_failure"
                                if run_manifest["status"] == "partial_failure"
                                else "tool_failed"
                            )
                        elif qualified:
                            run_manifest["status"] = "ok"
                        else:
                            run_manifest["status"] = "no_qualified"
            _write_run_manifest(run_dir, run_manifest)
        except KeyboardInterrupt:
            run_manifest["status"] = "cancelled"
            run_manifest["finished"] = _now()
            run_manifest["duration_s"] = round(time.time() - started, 1)
            run_manifest["error"] = (
                "interrupted by user; terminated child processes and preserved state"
            )
            run_manifest.setdefault("candidates", [])
            _write_run_manifest(run_dir, run_manifest)
            raise OptError("run cancelled", "cancelled", _manifest_public(run_manifest, opt_root))
        except OptError as exc:
            run_manifest["finished"] = run_manifest.get("finished") or _now()
            run_manifest["duration_s"] = round(time.time() - started, 1)
            if run_manifest.get("status") == "running":
                run_manifest["status"] = "failed"
            run_manifest["error"] = exc.message
            error_code = exc.code
            if exc.code in ("input_mismatch",):
                skip_publish = True
            _write_run_manifest(run_dir, run_manifest)
        gui_after = _gui_state_snapshot(project)
        run_manifest["gui_state"] = {
            "before": gui_before,
            "after": gui_after,
            "unchanged": gui_before == gui_after,
        }
        _write_run_manifest(run_dir, run_manifest)
        if skip_publish:
            raise OptError(
                run_manifest.get("error") or "run failed",
                error_code or "input_mismatch",
                _manifest_public(run_manifest, opt_root),
            )
        try:
            summary = _publish_run(opt_root, run_manifest, meta_with_fp)
        except OptError as exc:
            run_manifest["status"] = "publish_failed"
            run_manifest["error"] = exc.message
            _write_run_manifest(run_dir, run_manifest)
            raise
        result = {
            "run_id": run_id,
            "summary": summary,
            "run_dir": run_dir,
            "manifest": os.path.join(run_dir, "manifest.json"),
            "opt_root": opt_root,
            "log": outer_log,
            "limit_reason": killed_reason,
        }
        if flow != "main":
            result["handoff"] = context.get("handoff", "export_only")
            result["handoff_reason"] = context.get("handoff_reason")
        status = summary.get("status")
        ok = status in ("ok", "no_qualified") and not run_manifest.get("error")
        if error_code:
            code = error_code
        elif status == "ok":
            code = "ok"
        elif status == "no_qualified":
            code = "no_qualified"
        else:
            code = "partial_failure"
        result.update(
            {"ok": ok, "code": code, "error": run_manifest.get("error") if not ok else None}
        )
        return result


# ---------------------------------------------------------------------------
# public status / list / select / clean / run-xpn helpers


def _load_run_manifest(opt_root, run_id=None):
    runs_root = _runs_root(opt_root)
    if run_id:
        path = os.path.join(runs_root, run_id, "manifest.json")
        data = _load_json(path, None)
        if not isinstance(data, dict):
            raise OptError(f"run record not found: {run_id}", "not_found")
        return data
    if not os.path.isdir(runs_root):
        raise OptError("no run records yet", "not_found")
    dirs = []
    for name in os.listdir(runs_root):
        p = os.path.join(runs_root, name, "manifest.json")
        if os.path.isfile(p):
            dirs.append((os.path.getmtime(p), name, p))
    if not dirs:
        raise OptError("no run records yet", "not_found")
    dirs.sort(reverse=True)
    return _load_json(dirs[0][2], {})


def _load_summary(opt_root):
    return _load_json(os.path.join(opt_root, SUMMARY_JSON), None)


def _read_best_manifest(opt_root, flow="main"):
    return _load_json(os.path.join(_best_dir(opt_root, flow), "manifest.json"), None)


def _lock_info(opt_root):
    path = os.path.join(opt_root, ".work", _LOCK_NAME)
    data = _load_json(path, None)
    if not data:
        return None
    try:
        from .jtag import _pid_alive

        alive = bool(data.get("pid")) and _pid_alive(int(data["pid"]))
    except Exception:
        alive = True
    return {"path": path, "holder": data, "alive": alive}


def status_info(project, run_id=None):
    project = _resolve_project(project)
    opt_root = _opt_root(project)
    out = {
        "project": project,
        "opt_root": opt_root,
        "initialized": os.path.isdir(opt_root),
        "summary": _load_summary(opt_root),
        "best": {},
        "lock": _lock_info(opt_root) if os.path.isdir(opt_root) else None,
        "run": None,
        "stale": None,
    }
    for flow in FLOWS:
        bm = _read_best_manifest(opt_root, flow)
        if bm:
            out["best"][flow] = bm
    if run_id:
        out["run"] = _load_run_manifest(opt_root, run_id)
    elif out["summary"]:
        out["run_id"] = out["summary"].get("run_id")
    if out["summary"]:
        fp = out["summary"].get("fingerprint")
        if fp:
            try:
                version, _ = _resolve_hqfpga()
                flow = out["summary"].get("flow") or "main"
                # only recompute cheap main fingerprint; insight uses stored context
                if flow == "main":
                    fp_now, _ = _compute_fingerprint(project, version, flow, None)
                    out["stale"] = fp_now != fp
            except Exception:
                out["stale"] = None
    return out


def list_info(project, run_id=None):
    project = _resolve_project(project)
    opt_root = _opt_root(project)
    manifest = _load_run_manifest(opt_root, run_id)
    if os.path.normcase(os.path.abspath(manifest.get("project", ""))) != os.path.normcase(
        os.path.abspath(project)
    ):
        raise OptError("run record belongs to another project", "ownership_mismatch")
    return {
        "project": project,
        "run_id": manifest.get("run_id"),
        "flow": manifest.get("flow"),
        "strategy": manifest.get("strategy") or manifest.get("source"),
        "status": manifest.get("status"),
        "started": manifest.get("started"),
        "finished": manifest.get("finished"),
        "duration_s": manifest.get("duration_s"),
        "parameters": manifest.get("parameters"),
        "counts": _count_statuses(manifest.get("candidates", [])),
        "candidates": manifest.get("candidates", []),
        "best": _rank_candidates(manifest.get("candidates", []))[:1] or [],
        "error": manifest.get("error"),
        "run_dir": os.path.join(_runs_root(opt_root), manifest.get("run_id", "")),
    }


def _find_candidate(manifest, candidate):
    cands = manifest.get("candidates", [])
    matches = [
        c for c in cands if c.get("candidate_id") == candidate or c.get("task_id") == candidate
    ]
    if not matches:
        # numeric seed shorthand?
        if re.fullmatch(r"\d+", candidate):
            matches = [c for c in cands if str(c.get("seed")) == candidate]
    if len(matches) != 1:
        raise OptError(
            f"no unique candidate found for {candidate} ({len(matches)} matches)", "not_found"
        )
    return matches[0]


def _verify_candidate(project, opt_root, run_dir, manifest, candidate):
    meta = _project_meta(project)
    run_project = manifest.get("project", "")
    if os.path.normcase(os.path.abspath(run_project)) != os.path.normcase(os.path.abspath(project)):
        raise OptError(
            "candidate belongs to a different project than the current one", "input_mismatch"
        )
    if candidate.get("status") != "qualified":
        raise OptError(
            f"candidate {candidate.get('candidate_id')} has status {candidate.get('status')}; cannot select as best",
            "not_qualified",
        )
    # re-verify artifact hashes (bitstream/xpn/log/report)
    for key in ("bin", "xpn"):
        rel = candidate.get(key)
        if not rel:
            raise OptError(f"candidate is missing {key} path", "invalid_artifact")
        path = os.path.join(run_dir, rel)
        if not _is_within(run_dir, path) or not os.path.isfile(path):
            raise OptError(
                f"candidate {key} does not exist or escapes directory: {rel}", "invalid_artifact"
            )
        want = (candidate.get("hashes") or {}).get(key)
        if want and _sha256(path) != want:
            raise OptError(
                f"candidate {key} hash mismatch (file modified externally)", "hash_mismatch"
            )
    # re-verify other recorded hashes if present
    for key, want in (candidate.get("hashes") or {}).items():
        if key in ("bin", "xpn"):
            continue
        rel = (candidate.get("paths") or {}).get(key)
        if not rel:
            continue
        path = os.path.join(run_dir, rel)
        if not _is_within(run_dir, path) or not os.path.isfile(path):
            raise OptError(f"candidate {key} file missing: {rel}", "invalid_artifact")
        if _sha256(path) != want:
            raise OptError(
                f"candidate {key} hash mismatch (file modified externally)", "hash_mismatch"
            )
    ok_bin, why, _ = _check_bin(os.path.join(run_dir, candidate["bin"]), meta)
    if not ok_bin:
        raise OptError(f"bitstream re-verification failed: {why}", "input_mismatch")
    ok_xpn, why, _ = _check_xpn(os.path.join(run_dir, candidate["xpn"]), meta)
    if not ok_xpn:
        raise OptError(f"XPN re-verification failed: {why}", "input_mismatch")
    # source/constraint fingerprint must still match (if current check possible)
    if manifest.get("fingerprint"):
        try:
            version, _ = _resolve_hqfpga()
            fp_now, _ = _compute_fingerprint(
                project,
                version,
                manifest.get("flow") or "main",
                manifest.get("context") if manifest.get("flow") != "main" else None,
            )
            if fp_now != manifest["fingerprint"]:
                raise OptError(
                    "project source or constraint files changed; cannot select an old sweep candidate",
                    "input_mismatch",
                )
        except OptError:
            raise
        except Exception:
            pass
    return meta


def select_candidate(project, candidate, run_id=None):
    project = _resolve_project(project)
    opt_root = _opt_root(project)
    if not os.path.isdir(opt_root):
        raise OptError("no hq_opt work directory yet", "not_found")
    _ensure_owner(opt_root, project)
    with _ProjectLock(opt_root, "select"):
        # allow run_id:candidate syntax
        if run_id is None and ":" in candidate:
            maybe_run, maybe_cand = candidate.split(":", 1)
            if os.path.isdir(os.path.join(_runs_root(opt_root), maybe_run)):
                run_id, candidate = maybe_run, maybe_cand
        manifest = _load_run_manifest(opt_root, run_id)
        cand = _find_candidate(manifest, candidate)
        meta = _verify_candidate(
            project,
            opt_root,
            os.path.join(_runs_root(opt_root), manifest["run_id"]),
            manifest,
            cand,
        )
        summary = _make_summary(
            manifest,
            previous_best_run_id=(
                (_read_best_manifest(opt_root, manifest.get("flow") or "main")) or {}
            ).get("run_id"),
            retained_best=_read_best_manifest(opt_root, manifest.get("flow") or "main"),
        )
        # rebuild summary with selected candidate as best (ranked best not forced)
        summary["best"] = {
            "run_id": manifest["run_id"],
            "candidate_id": cand.get("candidate_id"),
            "task_id": cand.get("task_id"),
            "seed": cand.get("seed"),
            "flow": cand.get("flow"),
            "strategy": cand.get("strategy"),
            "setup_ps": cand.get("setup_ps"),
            "hold_ps": cand.get("hold_ps"),
            "fmax_mhz": cand.get("fmax_mhz"),
            "status": cand.get("status"),
            "reason": cand.get("reason"),
            "bin": cand.get("bin"),
            "xpn": cand.get("xpn"),
            "hashes": cand.get("hashes"),
            "selected": True,
        }
        summary["best_selected_from_run_id"] = manifest["run_id"]
        run_dir = os.path.join(_runs_root(opt_root), manifest["run_id"])
        c = dict(cand)
        c["_run_dir"] = run_dir
        c["_bin_abs"] = os.path.join(run_dir, cand["bin"])
        c["_xpn_abs"] = os.path.join(run_dir, cand["xpn"])
        meta["fingerprint"] = manifest.get("fingerprint")
        meta["handoff"] = manifest.get("context", {}).get("handoff", "native_candidate")
        meta["handoff_reason"] = manifest.get("context", {}).get("handoff_reason")
        staging, best_stage, _ = _stage_publish(opt_root, summary, c, meta)
        try:
            target = _publish_staged(opt_root, staging, best_stage, manifest.get("flow") or "main")
        except BaseException as exc:
            shutil.rmtree(staging, ignore_errors=True)
            raise OptError(
                f"failed to publish selection; previous best retained: {exc}", "publish_failed"
            )
        shutil.rmtree(staging, ignore_errors=True)
        return {
            "run_id": manifest["run_id"],
            "candidate_id": cand.get("candidate_id"),
            "best_dir": target,
            "best": summary["best"],
            "summary": summary,
            "manifest": os.path.join(target, "manifest.json"),
        }


def clean_history(project, keep=DEFAULT_KEEP_RUNS, dry_run=False):
    project = _resolve_project(project)
    opt_root = _opt_root(project)
    if not os.path.isdir(opt_root):
        return {"keep": keep, "dry_run": dry_run, "runs": [], "deleted": [], "protected": []}
    _ensure_owner(opt_root, project)
    with _ProjectLock(opt_root, "clean"):
        result = prune_history(opt_root, keep=keep, dry_run=dry_run, project=project)
    return result


def resolve_selected_xpn(project, run_id=None, candidate=None, flow=None):
    """Resolve an accepted candidate XPN for -xpn/-eco integration."""
    project = _resolve_project(project)
    opt_root = _opt_root(project)
    if not os.path.isdir(opt_root):
        raise OptError("no hq_opt work directory yet", "not_found")
    if run_id or candidate:
        manifest = _load_run_manifest(opt_root, run_id)
        if candidate:
            cand = _find_candidate(manifest, candidate)
        else:
            ranked = _rank_candidates(manifest.get("candidates", []))
            if not ranked:
                raise OptError("this run has no qualified candidates", "no_qualified")
            cand = ranked[0]
        _verify_candidate(
            project,
            opt_root,
            os.path.join(_runs_root(opt_root), manifest["run_id"]),
            manifest,
            cand,
        )
        xpn_rel = cand.get("xpn")
        run_dir = os.path.join(_runs_root(opt_root), manifest["run_id"])
        source = os.path.join(run_dir, xpn_rel)
        origin = {
            "run_id": manifest["run_id"],
            "task_id": cand.get("task_id"),
            "candidate_id": cand.get("candidate_id"),
            "flow": cand.get("flow"),
            "strategy": cand.get("strategy"),
            "xpn_sha256": _sha256(source),
            "bin_sha256": (cand.get("hashes") or {}).get("bin"),
        }
        return {"path": source, "origin": origin, "candidate": cand, "manifest": manifest}
    # use selected best (prefer main; flow explicit optional)
    flows = [flow] if flow else list(FLOWS)
    for fl in flows:
        bm = _read_best_manifest(opt_root, fl)
        if not bm:
            continue
        bin_path = os.path.join(_best_dir(opt_root, fl), bm["bin"]["file"])
        xpn_path = os.path.join(_best_dir(opt_root, fl), bm["xpn"]["file"])
        # verify copied best hashes and header/device against current project
        if _sha256(bin_path) != bm["bin"].get("sha256"):
            raise OptError(
                "best bitstream hash mismatch (file modified externally)", "hash_mismatch"
            )
        if _sha256(xpn_path) != bm["xpn"].get("sha256"):
            raise OptError("best XPN hash mismatch (file modified externally)", "hash_mismatch")
        meta = _project_meta(project)
        ok_b, why_b, _ = _check_bin(bin_path, meta)
        ok_x, why_x, _ = _check_xpn(xpn_path, meta)
        if not ok_b:
            raise OptError(f"best bitstream re-verification failed: {why_b}", "input_mismatch")
        if not ok_x:
            raise OptError(f"best XPN re-verification failed: {why_x}", "input_mismatch")
        if bm.get("project") and os.path.normcase(
            os.path.abspath(bm["project"])
        ) != os.path.normcase(os.path.abspath(project)):
            raise OptError(
                "best belongs to a different project than the current one", "input_mismatch"
            )
        origin = {
            "run_id": bm.get("run_id"),
            "task_id": bm.get("task_id"),
            "candidate_id": bm.get("candidate_id"),
            "flow": fl,
            "strategy": bm.get("strategy"),
            "xpn_sha256": _sha256(xpn_path),
            "bin_sha256": _sha256(bin_path),
        }
        return {"path": xpn_path, "origin": origin, "best": bm, "best_dir": _best_dir(opt_root, fl)}
    raise OptError("no accepted and selected best candidate yet", "not_found")


# ---------------------------------------------------------------------------
# CLI entry points


def _human_status(info):
    print(f"[OK] Project: {info['project']}")
    if not info["initialized"]:
        print("[i] no hq_opt work directory yet")
        return
    summary = info.get("summary")
    if summary:
        counts = summary.get("counts", {})
        print(
            f"[i] latest completed run: {summary.get('run_id')}  flow={summary.get('flow')} "
            f"strategy={summary.get('strategy')} status={summary.get('status')}"
        )
        print(
            f"    Candidates {counts.get('total', 0)}: qualified {counts.get('qualified', 0)}, "
            f"timing violation {counts.get('timing_violation', 0)}, timing unknown {counts.get('timing_unknown', 0)}, "
            f"incomplete {counts.get('incomplete', 0)}, tool failed {counts.get('tool_failed', 0)}"
        )
        best = summary.get("best")
        if best:
            print(
                f"[best] {best.get('run_id')}:{best.get('candidate_id')} "
                f"setup={best.get('setup_ps')} ps hold={best.get('hold_ps')} ps "
                f"fmax={best.get('fmax_mhz') if best.get('fmax_mhz') is not None else 'null'} MHz"
            )
        else:
            prev = summary.get("previous_best_run_id")
            print(
                "[i] no qualified candidates in this run, best=null"
                + (f"; retained previous best (run_id={prev})" if prev else "")
            )
        if info.get("stale"):
            print(
                "[WARN] project inputs changed; recent-run candidates require rescan, and selection will refuse stale results"
            )
    else:
        print("[i] no published summary yet")
    for flow, bm in (info.get("best") or {}).items():
        print(
            f"[best:{flow}] run={bm.get('run_id')} candidate={bm.get('candidate_id')} "
            f"setup={bm.get('setup_ps')} ps hold={bm.get('hold_ps')} ps"
        )
    if info.get("lock") and info["lock"].get("alive"):
        print(f"[WARN] hq_opt lock is held: {info['lock']['holder']}")
    print(
        "[i] Definitions: setup/hold in ps (worst across all reported paths/clocks); Fmax in MHz for reference only, null if missing."
    )


def _human_list(info):
    print(
        f"[OK] {info['run_id']}  flow={info['flow']} strategy={info['strategy']} "
        f"status={info['status']}"
    )
    for c in info.get("candidates", []):
        setup = "?" if c.get("setup_ps") is None else c.get("setup_ps")
        hold = "?" if c.get("hold_ps") is None else c.get("hold_ps")
        fmax = "null" if c.get("fmax_mhz") is None else f"{c['fmax_mhz']:.2f}"
        print(
            f"  {c.get('candidate_id'):>8}  {c.get('status'):<17} setup={setup} ps "
            f"hold={hold} ps fmax={fmax} MHz  {c.get('reason') or ''}"
        )
    print(
        "[i] Definitions: setup/hold in ps (minimum across paths/multiple clocks); Fmax in MHz for reference only, null if missing."
    )


def _human_select(res):
    b = res["best"]
    print(f"[OK] Selected {res['run_id']}:{res['candidate_id']} -> {res['best_dir']}")
    print(
        f"[best] setup={b.get('setup_ps')} ps hold={b.get('hold_ps')} ps "
        f"fmax={b.get('fmax_mhz') if b.get('fmax_mhz') is not None else 'null'} MHz"
    )


def _human_clean(res):
    verb = "preview clean" if res["dry_run"] else "clean"
    print(f"[OK] {verb}: keeping the most recent {res['keep']} batches")
    for r in res.get("runs", []):
        action = r.get("action")
        print(f"  [{action}] {r.get('run_id')} status={r.get('status')} {r.get('reason')}")


def _emit_machine(obj):
    print(json.dumps(obj, ensure_ascii=False))


def _machine_response(ok, code, result=None, log=None, error=None):
    obj = {"ok": ok, "code": code, "result": result, "log": log}
    if error is not None:
        obj["error"] = error
    return obj


def _invocation_log(opt_root, name):
    d = os.path.join(opt_root, ".work", "logs")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"{name}_{time.strftime('%Y%m%d_%H%M%S')}_{os.getpid()}.log")
    try:
        open(path, "ab").close()
    except OSError:
        return None
    return path


def _write_log_lines(log_path, lines):
    if log_path:
        try:
            with open(log_path, "a", encoding="utf-8", errors="replace") as f:
                f.write("\n".join(lines) + "\n")
        except OSError:
            pass


def _parse_common_project_arg(args, allow_positional=True):
    positionals = []
    for a in args:
        if not a.startswith("-") and (a.lower().endswith(".hqprj") or os.path.isdir(a)):
            positionals.append(a)
    if not positionals:
        return None, args
    project = positionals[0]
    rest = list(args)
    rest.remove(project)
    return project, rest


def command_seed_sweep(args):
    """CLI handler for -seed_sweep (kept as the existing entry point)."""
    json_mode = "--json" in args
    clean_args = [a for a in args if a != "--json"]
    project = None
    n, j = DEFAULT_SEED_COUNT, DEFAULT_JOBS
    flow = "main"
    no_dl = False
    dl = False
    i = 0
    try:
        while i < len(clean_args):
            a = clean_args[i]
            if a in ("-n", "-j"):
                if i + 1 >= len(clean_args):
                    raise OptError(f"{a} requires an argument", "invalid_args")
                try:
                    val = int(clean_args[i + 1])
                except ValueError:
                    raise OptError(f"{a} requires an integer: {clean_args[i + 1]}", "invalid_args")
                if a == "-n":
                    n = val
                else:
                    j = val
                i += 2
            elif a == "-ins":
                if flow != "main":
                    raise OptError("-ins and -ins_x cannot be used together", "invalid_args")
                flow = "insight"
                i += 1
            elif a == "-ins_x":
                if flow != "main":
                    raise OptError("-ins and -ins_x cannot be used together", "invalid_args")
                flow = "insight_x"
                i += 1
            elif a == "-no_dl":
                no_dl = True
                i += 1
            elif a == "-dl":
                dl = True
                i += 1
            elif a.startswith("-"):
                raise OptError(f"unknown -seed_sweep option: {a}", "invalid_args")
            elif project is None:
                project = a
                i += 1
            else:
                raise OptError(f"unexpected argument: {a}", "invalid_args")
        if n < 1 or j < 1:
            raise OptError("-n and -j must be >= 1", "invalid_args")
        project = _resolve_project(project)
        opt_root = _opt_root(project)
        log_path = _invocation_log(opt_root, "seed_sweep")
        capture = io.StringIO() if json_mode else None
        if json_mode:
            with contextlib.redirect_stdout(capture):
                result = run_seed_sweep(
                    project, n=n, j=j, flow=flow, no_dl=no_dl, json_mode=json_mode, argv=args
                )
        else:
            result = run_seed_sweep(
                project, n=n, j=j, flow=flow, no_dl=no_dl, json_mode=json_mode, argv=args
            )
        _write_log_lines(log_path, capture.getvalue().splitlines() if capture else [])
        if dl and not no_dl:
            from .downloader import spawn_gui_detached

            spawn_gui_detached(cwd=os.path.dirname(project))
        ok = bool(result.get("ok"))
        code = result.get("code") or ("ok" if ok else "partial_failure")
        error = result.get("error")
        if json_mode:
            _emit_machine(_machine_response(ok, code, result, result.get("log") or log_path, error))
        else:
            _human_run(result)
        return 0 if ok else 1
    except OptError as exc:
        if json_mode:
            _emit_machine(
                _machine_response(
                    False,
                    exc.code,
                    exc.result,
                    log_path if "log_path" in locals() else None,
                    exc.message,
                )
            )
        else:
            print(f"Error: {exc.message}")
        return 1


def _human_run(result):
    summary = result["summary"]
    counts = summary.get("counts", {})
    print(
        f"[OK] Batch {summary.get('run_id')}  flow={summary.get('flow')} "
        f"strategy={summary.get('strategy')} status={summary.get('status')}"
    )
    print(
        f"     Candidates {counts.get('total', 0)}: qualified {counts.get('qualified', 0)}, "
        f"timing violation {counts.get('timing_violation', 0)}, timing unknown {counts.get('timing_unknown', 0)}, "
        f"incomplete {counts.get('incomplete', 0)}, tool failed {counts.get('tool_failed', 0)}"
    )
    best = summary.get("best")
    if best:
        print(
            f"[best] {best.get('candidate_id')} setup={best.get('setup_ps')} ps "
            f"hold={best.get('hold_ps')} ps "
            f"fmax={best.get('fmax_mhz') if best.get('fmax_mhz') is not None else 'null'} MHz"
        )
    else:
        prev = summary.get("previous_best_run_id")
        print(
            "[i] no qualified candidates in this run, best=null"
            + (f"; retained previous best (run_id={prev})" if prev else "")
        )
    if summary.get("error"):
        print(f"[FAIL] {summary.get('error')}")
    for c in summary.get("candidates", []):
        setup = "?" if c.get("setup_ps") is None else c.get("setup_ps")
        hold = "?" if c.get("hold_ps") is None else c.get("hold_ps")
        fmax = "null" if c.get("fmax_mhz") is None else f"{c['fmax_mhz']:.2f}"
        print(
            f"  {c.get('candidate_id'):>8} {c.get('status'):<17} setup={setup} ps "
            f"hold={hold} ps fmax={fmax} MHz  {c.get('reason') or ''}"
        )
    print(f"[i] Summary: {os.path.join(result.get('opt_root', ''), SUMMARY_JSON)} / {SUMMARY_CSV}")
    print(f"[i] Log: {result.get('log')}")
    if result.get("handoff") == "export_only":
        print(f"[i] Limitation: {result.get('handoff_reason')}")
    print(
        "[i] Definitions: setup/hold in ps (minimum across paths/multiple clocks); Fmax in MHz for reference only, null if missing."
    )


def _scan_looptdo_opts(args):
    opts = {
        "project": None,
        "n": DEFAULT_LOOPTDO_COUNT,
        "j": DEFAULT_JOBS,
        "timeout": DEFAULT_LOOPTDO_TIMEOUT,
        "max_time": DEFAULT_LOOPTDO_MAX_TIME,
        "max_attempts": None,
        "slack": 0.0,
        "hold_slack": 0.0,
        "flow": "main",
        "no_dl": False,
        "dl": False,
        "json": False,
        "output": None,
        "looptdo": False,
    }
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--json":
            opts["json"] = True
            i += 1
        elif a == "-looptdo":
            opts["looptdo"] = True
            i += 1
        elif a == "-bin_only":
            raise OptError("-looptdo and -bin_only cannot be used together", "invalid_args")
        elif a == "-ins":
            if opts["flow"] != "main":
                raise OptError("-ins and -ins_x cannot be used together", "invalid_args")
            opts["flow"] = "insight"
            i += 1
        elif a == "-ins_x":
            if opts["flow"] != "main":
                raise OptError("-ins and -ins_x cannot be used together", "invalid_args")
            opts["flow"] = "insight_x"
            i += 1
        elif a == "-no_dl":
            opts["no_dl"] = True
            i += 1
        elif a == "-dl":
            opts["dl"] = True
            i += 1
        elif a in (
            "-n",
            "-j",
            "-timeout",
            "-max_time",
            "-max_attempts",
            "-slack",
            "-hold_slack",
            "-o",
        ):
            if i + 1 >= len(args):
                raise OptError(f"{a} requires an argument", "invalid_args")
            val = args[i + 1]
            if a == "-o":
                opts["output"] = val
            elif a in ("-slack", "-hold_slack"):
                try:
                    opts[a[1:]] = float(val)
                except ValueError:
                    raise OptError(f"{a} requires a number: {val}", "invalid_args")
            else:
                try:
                    iv = int(val)
                except ValueError:
                    raise OptError(f"{a} requires an integer: {val}", "invalid_args")
                if a == "-max_attempts":
                    opts["max_attempts"] = iv
                else:
                    opts[a[1:].replace("-", "_")] = iv
            i += 2
        elif a == "--hook" or a == "--hook-file":
            # accepted for compatibility but no dedicated hook support in looptdo backend
            if i + 1 >= len(args):
                raise OptError(f"{a} requires an argument", "invalid_args")
            i += 2
        elif a.startswith("-"):
            raise OptError(f"unknown looptdo option: {a}", "invalid_args")
        elif opts["project"] is None:
            opts["project"] = a
            i += 1
        else:
            raise OptError(f"unexpected argument: {a}", "invalid_args")
    if opts["n"] < 1 or opts["j"] < 1:
        raise OptError("-n and -j must be >= 1", "invalid_args")
    if opts["timeout"] < 1 or opts["max_time"] < 1:
        raise OptError("-timeout and -max_time must be positive integers", "invalid_args")
    return opts


def command_looptdo_build(args):
    json_mode = "--json" in args
    log_path = None
    try:
        opts = _scan_looptdo_opts(args)
        project = _resolve_project(opts["project"])
        opt_root = _opt_root(project)
        log_path = _invocation_log(opt_root, "looptdo")
        capture = io.StringIO() if json_mode else None
        if json_mode:
            with contextlib.redirect_stdout(capture):
                result = run_looptdo(
                    project,
                    n=opts["n"],
                    j=opts["j"],
                    timeout=opts["timeout"],
                    max_time=opts["max_time"],
                    max_attempts=opts["max_attempts"],
                    slack=opts["slack"],
                    hold_slack=opts["hold_slack"],
                    flow=opts["flow"],
                    no_dl=opts["no_dl"],
                    json_mode=json_mode,
                    argv=args,
                    script_name=os.path.basename(opts["output"] or "run.tcl"),
                )
        else:
            result = run_looptdo(
                project,
                n=opts["n"],
                j=opts["j"],
                timeout=opts["timeout"],
                max_time=opts["max_time"],
                max_attempts=opts["max_attempts"],
                slack=opts["slack"],
                hold_slack=opts["hold_slack"],
                flow=opts["flow"],
                no_dl=opts["no_dl"],
                json_mode=json_mode,
                argv=args,
                script_name=os.path.basename(opts["output"] or "run.tcl"),
            )
        _write_log_lines(log_path, capture.getvalue().splitlines() if capture else [])
        if opts["dl"] and not opts["no_dl"]:
            from .downloader import spawn_gui_detached

            spawn_gui_detached(cwd=os.path.dirname(project))
        ok = bool(result.get("ok"))
        code = result.get("code") or ("ok" if ok else "partial_failure")
        error = result.get("error")
        if json_mode:
            _emit_machine(_machine_response(ok, code, result, result.get("log") or log_path, error))
        else:
            _human_run(result)
        return 0 if ok else 1
    except OptError as exc:
        if json_mode:
            _emit_machine(_machine_response(False, exc.code, exc.result, log_path, exc.message))
        else:
            print(f"Error: {exc.message}")
        return 1


def command_opt(args):
    """CLI handler for -opt status|list|select|clean."""
    if not args or args[0] in ("-h", "--help"):
        print(
            "Usage: hqbuddy -opt <status|list|select <candidate>|clean> [<project.hqprj>] "
            "[--run <run_id>] [--json] [--keep N] [--dry-run]"
        )
        return 0
    json_mode = "--json" in args
    clean_args = [a for a in args if a != "--json"]
    command = clean_args.pop(0)
    if command not in ("status", "list", "select", "clean"):
        msg = f"unknown -opt subcommand: {command}"
        if json_mode:
            _emit_machine(_machine_response(False, "invalid_args", None, None, msg))
        else:
            print(f"Error: {msg}")
        return 1
    run_id = None
    keep = DEFAULT_KEEP_RUNS
    dry_run = False
    project_arg = None
    candidate = None
    try:
        i = 0
        rest = list(clean_args)
        while i < len(rest):
            a = rest[i]
            if a == "--run":
                if i + 1 >= len(rest):
                    raise OptError("--run requires run_id", "invalid_args")
                run_id = rest[i + 1]
                i += 2
            elif a == "--keep":
                if i + 1 >= len(rest):
                    raise OptError("--keep requires an integer", "invalid_args")
                try:
                    keep = int(rest[i + 1])
                except ValueError:
                    raise OptError("--keep requires an integer", "invalid_args")
                if keep < 0:
                    raise OptError("--keep cannot be negative", "invalid_args")
                i += 2
            elif a == "--dry-run":
                dry_run = True
                i += 1
            elif a == "--project":
                if i + 1 >= len(rest):
                    raise OptError("--project requires a path", "invalid_args")
                project_arg = rest[i + 1]
                i += 2
            elif a.startswith("-"):
                raise OptError(f"unknown -opt option: {a}", "invalid_args")
            elif command == "select" and candidate is None:
                candidate = a
                i += 1
            elif project_arg is None:
                project_arg = a
                i += 1
            else:
                raise OptError(f"unexpected argument: {a}", "invalid_args")
        if command == "select" and not candidate:
            raise OptError("candidate ID required: -opt select <candidate>", "invalid_args")
        project = _resolve_project(project_arg)
        opt_root = _opt_root(project)
        log_path = _invocation_log(opt_root, f"opt_{command}") if os.path.isdir(opt_root) else None
        capture = io.StringIO() if json_mode else None

        def _do():
            if command == "status":
                return status_info(project, run_id)
            if command == "list":
                return list_info(project, run_id)
            if command == "select":
                return select_candidate(project, candidate, run_id)
            return clean_history(project, keep=keep, dry_run=dry_run)

        if json_mode:
            with contextlib.redirect_stdout(capture):
                result = _do()
            _write_log_lines(log_path, capture.getvalue().splitlines())
            _emit_machine(_machine_response(True, "ok", result, log_path))
        else:
            result = _do()
            if command == "status":
                _human_status(result)
            elif command == "list":
                _human_list(result)
            elif command == "select":
                _human_select(result)
            else:
                _human_clean(result)
        return 0
    except OptError as exc:
        if json_mode:
            _emit_machine(_machine_response(False, exc.code, exc.result, None, exc.message))
        else:
            print(f"Error: {exc.message}")
        return 1
    except (OSError, ValueError, KeyError, TypeError) as exc:
        if json_mode:
            _emit_machine(_machine_response(False, "opt_error", None, None, str(exc)))
        else:
            print(f"Error: {exc}")
        return 1
