# -*- coding: utf-8 -*-
"""Tiny_SoC (XiST RISC-V soft-core) unified operations (design R12).

Preserves the original capabilities under ``-soc bin|fw|sim|ocd|boardtest``:
four-lane firmware split, IP regeneration, netlist simulation with UART
decode/expect check, OpenOCD guidance and optional board test (download only
when explicitly requested).
"""

from __future__ import annotations

import glob
import hashlib
import os
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path
from typing import Optional

from .. import config as config_mod
from .. import launcher
from . import artifacts, preflight
from . import build as build_mod
from . import project as project_mod
from . import runner as runner_mod
from . import targets as targets_mod
from . import tools as tools_mod
from .errors import SocError

RAM_SIZES = [4096, 8192, 16384, 32768, 65536, 73728, 81920, 98304, 131072, 262144, 524288]
PERIPHERAL_FLAGS = {
    "--uart0": "uart0",
    "--uart1": "uart1",
    "--spi0": "spi0",
    "--spi1": "spi1",
    "--i2c0": "i2c0",
    "--i2c1": "i2c1",
    "--timer0": "timer0",
    "--timer1": "timer1",
    "--gpio": "gpio",
    "--plic": "plic",
    "--clint": "clint",
    "--usr-axi0": "usr_axi0",
    "--usr-axi1": "usr_axi1",
    "--apb0": "apb0",
    "--apb1": "apb1",
    "--apb2": "apb2",
    "--apb3": "apb3",
    "--apb4": "apb4",
    "--ddr-axi": "ddr_axi",
}
_ALL_FLAGS = [
    "uart0",
    "uart1",
    "spi0",
    "spi1",
    "i2c0",
    "i2c1",
    "timer0",
    "timer1",
    "gpio",
    "plic",
    "clint",
    "usr_axi0",
    "usr_axi1",
    "apb0",
    "apb1",
    "apb2",
    "apb3",
    "apb4",
    "ddr_axi",
]


