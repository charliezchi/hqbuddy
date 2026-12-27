"""Bounded HqFpga installation discovery and deterministic version selection.

Discovery only checks configured scan roots plus a small set of system clues
(PATH-derived installs, fixed drive roots and a few common parent directories).
Each root is scanned one level deep for ``hqv*_xist_*_win64`` directories with
a bounded timeout.  Nothing is ever executed during discovery and no cache or
configuration file is written by read-only operations.
"""

from __future__ import annotations

import os
import re
import sys
import threading
from pathlib import Path
from typing import Any, Optional

from . import config as config_mod
from .utils import parse_version_info, version_sort_key

_COMPONENT_PATHS = {
    "has_hqfpga": ("build", "win_x64", "bin", "hqfpga.exe"),
    "has_hqui": ("build", "win_x64", "hqui", "hqui.exe"),
    "has_hqdnload": ("build", "hqdnload", "hqdnload.exe"),
    "has_cable": ("build", "hqdnload", "cable.exe"),
}
_PATH_KEYS = {
    "has_hqfpga": "hqfpga_path",
    "has_hqui": "hqui_path",
    "has_hqdnload": "hqdnload_path",
    "has_cable": "cable_path",
}
_WILDCARD_RE = re.compile(r"[*?]")
_SCAN_TIMEOUT_SECONDS = 2.0


def _version_dict(dir_path: str, dir_name: str, source: str) -> Optional[dict]:
    info = parse_version_info(dir_name)
    if info is None:
        return None
    main_ver, semver, build = info
    result: dict[str, Any] = {
        "name": dir_name,
        "path": os.path.normpath(os.path.abspath(dir_path)),
        "main_ver": main_ver,
        "semver": semver,
        "build": build,
        "source": source,
    }
    root = result["path"]
    for key, parts in _COMPONENT_PATHS.items():
        full = os.path.join(root, *parts)
        result[key] = os.path.isfile(full)
        result[_PATH_KEYS[key]] = full
    doc_chs = os.path.join(root, "doc", "hqfpga_um_chs.pdf")
    doc_eng = os.path.join(root, "doc", "hqfpga_um_eng.pdf")
    result.update(
        {
            "doc_dir": os.path.join(root, "doc"),
            "has_doc_chs": os.path.isfile(doc_chs),
            "has_doc_eng": os.path.isfile(doc_eng),
            "doc_chs_path": doc_chs,
            "doc_eng_path": doc_eng,
            "samples_dir": os.path.join(root, "samples"),
        }
    )
    return result


def _sort_candidates(versions: list[dict]) -> list[dict]:
    by_path = sorted(versions, key=lambda item: os.path.normcase(os.path.normpath(item["path"])))
    # Preserve all candidates for scan/use, but rank configured roots above
    # automatic discovery even when the latter finds a newer build.
    return sorted(
        by_path,
        key=lambda item: (item["source"] == "scan_path", version_sort_key(item)),
        reverse=True,
    )


def find_versions_in_root(root_dir: str, source: str = "scan_path") -> list[dict]:
    """Scan one directory (one level) for HqFpga version-named installations."""
    versions: list[dict] = []
    if not os.path.isdir(root_dir):
        return versions
    with os.scandir(root_dir) as entries:
        for entry in entries:
            if not entry.is_dir(follow_symlinks=False):
                continue
            name = entry.name
            if not (name.startswith("hqv") and name.endswith("_win64")):
                continue
            item = _version_dict(entry.path, name, source)
            if item is not None:
                versions.append(item)
    return _sort_candidates(versions)


def candidate_from_dir(path: str, source: str = "selected_path") -> Optional[dict]:
    """Validate a single directory as a version-named HqFpga installation."""
    if not path:
        return None
    normalized = os.path.normpath(os.path.abspath(os.path.expanduser(path)))
    if not os.path.isdir(normalized):
        return None
    return _version_dict(normalized, os.path.basename(normalized), source)


