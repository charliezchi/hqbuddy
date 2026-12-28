"""Versioned project intent. Local GUI state never participates in a diff."""

import difflib
import json
import os
import re
import sys
from pathlib import Path

from . import projectedit as edit
from . import projectfile as pf
from .native import require, write

DEFAULT = "hqbuddy.toml"
LISTS = {"rtl": "src", "sdc": "tc", "upc": "pc"}
LOCAL = {"STEP_CURR", "STEP_STATUS", "WORK_DIR"}
FIXED = LOCAL | {
    "VERSION",
    "OUT_DIR",
    "PROJ_NAME",
    "TOP_MODULE",
    "PLACE_6",
    "DIE",
    "PACKAGES",
    "SPEEDS",
    "CONDITION",
    "FAMILY",
}
PATHS = {"RTL_9", "BGEN_6", "XST_PATH"}


def text(value):
    require(
        isinstance(value, str) and not re.search(r"[\x00\r\n]", value),
        f"Invalid project string: {value!r}",
    )
    return value


def quote(value):
    return json.dumps(text(value), ensure_ascii=False)


def relative(folder, path):
    return Path(os.path.relpath(path, folder)).as_posix()


def portable(value):
    require(
        not os.path.isabs(text(value))
        and not os.path.splitdrive(value)[0]
        and not re.search(r"[a-zA-Z]:[\\/]", value),
        f"Configuration must not depend on local absolute paths: {value}",
    )
    return value


def render(path, lines):
    """Canonical TOML, independent of timestamps, step state and project location."""
    cfg = edit.scalars(lines)
    require(
        cfg.get("OUT_DIR") == "hq_run" and cfg.get("VERSION") == "hqui_project_3.0",
        "Configuration supports only hqui_project_3.0 and OUT_DIR=hq_run",
    )
    defaults = edit.scalars(pf.read_lines(edit.TEMPLATE))
    part = f"{cfg['DIE']}-{cfg.get('SPEEDS', '')}{cfg['PACKAGES']}{cfg.get('CONDITION', '')}"
    name = edit.valid_name(cfg["PROJ_NAME"])
    out = ["schema = 1", "", "[project]", "name = " + quote(name)]
    if path.name != name + ".hqprj":
        out.append("file = " + quote(path.name))
    out += ["device = " + quote(part), "top = " + quote(cfg.get("TOP_MODULE", ""))]
    seed = cfg.get("PLACE_6", "")
    if seed not in ("", "NONE"):
        require(seed.isdecimal(), f"Invalid placement seed: {seed}")
        out.append(f"seed = {int(seed)}")
    out += ["", "[files]"]
    groups = pf.parse(lines, str(path.parent))
    for label, group in LISTS.items():
        if not groups[group]:
            out.append(label + " = []")
            continue
        out.append(label + " = [")
        for entry in groups[group]:
            value = quote(relative(path.parent, entry.path))
            if entry.disabled:
                value = "{ path = " + value + ", enabled = false }"
            out.append("  " + value + ",")
        out.append("]")
    options = {}
    for k, value in sorted(cfg.items()):
        if k in FIXED or defaults.get(k) == value:
            continue
        if k in PATHS and value not in ("NONE", ""):
            value = relative(path.parent, pf._resolve(value, str(path.parent)))
        options[k] = portable(value)
    if options:
        out += ["", "[options]"]
        for k, value in options.items():
            out.append(f"{quote(k)} = {quote(value)}")
    return "\n".join(out) + "\n"


def parse_config(data):
    try:
        import tomllib
    except ImportError:
        try:
            import tomli as tomllib
        except ImportError:
            raise ValueError(
                "Python 3.10 requires tomli installed, or use Python 3.11 or newer"
            ) from None
    return tomllib.loads(data.decode("utf-8-sig"))


def table(obj, allowed, label):
    require(isinstance(obj, dict), f"{label} should be a table")
    extra = set(obj) - set(allowed)
    require(not extra, f"{label} has unknown fields: {sorted(extra)}")
    return obj


