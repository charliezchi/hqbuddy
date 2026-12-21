"""Human export and conversion shortcuts, structured physical-design queries."""

import argparse
import contextlib
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from . import device, eco, jtag, launcher, xpn2bin
from .hqprj_parser import parse_hqprj
from .native import Native, digest, require
from .physical import Index, differences, page, pin_clock, sha
from .xpnwork import Workspace, root_for

XPN = ("export", "status", "inspect", "find", "cell", "net", "trace", "clock", "diff", "bin")
ECO = (
    "status",
    "plan",
    "apply",
    "force",
    "query",
    "script",
    "probe",
    "diff",
    "verify",
    "bin",
    "rollback",
)

# Error text from modules outside this batch remains localized; match both forms.
_LEGACY_LOCK_BUSY = "".join(chr(c) for c in (0x9501, 0x88AB, 0x5360, 0x7528))
_LEGACY_CHANGED = "".join(chr(c) for c in (0x53D8, 0x5316))
_LEGACY_STALE = "".join(chr(c) for c in (0x8FC7, 0x671F))


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("formatter_class", lambda prog: argparse.HelpFormatter(prog, width=100))
        super().__init__(*args, **kwargs)

    def error(self, message):
        raise ValueError(f"Invalid arguments; see {self.prog} --help. {message}")


def _summary(mode: str) -> str:
    return {
        "-xpn": "Export and open the physical netlist by default. Available subcommands: "
        + " / ".join(XPN),
        "-xpn2bin": "Convert a single routed XPN to BIN; generates only, no download by default",
        "-eco": "Modify automatically using the original XPN as baseline. Available subcommands: "
        + " / ".join(ECO),
    }[mode]


def _build_parser(mode: str, cmd: str) -> Parser:
    suffix = "" if mode == "-xpn2bin" or cmd in ("export", "status") else " " + cmd
    p = Parser(
        prog="hqbuddy " + mode + suffix,
        allow_abbrev=False,
        description=_summary(mode)
        + ". Add --json for a single-object output; use --help after a subcommand for arguments.",
    )
    if cmd == "export":
        p.add_argument("project", nargs="?", metavar="project.hqprj")
        flow = p.add_mutually_exclusive_group()
        flow.add_argument("-ins", action="store_true", help="Native Insight")
        flow.add_argument("-ins_x", action="store_true", help="Current Insight X build")
        p.add_argument(
            "--opt", action="store_true", help="Use an hq_opt selected/specific batch candidate XPN"
        )
        p.add_argument("--run", dest="run_id", help="Specify the hq_opt batch run_id")
        p.add_argument("--candidate", help="Specify the hq_opt candidate number")
        p.add_argument("-no_open", "--no-open", action="store_true")
        p.add_argument(
            "-from_src",
            "--build",
            action="store_true",
            help="Run the corresponding implementation flow to fill in missing results",
        )
    elif cmd in ("bin", "status", "inspect") and mode != "-eco":
        p.add_argument("path", nargs="?", metavar="file.xpn")
    elif cmd == "diff" and mode == "-xpn":
        p.add_argument("path")
        p.add_argument("other")
    else:
        p.add_argument("--xpn", dest="path", help="Baseline XPN file")
    if cmd in ("bin", "export"):
        p.add_argument("-o", metavar="output path")
        p.add_argument(
            "--overwrite", action="store_true", help="Allow overwriting unmanaged target files"
        )
    if cmd != "export":
        p.add_argument(
            "--opt", action="store_true", help="Use the hq_opt selected best candidate XPN"
        )
        p.add_argument("--run", dest="run_id", help="Specify the hq_opt batch run_id")
        p.add_argument("--candidate", help="Specify the hq_opt candidate number")
    if cmd == "bin":
        dl = p.add_mutually_exclusive_group()
        dl.add_argument("--dl", action="store_true", help="Download to the board after generation")
        dl.add_argument("-no_dl", action="store_true", help=argparse.SUPPRESS)
    if cmd in ("find", "clock"):
        p.add_argument("query", nargs="?", default="")
        if cmd == "find":
            p.add_argument("--type", default="")
            p.add_argument("--site")
    if cmd in ("net", "cell", "trace"):
        p.add_argument("target")
    if cmd == "clock":
        p.add_argument("--ff", action="store_true", help="List FFs in physical components by clock")
    if cmd == "trace":
        p.add_argument("--backward", action="store_true")
        p.add_argument("--depth", type=int, default=1)
    if cmd == "query":
        p.add_argument("names", nargs="+")
    if cmd in ("apply", "plan"):
        p.add_argument("patch")
    if cmd == "force":
        p.add_argument("instance")
        p.add_argument("value", type=int)
        p.add_argument("--plan", action="store_true")
    if cmd in ("script", "probe"):
        p.add_argument(
            "--plan",
            action="store_true",
            help="Preview differences after execution without publishing the netlist",
        )
    if cmd == "script":
        p.add_argument(
            "script", help="Trusted Tcl modification script, executed in an isolated directory"
        )
    if cmd == "probe":
        p.add_argument("net")
        p.add_argument("loc")
        p.add_argument("--inv", action="store_true")
        p.add_argument("--io-type", choices=list(eco.STANDARDS), required=True)
    if cmd == "rollback":
        p.add_argument("--all", action="store_true")
    if cmd in ("plan", "apply", "force", "probe", "script"):
        p.add_argument("--expect", help="SHA-256 of the current input")
        p.add_argument(
            "--verify", action="store_true", help="Call vendor bitgen to verify before publishing"
        )
    p.set_defaults(limit=30, offset=0)
    if cmd not in ("bin", "export", "verify", "rollback", "status", "query"):
        p.add_argument("--limit", type=int)
        p.add_argument("--offset", type=int)
    return p