def public_candidate(item: dict) -> dict:
    """Return the JSON-safe public view of a candidate."""
    return {
        "path": item.get("path"),
        "name": item.get("name"),
        "source": item.get("source", ""),
        "main_ver": item.get("main_ver"),
        "semver": item.get("semver"),
        "build": item.get("build"),
        "valid": bool(item.get("has_hqfpga")),
        "components": {
            "hqfpga": bool(item.get("has_hqfpga")),
            "hqui": bool(item.get("has_hqui")),
            "hqdnload": bool(item.get("has_hqdnload")),
            "cable": bool(item.get("has_cable")),
            "doc_chs": bool(item.get("has_doc_chs")),
            "doc_eng": bool(item.get("has_doc_eng")),
        },
    }


def _fixed_drive_roots() -> list[Path]:
    """Return fixed local drive roots, system drive first, on Windows."""
    if sys.platform != "win32":
        return []
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        buffer = ctypes.create_unicode_buffer(512)
        length = kernel32.GetLogicalDriveStringsW(len(buffer), buffer)
        if length >= len(buffer):
            buffer = ctypes.create_unicode_buffer(length)
            length = kernel32.GetLogicalDriveStringsW(len(buffer), buffer)
        if not length or length >= len(buffer):
            return []
        # MULTI_SZ contains embedded NULs. The .value accessor stops at the first.
        drives = [part for part in buffer[:length].split("\x00") if part]
        fixed = []
        for drive in drives:
            if kernel32.GetDriveTypeW(drive) == 3:  # DRIVE_FIXED
                fixed.append(drive)
        system_drive = os.environ.get("SystemDrive", "C:").upper()
        fixed.sort(key=lambda d: (d.upper().rstrip("\\") != system_drive, d.upper()))
        return [Path(d) for d in fixed]
    except Exception:
        return []


def _common_parent_dirs() -> list[Path]:
    """Return a small set of common one-level parent directories."""
    roots: list[Path] = []
    system_drive = os.environ.get("SystemDrive", "C:")
    candidates = [
        Path(system_drive + "\\Program Files"),
        Path(system_drive + "\\Program Files (x86)"),
    ]
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        candidates.append(Path(local_appdata) / "Programs")
    user_profile = os.environ.get("USERPROFILE")
    if user_profile:
        candidates.append(Path(user_profile) / "Downloads")
        candidates.append(Path(user_profile) / "Desktop")
    seen = set()
    for candidate in candidates:
        key = os.path.normcase(os.path.normpath(str(candidate)))
        if key not in seen:
            seen.add(key)
            roots.append(candidate)
    return roots


def _local_hint(path: Path) -> bool:
    """Reject network hints before probing the filesystem."""
    if not path.is_absolute() or path.drive.startswith("\\\\") or str(path).startswith("//"):
        return False
    if sys.platform == "win32":
        import ctypes

        return ctypes.windll.kernel32.GetDriveTypeW(path.anchor) == 3
    return True


def _path_derived_roots() -> list[Path]:
    """Extract version directory hints; validate files inside the bounded worker."""
    roots: dict[str, Path] = {}
    for raw in os.environ.get("PATH", "").split(os.pathsep):
        candidate = Path(os.path.normpath(raw.strip().strip('"')))
        if tuple(part.lower() for part in candidate.parts[-3:]) == ("build", "win_x64", "bin"):
            candidate = candidate.parents[2]
        if parse_version_info(candidate.name) and _local_hint(candidate):
            roots.setdefault(os.path.normcase(str(candidate)), candidate)
    return list(roots.values())


def _scan_root_bounded(
    root: str, source: str, timeout: float = _SCAN_TIMEOUT_SECONDS
) -> tuple[list[dict], Optional[str]]:
    """Scan one root in a worker thread with a hard timeout."""
    versions: list[dict] = []
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            if source in ("path", "selected_path"):
                item = candidate_from_dir(root, source)
                if item and (source == "selected_path" or item["has_hqfpga"]):
                    versions.append(item)
            elif not os.path.isdir(root):
                raise NotADirectoryError(root)
            else:
                versions.extend(find_versions_in_root(root, source=source))
        except BaseException as exc:  # bounded diagnostics; never crash discovery
            errors.append(exc)

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        return [], "scan timed out after %.1fs" % timeout
    if errors:
        exc = errors[0]
        if isinstance(exc, NotADirectoryError):
            return [], "not a directory"
        return [], "cannot scan directory: %s" % exc
    return versions, None


