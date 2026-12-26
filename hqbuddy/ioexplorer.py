"""CLI for IO Explorer."""

import argparse
import contextlib
import json
import re
import subprocess
import sys
import webbrowser
from pathlib import Path

from . import device
from .hqprj_parser import parse_hqprj
from .ioproject import inspect_project
from .ioquery import DIRECTIONS, cache_dir, candidates, capabilities


def _options(args: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="hqbuddy -io", allow_abbrev=False)
    parser.add_argument("query", nargs="*")
    parser.add_argument("-device")
    parser.add_argument("-dir", choices=DIRECTIONS, type=str.upper)
    parser.add_argument("-pin", type=str.upper)
    parser.add_argument("-vccio", type=lambda x: x.upper().removesuffix("V"))
    parser.add_argument("-attr", type=str.upper)
    parser.add_argument("-port")
    parser.add_argument("-o", type=Path)
    parser.add_argument("-json", "--json", action="store_true")
    modes = parser.add_mutually_exclusive_group()
    for flag in ("list", "attrs", "pins", "check"):
        modes.add_argument("-" + flag, action="store_true")
    for flag in ("gui", "refresh"):
        parser.add_argument("-" + flag, action="store_true")
    opt = parser.parse_intermixed_args(args)
    if opt.vccio is not None:
        if not re.fullmatch(r"\d+(?:\.\d+)?", opt.vccio):
            parser.error("Expected a voltage such as 1.2 or 1.2V")
        if "." in opt.vccio:
            opt.vccio = opt.vccio.rstrip("0").rstrip(".")
    opt.project = None
    if opt.query and opt.query[0].lower().endswith(".hqprj"):
        opt.project = opt.query.pop(0)
    if len(opt.query) > 2 or (len(opt.query) == 2 and opt.attr):
        parser.error("Expected [project.hqprj] [STANDARD [ATTRIBUTE]]")
    opt.standard = opt.query[0].upper() if opt.query else None
    if len(opt.query) == 2:
        opt.attr = opt.query[1].upper()
    if opt.pins and (not opt.standard or opt.pin or opt.attr):
        parser.error("-pins requires a standard and no -pin or attribute")
    if (opt.attrs or opt.list) and (opt.query or opt.attr):
        parser.error("Use -list or -attrs without a standard or attribute")
    if opt.attrs and (opt.pin or opt.vccio or opt.dir):
        parser.error("-attrs lists device-wide attribute names")
    if opt.o and not opt.gui:
        parser.error("-o requires -gui")
    if opt.check or opt.port:
        if (
            opt.query
            or opt.attr
            or opt.pin
            or opt.vccio
            or opt.dir
            or opt.list
            or opt.attrs
            or opt.pins
        ):
            parser.error("Project inspection cannot be combined with capability filters")
    if not opt.project and (not opt.device or opt.check or opt.port):
        files = list(Path.cwd().glob("*.hqprj"))
        if len(files) == 1:
            opt.project = str(files[0])
    if (opt.port or opt.check) and not opt.project:
        parser.error("Specify a project for -port or -check")
    if opt.project and opt.device:
        parser.error("Specify a project or -device")
    return opt


def _query(data: dict, opt: argparse.Namespace) -> dict:
    pin, v, std, k = opt.pin, opt.vccio, opt.standard, opt.attr
    attrs = data["attributes"]
    if pin and pin not in data["pins"]:
        raise ValueError(f"Unknown pin: {pin}")
    if v and data["banks"] and not any(v in vs for vs in data["banks"].values()):
        raise ValueError(f"Unknown VCCIO: {v}")
    if std and not any(std in table for table in attrs.values()):
        raise ValueError(f"Unknown IO_TYPE: {std}")
    keys = sorted({key for table in attrs.values() for values in table.values() for key in values})
    if k and k not in keys:
        raise ValueError(f"Unknown attribute: {k}. Use -list for IO_TYPE.")
    result = dict(
        pin=pin, bank=data["pins"].get(pin, {}).get("bank"), vccio=v, standard=std, attribute=k
    )
    if opt.attrs:
        result.update(attributes=["IO_TYPE", *keys])
        return result
    results = {}
    for d in [opt.dir] if opt.dir else DIRECTIONS:
        if opt.pins:
            matches, unknown = [], []
            for name in data["pins"]:
                options = candidates(data, d, name, v)
                if options is None:
                    unknown.append(name)
                elif std in options:
                    matches.append(name)
            results[d] = dict(pins=matches, unknown=unknown)
            continue
        options = candidates(data, d, pin, v)
        if options is None:
            results[d] = {"status": "unknown"}
        elif not std and not k:
            results[d] = {"standards": options}
        elif std and std not in options:
            results[d] = {"status": "not_enumerated"}
        else:
            table = {}
            for s in [std] if std else options:
                values = attrs[d].get(s, {})
                table[s] = (values.get(k) or None) if k else values
            results[d] = {"values": table}
    result["directions"] = results
    return result