def help_text(mode: str = "-xpn") -> str:
    default_cmd = {"-xpn": "export", "-xpn2bin": "bin", "-eco": "status"}.get(mode, "export")
    parser = _build_parser(mode, default_cmd)
    return _summary(mode) + "\n\n" + parser.format_help()


def parse(mode, argv):
    args = [s for s in argv if s != "--json"]
    choices = ECO if mode == "-eco" else XPN
    cmd = (
        "bin"
        if mode == "-xpn2bin"
        else args.pop(0)
        if args and args[0] in choices
        else "status"
        if mode == "-eco"
        else "export"
    )
    p = _build_parser(mode, cmd)
    opts = p.parse_intermixed_args(args)
    require(
        0 < opts.limit <= 500 and opts.offset >= 0,
        "limit must be 1 to 500 and offset must be non-negative.",
    )
    opts.command = cmd
    opts.interactive = (
        "--json" not in argv and sys.stdin is not None and sys.stdin.isatty() and mode != "-eco"
    )
    return opts


def unique(paths, suffix):
    paths = sorted(set(paths))
    require(
        len(paths) == 1,
        f"Expected exactly one {suffix} file, found {len(paths)}; specify one explicitly. "
        + " ".join(str(p) for p in paths[:10]),
    )
    return paths[0]


def _opt_resolve(project, run_id=None, candidate=None):
    from . import opt

    try:
        return opt.resolve_selected_xpn(str(project), run_id=run_id, candidate=candidate)
    except opt.OptError as exc:
        raise ValueError(exc.message) from None


def select(opts):
    use_opt = bool(
        getattr(opts, "opt", False)
        or getattr(opts, "run_id", None)
        or getattr(opts, "candidate", None)
    )
    if opts.command == "export":
        project = (
            Path(opts.project).resolve()
            if opts.project
            else unique(Path.cwd().glob("*.hqprj"), ".hqprj")
        )
        require(
            project.is_file() and project.suffix.lower() == ".hqprj", f"Invalid project: {project}"
        )
        opts.project = project
        if use_opt:
            require(
                not (opts.ins or opts.ins_x or opts.build),
                "hq_opt candidate export cannot be combined with -ins/-ins_x/--build.",
            )
            opts._opt_resolved = _opt_resolve(project, opts.run_id, opts.candidate)
            dest = (
                Path(opts.o).absolute()
                if opts.o
                else project.parent / "hq_xpn" / (project.stem + "_opt.xpn")
            )
            require(dest.suffix.lower() == ".xpn", "Specify a .xpn output file.")
            return dest
        suffix = "_ins_x" if opts.ins_x else "_ins" if opts.ins else ""
        dest = (
            Path(opts.o).absolute()
            if opts.o
            else project.parent / "hq_xpn" / (project.stem + suffix + ".xpn")
        )
        require(dest.suffix.lower() == ".xpn", "Specify a .xpn output file.")
        return dest
    if use_opt:
        project = unique(Path.cwd().glob("*.hqprj"), ".hqprj")
        opts._opt_resolved = _opt_resolve(project, opts.run_id, opts.candidate)
        path = Path(opts._opt_resolved["path"]).resolve()
    elif opts.path:
        path = Path(opts.path).resolve()
    else:
        paths = [
            p
            for root in (Path.cwd(), Path.cwd() / "hq_xpn")
            for p in root.glob("*.xpn")
            if not p.stem.lower().endswith("_eco")
            and p.name.lower() not in ("aft_pack.xpn", "aft_place.xpn")
        ]
        if opts.interactive and opts.command == "bin" and len(paths) > 1:
            for i, candidate in enumerate(sorted(paths), 1):
                print(f"[{i}] {candidate}", file=sys.__stdout__)
            print("Select a number, or press Enter to cancel.", file=sys.__stdout__, flush=True)
            choice = sys.stdin.readline().strip()
            require(choice.isdecimal() and 1 <= int(choice) <= len(paths), "No file selected.")
            path = sorted(paths)[int(choice) - 1]
        else:
            path = unique(paths, ".xpn")
    require(
        path.is_file() and path.suffix.lower() == ".xpn",
        f"XPN does not exist or has the wrong extension: {path}",
    )
    return path


