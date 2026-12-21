"""Extract explicit IO register flags from placement reports."""

from pathlib import Path
from xml.etree import ElementTree

from .artifacts import locations, provenance


def parse_io(path):
    from .report import _read

    if path.suffix == ".xml":
        # Legacy Chinese GUI exports may use GBK without an encoding declaration.
        root = ElementTree.fromstring(_read(str(path)))
        tables = (
            (
                [c.text or "" for c in t.findall("cols/c")],
                [[v.text or "" for v in row.findall("v")] for row in t.findall("r")],
            )
            for t in root.iter("tbl")
        )
    else:
        lines = [
            line.strip().strip("|").split("|")
            for line in _read(str(path)).splitlines()
            if line.lstrip().startswith("|")
        ]
        tables = (
            (row, lines[i + 1 :])
            for i, row in enumerate(lines)
            if any(c.strip() == "PULLMODE" for c in row)
        )
    for header, rows in tables:
        cols = [c.strip().lower() for c in header]
        if not {"bank", "vccio", "in", "out", "tri"}.issubset(cols) or len(cols) < 9:
            continue
        result = []
        for row in rows:
            if len(row) != len(cols):
                break
            values = [v.strip() for v in row]
            fields = dict(zip(cols, values))
            if not values[0]:
                continue
            result.append(
                dict(
                    port=values[0],
                    direction=values[1],
                    pin=values[2],
                    standard=values[3],
                    bank=fields["bank"],
                    vccio=fields["vccio"],
                    ioreg={k: fields[k] or None for k in ("in", "out", "tri")},
                )
            )
        if result:
            return result
    return []


def io_report(work, project):
    candidates = [
        root / name
        for root in locations(Path(work), project)
        for name in ("_place.xml", "_place.rpt", "res_place.rpt")
        if (root / name).is_file()
    ]
    skipped = []
    for path in sorted(candidates, key=lambda f: f.stat().st_mtime_ns, reverse=True):
        try:
            rows = parse_io(path)
        except (OSError, ElementTree.ParseError, ValueError, LookupError):
            rows = []
        if rows:
            return dict(
                file=str(path),
                ports=rows,
                skipped=skipped,
                **provenance(path.parent, project, {"placement": path}),
            )
        skipped.append(str(path))
    raise ValueError(
        "No parseable placement I/O table found; run placement first and check _place.xml, _place.rpt or res_place.rpt"
    )
