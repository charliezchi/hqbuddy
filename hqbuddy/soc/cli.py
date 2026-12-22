# -*- coding: utf-8 -*-
"""CLI front end for ``hqbuddy -soc <subcommand> ...`` (design R02/R04).

Only parses arguments, invokes the business layer and renders human/JSON
results with stable exit codes (0/2/3/4/5/6).  Business modules never call
sys.exit and never mutate global cwd/PATH.
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Optional

from .. import config as config_mod
from . import artifacts
from . import build as build_mod
from . import doctor as doctor_mod
from . import merge as merge_mod
from . import presets as presets_mod
from . import project as project_mod
from . import runner as runner_mod
from . import targets as targets_mod
from . import tiny as tiny_mod
from . import toolchain as toolchain_mod
from .errors import Result, SocError
from .status import run_status

SUBCOMMANDS = (
    "list",
    "doctor",
    "new",
    "status",
    "build",
    "merge",
    "sim",
    "setup",
    "bin",
    "fw",
    "ocd",
    "boardtest",
)


class _HelpExit(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("formatter_class", lambda prog: argparse.HelpFormatter(prog, width=100))
        super().__init__(*args, **kwargs)

    def error(self, message):
        raise SocError(
            "BAD_ARGUMENT",
            message or "invalid argument",
            stage=self.prog,
            next=f"{self.prog} --help",
        )

    def exit(self, status=0, message=None):
        if message:
            (sys.stdout if status == 0 else sys.stderr).write(message)
        if status == 0:
            raise _HelpExit()
        raise SocError("BAD_ARGUMENT", message or "invalid argument", stage=self.prog)


def _add_common(
    p: argparse.ArgumentParser, *, project: bool = False, json_flag: bool = True
) -> None:
    if json_flag:
        p.add_argument("--json", action="store_true", help="output a single UTF-8 JSON object")
    if project:
        p.add_argument("--project", metavar="DIR", help="project root directory or soc.json path")


def build_parser() -> _Parser:
    parser = _Parser(
        prog="hqbuddy -soc",
        description="unified SoC development entry point (three ARM targets + Tiny_SoC)",
    )
    sub = parser.add_subparsers(dest="sub", metavar="<subcommand>")

    p = sub.add_parser("list", help="list targets/presets/sources and capabilities")
    _add_common(p)
    p.add_argument("--target", help="list only the specified target")

    p = sub.add_parser("doctor", help="optional read-only environment and project preflight")
    _add_common(p, project=True)
    p.add_argument("--target", help="target ID: sa5z30|sa5z50|sk7z80|tinysoc")
    p.add_argument(
        "--for",
        dest="purpose",
        choices=("new", "fpga", "mcu", "merge", "smoke", "firmware", "all"),
        help="check required dependencies by stage (default: list by available capabilities)",
    )

    p = sub.add_parser("new", help="create a SoC project from a preset")
    _add_common(p)
    p.add_argument("name", help="project name")
    p.add_argument("--target", required=True, help="target ID: sa5z30|sa5z50|sk7z80|tinysoc")
    p.add_argument("--preset", help="preset name (default chosen by target, e.g. ex4_uart)")
    p.add_argument(
        "--dir",
        dest="parent_dir",
        default=".",
        help="parent directory (default: current directory)",
    )
    p.add_argument("--demo", help="80K SK7Z-80 demo ZIP (explicitly specify source version)")
    p.add_argument("--device", help="Tiny_SoC device model (e.g. SL2S-25E or full part number)")
    p.add_argument("--ram-size", type=int, help="Tiny_SoC OnChipRAM size in bytes")
    p.add_argument("--prj", "--attach", dest="attach", help="existing .hqprj to attach to Tiny_SoC")
    for flag, dest in tiny_mod.PERIPHERAL_FLAGS.items():
        p.add_argument(
            flag,
            dest="periph_" + dest,
            action="store_true",
            help=f"enable Tiny_SoC peripheral {dest}",
        )

    p = sub.add_parser(
        "status", help="show project source, stage status and next command (read-only)"
    )
    _add_common(p, project=True)

    p = sub.add_parser("build", help="build FPGA / MCU / merge chain")
    _add_common(p, project=True)
    p.add_argument("stage", nargs="?", default="all", choices=("fpga", "mcu", "all"))

    p = sub.add_parser("merge", help="merge FPGA+MCU (cable.exe, no implicit download)")
    _add_common(p, project=True)
    p.add_argument(
        "--fpga", dest="fpga_file", help="manual FPGA bitstream (must be paired with --fw)"
    )
    p.add_argument("--fw", dest="fw_file", help="manual MCU firmware (must be paired with --fpga)")
    p.add_argument("-o", "--output", help="merged output path")
    p.add_argument("--remap", default="000", help="3-digit remap value (default 000)")
    p.add_argument("--target", help="explicit target for manual merge (or use a project)")

    p = sub.add_parser("sim", help="encrypted STAR model / Tiny_SoC netlist simulation")
    _add_common(p, project=True)
    p.add_argument(
        "--mode",
        choices=("smoke", "firmware"),
        default="smoke",
        help="smoke (default) or firmware; ARM firmware stays gated by preload capability",
    )
    p.add_argument(
        "--fw",
        dest="fw_file",
        help="firmware-mode firmware BIN (raw 80K BIN; ARM mode stays capability-gated)",
    )
    p.add_argument("--expect", help="expected UART text for firmware mode (non-empty)")
    p.add_argument(
        "--tb", dest="tb_file", help="custom TB (must follow the agreed monitoring protocol)"
    )
    p.add_argument("--baud", type=int, help="UART baud rate (default from wrapper/115200)")
    p.add_argument(
        "--time",
        dest="time_str",
        help="simulation time (positive value with unit; ARM default 201us, Tiny default 2ms)",
    )
    p.add_argument(
        "--timeout",
        type=int,
        default=300,
        help="wall-clock timeout in seconds (positive integer, default 300)",
    )
    p.add_argument("--bitp", help="Tiny_SoC TB_BITP (ns)")
    p.add_argument("--work", help="Tiny_SoC working directory (optional)")
    p.add_argument("--sdf", action="store_true", help="Tiny_SoC export SDF (timing check)")

    p = sub.add_parser("setup", help="toolchain check/install (pure Python, no PowerShell)")
    _add_common(p)
    p.add_argument("target", choices=("arm", "tinysoc", "all"))
    p.add_argument(
        "--install",
        action="store_true",
        help="install missing components into shared toolchains directory",
    )
    p.add_argument("--offline", metavar="DIR", help="install only from offline ZIP directory")
    p.add_argument(
        "--vendor",
        action="store_true",
        help="Tiny_SoC: install from official toolchain.zip/build_tools.zip"
        " in the --offline directory (no automatic HTTP download)",
    )
    p.add_argument(
        "--root",
        metavar="DIR",
        help="explicit toolchain root directory (default APPDATA/hqbuddy/toolchains)",
    )
    trust = p.add_mutually_exclusive_group()
    trust.add_argument(
        "--expect-sha256", metavar="HEX", help="expected trusted SHA-256 of vendor toolchain.zip"
    )
    trust.add_argument(
        "--trust-file",
        metavar="JSON",
        help="explicit trusted SHA-256 manifest for vendor offline packages",
    )

    p = sub.add_parser("bin", help="Tiny_SoC firmware split into 4-lane BIN (bin_regen equivalent)")
    _add_common(p, project=True)
    p.add_argument("fw", nargs="?", help="firmware file fw.bin / fw.elf")
    p.add_argument("-o", "--output", dest="out_dir", help="output directory")
    p.add_argument("--ram-size", type=int, help="OnChipRAM size in bytes")

    p = sub.add_parser("fw", help="embed Tiny_SoC firmware into IP and regenerate netlist")
    _add_common(p, project=True)
    p.add_argument("fw", nargs="?", help="firmware file (default MCU_Prj/build/fw.bin)")
    p.add_argument("--ram-size", type=int, help="override OnChipRAM size in bytes")

    p = sub.add_parser("ocd", help="Tiny_SoC OpenOCD online debugging guide")
    _add_common(p, project=True)

    p = sub.add_parser(
        "boardtest",
        help="Tiny_SoC board test (detect / loopback; download requires explicit --download)",
    )
    _add_common(p, project=True)
    p.add_argument("--detect", action="store_true")
    p.add_argument("--loopback", action="store_true")
    p.add_argument("--tx", default="L23")
    p.add_argument("--rx", default="K26")
    p.add_argument("--clk", default="D19")
    p.add_argument("--model")
    p.add_argument("--port")
    p.add_argument("--baud", type=int, default=115200)
    p.add_argument("--device")
    p.add_argument("--download", action="store_true", help="explicitly authorize hardware download")
    p.add_argument("--timeout", type=int, default=300)
    return parser


def help_text() -> str:
    return build_parser().format_help()


def _resolve_project(
    required: bool = True, explicit: Optional[str] = None
) -> Optional[project_mod.Project]:
    return project_mod.find_project(explicit=explicit, required=required)


def _make_result(command: str, data: dict, *, default_mode: Optional[str] = None) -> Result:
    std = {
        "schema",
        "command",
        "target",
        "mode",
        "ok",
        "exit_code",
        "code",
        "stage",
        "message",
        "tools",
        "artifacts",
        "warnings",
        "log",
        "next",
    }
    exit_code = int(data.get("exit_code", 0 if data.get("ok", True) else 3))
    ok = bool(data.get("ok", exit_code == 0)) and exit_code == 0
    code = data.get("code") or ("OK" if ok else "TOOL_FAILED")
    details = {k: v for k, v in data.items() if k not in std}
    return Result(
        command=command,
        target=data.get("target"),
        mode=data.get("mode", default_mode),
        ok=ok,
        exit_code=exit_code,
        code=code,
        stage=data.get("stage"),
        message=data.get("message", ""),
        tools=list(data.get("tools") or []),
        artifacts=list(data.get("artifacts") or []),
        warnings=list(data.get("warnings") or []),
        log=data.get("log"),
        next=data.get("next"),
        details=details,
    )


def _emit_error(command: str, exc: SocError, json_mode: bool) -> int:
    res = exc.to_result(command)
    # install failures carry actionable component-level failures in the
    # events list; keep them for tooling instead of dropping to a bare code.
    if command == "setup" and exc.details.get("events"):
        res.details = {**(res.details or {}), "events": exc.details["events"]}
    if json_mode:
        res.emit_json()
    else:
        print(f"Error: {exc.message}")
        if exc.tools:
            shown = 0
            for item in exc.tools:
                if isinstance(item, dict) and item.get("required") and not item.get("ok"):
                    name = item.get("name") or item.get("id") or "tool"
                    reason = item.get("reason") or item.get("message") or item.get("status") or ""
                    print(f"  [FAIL] {name}: {reason}")
                    fix = item.get("fix")
                    if fix:
                        print(f"         Fix: {fix}")
                    shown += 1
                    if shown >= 6:
                        break
        if exc.log:
            print(f"  [log] {exc.log}")
        if exc.next:
            print(f"Next: {exc.next}")
    return exc.exit_code


def _human_list(data: dict) -> None:
    source_by_target: dict = {}
    for src in data.get("sources", []):
        source_by_target.setdefault(src.get("target"), []).append(src)
    for t in data.get("targets", []):
        tid = t.get("id")
        print(f"Target {tid}: {t.get('display')} (family={t.get('family')}, core={t.get('core')})")
        for src in source_by_target.get(tid, []):
            print(f"  source: {src.get('source')} [{src.get('status')}] {src.get('detail', '')}")
    print("Presets:")
    for row in data.get("rows", []):
        gcc = (
            "gcc=yes"
            if row.get("gcc_supported")
            else (
                "gcc=no"
                if row.get("target") != "sk7z80" or row.get("status") != "missing-source"
                else "gcc=yes"
            )
        )
        caps = row.get("capabilities") or {}
        cap_s = " ".join(f"{k}={v}" for k, v in caps.items())
        note = f" note={row.get('gcc_note')}" if row.get("gcc_note") else ""
        zip_s = f" zip={row.get('zip')}" if row.get("zip") else ""
        print(
            f"  [{row.get('status')}] {row.get('target')}/{row.get('preset')} "
            f"device={row.get('device', '')} {gcc} {cap_s}{zip_s}{note}"
        )


def _human_doctor(data: dict) -> None:
    proj = data.get("project")
    proj_s = proj if proj else "no project checked"
    print(f"Doctor: target={data.get('target') or '-'} project={proj_s}")
    if data.get("purpose"):
        print(f"Purpose: {data.get('purpose')}")
    for c in data.get("checks", []):
        name = c.get("name") or c.get("id")
        req = (
            "required"
            if c.get("required")
            else ("optional" if c.get("required") is not None else "")
        )
        if c.get("status") == "not-checked":
            print(f"[skip] {name}: {c.get('reason', '')}")
            continue
        anchor = "[ ok ]" if c.get("ok") else ("[FAIL]" if c.get("required") else "[WARN]")
        parts = [f"{name}: {c.get('status')}"]
        if c.get("source"):
            parts.append(f"source={c.get('source')}")
        if c.get("path"):
            parts.append(f"path={c.get('path')}")
        if c.get("version"):
            parts.append(f"version={c.get('version')}")
        if req:
            parts.append(req)
        print(f"{anchor} " + "  ".join(parts))
        if not c.get("ok"):
            if c.get("reason"):
                print(f"       reason: {c.get('reason')}")
            if c.get("fix"):
                print(f"       fix: {c.get('fix')}")
            if c.get("recheck"):
                print(f"       recheck: {c.get('recheck')}")
    caps = data.get("capabilities") or []
    if caps:
        print("Capabilities:")
        for row in caps:
            state = row.get("capability")
            ready = "ready" if row.get("ready") else "not-ready"
            missing = row.get("missing") or []
            extra = f" missing={','.join(missing)}" if missing else ""
            print(f"  {row.get('target')} {row.get('stage')}: {state} [{ready}]{extra}")
    fails = sum(1 for c in data.get("checks", []) if c.get("required") and not c.get("ok"))
    warns = sum(1 for c in data.get("checks", []) if not c.get("ok") and not c.get("required"))
    oks = sum(1 for c in data.get("checks", []) if c.get("ok") and c.get("status") != "not-checked")
    print(f"Result: {fails} FAIL, {warns} WARN, {oks} ok")
    if data.get("next"):
        print(f"Next: {data.get('next')}")


def _human_status(data: dict) -> None:
    print(
        f"Project: {data.get('root')}  target={data.get('target')} preset={data.get('preset') or '-'} "
        f"source={data.get('source')}"
    )
    if data.get("manifest"):
        print(f"  manifest: {data.get('manifest')}")
    else:
        print("  manifest: (legacy project discovered read-only, no soc.json)")
    if data.get("device"):
        print(f"  device: {data.get('device')}")
    print(f"  fpga: {data.get('hqprj')}")
    print(f"  mcu:  {data.get('mcu')}")
    if data.get("hqip"):
        h = data["hqip"]
        print(
            f"  hqip: {h.get('hqip')} device={h.get('device')} ram={h.get('ram_size')} "
            f"peripherals={','.join(h.get('peripherals') or [])}"
        )
    for issue in data.get("project_issues") or []:
        print(f"Warning: {issue}")
    print("Stages:")
    for name, st in (data.get("stages") or {}).items():
        print(
            f"  {name}: {st.get('status')} (capability={st.get('capability')}) {st.get('reason', '')}"
        )
        ls = st.get("last_success")
        lf = st.get("last_failure")
        if ls:
            arts = ", ".join(
                f"{a.get('path')} sha256={str(a.get('sha256'))[:12]}"
                for a in ls.get("artifacts", [])
            )
            print(f"    last_success: {ls.get('finished_at')} {ls.get('message')} {arts}")
        if lf:
            print(
                f"    last_failure: {lf.get('finished_at')} {lf.get('message')} (log={lf.get('log')})"
            )
    if data.get("next"):
        print(f"Next: {data.get('next')}")
    else:
        print(data.get("message", ""))


def _human_build(data: dict) -> None:
    for st in data.get("stages", []):
        anchor = "[OK]" if st.get("ok") else "[FAIL]"
        art = st.get("artifact") or ""
        print(
            f"{anchor} stage {st.get('stage')}: {art}  sha256={str(st.get('sha256') or '')[:16]} log={st.get('log')}"
        )
    if data.get("message"):
        print(data["message"])
    for w in data.get("warnings") or []:
        print(f"Warning: {w}")


def _human_merge(data: dict) -> None:
    print(data.get("message", "merge completed"))
    print(f"  output: {data.get('output')}")
    print(f"  size: {data.get('size')}  sha256: {data.get('sha256')}")
    print(
        f"  fpga_sha256: {data.get('fpga_sha256')}  fw_sha256: {data.get('fw_sha256')}  remap={data.get('remap')}"
    )
    print(f"  verified={data.get('verified')} external={data.get('external')}")
    for w in data.get("warnings") or []:
        print(f"Warning: {w}")
    if data.get("log"):
        print(f"  [log] {data['log']}")


def _human_sim(data: dict) -> None:
    print(data.get("message", "simulation completed"))
    if data.get("target") == "tinysoc":
        print(f"  sim_time={data.get('sim_time')} timing_checked={data.get('timing_checked')}")
        print(f"  UART text: {data.get('uart_text', '')!r}")
        if data.get("log"):
            print(f"  [log] {data['log']}")
        for warning in data.get("warnings", []):
            print(f"Warning: {warning}")
        if data.get("expect") is not None:
            print(
                f"  expect={data.get('expect')!r} matched={data.get('expect_matched')} firmware_verified={data.get('firmware_verified')}"
            )
    else:
        print(f"  mode={data.get('mode')} timing_checked=false ({data.get('timing_note', '')})")
        print(
            f"  sim_time_ns={data.get('sim_time_ns')} reset_release_ns={data.get('reset_release_ns')} "
            f"clock_edges={data.get('clock_edges')} tx_final={data.get('tx_final')} tb_end_ns={data.get('tb_end_ns')}"
        )
        if data.get("model"):
            print(
                f"  model={data['model'].get('path')} sha256={data['model'].get('sha256')} binding={data['model'].get('library')}"
            )
        aw = data.get("adapted_wrapper") or {}
        if aw:
            print(
                f"  wrapper adapted(changed={aw.get('changed')}, added={aw.get('added_ports')}) source_unchanged={aw.get('source_unchanged')}"
            )
        print(
            f"  firmware_verified={data.get('firmware_verified')} smoke_pass={data.get('smoke_pass')}"
        )
        uart = data.get("uart") or {}
        print(
            f"  UART bytes={uart.get('bytes')} text={uart.get('text')!r} frame_errors={uart.get('frame_errors')}"
        )
        for w in (data.get("warnings") or [])[:5]:
            print(f"Warning: {w}")
        if len(data.get("warnings") or []) > 5:
            print(f"Warning: ... {len(data['warnings']) - 5} more warnings in log")
        simlog = data.get("simlog") or {}
        if simlog:
            print(f"  logs: {simlog}")


def _human_setup(data: dict) -> None:
    for ev in data.get("events", []):
        t = ev.get("type")
        anchor = {
            "install_begin": "[i]",
            "installed": "[OK]",
            "reuse": "[OK]",
            "ok": "[ ok ]",
            "missing": "[FAIL]",
        }.get(t, "[i]")
        print(f"{anchor} {ev.get('message')}")
    comps = data.get("components") or {}
    for key, item in comps.items():
        print(
            f"  {key}: ok={item.get('ok')} source={item.get('source', '')} "
            f"exe={item.get('exe', '')} version={item.get('version', '')}"
        )
        if item.get("fix"):
            print(f"       fix: {item.get('fix')}")
    root = data.get("managed_root")
    if root:
        print(f"Managed root: {root}")
    if not data.get("ok"):
        print(f"Next: hqbuddy -soc setup {data.get('target')} --install")


def _human_new(data: dict) -> None:
    print(
        f"Project created: {data.get('root')} (target={data.get('target')}, preset={data.get('preset')})"
    )
    print(f"  manifest: {data.get('manifest')}")
    root_arg = f'"{data.get("root")}"'
    print("Next:")
    print(f"  hqbuddy -soc doctor --project {root_arg} --for all")
    print(f"  hqbuddy -soc build all --project {root_arg}")
    if data.get("target") == "sk7z80":
        print(f"  hqbuddy -soc sim --project {root_arg} --mode smoke --time 201us --timeout 300")


def dispatch(ns, raw_argv: list) -> tuple[dict, Optional[str]]:
    """Return (data_dict_with_command_meta, human_renderer_name)."""
    cmd = ns.sub
    if cmd == "list":
        target_id = ns.target
        cfg = config_mod.load_config()
        data = presets_mod.list_presets(target_id, cfg)
        target = targets_mod.get_target(target_id).id if target_id else None
        data.update(
            {
                "ok": True,
                "exit_code": 0,
                "code": "OK",
                "stage": "list",
                "target": target,
                "message": f"Listed {len(data.get('rows', []))} presets",
            }
        )
        return data, "list"
    if cmd == "doctor":
        cfg = config_mod.load_config()
        data = doctor_mod.run_soc_doctor(
            target_id=ns.target,
            purpose=ns.purpose,
            project_path=ns.project,
            explicit_project=bool(ns.project),
            cfg=cfg,
            runner=runner_mod.get_runner(),
        )
        return data, "doctor"
    if cmd == "new":
        cfg = config_mod.load_config()
        peripherals = [
            dest
            for dest in tiny_mod.PERIPHERAL_FLAGS.values()
            if getattr(ns, "periph_" + dest, False)
        ]
        res = presets_mod.create_project(
            ns.name,
            ns.target,
            ns.preset,
            parent_dir=ns.parent_dir,
            demo=ns.demo,
            device=ns.device,
            ram_size=ns.ram_size,
            peripherals=peripherals,
            attach=ns.attach,
            cfg=cfg,
            runner=runner_mod.get_runner(),
        )
        data = dict(res)
        data.update(
            {
                "ok": True,
                "exit_code": 0,
                "code": "OK",
                "stage": "new",
                "message": f"Project created: {res['root']}",
            }
        )
        return data, "new"
    if cmd == "status":
        cfg = config_mod.load_config()
        project = _resolve_project(True, ns.project)
        data = run_status(project, cfg=cfg, runner=runner_mod.get_runner())
        data.update(
            {
                "ok": True,
                "exit_code": 0,
                "code": "OK",
                "stage": "status",
                "target": project.target_id,
            }
        )
        return data, "status"
    if cmd == "build":
        cfg = config_mod.load_config()
        project = _resolve_project(True, ns.project)
        data = build_mod.run_build(project, ns.stage, cfg=cfg, runner=runner_mod.get_runner())
        data.setdefault("message", "build completed")
        data["ok"] = True
        data["code"] = "OK"
        return data, "build"
    if cmd == "merge":
        cfg = config_mod.load_config()
        project = None
        if ns.project:
            project = _resolve_project(True, ns.project)
        else:
            project = project_mod.find_project(required=False)
        data = merge_mod.perform_merge(
            project,
            fpga_file=ns.fpga_file,
            fw_file=ns.fw_file,
            output=ns.output,
            remap=ns.remap,
            target_id=ns.target,
            cfg=cfg,
            runner=runner_mod.get_runner(),
        )
        data["message"] = data.get("message") or "merge succeeded"
        return data, "merge"
    if cmd == "sim":
        cfg = config_mod.load_config()
        project = _resolve_project(True, ns.project)
        runner = runner_mod.get_runner()
        if project.target_id == "tinysoc":
            if ns.mode == "smoke" and (ns.fw_file or ns.expect is not None):
                raise SocError(
                    "BAD_ARGUMENT", "--fw/--expect are not allowed in smoke mode", stage="parse"
                )
            if ns.mode == "firmware" and not ns.expect:
                raise SocError(
                    "BAD_ARGUMENT", "firmware mode requires non-empty --expect text", stage="parse"
                )
            expected_run = None
            if ns.mode == "firmware" and ns.fw_file:
                if not os.path.isfile(ns.fw_file):
                    raise SocError(
                        "BAD_ARGUMENT", f"firmware file not found: {ns.fw_file}", stage="parse"
                    )
                with artifacts.ProjectLock(project):
                    fw = tiny_mod.cmd_fw(project, ns.fw_file, ram_size=None, cfg=cfg, runner=runner)
                    expected_run = fw["record"]["run_id"]
            data = tiny_mod.sim_tinysoc(
                project,
                mode=ns.mode,
                tb_path=ns.tb_file,
                expect=ns.expect,
                expected_run=expected_run,
                time_str=ns.time_str or "2ms",
                bitp=ns.bitp,
                work=ns.work,
                want_sdf=ns.sdf,
                timeout=ns.timeout,
                cfg=cfg,
                runner=runner,
            )
            data["mode"] = ns.mode
            return data, "sim"
        from . import sim_arm

        data = sim_arm.run_star_sim(
            project,
            mode=ns.mode,
            fw_path=ns.fw_file,
            expect=ns.expect,
            tb_path=ns.tb_file,
            baud=ns.baud,
            time_str=ns.time_str or "201us",
            timeout=ns.timeout,
            cfg=cfg,
            runner=runner,
        )
        return data, "sim"
    if cmd == "setup":
        cfg = config_mod.load_config()
        data = toolchain_mod.setup_components(
            ns.target,
            install=ns.install,
            offline=ns.offline,
            root=ns.root,
            runner=runner_mod.get_runner(),
            vendor=ns.vendor,
            expect_sha256=ns.expect_sha256,
            trust_file=ns.trust_file,
        )
        data["message"] = (
            "toolchain check completed"
            if not ns.install
            else (
                "toolchain install/recheck completed"
                if data.get("ok")
                else "toolchain install/recheck failed"
            )
        )
        if not data.get("ok"):
            data["code"] = "TOOL_MISSING"
            data["next"] = f"hqbuddy -soc setup {ns.target} --install"
        return data, "setup"
    if cmd == "bin":
        cfg = config_mod.load_config()
        project = (
            project_mod.find_project(explicit=ns.project, required=False)
            if ns.project
            else project_mod.find_project(required=False)
        )
        if project and project.target_id != "tinysoc":
            raise SocError(
                "UNSUPPORTED", "bin subcommand only applies to Tiny_SoC projects", stage="bin"
            )
        data = tiny_mod.cmd_bin(
            project,
            ns.fw,
            out_dir=ns.out_dir,
            ram_size=ns.ram_size,
            cfg=cfg,
            runner=runner_mod.get_runner(),
        )
        return data, "bin_fw"
    if cmd == "fw":
        cfg = config_mod.load_config()
        project = _resolve_project(True, ns.project)
        with artifacts.ProjectLock(project):
            data = tiny_mod.cmd_fw(
                project, ns.fw, ram_size=ns.ram_size, cfg=cfg, runner=runner_mod.get_runner()
            )
        return data, "bin_fw"
    if cmd == "ocd":
        cfg = config_mod.load_config()
        project = (
            project_mod.find_project(explicit=ns.project, required=False)
            if ns.project
            else project_mod.find_project(required=False)
        )
        data = tiny_mod.cmd_ocd(project, cfg=cfg, runner=runner_mod.get_runner())
        return data, "ocd"
    if cmd == "boardtest":
        cfg = config_mod.load_config()
        project = (
            project_mod.find_project(explicit=ns.project, required=False)
            if ns.project
            else project_mod.find_project(required=False)
        )
        if ns.detect and ns.loopback:
            raise SocError(
                "BAD_ARGUMENT", "--detect and --loopback are mutually exclusive", stage="parse"
            )
        mode = "detect" if ns.detect else ("loopback" if ns.loopback else None)
        data = tiny_mod.cmd_boardtest(
            project,
            mode=mode,
            tx_pin=ns.tx,
            rx_pin=ns.rx,
            clk_pin=ns.clk,
            model=ns.model,
            port=ns.port,
            baud=ns.baud,
            device=ns.device,
            download=ns.download,
            timeout=ns.timeout,
            cfg=cfg,
            runner=runner_mod.get_runner(),
        )
        return data, "boardtest"
    raise SocError("UNKNOWN_SUBCOMMAND", f"unknown -soc subcommand: {cmd}", stage="parse")


def _guess_command(argv: list) -> str:
    for a in argv:
        if not a.startswith("-"):
            if a in SUBCOMMANDS:
                return a
            return a
    return "soc"


def soc_main(argv: list[str]) -> int:
    json_mode = "--json" in argv
    cmd_name = _guess_command(argv)
    parser = build_parser()
    try:
        ns = parser.parse_args(argv)
        cmd_name = ns.sub or "soc"
        if not ns.sub:
            raise SocError(
                "BAD_ARGUMENT", "missing subcommand", stage="parse", next="hqbuddy -soc --help"
            )
        data, renderer = dispatch(ns, argv)
        data.setdefault("command", cmd_name)
        if "--json" not in argv and "json" in data:
            # never leak mixed modes
            data.pop("json", None)
        if json_mode or getattr(ns, "json", False):
            res = _make_result(cmd_name, data)
            obj = res.to_dict()
            promoted = {}
            for k in (
                "device",
                "fpga_family",
                "sim_library",
                "firmware_verified",
                "firmware_evidence",
            ):
                if k in data:
                    promoted[k] = data[k]
            if promoted:
                obj["details"] = {**(obj.get("details") or {}), **promoted}
            res.details = obj.get("details", {})
            res.emit_json()
            return res.exit_code
        # Human rendering
        if renderer == "list":
            _human_list(data)
        elif renderer == "doctor":
            _human_doctor(data)
        elif renderer == "status":
            _human_status(data)
        elif renderer == "build":
            _human_build(data)
        elif renderer == "merge":
            _human_merge(data)
        elif renderer == "sim":
            _human_sim(data)
        elif renderer == "setup":
            _human_setup(data)
        elif renderer == "new":
            _human_new(data)
        elif renderer == "bin_fw":
            print(f"[OK] {data.get('message', '')}")
            for lane in data.get("lanes", []):
                print(f"  {lane}")
            if data.get("netlist"):
                print(f"  netlist: {data['netlist']}")
        elif renderer == "ocd":
            print(f"[OK] {data.get('message', '')}")
            for w in data.get("warnings") or []:
                print(f"Warning: {w}")
            for ln in data.get("guide", []):
                print(ln)
        elif renderer == "boardtest":
            print(f"[OK] {data.get('message', '')}")
            print(
                f"  model={data.get('model')} package={data.get('package')} downloaded={data.get('downloaded')}"
            )
            for w in data.get("warnings") or []:
                print(f"Warning: {w}")
            if data.get("log"):
                print(f"  [log] {data['log']}")
        res = _make_result(cmd_name, data)
        return res.exit_code
    except _HelpExit:
        return 0
    except SocError as exc:
        return _emit_error(cmd_name, exc, json_mode)
    except KeyboardInterrupt:
        print("Error: cancelled", sys.stderr)
        return 130
    except Exception as exc:
        err = SocError(
            "TOOL_FAILED",
            f"internal error: {type(exc).__name__}: {exc}",
            stage="internal",
            next="record the issue and check the command-line arguments",
        )
        return _emit_error(cmd_name, err, json_mode)