def export(ws, opts):
    from . import insight, insight_x, xhardware

    project = opts.project
    prj = parse_hqprj(str(project))
    version = launcher.require_hqfpga_version()
    parent = project.parent
    warnings = []
    if getattr(opts, "_opt_resolved", None):
        res = opts._opt_resolved
        source = Path(res["path"]).resolve()
        origin = dict(res["origin"])
        origin.update(flow="hq_opt", source=str(source), project=str(project), tool=version["name"])
        require(source.is_file(), f"hq_opt candidate XPN not found: {source}")
        data = source.read_bytes()
        require(digest(source) == origin.get("xpn_sha256"), "Candidate XPN changed during export.")
        index = Index(data)
        xpn2bin.routed(index)
        require(
            index.info["design"] == prj["top"] and index.info["device"] == prj["die"],
            "Exported netlist top or device does not match the project.",
        )
        part = device.get_device(str(project))
        require(
            part.startswith(f"{prj['die']}-{index.info['speed']}{index.info['package']}"),
            f"Netlist speed grade or package does not match the project device {part}.",
        )
        require(ws.base != source, "Cannot overwrite the original file of the implementation flow.")
        for run in ("hq_run", "hqins_run", "hqins_x"):
            require(
                parent / run not in ws.base.resolve().parents,
                "Put export results outside the implementation directory.",
            )
        reused = (
            ws.record.get("origin") == origin
            and ws.base.is_file()
            and ws.record.get("export_sha256") == digest(ws.base)
        )
        if reused:
            data = ws.base.read_bytes()
        else:
            ws.export(index, origin, opts.overwrite)
        return dict(
            xpn=str(ws.base), origin=origin, warnings=warnings, reused=reused, **index.summary()
        )
    if opts.ins_x:
        root = parent / "hqins_x"
        if opts.build:
            insight_x.run(["build", str(project)])
        folder, m = insight_x.current(root)
        require(
            insight_x.fresh_build(project, version, insight_x.load(root / "config.json"), m),
            "Insight X build is stale; run build again.",
        )
        xhardware.verify(folder, m)
        source = folder / "hq_run" / (prj["top"] + ".xpn")
        flow = "insight_x"
    else:
        if opts.ins:
            folder = parent / "hqins_run/hq_import/hqins_impl"
            if opts.build:
                insight.run_flow(insight.resolve_insight_project(str(project)))
            flow = "insight"
        else:
            folder = parent / "hq_run"
            if opts.build:
                Native(project, version).build("route", False)
            flow = "native"
        source = folder / "hq_temp/_step_run_route.dump"
    require(
        source.is_file(), f"No {flow} routing result found at {source}; use --build to generate it."
    )
    stale = [
        f
        for f in prj["sources"] + prj["tc"] + prj["pc"]
        if not Path(f).exists() or Path(f).stat().st_mtime_ns > source.stat().st_mtime_ns
    ]
    require(
        not stale,
        f"Input files are missing or newer than the routing result; re-implement.{stale[:3]}",
    )
    if flow == "native" and (folder / ".hqbuddy/native.json").exists():
        Native(project, version).build("status", False)
    elif flow == "insight":
        from . import buildman

        ctx = insight.resolve_insight_project(str(project))
        manifest = buildman.load(ctx)
        if manifest:
            inputs = buildman.compute_inputs(
                ctx, version, insight._probe_fp_list(ctx), insight._storage_params(ctx)
            )
            fresh, diffs = buildman.inputs_match(manifest, inputs)
            require(fresh, f"Insight inputs are stale; re-implement.{diffs[:3]}")
        else:
            warnings.append("No Insight manifest; checking the routing snapshot by file time.")
    elif flow == "native":
        warnings.append(
            "GUI routing snapshots are checked by file time and do not cover all indirect dependencies."
        )
    data = source.read_bytes()
    origin = dict(
        flow=flow, source=str(source), sha256=sha(data), project=str(project), tool=version["name"]
    )
    require(ws.base != source, "Cannot overwrite the original file of the implementation flow.")
    for run in ("hq_run", "hqins_run", "hqins_x"):
        require(
            parent / run not in ws.base.resolve().parents,
            "Put export results outside the implementation directory.",
        )
    reused = (
        ws.record.get("origin") == origin
        and ws.base.is_file()
        and ws.record.get("export_sha256") == digest(ws.base)
    )
    if reused:
        data = ws.base.read_bytes()
    elif not opts.ins_x:
        data = xpn2bin.vendor(
            ws.work,
            "design.load input.dump\nxpn.write result.xpn",
            {"input.dump": data},
            "result.xpn",
        )
    index = Index(data)
    xpn2bin.routed(index)
    require(
        index.info["design"] == prj["top"] and index.info["device"] == prj["die"],
        "Exported netlist top or device does not match the project.",
    )
    part = device.get_device(str(project))
    require(
        part.startswith(f"{prj['die']}-{index.info['speed']}{index.info['package']}"),
        f"Netlist speed grade or package does not match the project device {part}.",
    )
    require(digest(source) == origin["sha256"], "Routing result changed during export.")
    if not reused:
        ws.export(index, origin, opts.overwrite)
    return dict(
        xpn=str(ws.base), origin=origin, warnings=warnings, reused=reused, **index.summary()
    )


