"""Build manifest for the instrumented implementation flow.

A single-run build manifest fingerprints EVERY input the instrumented build
depends on: .hqprj build-relevant fields (volatile GUI bookkeeping excluded),
enabled source files in order with content hashes, include-dir contents,
generated-IP (.hqip) dependencies, device identity, tool identity, the probe
selection, storage parameters and the .ddf content.  `-insight -run` compares
the current inputs against the manifest of the last successful build and
re-instruments when anything changed, so stale instrumentation can no longer
be implemented silently (P0-A1).

The manifest also records the accepted outputs (bin path + sha256, per-stage
status, timing verdict) so `-insight -program` and `-insight -capture` can
verify they are operating on exactly the accepted build.
"""

import hashlib
import json
import os
import re
from pathlib import Path

from . import projectfile
from .hqprj_parser import parse_hqprj

MANIFEST_NAME = ".build_manifest.json"
CONSTRAINT_CONTENT = "Constraint file content changed: "
_INCLUDE = re.compile(rb'^\s*`include\s*"([^"]+)"')

# .hqprj lines excluded from the project fingerprint: volatile bookkeeping
# the GUI rewrites without any build-relevant meaning (mtimes, flow state).
_VOLATILE_KEYS = {"FILE_TIME", "FILE_TIME_CST", "STEP_CURR", "STEP_STATUS"}

# directories never scanned for IP deps (build artifacts, not design inputs)
_IP_SCAN_SKIP_DIRS = {"hqins_x", "hqins_run", "hq_run", "seed_sweep", "seed_sweep_ins", "hq_opt"}


def _sha256(path: str) -> str | None:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _fentry(path: str) -> dict:
    return {
        "path": path.replace(os.sep, "/"),
        "size": os.path.getsize(path),
        "sha256": _sha256(path),
    }


def _hqprj_fingerprint(hqprj: str, *, shadow=False) -> str:
    """Hash of build-relevant .hqprj content (volatile lines dropped)."""
    lines = []
    for ln in projectfile.read_lines(hqprj):
        key = ln.split("=", 1)[0].strip() if "=" in ln else ""
        if key in _VOLATILE_KEYS or (shadow and key == "OUT_DIR"):
            continue
        lines.append(ln.rstrip("\r\n"))
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def _dir_files(d: str) -> list:
    out = []
    for base, _dirs, files in os.walk(d):
        for f in files:
            out.append(os.path.join(base, f))
    return sorted(out)


def _expanded_inputs(proj, prj):
    """Track vendor-expanded inputs and local literal includes even before refresh."""
    work = Path(proj["work_dir"])
    listing = Path(proj["hqins_dir"]) / "hq_srcfile.f"
    sources = {Path(p) for p in prj["sources"]}
    found = set()
    if listing.is_file():
        for line in projectfile.read_lines(str(listing)):
            name = line.strip()
            if not name:
                continue
            for prefix in ("$WORK_DIR$", "$WORK_DIR"):
                if name.startswith(prefix):
                    name = name[len(prefix) :].lstrip("/\\")
                    break
            found.add(Path(os.path.normpath(work / name)))

    # A vendor list may be absent or outdated after source edits. Track
    # quoted includes relative to their parent, RTL_9 and the project root.
    pending = list(sources | found)
    seen = set()
    while pending:
        path = pending.pop()
        if not path.is_file():
            continue
        resolved = path.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        if path.suffix.lower() in {".vhd", ".vhdl", ".hqip"}:
            continue
        with path.open("rb") as stream:
            for line in stream:
                if b"`include" not in line:
                    continue
                match = _INCLUDE.match(line)
                if not match:
                    continue
                raw = match[1]
                name = raw.decode(projectfile.encoding(raw))
                for root in (path.parent, prj["include_dir"], work):
                    if not root:
                        continue
                    child = Path(os.path.normpath(Path(root) / name))
                    if child.is_file():
                        if child not in found:
                            found.add(child)
                            pending.append(child)
                        break
    return sorted(found - sources)


def compute_inputs(
    proj: dict, version: dict, probes: list, storage: dict, *, shadow: bool = False
) -> dict:
    """Fingerprint every build input.

    probes: ordered [{name, module, msb, lsb, sample_type, clk}] from the
    .hqins selection (caller collects via insight helpers).
    storage: {depth, windows, offset, level} from .hqins sections.
    """
    prj = parse_hqprj(proj["hqprj"])

    sources = [_fentry(p) for p in prj["sources"] if os.path.isfile(p)]
    missing = [p for p in prj["sources"] if not os.path.isfile(p)]

    includes = []
    if prj["include_dir"] and os.path.isdir(prj["include_dir"]):
        includes = [_fentry(p) for p in _dir_files(prj["include_dir"])]
    if proj.get("hqins_dir") and not shadow:
        known = {Path(entry["path"]) for entry in includes}
        for path in _expanded_inputs(proj, prj):
            if path not in known:
                if path.is_file():
                    includes.append(_fentry(str(path)))
                else:
                    missing.append(path.as_posix())

    # generated-IP dependencies: every .hqip under the project tree except
    # build/flow output directories
    ip_deps = []
    for base, dirs, files in os.walk(proj["work_dir"]):
        dirs[:] = [d for d in dirs if d not in _IP_SCAN_SKIP_DIRS]
        for f in files:
            if f.endswith(".hqip"):
                ip_deps.append(_fentry(os.path.join(base, f)))
    ip_deps.sort(key=lambda e: e["path"])

    hqfpga_exe = version.get("hqfpga_path", "")
    tool = {
        "name": version.get("name"),
        "semver": version.get("semver"),
        "build": version.get("build"),
        "exe_mtime": os.path.getmtime(hqfpga_exe) if os.path.isfile(hqfpga_exe) else None,
    }

    # constraints fingerprint (main-mode VLA builds carry no insight ddf)
    constraints = [_fentry(f) for f in (prj["tc"] + prj["pc"]) if os.path.isfile(f)]

    ddf_sha = _sha256(proj["ddf"]) if proj.get("ddf") and os.path.isfile(proj["ddf"]) else None

    return {
        "project": _hqprj_fingerprint(proj["hqprj"], shadow=shadow),
        "sources": sources,
        "missing_sources": missing,
        "includes": includes,
        "ip_deps": ip_deps,
        "constraints": constraints,
        "device": {
            "family": prj["family"],
            "die": prj["die"],
            "package": prj["fields"].get("PACKAGES", ""),
            "speed": prj["fields"].get("SPEEDS", ""),
            "condition": prj["fields"].get("CONDITION", ""),
        },
        "tool": tool,
        "probes": probes,
        "storage": storage,
        "ddf": ddf_sha,
    }


