"""Read HqFpga hierarchy tables. Each instance includes its descendants."""

import re
import tempfile
from pathlib import Path

from . import launcher
from .rtl import execute, setup


def parse_resources(text):
    rows, stack, columns = [], [], []
    offset = 0
    for line in text.splitlines():
        if not line.strip().startswith("|"):
            continue
        parts = line.strip().strip("|").split("|")
        if parts[0].strip() == "Hier Id":
            offset = 1
        parts = parts[offset:]
        if not parts:
            continue
        label = parts[0].strip()
        values = [v.strip() for v in parts[1:]]
        if label == "Name":
            columns = values
            continue
        if not columns or not label:
            continue
        # -inc_devcnt adds a device capacity row ahead of the actual root.
        if offset and not rows and values and all(v.isdecimal() for v in values):
            continue
        counts = [re.fullmatch(r"(\d+)(?:\((\d+)\))?", v) for v in values]
        if len(values) != len(columns) or not all(counts):
            raise ValueError(f"Invalid resource table data: {line}")
        indent = len(parts[0]) - len(parts[0].lstrip())
        while stack and indent <= stack[-1][0]:
            stack.pop()
        if not stack and rows:
            raise ValueError("Resource table contains multiple tops or invalid indentation")
        match = re.fullmatch(r"(.+)\(([^()]+)\)", label)
        instance, module = match.groups() if match else (label, label)
        stack.append((indent, instance))
        rows.append(
            dict(
                path=".".join(n for _, n in stack),
                module=module,
                depth=len(stack) - 1,
                resources={k: int(v[1]) for k, v in zip(columns, counts)},
                self_resources={k: int(v[2]) for k, v in zip(columns, counts) if v[2]},
            )
        )
    if not rows:
        raise ValueError("No hierarchy resource table found; check device and tool version")
    return rows


def resources(a):
    if a.from_report:
        from .artifacts import project_context, provenance
        from .report import _read

        path = a.from_report.resolve()
        if not path.is_file():
            raise ValueError(f"Report does not exist: {path}")
        rows = parse_resources(_read(str(path)))
        top = rows[0]["path"]
        project = project_context(a.project)[1] if a.project else None
        if project and project["top"] != top:
            raise ValueError("Report top does not match the specified project")
        meta = provenance(path.parent, project, {"resources": path})
        meta["file"] = str(path)
    else:
        top, script = setup(a, synthesis=True)
        exe = launcher.require_hqfpga_version()["hqfpga_path"]
        with tempfile.TemporaryDirectory(prefix="hq_resources_") as folder:
            text = execute(
                exe,
                Path(folder),
                script
                + "\nlang.set eng\nnl.hier.report -inc_header -inc_level -inc_self -o> hier.rpt",
                "hier.rpt",
            )
        rows = parse_resources(text)
        meta = dict(source="design.tdomap", freshness="generated")
    if a.instance:
        target = a.instance
        if target != top and not target.startswith(top + "."):
            target = top + "." + target
        rows = [row for row in rows if row["path"] == target]
        if not rows:
            raise ValueError(f"Instance not found in synthesis hierarchy: {target}")
    if a.sort:
        columns = {c.lower(): c for c in rows[0]["resources"]}
        if a.sort.lower() not in columns:
            raise ValueError("Sortable columns: " + ", ".join(columns.values()))
        rows.sort(key=lambda row: row["resources"][columns[a.sort.lower()]], reverse=True)
    return dict(schema=1, top=top, inclusive=True, rows=rows, **meta)