def execute(mode, opts, ws):
    cmd = opts.command
    if cmd == "export":
        return export(ws, opts)
    if cmd == "bin":
        source = ws.active() if mode == "-eco" else ws.base
        if mode == "-eco":
            require(ws.stack, "No ECO edits; use -xpn2bin to generate an original BIN.")
        dest = Path(opts.o).absolute() if opts.o else ws.root / (source.stem + ".bin")
        require(dest.suffix.lower() == ".bin", "Specify a .bin output file.")
        prior = ws.record.get("bins", {}).get(str(dest), {})
        if dest.exists() and not opts.overwrite:
            require(
                prior.get("source") == str(source) and prior.get("sha256") == digest(dest),
                f"BIN already exists with different origin or modified content; choose another -o or pass --overwrite explicitly: {dest}",
            )
        data, receipt = xpn2bin.bitgen(ws.work, Index(source.read_bytes()))
        opt_origin = (
            opts._opt_resolved.get("origin") if getattr(opts, "_opt_resolved", None) else None
        )
        ws.save_bin(source, dest, data, receipt, opts.overwrite, origin=opt_origin)
        result = dict(bin=str(dest), source=str(source), **receipt)
        if opt_origin:
            result["origin"] = opt_origin
        if opts.dl:
            result["downloaded"] = xpn2bin.program(dest, receipt)
        return result
    if mode == "-eco":
        return eco.execute(ws, opts)
    idx = ws.index(ws.base)

    def show(rows):
        return page(rows, opts.offset, opts.limit)

    if cmd in ("status", "inspect"):
        result = dict(xpn=str(ws.base), **idx.summary())
        if cmd == "status":
            origin = ws.record.get("origin")
            result.update(origin=origin, eco_steps=len(ws.stack), bins=ws.record.get("bins", {}))
            if origin:
                src = Path(origin["source"])
                result["snapshot_matches"] = (
                    src.is_file()
                    and digest(src) == origin["sha256"]
                    and idx.key == ws.record["export_sha256"]
                )
        else:
            result["io"] = show(idx.find("", "PIO", None))
        return result
    if cmd == "find":
        return show(idx.find(opts.query, opts.type, opts.site))
    if cmd == "cell":
        name = idx.resolve(opts.target)
        cell = idx.cells[name]
        program, attrs = idx.fields(name)
        return dict(
            cell=name,
            type=cell["type"],
            site=cell["site"],
            primitives=cell["primitives"],
            program=program,
            attributes=attrs,
            connections=show(idx.connections[name]),
        )
    if cmd == "net":
        require(opts.target in idx.nets, f"Net not found: {opts.target}")
        net = idx.nets[opts.target]
        route = re.split(r"(?m)^[ \t]+route\s+", idx.block(opts.target, net=True), maxsplit=1)
        wires = (
            [s.strip() for s in route[1].split(";")[0].split(",") if s.strip()]
            if len(route) == 2
            else []
        )
        return dict(
            net=opts.target,
            drivers=net["drivers"],
            loads=show(net["loads"]),
            routed=net["routed"],
            route=show(wires),
        )
    if cmd == "trace":
        require(1 <= opts.depth <= 16, "Trace depth must be 1 to 16.")
        rows, truncated = idx.trace(opts.target, opts.backward, opts.depth)
        return dict(show(rows), truncated=truncated, granularity="physical_component")
    if cmd == "clock":
        rows = []
        for name, net in idx.nets.items():
            pins = [p for p in net["loads"] if pin_clock(p[1])]
            if pins and opts.query.casefold() in name.casefold():
                if opts.ff:
                    for comp, pin in pins:
                        cell = idx.cells[comp]
                        for slot, instance in cell["primitives"]:
                            if slot.endswith("FF") and slot != "TIEOFF":
                                rows.append(
                                    dict(
                                        net=name,
                                        cell=comp,
                                        site=cell["site"],
                                        clock_pin=pin,
                                        instance=instance,
                                        slot=slot,
                                    )
                                )
                else:
                    rows.append(dict(net=name, clock_pins=len(pins), drivers=net["drivers"]))
        return show(rows)
    if cmd == "diff":
        return show(differences(idx, Index(Path(opts.other).read_bytes())))


