"""Implementation of the ``hqbuddy -cfg`` configuration command family."""

from __future__ import annotations

import json
import os
import re
import shlex
import stat
import subprocess
import sys
from typing import Optional

from .. import config, scanner
from ..config import ConfigError, mutate_config
from .commands import BY_NAME

_SCHEMA = 1
_WILDCARD_RE = re.compile(r"[*?]")
_ACTIONS = ("show", "scan", "add", "remove", "use", "auto", "edit")
_JSON_ACTIONS = ("show", "scan", "add", "remove", "use", "auto")


def help_text() -> str:
    entry = BY_NAME["-cfg"]
    lines = ["Usage: " + entry["usage"], "", entry["summary"], "", "Options:"]
    lines.extend("  " + option for option in entry["options"])
    if entry.get("details"):
        lines.extend(["", entry["details"]])
    return "\n".join(lines) + "\n"


def _normalize_path(raw: str) -> str:
    expanded = os.path.expandvars(os.path.expanduser(raw))
    return os.path.normpath(os.path.abspath(expanded))


def _path_key(raw: str) -> str:
    expanded = os.path.expandvars(os.path.expanduser(raw))
    normalized = os.path.normpath(os.path.abspath(expanded))
    return os.path.normcase(normalized)


def _base_result(
    action: str,
    cfg_path: str,
    *,
    ok: bool,
    exit_code: int,
    code: str,
    message: str,
    changed: bool = False,
    selection: Optional[dict] = None,
    candidates: Optional[list] = None,
    warnings: Optional[list] = None,
    next_step: str = "",
    config_exists: Optional[bool] = None,
    scan_path: Optional[list] = None,
    sources: Optional[list] = None,
) -> dict:
    result = {
        "schema": _SCHEMA,
        "command": "cfg",
        "action": action,
        "ok": bool(ok),
        "exit_code": int(exit_code),
        "code": code,
        "message": message,
        "config_path": cfg_path,
        "changed": bool(changed),
        "selection": selection,
        "candidates": list(candidates or []),
        "warnings": list(warnings or []),
        "next": next_step,
    }
    if config_exists is not None:
        result["config_exists"] = bool(config_exists)
    if scan_path is not None:
        result["scan_path"] = list(scan_path)
    if sources is not None:
        result["sources"] = list(sources)
    return result


def _emit(action: str, result: dict, json_mode: bool) -> int:
    if json_mode:
        sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        sys.stdout.flush()
    else:
        if not result["ok"]:
            print("Error: " + result["message"], file=sys.stderr)
        else:
            print(result["message"])
        if result["changed"]:
            print("Changed: yes")
        selection = result.get("selection")
        if selection and selection.get("mode"):
            path = selection.get("path") or "-"
            build = selection.get("build") or "-"
            print(
                "Selection: %s [%s] -> %s (build %s)"
                % (selection.get("mode"), selection.get("source") or "-", path, build)
            )
            if selection.get("reason"):
                print("Reason: " + selection["reason"])
        if action == "show" and result.get("config_path"):
            state = "exists" if result.get("config_exists") else "not created"
            print("Config file: %s (%s)" % (result["config_path"], state))
            roots = result.get("scan_path") or []
            print("Scan roots: " + (", ".join(roots) if roots else "(none)"))
        if action == "scan":
            print("Candidates:")
            if not result["candidates"]:
                print("  (none)")
            for item in result["candidates"]:
                components = item.get("components") or {}
                available = ",".join(k for k, v in components.items() if v) or "none"
                state = "valid" if item.get("valid") else "incomplete"
                print(
                    "  [%s] %s  build=%s  source=%s  components=%s"
                    % (state, item.get("path"), item.get("build"), item.get("source"), available)
                )
        if result.get("warnings"):
            print("Warnings:")
            for warning in result["warnings"]:
                print("  - " + warning)
        if result.get("next"):
            print("Next: " + result["next"])
        if result["ok"] and action in ("add", "remove", "use", "auto"):
            selection = result.get("selection") or {}
            if selection.get("path"):
                print("Selected path: " + str(selection["path"]))
    return int(result["exit_code"])