def read_hqip_value(hqip: str, key: str) -> Optional[str]:
    if not hqip or not os.path.isfile(hqip):
        return None
    try:
        with open(hqip, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                s = line.strip()
                if s.startswith(key + "="):
                    return s[len(key) + 1 :].strip()
    except OSError:
        return None
    return None


def set_hqip_value(hqip: str, key: str, value: str) -> bool:
    return update_hqip_values(hqip, {key: value})


def update_hqip_values(hqip: str, updates: dict) -> bool:
    if not os.path.isfile(hqip):
        return False
    try:
        with open(hqip, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
    except OSError:
        return False
    missing = set(updates)
    for i, ln in enumerate(lines):
        for k, v in updates.items():
            if ln.startswith(k + "="):
                lines[i] = f"{k}={v}\n"
                missing.discard(k)
    if missing:
        return False
    artifacts.atomic_write_bytes(hqip, "".join(lines).encode("utf-8"))
    return True


def hqip_summary(hqip: str) -> dict:
    ram = read_hqip_value(hqip, "INPUT_PARAMS.RAM_SIZE")
    device = read_hqip_value(hqip, "device") or ""
    bins = [read_hqip_value(hqip, f"INPUT_PARAMS.BIN{k}_PATH") or "" for k in range(4)]
    pers = [
        p
        for p in _ALL_FLAGS
        if (read_hqip_value(hqip, f"USER_PORT_SEL.{p}") or "").upper() == "TRUE"
    ]
    return {
        "hqip": os.path.abspath(hqip),
        "device": device,
        "ram_size": int(ram) if ram and ram.isdigit() else None,
        "bins": bins,
        "peripherals": pers,
        "output_module": read_hqip_value(hqip, "output_module") or "xsIP_Tiny_SoC",
    }


def split_fw_bin(data: bytes, ram_size: int, out_dir: str) -> list[str]:
    """Split firmware bytes into four ``$readmemb`` lanes.

    BIN_k holds byte k of every little-endian 32-bit word of the firmware;
    every line is 8 binary characters (MSB first) and the line count is
    ``ram_size / 4``; short images are zero padded, oversized images rejected.
    """
    if not isinstance(ram_size, int) or ram_size not in RAM_SIZES:
        raise SocError(
            "BAD_ARGUMENT",
            f"invalid RAM_SIZE={ram_size}; valid values: {' '.join(map(str, RAM_SIZES))}",
            stage="bin",
        )
    if not data:
        raise SocError(
            "ARTIFACT_INVALID", "firmware is empty (0 bytes), refusing to split", stage="bin"
        )
    if len(data) > ram_size:
        raise SocError(
            "ARTIFACT_INVALID",
            f"firmware {len(data)} B exceeds OnChipRAM {ram_size} B; refusing to generate oversized init files",
            stage="bin",
            next="reduce firmware size or increase --ram-size",
        )
    n_words = ram_size // 4
    padded = data + b"\x00" * (ram_size - len(data))
    os.makedirs(out_dir, exist_ok=True)
    paths: list[str] = []
    for k in range(4):
        p = os.path.join(out_dir, f"fw{k}.bin")
        lines = []
        for i in range(n_words):
            byte = padded[4 * i + k]
            lines.append(format(byte, "08b"))
        with open(p, "w", encoding="ascii", newline="\n") as fh:
            fh.write("\n".join(lines) + "\n")
        paths.append(os.path.abspath(p).replace("\\", "/"))
    return paths


def reassemble_lanes(lanes: list[str], ram_size: int) -> bytes:
    """Inverse of split_fw_bin (used by tests and format verification)."""
    cols = []
    for p in lanes:
        with open(p, "r", encoding="ascii") as fh:
            rows = [ln.strip() for ln in fh if ln.strip()]
        if len(rows) != ram_size // 4:
            raise ValueError(f"{p}: expected {ram_size // 4} lines, got {len(rows)}")
        cols.append([int(r, 2) for r in rows])
    out = bytearray()
    for i in range(ram_size // 4):
        for k in range(4):
            out.append(cols[k][i] & 0xFF)
    return bytes(out)


def _resolve_tool_for_project(
    project: Optional[project_mod.Project],
    key: str,
    cfg: dict,
    runner,
    purpose: Optional[str] = None,
) -> dict:
    avoid = [project.root] if project else []
    info = tools_mod.resolve_component(
        key,
        cfg=cfg,
        runner=runner,
        avoid_roots=avoid,
        target_id=project.target_id if project else "tinysoc",
        purpose=purpose,
    )
    if not info.get("ok"):
        code = info.get("reason_code") or "TOOL_MISSING"
        raise SocError(
            code,
            info.get("message") or f"missing tool {key}",
            stage=key,
            target=project.target_id if project else "tinysoc",
            next=info.get("fix", ""),
            tools=[info],
        )
    return info


def _elf_to_bin(elf_path: str, objcopy_exe: str, runner) -> str:
    out = os.path.splitext(elf_path)[0] + ".bin"
    if os.path.abspath(out) == os.path.abspath(elf_path):
        out = elf_path + ".bin"
    r = runner.run([objcopy_exe, "-O", "binary", elf_path, out], timeout=120)
    if r.timed_out:
        raise SocError("TIMEOUT", "objcopy ELF conversion timed out", stage="bin")
    if r.returncode != 0 or not os.path.isfile(out) or os.path.getsize(out) == 0:
        raise SocError(
            "TOOL_FAILED",
            f"ELF to BIN conversion failed (exit {r.returncode}): {r.output.strip()[-200:]}",
            stage="bin",
            next="check that the ELF is linked correctly",
        )
    return out


def cmd_bin(
    project: Optional[project_mod.Project],
    fw_path: Optional[str],
    *,
    out_dir: Optional[str],
    ram_size: Optional[int],
    cfg: Optional[dict] = None,
    root: Optional[str] = None,
    runner=None,
) -> dict:
    cfg = cfg if cfg is not None else config_mod.load_config()
    runner = runner or runner_mod.get_runner()
    if not fw_path:
        raise SocError(
            "BAD_ARGUMENT", "bin requires a firmware file <fw.bin|fw.elf>", stage="parse"
        )
    fw_abs = os.path.abspath(fw_path)
    if not os.path.isfile(fw_abs):
        raise SocError("BAD_ARGUMENT", f"firmware file not found: {fw_path}", stage="bin")
    if ram_size is None and project:
        ram_size = project.data.get("ram_size")
        if ram_size is None and project.hqip:
            ram_size = int(read_hqip_value(project.hqip, "INPUT_PARAMS.RAM_SIZE") or 0)
    if ram_size is None:
        raise SocError(
            "BAD_ARGUMENT",
            "--ram-size is required (valid values: %s)" % " ".join(map(str, RAM_SIZES)),
            stage="parse",
        )
    ram_size = int(ram_size)
    if fw_abs.lower().endswith(".elf"):
        riscv = _resolve_tool_for_project(project, "riscv", cfg, runner, "mcu")
        fw_abs = _elf_to_bin(fw_abs, riscv.get("objcopy") or "", runner)
    data = open(fw_abs, "rb").read()
    out = os.path.abspath(out_dir or (os.path.join(os.path.dirname(fw_abs), "rom")))
    lanes = split_fw_bin(data, ram_size, out)
    return {
        "ok": True,
        "exit_code": 0,
        "code": "OK",
        "stage": "bin",
        "target": "tinysoc",
        "lanes": lanes,
        "ram_size": ram_size,
        "fw": fw_abs,
        "size": len(data),
        "message": f"split into 4-lane BIN at {out} ({len(data)} B -> {ram_size} B)",
    }


def _embed_digest(project):
    # Source tree excludes build/. Track the actual image and generated files
    # independently, including external images supplied via fw or sim --fw.
    basis = {
        "embed_schema": 2,
        "ram_size": project.data.get("ram_size"),
        "device": project.tiny_device(),
        "ip": os.path.relpath(project.hqip, project.root) if project.hqip else None,
    }
    return artifacts.current_stage_inputs(project, "mcu", basis)["digest"]


def embed_status(project, state=None):
    return artifacts.evaluate_stage(project, "embed", state, _embed_digest(project))


def _verified_embed(project):
    ev = embed_status(project)
    if ev["status"] != "ok":
        raise SocError(
            "ARTIFACT_STALE",
            f"firmware or netlist must be regenerated: {ev['reason']}",
            stage="sim",
            target="tinysoc",
            mode="firmware",
            next="rerun hqbuddy -soc build all or run -soc fw with an explicit firmware file",
        )
    return ev["last_success"]


def cmd_fw(
    project: project_mod.Project,
    fw_path: Optional[str],
    *,
    ram_size: Optional[int],
    cfg: Optional[dict] = None,
    root: Optional[str] = None,
    runner=None,
) -> dict:
    """Embed firmware into the project's .hqip and regenerate the IP netlist."""
    cfg = cfg if cfg is not None else config_mod.load_config()
    runner = runner or runner_mod.get_runner()
    if project.target_id != "tinysoc":
        raise SocError(
            "UNSUPPORTED",
            "fw subcommand only applies to Tiny_SoC projects",
            stage="fw",
            target=project.target_id,
        )
    hqip = project.hqip
    if not hqip or not os.path.isfile(hqip):
        raise SocError(
            "PROJECT_INVALID",
            f"project is missing Tiny_SoC .hqip: {hqip}",
            stage="fw",
            target="tinysoc",
        )
    src = os.path.abspath(fw_path) if fw_path else project.mcu_bin_path()
    if not os.path.isfile(src):
        raise SocError(
            "BAD_ARGUMENT",
            f"firmware file not found: {src} (build firmware first or pass fw.bin/fw.elf as argument)",
            stage="fw",
            next="hqbuddy -soc build mcu --project <DIR>",
        )
    if src.lower().endswith(".elf"):
        riscv = _resolve_tool_for_project(project, "riscv", cfg, runner, "fw")
        src = _elf_to_bin(src, riscv.get("objcopy") or "", runner)
    ram = int(
        ram_size
        or project.data.get("ram_size")
        or read_hqip_value(hqip, "INPUT_PARAMS.RAM_SIZE")
        or 0
    )
    ip_ram = read_hqip_value(hqip, "INPUT_PARAMS.RAM_SIZE")
    if ip_ram and str(ram) != ip_ram.strip():
        raise SocError(
            "PROJECT_INVALID",
            "firmware split capacity does not match .hqip RAM_SIZE; verify project configuration",
            stage="fw",
        )
    data = Path(src).read_bytes()
    rom_dir = os.path.join(os.path.dirname(hqip), "rom")
    source_info = artifacts.file_info(src, project.root)
    fw_sha = hashlib.sha256(data).hexdigest()
    if fw_sha != source_info["sha256"]:
        raise SocError("ARTIFACT_STALE", "file changed while reading firmware", stage="fw")
    # backup hqip + netlist, update, run ipgen, verify fresh netlist
    netlist = os.path.splitext(hqip)[0] + ".v"
    run_id = artifacts.new_run_id()
    run_dir = os.path.join(project.state_dir, "runs", run_id)
    log_path = artifacts.stage_log_path(project, "fw", run_id)
    os.makedirs(run_dir, exist_ok=True)
    paths = [hqip, netlist] + [os.path.join(rom_dir, f"fw{k}.bin") for k in range(4)]
    backups = []
    pre_net = build_mod._stat_snapshot(netlist)
    try:
        for path in paths:
            previous = build_mod._stat_snapshot(path)
            backup = build_mod._backup_file(path, run_dir)
            if os.path.isfile(path) and not backup:
                raise SocError("TOOL_FAILED", f"cannot back up file {path}", stage="fw")
            backups.append((path, backup, previous))
        digest = _embed_digest(project)
        lanes = split_fw_bin(data, ram, rom_dir)
        updates = {f"INPUT_PARAMS.BIN{k}_PATH": lanes[k] for k in range(4)}
        if not update_hqip_values(hqip, updates):
            raise SocError(
                "PROJECT_NOT_ADAPTED",
                f".hqip is missing BIN0..3_PATH config keys: {hqip}",
                stage="fw",
            )
        ip_inputs = [artifacts.file_info(path, project.root) for path in [hqip, *lanes]]
        cmd = build_mod.cli_argv(["-ipgen", hqip])
        r = runner.run(
            cmd,
            cwd=os.path.dirname(hqip),
            env=build_mod._child_env(project, []),
            timeout=1800,
            log_path=log_path,
        )
        if r.timed_out:
            raise SocError("TIMEOUT", "Tiny_SoC IP regeneration timed out (1800s)", stage="fw")
        if r.returncode != 0:
            raise SocError(
                "TOOL_FAILED",
                f"Tiny_SoC IP regeneration failed (exit {r.returncode}): "
                f"{' | '.join((r.output or '').strip().splitlines()[-2:])}",
                stage="fw",
                next="check the log and verify .hqip/BIN paths",
            )
        post = build_mod._stat_snapshot(netlist)
        if post is None or post["size"] == 0:
            raise SocError(
                "ARTIFACT_INVALID",
                f"ipgen did not generate a non-empty netlist: {netlist}",
                stage="fw",
            )
        if pre_net is not None and pre_net == post:
            raise SocError(
                "ARTIFACT_INVALID", "ipgen returned 0 but the netlist was not updated", stage="fw"
            )
        if (
            digest != _embed_digest(project)
            or source_info != artifacts.file_info(src, project.root)
            or ip_inputs != [artifacts.file_info(path, project.root) for path in [hqip, *lanes]]
        ):
            raise SocError(
                "ARTIFACT_STALE", "inputs changed while generating IP; retry", stage="fw"
            )
        net = artifacts.file_info(netlist, project.root)
        started = artifacts.utc_now()
        rec = {
            "status": "ok",
            "ok": True,
            "stage": "embed",
            "exit_code": 0,
            "code": "OK",
            "message": "Tiny_SoC firmware split and embedded into IP netlist successfully",
            "target": "tinysoc",
            "preset": project.preset,
            "input_digest": digest,
            "run_id": run_id,
            "fw_sha256": fw_sha,
            "netlist_sha256": net["sha256"],
            "command": cmd,
            "started_at": started,
            "finished_at": artifacts.utc_now(),
            "log": build_mod._log_rel(project, log_path),
            "artifacts": [net, source_info, *ip_inputs],
            "warnings": [],
        }
        artifacts.record_success(project, "embed", rec)
        shutil.rmtree(run_dir, ignore_errors=True)
        return {
            "ok": True,
            "exit_code": 0,
            "code": "OK",
            "stage": "fw",
            "target": "tinysoc",
            "lanes": lanes,
            "netlist": netlist,
            "artifact": netlist,
            "sha256": net["sha256"],
            "size": net["size"],
            "record": rec,
            "hqip": hqip,
            "log": log_path,
            "ram_size": ram,
            "message": f"firmware embedded into IP and netlist regenerated: {netlist}",
        }
    except Exception as exc:
        if isinstance(exc, SocError) and os.path.isfile(log_path):
            exc.log = log_path
        for path, backup, previous in backups:
            build_mod._restore_file(path, backup, previous)
        shutil.rmtree(run_dir, ignore_errors=True)
        raise


def _tb_references_module(tb_path: str, module: str) -> bool:
    try:
        text = open(tb_path, "r", encoding="utf-8", errors="replace").read()
    except OSError:
        return False
    return bool(re.search(r"\b" + re.escape(module) + r"\s+(\w+)\s*\(", text))


def _export_plain_netlist(
    hqip: str, work: str, want_sdf: bool, cfg: dict, runner, *, family: str, export_log: str
) -> tuple[str, Optional[str]]:
    module = read_hqip_value(hqip, "output_module") or "xsIP_Tiny_SoC"
    device = read_hqip_value(hqip, "device")
    if not device:
        raise SocError("PROJECT_INVALID", f".hqip is missing device=: {hqip}", stage="sim")
    netlist_src = os.path.splitext(hqip)[0] + ".v"
    if not os.path.isfile(netlist_src):
        raise SocError(
            "ARTIFACT_INVALID",
            f"IP netlist not found: {netlist_src} (run -soc build all or -soc fw first)",
            stage="sim",
            next="hqbuddy -soc build all --project <DIR>",
        )
    hq = tools_mod.hqfpga_component(cfg, purpose="fpga")
    if not hq.get("ok"):
        raise SocError(
            hq.get("reason_code") or "TOOL_MISSING",
            hq.get("message") or "HqFpga not found",
            stage="sim",
            next=hq.get("fix", ""),
            tools=[hq],
        )
    fam = family
    v_out = os.path.join(work, "sim_plain.v").replace("\\", "/")
    sdf_out = os.path.join(work, "sim_plain.sdf").replace("\\", "/")
    tcl = (
        f"dv.setup {fam} {device}\n"
        f"design.analyze {{{netlist_src.replace(chr(92), '/')}}}\n"
        f"design.rtlsyn -top {module}\n"
        f"design.tdomap -no_ioins\n"
        f"nl.write {{{v_out}}}\n"
    )
    if want_sdf:
        tcl += f"nl.write {{{sdf_out}}} -sdf\n"
    tcl += 'puts "@@TS-EXPORT-DONE@@"\n'
    tcl_path = os.path.join(work, "export_plain.tcl")
    with open(_win_long_path(tcl_path), "w", encoding="gbk", errors="replace") as fh:
        fh.write(tcl)
    env = tools_mod.make_local_env([os.path.dirname(hq["exe"])], avoid_roots=[os.getcwd()])
    r = runner.run(
        launcher.side_session_cmd(hq["exe"], tcl_path),
        cwd=work,
        env=env,
        timeout=900,
        log_path=export_log,
    )
    if r.timed_out:
        raise SocError(
            "TIMEOUT", "plain netlist export timed out (900s)", stage="sim", log=export_log
        )
    if "@@TS-EXPORT-DONE@@" not in (r.output or "") or not os.path.isfile(v_out):
        raise SocError(
            "TOOL_FAILED",
            "plain netlist export failed: "
            + " | ".join((r.output or "").strip().splitlines()[-3:]),
            stage="sim",
            log=export_log,
            next="check the HqFpga installation and IP netlist",
        )
    sdf = sdf_out if want_sdf and os.path.isfile(sdf_out) else None
    return v_out, sdf


def _win_long_path(path: str) -> str:
    """Return an extended-length (``\\\\?\\``) path for Windows filesystem ops.

    Keep directory *layout* unchanged: every returned path still points at the
    same file, only the low-level open/makedirs/remove calls get the prefix so
    users on long APPDATA/TEMP roots do not hit MAX_PATH (WinError 2/3).
    """
    p = os.path.abspath(path)
    if os.name != "nt" or p.startswith("\\\\?\\"):
        return p
    if p.startswith("\\\\"):
        return "\\\\?\\UNC\\" + p[2:]
    return "\\\\?\\" + p


def _fs_rmtree(path: str) -> None:
    """Remove a directory tree without ever touching a user-owned path.

    Used only for run directories created by ``sim_tinysoc`` itself (hqbuddy
    owned marker verified before use).
    """
    target = _win_long_path(path) if os.name == "nt" else os.path.abspath(path)
    shutil.rmtree(target, ignore_errors=True)


def _decode_uart_bytes_from_log(text: str) -> tuple[list[int], str]:
    decoded = re.findall(r"UART RX decoded:\s*0x([0-9a-fA-F]{2})", text)
    data = [int(h, 16) for h in decoded]
    # Also accept ASCII-safe hex dumps produced by custom TBs? No: only the
    # protocol marker above is trusted to avoid log forgery via arbitrary text.
    chars = "".join(chr(b) if 32 <= b < 127 else f"<{b:02x}>" for b in data)
    return data, chars


def sim_tinysoc(
    project: project_mod.Project,
    *,
    mode: str = "smoke",
    tb_path: Optional[str] = None,
    expected_run: Optional[str] = None,
    expect: Optional[str] = None,
    time_str: str = "2ms",
    bitp: Optional[str] = None,
    work: Optional[str] = None,
    want_sdf: bool = False,
    timeout: int = 600,
    cfg: Optional[dict] = None,
    root: Optional[str] = None,
    runner=None,
) -> dict:
    cfg = cfg if cfg is not None else config_mod.load_config()
    runner = runner or runner_mod.get_runner()
    if mode == "smoke" and expect is not None:
        raise SocError(
            "BAD_ARGUMENT",
            "smoke mode does not allow --expect (expected text is only for firmware assertions)",
            stage="parse",
        )
    checks = preflight.require_checks(
        project, "smoke", command="sim", mode=mode, cfg=cfg, root=root, runner=runner
    )
    ms = next(
        (c.get("modelsim") for c in checks if c.get("id") == "modelsim" and c.get("modelsim")), None
    )
    if not ms or not ms.get("ok"):
        # collect checks may resolve again; keep robust
        ms = __import__("hqbuddy.soc.simenv", fromlist=["resolve_modelsim"]).resolve_modelsim(
            cfg, runner=runner
        )
        if not ms.get("ok"):
            raise SocError(
                ms.get("reason_code") or "TOOL_MISSING",
                ms.get("message") or "ModelSim is unavailable",
                stage="smoke",
                next=ms.get("fix", ""),
            )
    hqip = project.hqip
    if not hqip or not os.path.isfile(hqip):
        raise SocError("PROJECT_INVALID", f"Tiny_SoC .hqip does not exist: {hqip}", stage="sim")
    module = read_hqip_value(hqip, "output_module") or "xsIP_Tiny_SoC"
    default_tb = Path(__file__).resolve().parents[2] / "templates" / "tinysoc_tb.v"
    tb_abs = os.path.abspath(tb_path or default_tb)
    if not os.path.isfile(tb_abs):
        raise SocError("BAD_ARGUMENT", f"TB file not found: {tb_path}", stage="sim")
    if mode == "firmware":
        if not expect:
            raise SocError(
                "BAD_ARGUMENT", "firmware mode requires non-empty --expect text", stage="parse"
            )
        embedded = _verified_embed(project)
        if expected_run and embedded.get("run_id") != expected_run:
            raise SocError(
                "ARTIFACT_STALE",
                "the specified firmware was replaced by another embed",
                stage="sim",
            )
    dev = project.tiny_device()
    if not dev:
        raise SocError(
            "PROJECT_INVALID",
            "Tiny_SoC project is missing device (soc.json or device= in .hqip)",
            stage="sim",
            target="tinysoc",
        )
    sim_lib = targets_mod.sim_library_for_tiny_device(dev)
    sim_family = targets_mod.family_for_tiny_device(dev)
    if work:
        # --work only selects a *parent* root; each run creates its own
        # isolated run dir beneath it.  Never touch the user's own tree.
        run_name = f"sim_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}"
        work_dir = os.path.join(os.path.abspath(work), run_name)
        os.makedirs(_win_long_path(work_dir), exist_ok=False)
    else:
        work_dir = tempfile.mkdtemp(prefix="hqbuddy_tinysim_")
    work_fs = _win_long_path(work_dir)
    owned_marker = os.path.join(work_fs, ".hqbuddy-sim-run")
    with open(owned_marker, "w", encoding="utf-8") as fh:
        fh.write("hqbuddy tinysoc sim run dir\n")
    logs_dir = os.path.join(project.state_dir, "logs", os.path.basename(work_dir))
    os.makedirs(logs_dir, exist_ok=False)
    log_path = os.path.join(logs_dir, "vsim.log")
    # Keep logs outside the disposable ModelSim workspace.
    try:
        v_plain, sdf = _export_plain_netlist(
            hqip,
            work_dir,
            want_sdf,
            cfg,
            runner,
            family=sim_family,
            export_log=os.path.join(logs_dir, "export.log"),
        )
        warnings = []
        if not _tb_references_module(tb_abs, module):
            warnings.append(
                f"{module} instantiation not found in TB: the TB must instantiate the netlist top and name the instance dut, plus xsGSR/xsPWR"
            )
        # ModelSim commands run in this run dir only: vlib creates a fresh
        # ``work`` library *inside* it; vlog/first vsim pick up MODELSIM from
        # the local modelsim.ini copy below.  Pre-existing libraries in the
        # user tree are never touched because work_dir is hqbuddy-owned.
        ms_root = ms.get("path", "")
        install_ini = os.path.join(ms_root, "modelsim.ini")
        local_ini = os.path.join(work_fs, "modelsim.ini")
        if os.path.isfile(install_ini):
            shutil.copyfile(install_ini, local_ini)
        ms_env = tools_mod.make_local_env(
            [ms.get("bin_dir") or ""], avoid_roots=[project.root, work_dir]
        )
        if os.path.isfile(local_ini):
            ms_env["MODELSIM"] = local_ini
        vsim = ms["exe"]
        logs = []

        def _run_ms(args, log_name, to=1800):
            lp = os.path.join(logs_dir, log_name)
            r = runner.run(args, cwd=work_dir, env=ms_env, timeout=to, log_path=lp)
            logs.append(lp)
            if r.timed_out:
                raise SocError(
                    "TIMEOUT",
                    f"ModelSim {os.path.basename(args[0])} timed out ({to}s)",
                    stage="sim",
                    log=lp,
                )
            if r.returncode != 0:
                raise SocError(
                    "TOOL_FAILED",
                    f"ModelSim {os.path.basename(args[0])} failed (exit {r.returncode}): "
                    f"{' | '.join((r.output or '').strip().splitlines()[-3:])}",
                    stage="sim",
                    log=lp,
                )
            return r, lp

        vlog = ms["tools"]["vlog"]
        vlib = ms["tools"]["vlib"]
        _run_ms([vlib, "work"], "vlib.log", 120)
        r_v1, l_v1 = _run_ms(
            [vlog, "+define+SIM", "-work", "work", v_plain], "vlog_netlist.log", 600
        )
        r_v2, l_v2 = _run_ms(
            [vlog, "+define+SIM", "-work", "work", tb_abs.replace("\\", "/")], "vlog_tb.log", 300
        )
        do_path = os.path.join(work_dir, "run_tinysoc.do")
        with open(do_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(f"run {time_str}\nquit -f\n")
        vsim_args = [vsim, "-c", "-t", "1ns", "-L", sim_lib]
        if sdf:
            vsim_args += ["-sdftyp", f"/tb_tinysoc/dut={sdf.replace(os.sep, '/')}"]
        if bitp:
            vsim_args += [f"-gTB_BITP={bitp}"]
        vsim_args += ["-voptargs=+acc", "work.tb_tinysoc", "-do", do_path]
        r_sim, l_sim = _run_ms(vsim_args, "vsim.log", timeout)
        text = "\n".join(
            open(p, "r", encoding="utf-8", errors="replace").read() for p in (l_v1, l_v2, l_sim)
        )
        # Never use pre-existing log content; only outputs from this run.
        errs = [ln for ln in text.splitlines() if re.search(r"\*\*\s*(Error|Fatal)", ln, re.I)]
        if errs:
            raise SocError(
                "SIM_MISMATCH" if mode == "firmware" else "TOOL_FAILED",
                "simulation log contains Error/Fatal: " + " | ".join(errs[:2]),
                stage="sim",
                log=log_path,
                warnings=warnings,
            )
        data, chars = _decode_uart_bytes_from_log(
            Path(l_sim).read_text(encoding="utf-8", errors="replace")
        )
        result = {
            "ok": True,
            "exit_code": 0,
            "code": "OK",
            "stage": "sim",
            "target": "tinysoc",
            "mode": mode,
            "log": log_path,
            "device": dev,
            "fpga_family": sim_family,
            "sim_library": sim_lib,
            "warnings": warnings,
            "sim_time": time_str,
            "decoded_bytes": data,
            "uart_text": chars,
            "timing_checked": bool(sdf),
            "firmware_verified": False,
            "preload": {
                "available": False,
                "note": "Tiny_SoC firmware is embedded in IP netlist init",
            },
        }
        if mode == "firmware":
            if _verified_embed(project) != embedded:
                raise SocError(
                    "ARTIFACT_STALE",
                    "the firmware embed record changed during simulation",
                    stage="sim",
                    log=log_path,
                )
            exp_bytes = expect.encode("utf-8")
            # Find contiguous byte subsequence in decoded UART stream.
            found = any(
                data[i : i + len(exp_bytes)] == list(exp_bytes)
                for i in range(max(0, len(data) - len(exp_bytes) + 1))
            )
            if not found:
                raise SocError(
                    "UART_MISMATCH",
                    f"decoded UART output does not contain a contiguous match for expected text: expected={expect!r}, actual={chars!r}",
                    stage="sim",
                    log=log_path,
                    target="tinysoc",
                    mode=mode,
                    next="check firmware output text, TB and baud rate (TB_BITP)",
                    warnings=warnings,
                )
            result["firmware_verified"] = Path(tb_abs).read_bytes() == default_tb.read_bytes()
            if not result["firmware_verified"]:
                warnings.append(
                    "custom TB output is only used for matching, not as firmware verification evidence from the built-in UART monitor"
                )
            result["expect"] = expect
            result["expect_matched"] = True
            result["firmware_evidence"] = {
                "netlist_stage": "ok",
                "fw_sha256": embedded["fw_sha256"],
                "netlist_sha256": embedded["netlist_sha256"],
                "uart_protocol": "TB UART RX decoded 0xNN bytes, contiguous match",
            }
            result["message"] = f"Tiny_SoC netlist simulation passed, UART matched: {expect!r}"
        else:
            result["message"] = "Tiny_SoC netlist simulation completed"
        return result
    except SocError as exc:
        if not exc.log and os.path.isfile(log_path):
            exc.log = log_path
        raise
    finally:
        # Only remove the run directory we created and can prove is ours
        # (ownership marker + hqbuddy run-dir naming).  The --work parent,
        # user work libs, configs and logs are never touched.
        try:
            if os.path.isfile(owned_marker) and os.path.basename(work_dir).startswith(
                ("sim_", "hqbuddy_tinysim_")
            ):
                _fs_rmtree(work_dir)
        except OSError:
            pass


def cmd_ocd(
    project: Optional[project_mod.Project],
    *,
    cfg: Optional[dict] = None,
    root: Optional[str] = None,
    runner=None,
) -> dict:
    cfg = cfg if cfg is not None else config_mod.load_config()
    runner = runner or runner_mod.get_runner()
    # Locate vendor OpenOCD: config/PATH via resolve_component, then managed/legacy paths.
    avoid = [project.root] if project else []
    found = tools_mod.resolve_component(
        "openocd",
        cfg=cfg,
        root=root,
        runner=runner,
        avoid_roots=avoid,
        target_id="tinysoc",
        purpose="ocd",
    )
    exe = found.get("exe") if found.get("ok") else ""
    if not exe:
        candidates = []
        home = os.path.expanduser("~")
        managed = tools_mod.get_managed_root(root)
        candidates += glob.glob(
            os.path.join(managed, "openocd*", "**", "bin", "openocd.exe"), recursive=True
        )
        candidates += glob.glob(
            os.path.join(managed, "openocd*", "**", "openocd.exe"), recursive=True
        )
        candidates += glob.glob(
            os.path.join(home, ".hqbuddy", "tools", "openocd-xist", "bin", "openocd.exe")
        )
        candidates += glob.glob(
            os.path.join(home, ".hqbuddy", "tools", "openocd-xist", "openocd.exe")
        )
        candidates += glob.glob(
            os.path.join(
                home, ".hqbuddy", "tools", "xpack", "xpack-openocd-*", "bin", "openocd.exe"
            )
        )
        for c in candidates:
            if os.path.isfile(c):
                exe = c
                break
    if not exe:
        raise SocError(
            "TOOL_MISSING",
            "OpenOCD not found (Tiny_SoC requires the vendor build with built-in vexriscv target)",
            stage="ocd",
            target="tinysoc",
            next=(
                "download the official openocd.zip and extract it to %APPDATA%/hqbuddy/toolchains/openocd-xist or "
                '%USERPROFILE%/.hqbuddy/tools/openocd-xist, or set "openocd" in config.json'
            ),
        )
    ocd_dir = (
        os.path.dirname(os.path.dirname(exe))
        if os.path.basename(os.path.dirname(exe)).lower() == "bin"
        else os.path.dirname(exe)
    )
    cfg_dir = os.path.join(ocd_dir, "cfg")
    soft_cfg = os.path.join(cfg_dir, "debug_softTap.cfg")
    warnings = []
    if "xist" not in exe.lower() and not os.path.isfile(soft_cfg):
        warnings.append(
            "current OpenOCD may not be the vendor build (standard releases usually lack the vexriscv target)"
        )
    guide = [
        "Tiny_SoC online debugging (soft JTAG, UG00034 §5.5 + official debug_softTap.cfg):",
        f"  openocd -f {os.path.join(cfg_dir, 'cmsis-dap.cfg') if os.path.isdir(cfg_dir) else 'cmsis-dap.cfg'}",
        f"          -f {soft_cfg if os.path.isfile(soft_cfg) else 'debug_softTap.cfg'}",
        "  key parameters: TAP irlen=4 expected-id 0x10001fff; target vexriscv dbgbase 0xF00F0000;",
        "  requires env var workspace_loc and existence of workspace/software/cpu0.yaml (minimal yaml: debug: / - hardwareBreakpointCount: 4)",
        "  adapter: vendor OpenOCD has no XiST cable driver; use a CMSIS-DAP/J-Link/FTDI probe connected to the soft TAP",
        "  GDB: riscv-none-elf-gdb fw.elf; target extended-remote :3333; set arch riscv:rv32",
    ]
    return {
        "ok": True,
        "exit_code": 0,
        "code": "OK",
        "stage": "ocd",
        "target": "tinysoc",
        "openocd": exe,
        "cfg_dir": cfg_dir,
        "warnings": warnings,
        "guide": guide,
        "message": f"OpenOCD: {exe}",
    }


def cmd_boardtest(
    project: Optional[project_mod.Project],
    *,
    mode: Optional[str],
    tx_pin: str = "L23",
    rx_pin: str = "K26",
    clk_pin: str = "D19",
    model: Optional[str] = None,
    port: Optional[str] = None,
    baud: int = 115200,
    device: Optional[str] = None,
    download: bool = False,
    timeout: int = 300,
    cfg: Optional[dict] = None,
    root: Optional[str] = None,
    runner=None,
) -> dict:
    cfg = cfg if cfg is not None else config_mod.load_config()
    runner = runner or runner_mod.get_runner()
    if mode not in ("detect", "loopback"):
        raise SocError(
            "BAD_ARGUMENT",
            "boardtest requires --detect or --loopback",
            stage="parse",
            next="hqbuddy -soc boardtest --detect or --loopback --device <part>",
        )
    hq = tools_mod.hqfpga_component(cfg, purpose="merge")
    if not hq.get("ok"):
        raise SocError(
            hq.get("reason_code") or "TOOL_MISSING",
            hq.get("message") or "cable.exe not found",
            stage="boardtest",
            next=hq.get("fix", ""),
            tools=[hq],
        )
    cable = hq["exe"]
    env = tools_mod.make_local_env([os.path.dirname(cable)], avoid_roots=[os.getcwd()])
    log_path = os.path.join(
        tempfile.gettempdir(), "hqbuddy", "boardtest", f"boardtest_{artifacts.new_run_id()}.log"
    )
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    # detect_model
    if not model:
        r = runner.run([cable, "--detect_model"], env=env, timeout=120, log_path=log_path)
        if r.timed_out:
            raise SocError(
                "TIMEOUT", "cable --detect_model timed out (120s)", stage="boardtest", log=log_path
            )
        m = re.search(r"Device Model\s*:\s*(\S+)", r.output or "")
        mp = re.search(r"Package\s*:\s*(\S+)", r.output or "")
        if not m:
            raise SocError(
                "TOOL_FAILED",
                "detect_model did not report a Device Model (check downloader connection/driver): "
                + " | ".join((r.output or "").strip().splitlines()[-2:]),
                stage="boardtest",
                log=log_path,
            )
        model = m.group(1)
        pkg = mp.group(1) if mp else "?"
        warnings = []
    else:
        pkg = "?"
        warnings = []
    if mode == "detect":
        if (
            device
            and pkg != "?"
            and not pkg.upper().startswith(device.upper().rsplit("-", 1)[0][:10])
        ):
            warnings.append(f"project device={device} does not match measured package={pkg} prefix")
        return {
            "ok": True,
            "exit_code": 0,
            "code": "OK",
            "stage": "boardtest",
            "target": "tinysoc",
            "mode": "detect",
            "model": model,
            "package": pkg,
            "warnings": warnings,
            "log": log_path,
            "message": f"detect_model: {model} package={pkg}",
        }
    # loopback
    if not device:
        raise SocError(
            "BAD_ARGUMENT",
            "--loopback requires --device <part> (the detect package name cannot be used directly as the project device part)",
            stage="parse",
        )
    work = os.path.join(tempfile.gettempdir(), "hqbuddy_boardtest", time.strftime("%Y%m%d_%H%M%S"))
    os.makedirs(work, exist_ok=True)

    def _run_cli(args, to=1800):
        cmd = build_mod.cli_argv(args)
        r = runner.run(
            cmd, cwd=work, env=build_mod._child_env(None, []), timeout=to, log_path=log_path
        )
        if r.timed_out:
            raise SocError(
                "TIMEOUT",
                f"boardtest subcommand timed out: {' '.join(args)}",
                stage="boardtest",
                log=log_path,
            )
        if r.returncode != 0:
            raise SocError(
                "TOOL_FAILED",
                f"boardtest subcommand failed (exit {r.returncode}): {' '.join(args)}",
                stage="boardtest",
                log=log_path,
            )
        return r

    _run_cli(["-new_prj", "loopback", "-device", device])
    prj = os.path.join(work, "loopback.hqprj")
    if not os.path.isfile(prj):
        raise SocError(
            "TOOL_FAILED",
            "new_prj did not generate loopback.hqprj",
            stage="boardtest",
            log=log_path,
        )
    top_v = os.path.join(work, "top.v")
    with open(top_v, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(
            "// hqbuddy -soc boardtest loopback (txd=rxd)\n"
            "module top (\n    input  sys_clk,\n    output uart0_txd,\n    input  uart0_rxd\n);\n"
            "    assign uart0_txd = uart0_rxd;\nendmodule\n"
        )
    upc = os.path.join(work, "loopback.upc")
    with open(upc, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(
            f"phycst.start\n"
            f'phycst.pin.set {{sys_clk}} {clk_pin} -attr "IO_TYPE=LVCMOS33"\n'
            f'phycst.pin.set {{uart0_txd}} {tx_pin} -attr "IO_TYPE=LVCMOS33"\n'
            f'phycst.pin.set {{uart0_rxd}} {rx_pin} -attr "IO_TYPE=LVCMOS33"\n'
            f"phycst.end\n"
        )
    sdc = os.path.join(work, "loopback.sdc")
    with open(sdc, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("create_clock -period 40.0 [get_ports sys_clk]\n")
    _run_cli(["-add", top_v, upc, sdc, prj])
    _run_cli(["-set_top", "top", prj])
    _run_cli(["-build", prj], to=2400)
    candidates = [os.path.join(work, "hq_tcl", "loopback.bin"), os.path.join(work, "loopback.bin")]
    binf = next((p for p in candidates if os.path.isfile(p) and os.path.getsize(p) > 0), None)
    if not binf:
        raise SocError(
            "ARTIFACT_INVALID",
            "loopback build did not produce a bitstream",
            stage="boardtest",
            log=log_path,
        )
    if not download:
        return {
            "ok": True,
            "exit_code": 0,
            "code": "OK",
            "stage": "boardtest",
            "target": "tinysoc",
            "mode": "loopback",
            "model": model,
            "package": pkg,
            "bitstream": binf,
            "downloaded": False,
            "warnings": warnings,
            "log": log_path,
            "message": "loopback self-test bitstream built; --download not specified, hardware download skipped",
        }
    # Explicit authorization required to download
    if model == "?":
        raise SocError(
            "TOOL_MISSING",
            "missing measured downloader model --model; refusing to download",
            stage="boardtest",
        )
    r = runner.run(
        [cable, "--sealion", binf, "--model", model, "--Burst"],
        env=env,
        timeout=timeout,
        log_path=log_path,
    )
    if r.timed_out:
        raise SocError("TIMEOUT", "cable download timed out", stage="boardtest", log=log_path)
    out = r.output or ""
    if "Task completed" not in out or re.search(r"^\s*(error|fail)", out, re.M | re.I):
        raise SocError(
            "TOOL_FAILED",
            "download failed: " + " | ".join(out.strip().splitlines()[-2:]),
            stage="boardtest",
            log=log_path,
        )
    # Serial echo self-check (optional dependency pyserial)
    try:
        import serial  # type: ignore
    except ImportError:
        return {
            "ok": True,
            "exit_code": 0,
            "code": "OK",
            "stage": "boardtest",
            "target": "tinysoc",
            "mode": "loopback",
            "model": model,
            "package": pkg,
            "bitstream": binf,
            "downloaded": True,
            "serial_checked": False,
            "warnings": warnings + ["pyserial not installed; skipping serial echo self-test"],
            "log": log_path,
            "message": "loopback bitstream downloaded; serial self-test skipped",
        }
    ports = [port] if port else [f"COM{n}" for n in range(1, 33)]
    opened = None
    for p in ports:
        try:
            opened = serial.Serial(p, baud, timeout=1)
            break
        except Exception:
            continue
    if not opened:
        raise SocError(
            "TOOL_FAILED",
            "no openable serial port found (specify --port or check drivers)",
            stage="boardtest",
            log=log_path,
        )
    time.sleep(0.5)
    opened.reset_input_buffer()
    opened.write(b"LOOPBACK-OK-12345")
    opened.flush()
    time.sleep(1)
    buf = opened.read(4096)
    opened.close()
    if b"LOOPBACK-OK" not in buf:
        raise SocError(
            "ASSERTION_FAILED",
            f"no echo received (got {buf!r}); check tx/rx pins or wiring",
            stage="boardtest",
            log=log_path,
        )
    return {
        "ok": True,
        "exit_code": 0,
        "code": "OK",
        "stage": "boardtest",
        "target": "tinysoc",
        "mode": "loopback",
        "model": model,
        "package": pkg,
        "bitstream": binf,
        "downloaded": True,
        "serial_checked": True,
        "warnings": warnings,
        "log": log_path,
        "message": "loopback serial echo self-test passed",
    }
