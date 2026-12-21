"""Read implementation evidence without launching the FPGA tools."""

import re

from .artifacts import locations, provenance


def log_candidates(work, project, *, routing=False):
    candidates = {}
    for root in locations(work, project):
        main = root / "hqfpga.log"
        if main.is_file():
            candidates[main] = root
        for stage in ("route",) if routing else ("syn", "route", "bit"):
            for path in (root / ".hqbuddy").glob(stage + "-*.log"):
                if path.is_file():
                    candidates[path] = root
    return sorted(candidates.items(), key=lambda item: item[0].stat().st_mtime_ns, reverse=True)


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


def error_report(work, project, *, optional=False):
    selected = next(iter(log_candidates(work, project)), None)
    if not selected and optional:
        return None
    if not selected:
        raise ValueError("No HqFpga or Native log found")
    path, root = selected
    stage = None
    if path.parent.name == ".hqbuddy":
        stage = {"syn": "synthesis", "route": "route", "bit": "bitgen"}[path.name.split("-")[0]]
    errors = []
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
        errors.append(
            dict(stage=stage, code=code, file=file, line=lineno, log_line=number, message=message)
        )
    return dict(log=str(path), errors=errors, **provenance(root, project, {"log": path}))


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