def _selection_result(cfg: dict | None) -> dict:
    try:
        return scanner.resolve_selection(cfg)
    except ConfigError as exc:
        return {
            "ok": False,
            "exit_code": 4,
            "code": "CONFIG_INVALID",
            "message": str(exc),
            "next": "hqbuddy -cfg edit",
            "selection": None,
            "candidates": [],
            "warnings": [],
            "sources": [],
            "version": None,
        }


def _validate_path_argument(
    raw: str, action: str, cfg_path: str, json_mode: bool, *, require_exists: bool
) -> tuple[Optional[str], Optional[int]]:
    if not raw.strip():
        result = _base_result(
            action,
            cfg_path,
            ok=False,
            exit_code=2,
            code="BAD_ARGUMENT",
            message="Directory path must not be empty.",
            next_step="hqbuddy -cfg --help",
        )
        return None, _emit(action, result, json_mode)
    if _WILDCARD_RE.search(raw):
        result = _base_result(
            action,
            cfg_path,
            ok=False,
            exit_code=2,
            code="BAD_ARGUMENT",
            message="Wildcard paths are not supported; pass a concrete directory: %s" % raw,
            next_step="hqbuddy -cfg --help",
        )
        return None, _emit(action, result, json_mode)
    normalized = _normalize_path(raw)
    if require_exists:
        try:
            info = os.stat(normalized)
        except FileNotFoundError:
            result = _base_result(
                action,
                cfg_path,
                ok=False,
                exit_code=2,
                code="PATH_NOT_FOUND",
                message="Directory does not exist: %s" % normalized,
                next_step="hqbuddy -cfg scan",
            )
            return None, _emit(action, result, json_mode)
        except PermissionError:
            result = _base_result(
                action,
                cfg_path,
                ok=False,
                exit_code=2,
                code="PATH_PERMISSION_DENIED",
                message="Permission denied accessing directory: %s" % normalized,
                next_step="Choose a readable directory or fix its permissions.",
            )
            return None, _emit(action, result, json_mode)
        except OSError as exc:
            result = _base_result(
                action,
                cfg_path,
                ok=False,
                exit_code=2,
                code="PATH_INVALID",
                message="Cannot access directory %s: %s" % (normalized, exc),
                next_step="hqbuddy -cfg --help",
            )
            return None, _emit(action, result, json_mode)
        if not stat.S_ISDIR(info.st_mode):
            result = _base_result(
                action,
                cfg_path,
                ok=False,
                exit_code=2,
                code="PATH_NOT_DIRECTORY",
                message="Not a directory: %s" % normalized,
                next_step="hqbuddy -cfg --help",
            )
            return None, _emit(action, result, json_mode)
        try:
            with os.scandir(normalized) as entries:
                next(entries, None)
        except PermissionError:
            result = _base_result(
                action,
                cfg_path,
                ok=False,
                exit_code=2,
                code="PATH_PERMISSION_DENIED",
                message="Permission denied reading directory: %s" % normalized,
                next_step="Choose a readable directory or fix its permissions.",
            )
            return None, _emit(action, result, json_mode)
        except OSError as exc:
            result = _base_result(
                action,
                cfg_path,
                ok=False,
                exit_code=2,
                code="PATH_INVALID",
                message="Cannot read directory %s: %s" % (normalized, exc),
                next_step="hqbuddy -cfg --help",
            )
            return None, _emit(action, result, json_mode)
    return normalized, None


def _cfg_load_failure(action: str, exc: ConfigError, cfg_path: str, json_mode: bool) -> int:
    result = _base_result(
        action,
        cfg_path,
        ok=False,
        exit_code=4,
        code="CONFIG_INVALID",
        message=str(exc),
        next_step="hqbuddy -cfg edit",
        config_exists=os.path.exists(cfg_path),
    )
    return _emit(action, result, json_mode)