def manifest_path(proj: dict) -> str:
    return os.path.join(proj["hqins_dir"], "hq_import", MANIFEST_NAME)


def load(proj: dict) -> dict | None:
    path = manifest_path(proj)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def save(proj: dict, manifest: dict) -> str:
    path = manifest_path(proj)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
    return path


def new_build_id() -> str:
    import time

    return time.strftime("%Y%m%d_%H%M%S")


def inputs_match(old: dict | None, new: dict) -> tuple:
    """Compare current inputs against a manifest.  Returns (fresh, diffs)
    where diffs is a list of human-readable change descriptions."""
    if old is None or "inputs" not in old:
        return False, ["No previous build manifest"]
    old = old["inputs"]

    diffs: list = []

    def entry_map(entries):
        # older manifests recorded double-slash $WORK_DIR expansions —
        # normalize keys or a copied project shows up as a remove+add pair
        # of the same file (R7-D3)
        return {os.path.normpath(e["path"]).replace(os.sep, "/"): e for e in entries}

    # sources: order matters (file list order affects elaboration)
    if old.get("project") != new["project"]:
        diffs.append("Project configuration (.hqprj fields)")

    # path keys normalized: older manifests recorded double-slash $WORK_DIR
    # expansions which would read as remove+add of the same file (R7-D3)
    os_ = [
        {**e, "path": os.path.normpath(e["path"]).replace(os.sep, "/")}
        for e in old.get("sources", [])
    ]
    ns_ = [{**e, "path": os.path.normpath(e["path"]).replace(os.sep, "/")} for e in new["sources"]]
    if [e["path"] for e in os_] != [e["path"] for e in ns_]:
        oldp, newp = {e["path"] for e in os_}, {e["path"] for e in ns_}
        removed, added = sorted(oldp - newp), sorted(newp - oldp)
        if removed:
            diffs.append("Removed source files: " + ", ".join(os.path.basename(p) for p in removed))
        if added:
            diffs.append("Added source files: " + ", ".join(os.path.basename(p) for p in added))
    else:
        changed = [b["path"] for a, b in zip(os_, ns_) if a["sha256"] != b["sha256"]]
        if changed:
            diffs.append(
                "Modified source files: " + ", ".join(os.path.basename(p) for p in changed)
            )

    if sorted(old.get("missing_sources", [])) != sorted(new["missing_sources"]):
        diffs.append("Missing source file set changed")

    a, b = entry_map(old.get("includes", [])), entry_map(new["includes"])
    paths_a, paths_b = set(a), set(b)
    if paths_a != paths_b:
        diffs.append(
            "Include directory set changed: "
            f"+{sorted(paths_b - paths_a) or '-'} / -{sorted(paths_a - paths_b) or '-'}"
        )
    else:
        chg = [p for p in paths_a if a[p]["sha256"] != b[p]["sha256"]]
        if chg:
            diffs.append("Include content changed: " + ", ".join(os.path.basename(p) for p in chg))

    a, b = entry_map(old.get("ip_deps", [])), entry_map(new["ip_deps"])
    if set(a) != set(b):
        diffs.append("IP dependencies changed (.hqip)")
    else:
        chg = [p for p in a if a[p]["sha256"] != b[p]["sha256"]]
        if chg:
            diffs.append("IP content changed: " + ", ".join(os.path.basename(p) for p in chg))

    a, b = entry_map(old.get("constraints", [])), entry_map(new["constraints"])
    if set(a) != set(b):
        diffs.append("Constraint file set changed (SDC/UPC)")
    else:
        chg = [p for p in a if a[p]["sha256"] != b[p]["sha256"]]
        if chg:
            diffs.append(CONSTRAINT_CONTENT + ", ".join(os.path.basename(p) for p in chg))

    if old.get("device") != new["device"]:
        diffs.append("Device (family/die/package/speed)")
    if old.get("tool") != new["tool"]:
        diffs.append("Tool version")
    if old.get("probes") != new["probes"]:
        diffs.append("Probe selection")
    if old.get("storage") != new["storage"]:
        diffs.append("Sampling parameters (depth/windows/offset/level)")
    if old.get("ddf") != new["ddf"]:
        diffs.append(".ddf content")

    return (not diffs), diffs