def _render(report: dict) -> str:
    lines = [f"{report['device']}  |  {report['build']}"]

    def show(name, values):
        lines.append(f"  {name:<18} " + (" ".join(values) if values else "(none returned)"))

    if "html" in report and "scope" not in report:
        return "\n".join([*lines, report["html"]])
    if "scope" in report:
        lines.extend([report["scope"], *report["warnings"]])
        for row in report["ports"]:
            lines.append(
                f"{row['port']}  {row['direction'] or '?'}  {row['pin'] or '-'}  {row['status']}"
            )
            for key, val in row["current"].items():
                lines.append(f"  {key}={val}")
            lines.extend("  " + s for s in row["issues"] + row["unknown"])
            if len(report["ports"]) == 1:
                show("IO_TYPE", row["standards"])
                for key, values in row["allowed"].items():
                    show(key, values)
    if "attributes" in report:
        show("Attributes", report["attributes"])
    lines.extend(
        f"{k}: {report[k]}"
        for k in ("pin", "bank", "vccio", "standard", "attribute")
        if report.get(k)
    )
    for d, row in report.get("directions", {}).items():
        lines.append(d)
        if "status" in row:
            lines.append("  " + row["status"])
        for key in ("standards", "pins", "unknown"):
            if key in row and (key != "unknown" or row[key]):
                show(key, row[key])
        for s, values in row.get("values", {}).items():
            if isinstance(values, dict):
                for key, items in values.items():
                    show(key, items)
            else:
                show(s, values)
    if "html" in report:
        lines.append(report["html"])
    return "\n".join(lines)


def _part(opt: argparse.Namespace) -> str | None:
    if opt.project:
        part = device.get_device(opt.project)
    elif opt.device:
        part = device.normalize_part(opt.device.upper())
    else:
        part = None
    return part


def _report(opt: argparse.Namespace, data: dict) -> dict:
    report = {key: data[key] for key in ("device", "family", "build")}
    if opt.check or opt.port:
        report.update(inspect_project(parse_hqprj(opt.project), data, opt.port))
    else:
        report.update(_query(data, opt))
    return report


def _run(opt: argparse.Namespace) -> dict:
    part = _part(opt)
    if not part:
        raise ValueError("Specify -device PART or a single .hqprj")
    data = capabilities(part, opt.refresh)
    report = _report(opt, data)
    if opt.gui:
        from tempfile import NamedTemporaryFile

        from .iohtml import render

        html = render(data, report, opt.dir)
        if opt.o:
            path = opt.o.resolve()
            if path.suffix.lower() != ".html":
                raise ValueError("Expected an .html output path")
            with path.open("x", encoding="utf-8") as stream:
                stream.write(html)
        else:
            with NamedTemporaryFile(
                "w",
                suffix=".html",
                prefix="explorer_",
                dir=cache_dir(),
                encoding="utf-8",
                delete=False,
            ) as stream:
                stream.write(html)
                path = Path(stream.name)
            webbrowser.open(path.as_uri())
        report["html"] = str(path)
    return report


def run_io(args: list[str]) -> None:
    opt = _options(args)
    try:
        if opt.gui and not opt.o and not opt.json:
            from .ioserver import serve

            serve(opt, _part(opt), lambda data: _report(opt, data))
            return
        with contextlib.redirect_stdout(sys.stderr):
            report = _run(opt)
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        if opt.json:
            print(json.dumps({"error": str(exc)}))
        else:
            print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    print(json.dumps(report, ensure_ascii=False) if opt.json else _render(report))
    if opt.check and any(p["status"] == "mismatch" for p in report["ports"]):
        raise SystemExit(1)
