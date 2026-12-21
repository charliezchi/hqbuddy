"""Read HqFpga state recoding tables without guessing register bit order."""

import argparse
import json
import re
import sys

from .artifacts import locations, project_context, provenance
from .report import _read


def parse_fsm(text):
    machines = []
    lines = iter(line.strip() for line in text.splitlines() if line.strip())
    for line in lines:
        src = line.split()
        dst = next(lines, "").split()
        if (
            len(src) < 2
            or src[0] != ".fromstates"
            or len(dst) < 2
            or dst[0] != ".tostates"
            or next(lines, "") != ".begin"
        ):
            raise ValueError(f"Invalid state machine table header: {line}")
        mapping = []
        for line in lines:
            if line == ".end":
                break
            pair = line.split()
            if len(pair) != 2 or any(
                len(code) != width or not re.fullmatch("[01]+", code)
                for code, width in zip(pair, (len(src) - 1, len(dst) - 1))
            ):
                raise ValueError(f"Invalid state encoding or bit width: {line}")
            mapping.append(dict(rtl=pair[0], hardware=pair[1]))
        else:
            raise ValueError("State mapping is missing .end")
        if not mapping:
            raise ValueError("State mapping is empty")
        name = re.sub(r"\[\d+\]$", "", src[1])
        machines.append(
            dict(
                name=name,
                instance=name.rpartition("/")[0],
                rtl_bits=src[1:],
                hardware_bits=dst[1:],
                mapping=mapping,
            )
        )
    return machines


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hqbuddy -fsm",
        description="Query synthesized state encoding; bit order is left-to-right in the mapping file",
        formatter_class=lambda prog: argparse.HelpFormatter(prog, width=100),
    )
    parser.add_argument("action", choices=["list", "show", "decode"], nargs="?", default="list")
    parser.add_argument("name", nargs="?")
    parser.add_argument("bits", nargs="?")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--project", default=".", help="Project file or directory")
    return parser


def help_text() -> str:
    return build_parser().format_help()


def run(args):
    parser = build_parser()
    a = parser.parse_args(args)
    try:
        if (bool(a.name), bool(a.bits)) != (a.action != "list", a.action == "decode"):
            raise ValueError(
                "Usage: -fsm list | show <instance> | decode <instance> <synthesized binary code>"
            )
        root, project = project_context(a.project)
        paths = [p / "org_vs_imp.fsmap" for p in locations(root, project)]
        path = max(
            (p for p in paths if p.is_file()), key=lambda p: p.stat().st_mtime_ns, default=None
        )
        if not path:
            raise ValueError(
                "org_vs_imp.fsmap not found; specify a project or directory with synthesis results"
            )
        report = dict(file=str(path), **provenance(path.parent, project, {"fsm": path}))
        text = _read(str(path))
        if not text and path.stat().st_size:
            raise ValueError("Cannot read state machine mapping file")
        machines = parse_fsm(text)
        if a.action == "list":
            report["machines"] = [
                dict(name=m["name"], instance=m["instance"], states=len(m["mapping"]))
                for m in machines
            ]
        else:
            hits = [m for m in machines if a.name == m["name"] or a.name == m["instance"]]
            if len(hits) != 1:
                raise ValueError(
                    "State machine not found or not unique; use list to see full names"
                )
            machine = hits[0]
            report.update(machine)
            if a.bits:
                matches = [r["rtl"] for r in machine["mapping"] if r["hardware"] == a.bits]
                if not matches:
                    raise ValueError(
                        "Synthesized code not found; check bit width and .tostates bit order"
                    )
                report.update(hardware=a.bits, rtl=matches)
        if not a.json and report["freshness"] != "no_newer_inputs":
            print("Warning: mapping may be stale or unverifiable; check the build provenance.")
        print(json.dumps(report, ensure_ascii=False, indent=None if a.json else 2))
    except (ValueError, OSError) as exc:
        print(f"Error: state machine query failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