def _read_only_action(action: str, cfg_path: str, json_mode: bool) -> int:
    config_exists = os.path.exists(cfg_path)
    try:
        cfg = config.load_config(cfg_path)
    except ConfigError as exc:
        return _cfg_load_failure(action, exc, cfg_path, json_mode)
    selection_result = _selection_result(cfg)
    if selection_result.get("code") == "CONFIG_INVALID":
        result = _base_result(
            action,
            cfg_path,
            ok=False,
            exit_code=4,
            code="CONFIG_INVALID",
            message=selection_result.get("message", "Invalid configuration"),
            next_step="hqbuddy -cfg edit",
            config_exists=config_exists,
        )
        return _emit(action, result, json_mode)
    selection = selection_result.get("selection")
    warnings = list(selection_result.get("warnings") or [])
    if not selection_result.get("ok"):
        message = selection_result.get("message", "No HqFpga installation found.")
        if action == "show":
            pass
        else:
            message = "Scan completed: " + message
    else:
        message = selection_result.get("message", "Configuration is usable.")
        if action == "scan":
            message = "Scan completed: " + message
    next_step = selection_result.get("next") or "hqbuddy -root"
    result = _base_result(
        action,
        cfg_path,
        ok=True,
        exit_code=0,
        code="OK",
        message=message,
        changed=False,
        selection=selection,
        candidates=selection_result.get("candidates"),
        warnings=warnings,
        next_step=next_step,
        config_exists=config_exists,
        scan_path=cfg.get("scan_path") or [],
        sources=selection_result.get("sources"),
    )
    result["config_exists"] = config_exists
    return _emit(action, result, json_mode)


def _add_action(raw: str, cfg_path: str, json_mode: bool) -> int:
    action = "add"
    normalized, code = _validate_path_argument(
        raw, action, cfg_path, json_mode, require_exists=True
    )
    if code is not None:
        return code
    direct_install = None
    candidate = scanner.candidate_from_dir(normalized)
    if candidate is not None:
        if not candidate.get("has_hqfpga"):
            result = _base_result(
                action,
                cfg_path,
                ok=False,
                exit_code=2,
                code="INVALID_INSTALL",
                message="Directory looks like an HqFpga version directory but is missing "
                "build/win_x64/bin/hqfpga.exe: %s" % normalized,
                next_step="hqbuddy -cfg scan",
            )
            return _emit(action, result, json_mode)
        direct_install = normalized
        root_to_add = os.path.dirname(normalized)
    else:
        root_to_add = normalized

    def mutate(cfg: dict) -> tuple[dict, bool]:
        roots = cfg.setdefault("scan_path", [])
        key = _path_key(root_to_add)
        if any(_path_key(existing) == key for existing in roots):
            return cfg, False
        roots.append(root_to_add)
        return cfg, True

    try:
        _, changed = mutate_config(mutate, cfg_path)
        new_cfg = config.load_config(cfg_path)
    except ConfigError as exc:
        result = _base_result(
            action,
            cfg_path,
            ok=False,
            exit_code=4,
            code="CONFIG_WRITE_FAILED",
            message=str(exc),
            next_step="hqbuddy -cfg edit",
        )
        return _emit(action, result, json_mode)

    selection_result = _selection_result(new_cfg)
    warnings = list(selection_result.get("warnings") or [])
    root_prefix = _path_key(root_to_add).rstrip("\\/") + os.sep
    valid_found = bool(direct_install)
    if not valid_found:
        for item in selection_result.get("candidates", []):
            if not item.get("valid"):
                continue
            candidate_key = _path_key(item.get("path") or "")
            if candidate_key.startswith(root_prefix):
                valid_found = True
                break
    if direct_install:
        prefix = "Detected HqFpga installation at %s; registered parent root: %s" % (
            direct_install,
            root_to_add,
        )
    else:
        prefix = "Registered scan root: %s" % root_to_add
    if changed:
        message = prefix
    else:
        message = "Scan root already registered: %s" % root_to_add
        if direct_install:
            message = "Detected HqFpga installation at %s; parent root already registered: %s" % (
                direct_install,
                root_to_add,
            )
    if not valid_found:
        warnings.append("No HqFpga installation found under the registered root: %s" % root_to_add)
    next_step = selection_result.get("next") or "hqbuddy -root"
    result = _base_result(
        action,
        cfg_path,
        ok=True,
        exit_code=0,
        code="OK",
        message=message,
        changed=changed,
        selection=selection_result.get("selection"),
        candidates=selection_result.get("candidates"),
        warnings=warnings,
        next_step=next_step,
        config_exists=True,
        scan_path=new_cfg.get("scan_path") or [],
        sources=selection_result.get("sources"),
    )
    return _emit(action, result, json_mode)


