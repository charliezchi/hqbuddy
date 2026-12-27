"""Read implementation evidence without launching the FPGA tools."""

import re
from itertools import groupby

from .artifacts import locations, provenance


def _log_groups(work, project, *, routing=False):
    candidates = {}
    for root in locations(work, project):
        main = root / "hqfpga.log"
        if main.is_file():
            candidates[main] = root
        for stage in ("route",) if routing else ("syn", "route", "bit"):
            for path in (root / ".hqbuddy").glob(stage + "-*.log"):
                if path.is_file():
                    candidates[path] = root
    stamps = {path: path.stat().st_mtime_ns for path in candidates}
    ordered = sorted(candidates, key=lambda p: (-stamps[p], str(p)))
    for _, paths in groupby(ordered, key=stamps.get):
        yield [(path, candidates[path]) for path in paths]


def log_lines(path):
    with path.open("rb") as stream:
        for raw in stream:
            try:
                yield raw.decode("utf-8-sig").strip()
            except UnicodeDecodeError:
                yield raw.decode("gb18030", errors="replace").strip()


STAGES = {
    "# Design Analysis": "analysis",
    "# RTL Synthesis": "synthesis",
    "# Timing Driven Optimization And Mapping": "mapping",
    "# Packing": "packing",
    "# Placement": "placement",
    "# Routing": "routing",
    "# Bitstream Generation": "bitgen",
}
ERROR = re.compile(r"^(?:ERROR|FATAL)\b(?:\(([^)]+)\))?\s*:?\s*(.*)", re.I)
# Vendor logs may separate a location from the message with a full-width colon.
LOCATION = re.compile(
    r"^(.+?\.(?:v|sv|vh|svh|vhd|vhdl|sdc|upc|tcl))\((\d+)\)\s*[," + chr(0xFF1A) + r":]?\s*(.*)",
    re.I,
)


def _errors(path):
    stage = None
    if path.parent.name == ".hqbuddy":
        stage = {"syn": "synthesis", "route": "route", "bit": "bitgen"}[path.name.split("-")[0]]
    for number, line in enumerate(log_lines(path), 1):
        stage = STAGES.get(line, stage)
        match = ERROR.match(line)
        if not match:
            continue
        code, message = match.groups()
        location = LOCATION.match(message)
        file, lineno = None, None
        if location:
            file, value, message = location.groups()
            lineno = int(value)
        yield dict(stage=stage, code=code, file=file, line=lineno, log_line=number, message=message)


def _history(groups):
    # A status query should not read an entire archive of implementation logs.
    checked = 0
    limited = False
    for group in groups:
        for path, _ in group:
            if checked >= 3:
                return None, True
            checked += 1
            try:
                if path.stat().st_size > 4 * 1024 * 1024:
                    limited = True
                    continue
                first = next(_errors(path), None)
            except OSError:
                limited = True
                continue
            if first:
                return dict(log=str(path), error=first), limited
    return None, limited


def error_report(work, project, *, optional=False):
    groups = _log_groups(work, project)
    latest = next(groups, [])
    if not latest and optional:
        return None
    if not latest:
        raise ValueError("No HqFpga or Native log found")
    path, root = latest[0]
    tied = [str(p) for p, _ in latest] if len(latest) > 1 else []
    errors = []
    for candidate, _ in latest:
        for error in _errors(candidate):
            if tied:
                error["log"] = str(candidate)
            errors.append(error)
    meta = provenance(root, project, {"log": path})
    if tied and meta["freshness"] != "stale":
        meta["freshness"] = "unknown"
    older, limited = _history(groups) if not errors else (None, False)
    return dict(
        log=str(path),
        errors=errors,
        ambiguous_logs=tied,
        older_error=older,
        history_limited=limited,
        **meta,
    )


def constraint_scope(project, text):
    """Only report switches explicitly stated in the timing report."""

    def switch(label):
        values = set(re.findall(r"(?im)^#\s*" + label + r"\s*:\s*(yes|no)\b", text.lower()))
        return values == {"yes"} if len(values) == 1 else None

    return dict(
        timing_files=project["tc"] if project else None,
        unconstrained_io=switch("analyze/report paths between unconstrained io and registers"),
        cross_clock=switch("analyze/report cross clock domain paths"),
    )