def _normalize_root_path(raw: str) -> str:
    return os.path.normpath(os.path.abspath(os.path.expandvars(os.path.expanduser(raw))))


def discover(
    cfg: dict,
    *,
    include_system: bool = True,
    timeout: float = _SCAN_TIMEOUT_SECONDS,
) -> dict:
    """Run bounded discovery and return candidates, warnings and source records."""
    candidates: dict[str, dict] = {}
    warnings: list[str] = []
    sources: list[dict] = []
    scanned_roots: set[tuple[str, bool]] = set()
    roots: list[tuple[str, str, bool]] = []

    for raw_root in cfg.get("scan_path") or []:
        if not isinstance(raw_root, str) or not raw_root.strip():
            warnings.append("ignored invalid scan_path entry: %r" % (raw_root,))
            continue
        if _WILDCARD_RE.search(raw_root):
            warnings.append("ignored scan_path entry with wildcard: %s" % raw_root)
            continue
        roots.append((_normalize_root_path(raw_root), "scan_path", True))

    if include_system:
        for root in _path_derived_roots():
            roots.append((str(root), "path", False))
        for root in _fixed_drive_roots():
            roots.append((str(root), "fixed-drive", False))
        for root in _common_parent_dirs():
            if _local_hint(Path(root)):
                roots.append((str(root), "common-dir", False))

    for root, source, explicit in roots:
        key = (os.path.normcase(os.path.normpath(root)), source == "path")
        if key in scanned_roots:
            continue
        scanned_roots.add(key)
        record: dict[str, Any] = {"kind": source, "root": root, "status": "ok", "count": 0}
        versions, error = _scan_root_bounded(root, source, timeout)
        if error == "not a directory":
            if explicit:
                record["status"] = "missing"
                warnings.append("scan_path root is not a directory: %s" % root)
            else:
                record["status"] = "missing"
            sources.append(record)
            continue
        if error:
            record["status"] = "timeout" if "timed out" in error else "error"
            record["warning"] = error
            warnings.append("%s: %s" % (root, error))
            sources.append(record)
            continue
        record["count"] = sum(1 for v in versions if v.get("has_hqfpga"))
        sources.append(record)
        for item in versions:
            path_key = os.path.normcase(os.path.normpath(item["path"]))
            if path_key not in candidates:
                candidates[path_key] = item

    sorted_items = _sort_candidates(list(candidates.values()))
    return {"candidates": sorted_items, "warnings": warnings, "sources": sources}


def _selection_payload(mode: str, source: str, version: Optional[dict], reason: str = "") -> dict:
    payload = {
        "mode": mode,
        "source": source,
        "path": version["path"] if version else None,
        "build": version["build"] if version else None,
        "semver": version["semver"] if version else None,
        "name": version["name"] if version else None,
    }
    if reason:
        payload["reason"] = reason
    return payload