def _remove_action(raw: str, cfg_path: str, json_mode: bool) -> int:
    action = "remove"
    normalized, code = _validate_path_argument(
        raw, action, cfg_path, json_mode, require_exists=False
    )
    if code is not None:
        return code
    key = _path_key(normalized)

    def mutate(cfg: dict) -> tuple[dict, bool]:
        roots = cfg.setdefault("scan_path", [])
        kept = [root for root in roots if _path_key(root) != key]
        if len(kept) == len(roots):
            return cfg, False
        cfg["scan_path"] = kept
        return cfg, True

    try:
        _, changed = mutate_config(mutate, cfg_path)
        new_cfg = config.load_config(cfg_path)
    except ConfigError as exc:
        result = _base_result(
            action,
            cfg_path,
            ok=False,
            exit_code=4,
            code="CONFIG_WRITE_FAILED",
            message=str(exc),
            next_step="hqbuddy -cfg edit",
        )
        return _emit(action, result, json_mode)

    selection_result = _selection_result(new_cfg)
    warnings = list(selection_result.get("warnings") or [])
    if changed:
        message = (
            "Removed scan root: %s (files on disk and fixed selection are unchanged)" % normalized
        )
    else:
        message = "Scan root not registered: %s" % normalized
    next_step = selection_result.get("next") or "hqbuddy -root"
    result = _base_result(
        action,
        cfg_path,
        ok=True,
        exit_code=0,
        code="OK",
        message=message,
        changed=changed,
        selection=selection_result.get("selection"),
        candidates=selection_result.get("candidates"),
        warnings=warnings,
        next_step=next_step,
        config_exists=True,
        scan_path=new_cfg.get("scan_path") or [],
        sources=selection_result.get("sources"),
    )
    return _emit(action, result, json_mode)


def _pin_selection(cfg_path: str, path: str) -> tuple[bool, dict]:
    def mutate(cfg: dict) -> tuple[dict, bool]:
        changed = cfg.get("selected_path") != path or cfg.get("selected_build") is not None
        cfg["selected_path"] = path
        cfg["selected_build"] = None
        return cfg, changed

    _, changed = mutate_config(mutate, cfg_path)
    new_cfg = config.load_config(cfg_path)
    return changed, new_cfg