def run(mode, argv):
    machine = "--json" in argv
    capture = io.StringIO()
    try:
        with contextlib.redirect_stdout(capture), contextlib.redirect_stderr(capture):
            opts = parse(mode, argv)
            base = select(opts)
            work = root_for(base) / ".work"
            require(work.resolve() == work, "Working directory must not use links or redirection.")
            with jtag.Lock(str(work / "session.lock"), "xpn"):
                ws = Workspace(base)
                if mode == "-eco":
                    require(
                        not base.stem.lower().endswith("_eco"),
                        "Use --xpn to specify the original baseline; ECO continues automatically.",
                    )
                for original, record in ws.records.items():
                    if (
                        record.get("history")
                        and ws.root / (Path(original).stem + "_eco.xpn") == base
                    ):
                        require(
                            opts.command != "export", "Cannot overwrite a registered ECO version."
                        )
                        if opts.command == "bin":
                            require(
                                Path(original).is_absolute()
                                and root_for(Path(original)) == ws.root,
                                "ECO baseline location is abnormal.",
                            )
                            ws = Workspace(Path(original))
                            mode = "-eco"
                        break
                result = execute(mode, opts, ws)
    except (
        ValueError,
        OSError,
        RuntimeError,
        KeyError,
        TypeError,
        AttributeError,
        EOFError,
        subprocess.SubprocessError,
        SystemExit,
    ) as exc:
        if isinstance(exc, SystemExit) and exc.code == 0:
            help_text = capture.getvalue().strip().replace("usage:", "Usage:", 1)
            print(
                json.dumps(dict(ok=True, result=dict(help=help_text)), ensure_ascii=False)
                if machine
                else help_text
            )
            return
        error = (
            capture.getvalue()[-600:] if isinstance(exc, SystemExit) else str(exc)
        ) or "Operation failed."
        error = error.removeprefix("Error:").strip()
        if machine:
            code = "eco_error" if mode == "-eco" else "xpn_error"
            if isinstance(exc, subprocess.TimeoutExpired):
                code = "tool_timeout"
            elif _LEGACY_LOCK_BUSY in error or "lock is held" in error or "lock is busy" in error:
                code = "busy"
            elif (
                _LEGACY_CHANGED in error
                or _LEGACY_STALE in error
                or "--expect" in error
                or "changed" in error
                or "stale" in error
                or "expired" in error
                or "outdated" in error
            ):
                code = "input_mismatch"
            print(json.dumps(dict(ok=False, code=code, error=error), ensure_ascii=False))
        else:
            print("Error:", error)
        raise SystemExit(1) from None
    if machine:
        print(json.dumps(dict(ok=True, command=opts.command, result=result), ensure_ascii=False))
    elif opts.command in ("export", "bin"):
        for warning in result.get("warnings", []):
            print("Warning:", warning)
        print("[OK] Generated", result.get("bin") or result["xpn"])
        if "downloaded" in result:
            print("[OK] Downloaded to", result["downloaded"])
        if opts.command == "export" and not opts.no_open:
            try:
                os.startfile(result["xpn"])
            except OSError as exc:
                print("Warning: Could not open file.", exc)
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