def resolve_selection(
    cfg: Optional[dict] = None,
    *,
    include_system: bool = True,
    timeout: float = _SCAN_TIMEOUT_SECONDS,
) -> dict:
    """Resolve the selected HqFpga installation using the unified precedence."""
    if cfg is None:
        cfg = config_mod.load_config()
    discovery = discover(cfg, include_system=include_system, timeout=timeout)
    candidates: list[dict] = discovery["candidates"]
    warnings: list[str] = discovery["warnings"]
    fixed_path = cfg.get("selected_path")
    fixed_build = cfg.get("selected_build")
    selected: Optional[dict] = None
    result: dict[str, Any] = {
        "schema": 1,
        "ok": False,
        "exit_code": 3,
        "code": "NO_INSTALL",
        "message": "No HqFpga installation found.",
        "next": "hqbuddy -cfg scan  (or hqbuddy -cfg add <dir>)",
    }

    if fixed_path:
        fixed, error = _scan_root_bounded(fixed_path, "selected_path", timeout)
        if error:
            warnings.append(f"{fixed_path}: {error}")
        candidate = fixed[0] if fixed else None
        if candidate is not None and not any(
            os.path.normcase(c["path"]) == os.path.normcase(candidate["path"]) for c in candidates
        ):
            candidates.append(candidate)
            candidates = _sort_candidates(candidates)
        if candidate is not None and candidate["has_hqfpga"]:
            selected = candidate
            result.update(
                {
                    "ok": True,
                    "exit_code": 0,
                    "code": "OK",
                    "message": "Selected fixed HqFpga installation: %s" % candidate["path"],
                    "next": "",
                    "selection": _selection_payload("fixed-path", "selected_path", candidate),
                }
            )
        else:
            reason = "fixed path is not a valid HqFpga installation: %s" % fixed_path
            result.update(
                {
                    "code": "FIXED_PATH_INVALID",
                    "message": "Selected fixed HqFpga path is invalid: %s" % fixed_path,
                    "next": "hqbuddy -cfg auto  (or hqbuddy -cfg use <dir>)",
                    "selection": _selection_payload("fixed-path", "selected_path", None, reason),
                }
            )
    elif fixed_build:
        matches = [
            c
            for c in candidates
            if c.get("has_hqfpga") and c["build"].casefold() == fixed_build.casefold()
        ]
        if len(matches) == 1:
            selected = matches[0]
            result.update(
                {
                    "ok": True,
                    "exit_code": 0,
                    "code": "OK",
                    "message": "Selected fixed build %s at %s" % (fixed_build, selected["path"]),
                    "next": "",
                    "selection": _selection_payload("fixed-build", "selected_build", selected),
                }
            )
        elif not matches:
            reason = "configured selected_build %r was not found" % fixed_build
            result.update(
                {
                    "code": "FIXED_BUILD_MISSING",
                    "message": "Fixed HqFpga build %r was not found on disk." % fixed_build,
                    "next": "hqbuddy -cfg scan  or  hqbuddy -cfg auto",
                    "selection": _selection_payload("fixed-build", "selected_build", None, reason),
                }
            )
        else:
            paths = ", ".join(c["path"] for c in matches)
            reason = "multiple installations share build %r: %s" % (fixed_build, paths)
            result.update(
                {
                    "code": "FIXED_BUILD_AMBIGUOUS",
                    "message": "Fixed HqFpga build %r matches multiple paths: %s"
                    % (fixed_build, paths),
                    "next": 'hqbuddy -cfg use "<path>"',
                    "selection": _selection_payload("fixed-build", "selected_build", None, reason),
                }
            )
    else:
        valid = [c for c in candidates if c.get("has_hqfpga")]
        if valid:
            selected = valid[0]
            result.update(
                {
                    "ok": True,
                    "exit_code": 0,
                    "code": "OK",
                    "message": "Selected %s (%s, build %s)"
                    % (selected["path"], selected["semver"], selected["build"]),
                    "next": "",
                    "selection": _selection_payload(
                        "auto", selected.get("source", "auto"), selected
                    ),
                }
            )
        else:
            result["selection"] = _selection_payload("none", "auto", None)

    result["version"] = selected
    result["candidates"] = [public_candidate(c) for c in candidates]
    result["warnings"] = warnings
    result["sources"] = discovery["sources"]
    return result


def scan_all(config: dict) -> list[dict]:
    """Compatibility helper: return valid discovered installations sorted."""
    return [c for c in discover(config)["candidates"] if c.get("has_hqfpga")]


def resolve_selected_version(
    cfg: Optional[dict] = None,
    *,
    timeout: float = _SCAN_TIMEOUT_SECONDS,
) -> Optional[dict]:
    """Resolve only the selected installation version dict, or None.

    A configured ``selected_path`` takes precedence over every discovered
    candidate, so a valid fixed path is checked directly without scanning
    other roots.  All other cases fall back to full selection.
    """
    if cfg is None:
        cfg = config_mod.load_config()
    fixed_path = cfg.get("selected_path")
    if fixed_path:
        candidates, error = _scan_root_bounded(fixed_path, "selected_path", timeout)
        candidate = candidates[0] if candidates else None
        if not error and candidate is not None and candidate.get("has_hqfpga"):
            return candidate
        return None
    return resolve_selection(cfg, timeout=timeout).get("version")


def get_selected_version(versions: list, selected_build: Optional[str]) -> Optional[dict]:
    """Compatibility selector without silent fallback when a fixed build is missing."""
    if selected_build:
        matches = [
            v for v in versions if v.get("build", "").casefold() == selected_build.casefold()
        ]
        return matches[0] if len(matches) == 1 else None
    return versions[0] if versions else None