def _use_action(raw: str, cfg_path: str, json_mode: bool) -> int:
    action = "use"
    if not raw.strip():
        result = _base_result(
            action,
            cfg_path,
            ok=False,
            exit_code=2,
            code="BAD_ARGUMENT",
            message="Usage path or build-id must not be empty.",
            next_step="hqbuddy -cfg --help",
        )
        return _emit(action, result, json_mode)
    looks_like_path = (
        os.path.isdir(raw)
        or "/" in raw
        or "\\" in raw
        or (len(raw) >= 2 and raw[1] == ":")
        or raw.startswith(".")
    )
    if not looks_like_path:
        try:
            cfg = config.load_config(cfg_path)
        except ConfigError as exc:
            return _cfg_load_failure(action, exc, cfg_path, json_mode)
        discovery = scanner.discover(cfg)
        matches = [
            item
            for item in discovery["candidates"]
            if item.get("has_hqfpga") and item["build"].casefold() == raw.casefold()
        ]
        public = [scanner.public_candidate(item) for item in discovery["candidates"]]
        if not matches:
            result = _base_result(
                action,
                cfg_path,
                ok=False,
                exit_code=3,
                code="SELECTION_NOT_FOUND",
                message="No HqFpga installation with build id %r was found." % raw,
                candidates=public,
                warnings=discovery["warnings"],
                next_step="hqbuddy -cfg scan",
                config_exists=os.path.exists(cfg_path),
            )
            return _emit(action, result, json_mode)
        if len(matches) > 1:
            paths = ", ".join(item["path"] for item in matches)
            result = _base_result(
                action,
                cfg_path,
                ok=False,
                exit_code=2,
                code="AMBIGUOUS_BUILD",
                message="Build id %r matches multiple installations: %s" % (raw, paths),
                candidates=public,
                warnings=discovery["warnings"],
                next_step='hqbuddy -cfg use "<path>"',
                config_exists=os.path.exists(cfg_path),
            )
            return _emit(action, result, json_mode)
        chosen_path = matches[0]["path"]
        detected_message = "Pinned build %s at %s" % (raw, chosen_path)
    else:
        normalized, code = _validate_path_argument(
            raw, action, cfg_path, json_mode, require_exists=True
        )
        if code is not None:
            return code
        candidate = scanner.candidate_from_dir(normalized)
        if candidate is None or not candidate.get("has_hqfpga"):
            result = _base_result(
                action,
                cfg_path,
                ok=False,
                exit_code=2,
                code="INVALID_INSTALL",
                message="Not a valid HqFpga installation directory: %s "
                "(expected hqv*_xist_*_win64 with build/win_x64/bin/hqfpga.exe)" % normalized,
                next_step="hqbuddy -cfg scan",
                config_exists=os.path.exists(cfg_path),
            )
            return _emit(action, result, json_mode)
        chosen_path = normalized
        detected_message = "Pinned HqFpga installation: %s" % chosen_path

    try:
        changed, new_cfg = _pin_selection(cfg_path, chosen_path)
    except ConfigError as exc:
        result = _base_result(
            action,
            cfg_path,
            ok=False,
            exit_code=4,
            code="CONFIG_WRITE_FAILED",
            message=str(exc),
            next_step="hqbuddy -cfg edit",
        )
        return _emit(action, result, json_mode)
    selection_result = _selection_result(new_cfg)
    message = detected_message if changed else "Already pinned: %s" % chosen_path
    result = _base_result(
        action,
        cfg_path,
        ok=True,
        exit_code=0,
        code="OK",
        message=message,
        changed=changed,
        selection=selection_result.get("selection"),
        candidates=selection_result.get("candidates"),
        warnings=selection_result.get("warnings") or [],
        next_step=selection_result.get("next") or "hqbuddy -root",
        config_exists=True,
        scan_path=new_cfg.get("scan_path") or [],
        sources=selection_result.get("sources"),
    )
    return _emit(action, result, json_mode)


def _auto_action(cfg_path: str, json_mode: bool) -> int:
    action = "auto"

    def mutate(cfg: dict) -> tuple[dict, bool]:
        changed = cfg.get("selected_path") is not None or cfg.get("selected_build") is not None
        cfg["selected_path"] = None
        cfg["selected_build"] = None
        return cfg, changed

    try:
        _, changed = mutate_config(mutate, cfg_path)
        new_cfg = config.load_config(cfg_path)
    except ConfigError as exc:
        result = _base_result(
            action,
            cfg_path,
            ok=False,
            exit_code=4,
            code="CONFIG_WRITE_FAILED",
            message=str(exc),
            next_step="hqbuddy -cfg edit",
        )
        return _emit(action, result, json_mode)
    selection_result = _selection_result(new_cfg)
    warnings = list(selection_result.get("warnings") or [])
    if changed:
        message = "Fixed selection cleared; automatic selection is active."
    else:
        message = "No fixed selection was set; automatic selection is unchanged."
    result = _base_result(
        action,
        cfg_path,
        ok=True,
        exit_code=0,
        code="OK",
        message=message,
        changed=changed,
        selection=selection_result.get("selection"),
        candidates=selection_result.get("candidates"),
        warnings=warnings,
        next_step=selection_result.get("next") or "hqbuddy -root",
        config_exists=True,
        scan_path=new_cfg.get("scan_path") or [],
        sources=selection_result.get("sources"),
    )
    return _emit(action, result, json_mode)


def _open_editor(path: str) -> int | None:
    editor = os.environ.get("EDITOR") or os.environ.get("VISUAL")
    if editor:
        try:
            command = shlex.split(editor)
        except ValueError:
            command = [editor]
        if not command:
            return None
        try:
            proc = subprocess.run(command + [path], check=False)
            return proc.returncode
        except OSError:
            return None
    if sys.platform == "win32":
        try:
            os.startfile(path)  # noqa: S606 - Windows shell association
            return 0
        except (OSError, AttributeError):
            try:
                subprocess.Popen(["notepad", path])
                return 0
            except OSError:
                return None
    try:
        subprocess.Popen(["xdg-open", path])
        return 0
    except OSError:
        return None