def materialize(config, doc):
    table(doc, ("schema", "project", "files", "options"), "configuration")
    require(type(doc.get("schema")) is int and doc["schema"] == 1, "schema = 1 is required")
    project = table(doc["project"], ("name", "file", "device", "top", "seed"), "project")
    name = edit.valid_name(project["name"])
    filename = edit.valid_name(project.get("file", name + ".hqprj"))
    require(filename.lower().endswith(".hqprj"), "project.file should be a project filename")
    path = config.parent / filename
    require(not path.is_symlink(), "Project cannot be a symlink")
    fields = edit.device_fields(text(project["device"]))
    fields.update(PROJ_NAME=name, TOP_MODULE=text(project.get("top", "")))
    if "seed" in project:
        seed = project["seed"]
        require(type(seed) is int and seed > 0, "seed should be a positive integer")
        fields["PLACE_6"] = str(seed)
    options = doc.get("options", {})
    require(isinstance(options, dict), "options should be a table")
    for k, value in options.items():
        require(
            k not in FIXED and not k.startswith("FILE_") and re.fullmatch(r"\w+", k),
            f"options fields not allowed: {k}",
        )
        if type(value) in (int, bool):
            value = str(value).lower()
        fields[k] = portable(value)
        if k in PATHS and value not in ("NONE", ""):
            fields[k] = "$WORK_DIR$" + Path(value).as_posix()
    files = table(doc["files"], LISTS, "files")
    groups = {}
    for label, group in LISTS.items():
        entries = files.get(label, [])
        require(isinstance(entries, list), f"files.{label} should be an array")
        groups[group] = []
        for item in entries:
            enabled = True
            if isinstance(item, dict):
                table(item, ("path", "enabled"), label)
                enabled = item.get("enabled", True)
                require(type(enabled) is bool, "enabled must be a boolean")
                item = item["path"]
            f = path.parent / portable(item)
            require(edit.kind(f) == group, f"File category mismatch: {item}")
            groups[group].append(pf.Entry(str(f), not enabled))
    edit.check_files(groups)
    require(
        not fields["TOP_MODULE"] or any(not e.disabled for e in groups["src"]),
        "At least one enabled source file is required when setting a top module",
    )
    lines = edit.update(pf.read_lines(edit.TEMPLATE), fields)
    return path, pf.relayout(lines, str(path.parent), groups)


def export(path):
    config = path.parent / DEFAULT
    require(not config.is_symlink(), "Configuration cannot be a symlink")
    raw, lines = edit.load(path)
    out = render(path, lines)
    # Refuse to emit an apparently portable file we cannot read back.
    restored, rebuilt = materialize(config, parse_config(out.encode("utf8")))
    require(
        restored == path and render(restored, rebuilt) == out,
        "Project configuration cannot round-trip losslessly",
    )
    if config.exists():
        old = config.read_bytes()
        old_doc = parse_config(old)
        try:
            same = render(*materialize(config, old_doc)) == out
        except (ValueError, KeyError, OSError):
            same = False
        if same:
            print("[skip] configuration unchanged; keeping existing comments and formatting")
            return
        write(config.with_suffix(".toml.bak"), old)
    require(path.read_bytes() == raw, "Project changed during export")
    write(config, out.encode("utf8"))
    print(f"[OK] exported: {config}")


IGNORE = (
    "/*.hqprj",
    "/*.hqprj.hqibak",
    "/hqprjUI.json",
    "/hq_run/",
    "/hq_tcl/",
    "/.hqbuddy-backups/",
    "/hqbuddy.toml.bak",
)


def gitignore(folder):
    path = folder / ".gitignore"
    require(not path.is_symlink(), "Refusing to modify symlinked .gitignore")
    data = path.read_bytes() if path.exists() else b""
    lines = data.decode("utf-8-sig").splitlines()
    missing = [pattern for pattern in IGNORE if pattern not in lines]
    if missing:
        nl = "\r\n" if b"\r\n" in data else "\n"
        prefix = nl if data and not data.endswith(b"\n") else ""
        write(path, data + (prefix + "# HqBuddy" + nl + nl.join(missing) + nl).encode())
    print(f"[OK] checked {path}; tracked files are still managed by Git")


def command(args):
    if args == ["gitignore"]:
        gitignore(Path.cwd())
        return
    if not 1 <= len(args) <= 2 or args[0] not in ("export", "diff", "apply", "check"):
        sys.exit(
            "Usage: hqbuddy -prj export|check [project.hqprj] or -prj diff|apply [hqbuddy.toml] or -prj gitignore"
        )
    action = args[0]
    if action in ("export", "check"):
        path, extra = edit.select(args[1:])
        require(not extra, "Please specify a .hqprj file")
        if action == "export":
            export(path)
        else:
            _, lines = edit.load(path)
            groups = pf.parse(lines, str(path.parent))
            edit.check_files(groups)
            ok, problems, _ = pf.validate(lines, str(path.parent))
            require(ok, ", ".join(problems))
            edit.verify(path, lines, groups, required=True)
            print(f"[OK] project structure matches official Tcl readback: {path}")
        return
    config = Path(args[1] if len(args) == 2 else DEFAULT).resolve(strict=True)
    doc = parse_config(config.read_bytes())
    path, lines = materialize(config, doc)
    desired = render(path, lines)
    previous, current = edit.load(path) if path.exists() else (None, [])
    original = render(path, current) if current else ""
    if desired == original:
        print("[OK] project definition matches; keeping local run state")
        return
    if action == "diff":
        sys.stdout.writelines(
            difflib.unified_diff(
                original.splitlines(True),
                desired.splitlines(True),
                fromfile=path.name,
                tofile=config.name,
            )
        )
        raise SystemExit(1)
    if current:
        # Preserve unrecognized fields and comments on existing projects.
        fields = edit.scalars(lines)
        groups = pf.parse(lines, str(path.parent))
        lines = pf.relayout(edit.update(current, fields), str(path.parent), groups)
        require(
            render(path, lines) == desired,
            "Local extended fields are not covered by configuration; export and compare first",
        )
    edit.publish(path, previous, lines)