def _edit_action(cfg_path: str) -> int:
    action = "edit"
    created = False
    warnings: list[str] = []
    if not os.path.exists(cfg_path):
        try:
            config.save_config(config.DEFAULT_CONFIG, cfg_path)
            created = True
        except ConfigError as exc:
            result = _base_result(
                action,
                cfg_path,
                ok=False,
                exit_code=4,
                code="CONFIG_WRITE_FAILED",
                message=str(exc),
                config_exists=False,
            )
            return _emit(action, result, False)
    else:
        try:
            config.load_config(cfg_path)
        except ConfigError as exc:
            warnings.append(str(exc))
    rc = _open_editor(cfg_path)
    if rc is None:
        result = _base_result(
            action,
            cfg_path,
            ok=False,
            exit_code=4,
            code="EDITOR_FAILED",
            message="Could not launch an editor for %s; set EDITOR or fix manually." % cfg_path,
            warnings=warnings,
            next_step="Set EDITOR and retry hqbuddy -cfg edit.",
            config_exists=True,
        )
        return _emit(action, result, False)
    if rc != 0:
        warnings.append("Editor exited with code %d." % rc)
    message = (
        "Created default configuration and opened it for editing: %s" % cfg_path
        if created
        else "Opened configuration file for editing: %s" % cfg_path
    )
    result = _base_result(
        action,
        cfg_path,
        ok=True,
        exit_code=0,
        code="OK",
        message=message,
        changed=created,
        warnings=warnings,
        config_exists=os.path.exists(cfg_path),
    )
    return _emit(action, result, False)


def run_cfg(argv: list[str]) -> int:
    """Entry point for ``hqbuddy -cfg ...``."""
    cfg_path = config.get_config_path()
    args = list(argv)
    json_mode = "--json" in args
    if args and args[0] in ("-h", "--help"):
        sys.stdout.write(help_text())
        return 0
    action = "show"
    rest = args
    if args and not args[0].startswith("-"):
        action = args[0]
        rest = args[1:]
        if action not in _ACTIONS:
            result = _base_result(
                action,
                cfg_path,
                ok=False,
                exit_code=2,
                code="BAD_ARGUMENT",
                message="Unknown -cfg action: %s" % action,
                next_step="hqbuddy -cfg --help",
            )
            return _emit(action, result, json_mode)
    rest = [a for a in rest if a != "--json"]
    if json_mode and action not in _JSON_ACTIONS:
        result = _base_result(
            action,
            cfg_path,
            ok=False,
            exit_code=2,
            code="BAD_ARGUMENT",
            message="--json is not supported for -cfg %s" % action,
            next_step="hqbuddy -cfg --help",
        )
        return _emit(action, result, False)
    options = [a for a in rest if a.startswith("-") and a != "-"]
    positional = [a for a in rest if not (a.startswith("-") and a != "-")]
    needs_one = action in ("add", "remove", "use")
    if needs_one:
        if len(positional) != 1 or options:
            result = _base_result(
                action,
                cfg_path,
                ok=False,
                exit_code=2,
                code="BAD_ARGUMENT",
                message="Usage: hqbuddy -cfg %s <argument> [--json]" % action,
                next_step="hqbuddy -cfg --help",
            )
            return _emit(action, result, json_mode)
    elif positional or options:
        result = _base_result(
            action,
            cfg_path,
            ok=False,
            exit_code=2,
            code="BAD_ARGUMENT",
            message="Unexpected argument for -cfg %s." % action,
            next_step="hqbuddy -cfg --help",
        )
        return _emit(action, result, json_mode)

    if action in ("show", "scan"):
        return _read_only_action(action, cfg_path, json_mode)
    if action == "add":
        return _add_action(positional[0], cfg_path, json_mode)
    if action == "remove":
        return _remove_action(positional[0], cfg_path, json_mode)
    if action == "use":
        return _use_action(positional[0], cfg_path, json_mode)
    if action == "auto":
        return _auto_action(cfg_path, json_mode)
    return _edit_action(cfg_path)
