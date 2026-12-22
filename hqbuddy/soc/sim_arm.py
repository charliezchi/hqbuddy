# -*- coding: utf-8 -*-
"""Encrypted-model simulation for STAR (Cortex-M33) ARM targets (R09/R10).

Hard constraint: only the vendor encrypted model ``xsSTAR.vp`` from the
selected HqFpga installation and the trusted ``XiST_SHARK`` simulation
library are used.  No plaintext core source search, fallback or
``--core-rtl`` path exists.  Wrapper adaptation, testbench and work library
are created only inside a fresh temporary directory; project and install
trees are never modified.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from typing import Optional

from .. import config as config_mod
from . import artifacts, preflight
from . import project as project_mod
from . import runner as runner_mod
from . import simenv as simenv_mod
from . import tools as tools_mod
from .errors import SocError
from .uart import decode_uart_8n1

TIMING_DISCLAIMER = "Functional simulation only +notimingchecks, timing_checked=false"
REQUIRED_STAR_PORTS = {
    "DONE_GWE": "1'b1",
    "SRAMTEST": "80'd0",
    "power_enable": "1'b1",
    "power_enable1": "1'b1",
    "power_enable2": "1'b1",
    "power_enable3": "1'b1",
}


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def _mask_verilog(text: str) -> str:
    """Return a same-length copy with comments/strings replaced by spaces."""
    out = list(text)
    i = 0
    n = len(text)
    state = "code"
    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if state == "code":
            if c == "/" and nxt == "/":
                state = "line"
                out[i] = out[i + 1] = " "
                i += 2
                continue
            if c == "/" and nxt == "*":
                state = "block"
                out[i] = out[i + 1] = " "
                i += 2
                continue
            if c == '"':
                state = "string"
                out[i] = " "
                i += 1
                continue
            i += 1
        elif state == "line":
            if c == "\n":
                state = "code"
            else:
                out[i] = " "
            i += 1
        elif state == "block":
            if c == "*" and nxt == "/":
                out[i] = out[i + 1] = " "
                state = "code"
                i += 2
                continue
            if c != "\n":
                out[i] = " "
            i += 1
        elif state == "string":
            if c == "\\":
                out[i] = " "
                if i + 1 < n:
                    out[i + 1] = " "
                i += 2
                continue
            if c == '"':
                state = "code"
            out[i] = " "
            i += 1
    return "".join(out)


def _find_matching_paren(masked: str, open_idx: int) -> Optional[int]:
    depth = 0
    for i in range(open_idx, len(masked)):
        ch = masked[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
    return None


def _const_is_zero(expr: str) -> Optional[bool]:
    s = expr.strip()
    if not re.fullmatch(r"(?:\d+)?'[bBdDhHoO][0-9a-fA-F_]+|\d+", s):
        return None
    m = re.fullmatch(r"(?:\d+)?'[bBdDhHoO]([0-9a-fA-F_]+)", s)
    digits = m.group(1).replace("_", "") if m else s
    try:
        base = 10
        if m:
            letter = s.split("'", 1)[1][0].lower()
            base = {"b": 2, "d": 10, "h": 16, "o": 8}[letter]
        return int(digits, base) == 0
    except ValueError:
        return None


def adapt_star_wrapper(text: str, *, source_name: str = "xsIP_STAR_Processor.v") -> dict:
    """Adapt the vendor STAR wrapper in memory (idempotent, comment-safe).

    Replaces the single ``STAR u_star (`` (or already ``xsSTAR ...``)
    instance with ``xsSTAR`` and adds only missing tie-off ports
    (DONE_GWE/SRAMTEST/power_enable*), preserving existing connections,
    parameters, comments and all other instances.
    """
    masked = _mask_verilog(text)
    matches = []
    for m in re.finditer(r"\b(STAR|xsSTAR)\s+(\w+)\s*\(", masked):
        # Exclude module declarations such as "module STAR #(..."
        before = masked[max(0, m.start() - 30) : m.start()]
        if re.search(r"\bmodule\s*$", before):
            continue
        matches.append((m.start(), m.end(), m.group(1), m.group(2)))
    if not matches:
        raise SocError(
            "SIM_MISMATCH",
            f"{source_name}: no supported STAR/xsSTAR instance found (unknown wrapper signature)",
            stage="adapter",
            next="Use xsIP_STAR_Processor.v from official ex4_uart, or adapt the new signature per the design docs",
        )
    if len(matches) > 1:
        raise SocError(
            "SIM_MISMATCH",
            f"{source_name}: found {len(matches)} STAR/xsSTAR instances (duplicate instances), refusing to adapt",
            stage="adapter",
        )
    start, end, module, inst = matches[0]
    if module == "STAR" and inst != "u_star":
        raise SocError(
            "SIM_MISMATCH",
            f"{source_name}: unknown STAR instance signature '{module} {inst}' (expected STAR u_star)",
            stage="adapter",
        )
    if module == "xsSTAR" and inst != "u_star":
        # Already-adapted 50K wrapper uses xsSTAR inst, but for SK7Z-80 require
        # the known u_star signature; register-specific adapter rejects.
        raise SocError(
            "SIM_MISMATCH",
            f"{source_name}: unknown xsSTAR instance name '{inst}' (expected u_star)",
            stage="adapter",
        )
    open_idx = end - 1
    close_idx = _find_matching_paren(masked, open_idx)
    if close_idx is None:
        raise SocError(
            "SIM_MISMATCH",
            f"{source_name}: unmatched parenthesis in STAR port list",
            stage="adapter",
        )
    after = masked[close_idx + 1 :].lstrip()
    if not after.startswith(";"):
        raise SocError(
            "SIM_MISMATCH",
            f"{source_name}: STAR instance missing terminating semicolon",
            stage="adapter",
        )

    port_region_orig = text[open_idx + 1 : close_idx]
    port_region_masked = masked[open_idx + 1 : close_idx]
    existing: dict[str, str] = {}
    duplicate = set()
    for pm in re.finditer(r"\.(\w+)\s*\(", port_region_masked):
        pname = pm.group(1)
        p_open_rel = pm.end() - 1
        p_close_rel = _find_matching_paren(port_region_masked, p_open_rel)
        if p_close_rel is None:
            raise SocError(
                "SIM_MISMATCH",
                f"{source_name}: unmatched parenthesis for port {pname}",
                stage="adapter",
            )
        expr = port_region_orig[p_open_rel + 1 : p_close_rel].strip()
        if pname in existing:
            duplicate.add(pname)
        existing[pname] = expr
    if duplicate:
        raise SocError(
            "SIM_MISMATCH",
            f"{source_name}: duplicate port connections {sorted(duplicate)} (port conflict)",
            stage="adapter",
        )
    for pname, expr in existing.items():
        if pname in REQUIRED_STAR_PORTS and expr == "":
            raise SocError(
                "SIM_MISMATCH",
                f"{source_name}: required port {pname} is an empty connection (port conflict)",
                stage="adapter",
            )
    missing: list[tuple[str, str]] = []
    preserved: list[str] = []
    for pname, val in REQUIRED_STAR_PORTS.items():
        if pname in existing:
            expr = existing[pname]
            is_zero = _const_is_zero(expr)
            if pname == "SRAMTEST":
                if is_zero is False:
                    raise SocError(
                        "SIM_MISMATCH",
                        f"{source_name}: SRAMTEST is connected to non-zero constant {expr} (port conflict)",
                        stage="adapter",
                    )
            else:
                if is_zero is True:
                    raise SocError(
                        "SIM_MISMATCH",
                        f"{source_name}: {pname} is connected to 0 (port conflict, should be active high)",
                        stage="adapter",
                    )
            preserved.append(pname)
        else:
            missing.append((pname, val))

    changed = False
    new_text = text
    if missing:
        # Insert after the last significant character inside the port list.
        # Do this BEFORE renaming the module token so original offsets stay valid.
        last_sig = -1
        for idx in range(len(port_region_masked) - 1, -1, -1):
            if not port_region_masked[idx].isspace():
                last_sig = idx
                break
        line_start = text.rfind("\n", 0, start) + 1
        indent = re.match(r"[ \t]*", text[line_start:start]).group(0)
        if last_sig < 0:
            sep = ""
            insert_pos = open_idx + 1
            block = (
                "\n"
                + indent
                + "    "
                + (",\n" + indent + "    ").join(f".{p}({v})" for p, v in missing)
                + "\n"
                + indent
            )
        else:
            insert_rel = last_sig + 1
            char_at = port_region_orig[last_sig] if last_sig < len(port_region_orig) else ""
            sep = "" if char_at == "," else ","
            insert_pos = open_idx + 1 + insert_rel
            block = (
                sep
                + "\n"
                + indent
                + "    "
                + (",\n" + indent + "    ").join(f".{p}({v})" for p, v in missing)
                + "\n"
                + indent
            )
        new_text = new_text[:insert_pos] + block + new_text[insert_pos:]
        changed = True
    if module != "xsSTAR":
        new_text = new_text[:start] + "xsSTAR" + new_text[start + len(module) :]
        changed = True
    # Validate result syntax basics and idempotency.
    return {
        "text": new_text,
        "changed": changed,
        "module": module,
        "new_module": "xsSTAR",
        "instance": inst,
        "added_ports": [p for p, _ in missing],
        "preserved_ports": preserved,
        "existing_ports": sorted(existing),
        "original_sha256": _sha256_text(text),
        "adapted_sha256": _sha256_text(new_text),
        "source": source_name,
    }


def _parse_top_module_ports(text: str) -> tuple[Optional[str], dict]:
    masked = _mask_verilog(text)
    m = re.search(r"\bmodule\s+(\w+)\s*(?:#\s*\(.*?\)\s*)?\((.*?)\)\s*;", masked, re.S)
    if not m:
        return None, {}
    name = m.group(1)
    header = m.group(2)
    ports = {}
    for pm in re.finditer(
        r"\b(input|output|inout)\b\s*(?:wire|reg|logic)?\s*(?:signed)?\s*(?:\[[^\]]+\]\s*)?([A-Za-z_]\w*)",
        header,
    ):
        ports[pm.group(2)] = pm.group(1)
    if not ports:
        # Non-ANSI port list: collect names then default direction unknown
        for tok in re.findall(r"[A-Za-z_]\w*", header):
            ports[tok] = "inout"
    return name, ports


def parse_sim_time_ns(value: str) -> float:
    if not isinstance(value, str) or not value.strip():
        raise SocError(
            "BAD_ARGUMENT",
            "--time requires a positive value with unit, e.g. 201us / 20ms / 500ns",
            stage="parse",
        )
    m = re.fullmatch(r"\s*([0-9]+(?:\.[0-9]+)?)\s*(ns|us|ms|s)\s*", value)
    if not m:
        raise SocError(
            "BAD_ARGUMENT",
            f"Invalid --time '{value}': must be a positive value with unit (ns/us/ms/s)",
            stage="parse",
        )
    num = float(m.group(1))
    if num <= 0:
        raise SocError("BAD_ARGUMENT", f"--time must be positive: {value}", stage="parse")
    mult = {"ns": 1.0, "us": 1e3, "ms": 1e6, "s": 1e9}[m.group(2)]
    return num * mult


def validate_firmware(raw: bytes, spec, *, path: str = "fw.bin") -> dict:
    """Validate raw ARM firmware image header vectors/range (R10/A18)."""
    if not raw:
        raise SocError(
            "ARTIFACT_INVALID",
            "Firmware is empty (0 bytes), refusing to simulate",
            stage="firmware",
            target=spec.id,
        )
    # Reject text HEX masquerading as BIN
    sample = raw[:4096]
    is_text = b"\x00" not in sample and all(b in b"0123456789abcdefABCDEF: \t\r\n" for b in sample)
    if sample.lstrip().startswith(b":") or (is_text and b"\n" in sample):
        raise SocError(
            "BAD_FORMAT",
            "Text HEX content detected; only raw BIN is supported initially, text HEX is not treated as BIN",
            stage="firmware",
            target=spec.id,
            next="Use objcopy -O binary to produce a raw BIN",
        )
    if len(raw) > spec.irom.size:
        raise SocError(
            "ARTIFACT_INVALID",
            f"Firmware size {len(raw)} B exceeds IROM capacity {spec.irom.size} B",
            stage="firmware",
            target=spec.id,
        )
    if len(raw) < 8:
        raise SocError(
            "ARTIFACT_INVALID",
            "Firmware is smaller than 8 bytes and cannot contain MSP and reset vector",
            stage="firmware",
            target=spec.id,
        )
    msp = int.from_bytes(raw[0:4], "little")
    reset = int.from_bytes(raw[4:8], "little")
    if msp % 8 != 0:
        raise SocError(
            "ARTIFACT_INVALID",
            f"Initial MSP 0x{msp:08X} is not 8-byte aligned",
            stage="firmware",
            target=spec.id,
        )
    if not (spec.iram.base <= msp <= spec.iram.base + spec.iram.size):
        raise SocError(
            "ARTIFACT_INVALID",
            f"Initial MSP 0x{msp:08X} is outside the valid IRAM range "
            f"[0x{spec.iram.base:08X}, 0x{spec.iram.base + spec.iram.size:08X}]",
            stage="firmware",
            target=spec.id,
        )
    if (reset & 1) == 0:
        raise SocError(
            "ARTIFACT_INVALID",
            f"Reset vector 0x{reset:08X} is even (missing Thumb bit), refusing to simulate",
            stage="firmware",
            target=spec.id,
        )
    reset_addr = reset & ~1
    if not (spec.irom.base <= reset_addr < spec.irom.base + spec.irom.size):
        raise SocError(
            "ARTIFACT_INVALID",
            f"Reset vector address 0x{reset_addr:08X} is outside IROM range",
            stage="firmware",
            target=spec.id,
        )
    if reset_addr >= len(raw):
        raise SocError(
            "ARTIFACT_INVALID",
            f"Reset vector address 0x{reset_addr:08X} is outside firmware image length {len(raw)} B",
            stage="firmware",
            target=spec.id,
        )
    return {
        "path": path,
        "size": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "msp": f"0x{msp:08X}",
        "reset_vector": f"0x{reset:08X}",
        "reset_address": f"0x{reset_addr:08X}",
        "irom": {"base": f"0x{spec.irom.base:08X}", "size": spec.irom.size},
        "iram": {"base": f"0x{spec.iram.base:08X}", "size": spec.iram.size},
    }


# ---------------------------------------------------------------------------
# Preload capability (R10)
# ---------------------------------------------------------------------------

VERIFIED_BIST_MODEL_SHA256 = "dd419666b2a3918d9122739f9af1465e51c1d3a0db9fc74aa19010c499924364"

PRELOAD_EXPERIMENT = {
    "model": "build/common/sim/verilog/XIST/shark/xsSTAR.vp",
    "model_revision": "0.1 (2026-11-26 rev 0.1, header of official encrypted model)",
    "model_sha256": VERIFIED_BIST_MODEL_SHA256,
    "environment": "hqbuddy 4.0.3 + HqFpga 3.1.1 FT122026 + ModelSim SE-64 2020.4",
    "status": "unavailable",
    "summary": "No verifiable generic IROM firmware preload interface; exact model hash exposes a public BIST SRAM0 probe path only in a dedicated harness",
    "checks": [
        {
            "name": "encrypted model compile/load",
            "command": "vlog -work XiST_SHARK xsSTAR.vp / vopt -L XiST_SHARK",
            "result": "0 errors; module xsSTAR compiled and bound from XiST_SHARK (vopt: Loading module XiST_SHARK.xsSTAR)",
        },
        {
            "name": "public hierarchy introspection",
            "command": "find instances -r /tb_star/*",
            "result": "u_star instance type is xsSTAR; only project wrapper modules around it, no public preload module",
        },
        {
            "name": "protected internal objects",
            "command": "find signals /tb_star/dut/core_inst/inst/u_star/*",
            "result": "Returns only 133 top-level port signals; no internal registers/memories/preload hooks are visible",
        },
        {
            "name": "memory object discovery",
            "command": "mem list; mem list -r",
            "result": "Empty list: no memory objects inside the model accessible through public ModelSim interfaces",
        },
        {
            "name": "model interface review",
            "result": "Parameters are configuration items; public BIST pins DATARAM_BIST/BIST_CLK_CIB/RAM_CEBM/RAM_WEBM/RAM_AM/RAM_DM/RAM_BWEBM/RAM_Q allow internal 16 KiB SRAM0 write/read and SRAM-linked probe execution for the exact verified model hash in a dedicated harness; generic IROM 0x0 preload and UART firmware flow remain unverified/unsupported",
        },
    ],
    "conclusion": (
        "Generic IROM firmware preload and UART execution remain unsupported without a dedicated harness, "
        "so firmware mode returns PRELOAD_UNAVAILABLE (exit 3) by design. "
        "The exact model revision exposes public BIST access only to internal SRAM0; that scoped probe path "
        "does not open arbitrary BIN loading in the CLI."
    ),
    "vendor_request": [
        "Publicly supported memory initialization method (e.g. $readmemh/mem load hook, parameter, or public port protocol)",
        "Writable mapping, address offsets, and reset behavior for IROM 0x00000000 (2 MiB) / IRAM 0x20000000 (128 KiB)",
        "Verifiable read-back interface and licensing terms (plaintext core source not required)",
    ],
}

SRAM_BIST_SCOPE = (
    "Exact verified official model revision exposes public BIST pins for internal 16 KiB SRAM0 "
    "write/read and SRAM-linked probe execution in a dedicated harness; it does not provide "
    "generic IROM/UART firmware preload in the CLI."
)


def _file_sha256(path: str) -> str:
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()


def sram_bist_capability(model_path: str) -> dict:
    """Report the verified, model-hash-gated public BIST SRAM0 experiment."""
    sha = _file_sha256(model_path) if model_path and os.path.isfile(model_path) else ""
    return {
        "available": sha == VERIFIED_BIST_MODEL_SHA256,
        "model_sha256": sha,
        "verified_model_sha256": VERIFIED_BIST_MODEL_SHA256,
        "scope": SRAM_BIST_SCOPE,
    }


def preload_capability(*, cfg=None, root=None, runner=None) -> dict:
    """Report verified availability of a public generic firmware preload interface.

    The actual capability probe is implemented by our controlled experiments
    against the official encrypted model; until a verifiable generic preload
    interface is demonstrated this returns PRELOAD_UNAVAILABLE instead of
    pretending to load firmware. The separately verified public BIST SRAM0
    experiment is reported but does not open CLI firmware execution.
    """
    cfg = cfg or config_mod.load_config()
    v = tools_mod.resolve_hqfpga(cfg)
    model = ""
    if v:
        model = os.path.join(
            v["path"], "build", "common", "sim", "verilog", "XIST", "shark", "xsSTAR.vp"
        )
    model_ok = os.path.isfile(model)
    bist = sram_bist_capability(model if model_ok else "")
    message = "The current model provides no verifiable generic IROM firmware preload interface"
    if bist.get("available"):
        message += (
            "; the verified model revision exposes public BIST access only to internal "
            "16 KiB SRAM0 in a dedicated harness, not CLI firmware execution"
        )
    return {
        "available": False,
        "code": "PRELOAD_UNAVAILABLE",
        "message": message,
        "model": model if model_ok else "",
        "fix": (
            "Model smoke tests and existing firmware validation continue per docs; firmware execution requires the vendor to provide a public generic memory initialization interface/address map, "
            "or a model version supporting a public preload interface"
        ),
        "public_sram_bist": bist,
        "experiment": PRELOAD_EXPERIMENT,
    }


# ---------------------------------------------------------------------------
# Testbench generation and simulation
# ---------------------------------------------------------------------------


def _generate_tb(
    top_module: str, ports: dict, *, sim_end_ns: float, trace_file: str = "uart_trace.txt"
) -> str:
    required = ("CLK_IN", "RST_N", "UART0_TX", "UART0_RX", "SWD_CLK", "SWD_IO")
    missing = [p for p in required if p not in ports]
    if missing:
        raise SocError(
            "SIM_MISMATCH",
            f"Wrapper top module {top_module} is missing required ports: {', '.join(missing)}",
            stage="tb",
            next="Use the official STAR wrapper from ex4_uart",
        )
    civil_lines = []
    connections = []
    declared = set()
    for name, direction in ports.items():
        if name == "CLK_IN":
            connections.append(f".{name}(clk)")
        elif name == "RST_N":
            connections.append(f".{name}(rst_n)")
        elif name == "UART0_TX":
            connections.append(f".{name}(uart_tx)")
        elif name == "UART0_RX":
            connections.append(f".{name}(uart_rx)")
        elif name == "SWD_CLK":
            connections.append(f".{name}(swd_clk)")
        elif name in ("SWD_IO", "GPIO0", "GPIO1") or direction == "inout":
            if name not in declared:
                civil_lines.append(f"    wire {name}_wire;")
                declared.add(name)
            connections.append(f".{name}({name}_wire)")
        elif direction == "input":
            connections.append(f".{name}(1'b0)")
        else:
            connections.append(f".{name}()")
    end_int = int(round(sim_end_ns))
    lines = [
        "`timescale 1ns/1ps",
        "// Generated by hqbuddy -soc sim for encrypted STAR model smoke/firmware run.",
        "// Protocol: tb_star, 40 ns clock, reset release, uart_trace.txt transitions,",
        "// SIM_DONE marker with clock_edges/reset_released/tx.",
        "module tb_star;",
        "    reg clk = 1'b0;",
        "    reg rst_n = 1'b0;",
        "    reg swd_clk = 1'b0;",
        "    reg uart_rx = 1'b1;",
        "    wire uart_tx;",
        "    integer clk_edges = 0;",
        "    integer trace_fd = 0;",
        "    reg reset_released = 1'b0;",
        "    reg last_tx = 1'bx;",
        "    always #20 clk = ~clk;",
        "    always @(posedge clk) if (reset_released) clk_edges = clk_edges + 1;",
        "    " + top_module + " dut (",
        "        " + ",\n        ".join(connections),
        "    );",
        "    xsGSR xsGSR_INST (.GSR(1'b1));",
        "    xsPWR xsPWR_INST (.PUR(1'b1));",
        "    initial begin",
        f'        trace_fd = $fopen("{trace_file}", "w");',
        '        if (trace_fd == 0) begin $display("TB_ERROR cannot open trace file"); $finish; end',
        '        $fwrite(trace_fd, "TRACE 0 %b\\n", uart_tx);',
        "        last_tx = uart_tx;",
        "        #200;",
        "        rst_n = 1'b1;",
        "        reset_released = 1'b1;",
        '        $display("TB_RESET_RELEASED t=%0d", $time);',
        '        $fwrite(trace_fd, "RESET_RELEASE %0d\\n", $time);',
        "    end",
        "    always @(uart_tx) begin",
        "        if (trace_fd != 0) begin",
        '            $fwrite(trace_fd, "TRACE %0d %b\\n", $time, uart_tx);',
        "            last_tx = uart_tx;",
        "        end",
        "    end",
        "    initial begin",
        f"        #{end_int};",
        '        $fwrite(trace_fd, "CLOCK_EDGES %0d\\n", clk_edges);',
        '        $fwrite(trace_fd, "TX_FINAL %b\\n", uart_tx);',
        '        $fwrite(trace_fd, "TB_END %0d\\n", $time);',
        "        $fclose(trace_fd);",
        '        $display("SIM_DONE t=%0d clock_edges=%0d reset_released=1 tx=%b", $time, clk_edges, uart_tx);',
        "        $finish;",
        "    end",
        "endmodule",
    ]
    return "\n".join(lines) + "\n"


def _parse_trace_file(path: str) -> dict:
    events: list[tuple[float, str]] = []
    info: dict = {"events": events}
    try:
        text = open(path, "r", encoding="utf-8", errors="replace").read()
    except OSError:
        return info
    for line in text.splitlines():
        parts = line.strip().split()
        if not parts:
            continue
        tag = parts[0]
        if tag == "TRACE" and len(parts) >= 3:
            try:
                events.append((float(parts[1]), parts[2].lower()))
            except ValueError:
                pass
        elif tag in ("RESET_RELEASE", "TB_END") and len(parts) >= 2:
            try:
                info[tag.lower() + "_ns"] = float(parts[1])
            except ValueError:
                pass
        elif tag == "CLOCK_EDGES" and len(parts) >= 2:
            try:
                info["clock_edges"] = int(parts[1])
            except ValueError:
                pass
        elif tag == "TX_FINAL" and len(parts) >= 2:
            info["tx_final"] = parts[1].lower()
    return info


def _collect_warnings(text: str) -> list[str]:
    out = []
    for line in text.splitlines():
        s = line.strip()
        if re.search(r"\*\*\s*Warning", s) or s.startswith("Warning:"):
            out.append(s)
    # de-duplicate consecutive duplicates while preserving order
    uniq = []
    for w in out:
        if not uniq or uniq[-1] != w:
            uniq.append(w)
    return uniq


def _log_has_error(text: str) -> list[str]:
    errs = []
    for line in text.splitlines():
        s = line.strip()
        if (
            re.search(r"\*\*\s*(Error|Fatal)\b", s)
            or re.search(r"\bFatal\s*:", s)
            or re.search(r"^\s*Error\s*:", s)
            or "TB_ERROR" in s
        ):
            # Ignore summary lines like "Errors: 0"
            if re.search(r"\bErrors?\s*:\s*0\b", s, re.I):
                continue
            errs.append(s)
    return errs


def _read_log_text(path: str) -> str:
    try:
        data = open(path, "rb").read()
        return runner_mod.decode_output(data)
    except OSError:
        return ""


def run_star_sim(
    project: project_mod.Project,
    *,
    mode: str = "smoke",
    fw_path: Optional[str] = None,
    expect: Optional[str] = None,
    tb_path: Optional[str] = None,
    baud: Optional[int] = None,
    time_str: str = "201us",
    timeout: int = 300,
    cfg: Optional[dict] = None,
    root: Optional[str] = None,
    runner=None,
) -> dict:
    cfg = cfg or config_mod.load_config()
    runner = runner or runner_mod.get_runner()
    if mode not in ("smoke", "firmware"):
        raise SocError(
            "BAD_ARGUMENT", f"Unknown sim --mode '{mode}' (smoke|firmware)", stage="parse"
        )
    if project.target_id != "sk7z80":
        raise SocError(
            "UNSUPPORTED",
            f"Encrypted STAR simulation for target {project.target_id} is not yet available/verified",
            stage="sim",
            target=project.target_id,
            next="Currently only sk7z80 uses the official xsSTAR.vp; 30K/50K are unverified and not advertised as supported",
        )
    if not isinstance(timeout, int) or isinstance(timeout, bool) or timeout <= 0:
        raise SocError(
            "BAD_ARGUMENT", "--timeout must be a positive integer number of seconds", stage="parse"
        )
    sim_end_ns = parse_sim_time_ns(time_str)
    if mode == "smoke":
        if fw_path or expect is not None:
            raise SocError(
                "BAD_ARGUMENT", "smoke mode does not accept --fw/--expect", stage="parse"
            )
    else:
        if not fw_path:
            raise SocError("BAD_ARGUMENT", "firmware mode requires --fw <fw.bin>", stage="parse")
        if expect is None or expect == "":
            raise SocError(
                "BAD_ARGUMENT", "firmware mode requires non-empty --expect text", stage="parse"
            )
        fw_abs = os.path.abspath(fw_path)
        if not os.path.isfile(fw_abs):
            raise SocError(
                "BAD_ARGUMENT", f"Firmware file does not exist: {fw_path}", stage="firmware"
            )
        raw = open(fw_abs, "rb").read()
        fw_info = validate_firmware(raw, project.spec, path=fw_abs)
    # Preflight (for firmware, validate firmware BEFORE probing preload so bad
    # images get deterministic input errors even if model lacks preload).
    checks = preflight.require_checks(
        project, "smoke", command="sim", mode=mode, cfg=cfg, root=root, runner=runner
    )
    if mode == "firmware":
        pre = preload_capability(cfg=cfg, root=root, runner=runner)
        if not pre.get("available"):
            raise SocError(
                pre.get("code") or "PRELOAD_UNAVAILABLE",
                pre.get("message")
                or "The current model provides no verifiable generic IROM firmware preload interface",
                stage="preload",
                target="sk7z80",
                mode="firmware",
                next="hqbuddy -soc sim --mode smoke",
                details={"preload": pre, "firmware": fw_info, "model": pre.get("model", "")},
            )
        # Verified preload path is implemented below once a public interface exists.
        raise SocError(
            "PRELOAD_UNAVAILABLE",
            "Preload interface is not implemented yet (no verified public interface)",
            stage="preload",
            target="sk7z80",
            mode="firmware",
        )
    # Resolve components from checks / environment
    ms = simenv_mod.resolve_modelsim(cfg, runner=runner, avoid_roots=[project.root])
    if not ms.get("ok"):
        raise SocError(
            ms.get("reason_code") or "TOOL_MISSING",
            ms.get("message") or "ModelSim is unavailable",
            stage="modelsim",
            target="sk7z80",
            next=ms.get("fix", ""),
        )
    hq = tools_mod.hqfpga_component(cfg, purpose="fpga")
    if not hq.get("ok"):
        raise SocError(
            hq.get("reason_code") or "TOOL_MISSING",
            hq.get("message") or "HqFpga encrypted model not found",
            stage="model",
            target="sk7z80",
            next=hq.get("fix", ""),
        )
    model = simenv_mod.model_info(
        hq.get("hqfpga_root") or (hq.get("version_dict") or {}).get("path", ""), "shark"
    )
    if not model.get("ok"):
        raise SocError(
            model.get("reason_code") or "MODEL_MISSING",
            model.get("message") or "Missing official encrypted model xsSTAR.vp",
            stage="model",
            target="sk7z80",
            next="Fix the HqFpga installation and re-run hqbuddy -simlib",
        )
    # Never trust a model file located inside the project/work tree.
    try:
        if os.path.commonpath(
            [
                os.path.normcase(os.path.realpath(model["path"])),
                os.path.normcase(os.path.realpath(project.root)),
            ]
        ) == os.path.normcase(os.path.realpath(project.root)):
            raise SocError(
                "MODEL_UNTRUSTED",
                f"Encrypted model is inside the project directory; refusing to use a same-named model in the project: {model['path']}",
                stage="model",
                target="sk7z80",
                next="Use only the official xsSTAR.vp from the selected HqFpga install tree and re-run -simlib",
            )
    except ValueError:
        pass
    # Wrapper resolution & adaptation (in memory then temp file)
    wrapper_rel = project.data.get("wrapper") or project.spec.wrapper_relpath
    if not wrapper_rel:
        raise SocError(
            "PROJECT_INVALID", "Project does not declare a STAR wrapper path", stage="adapter"
        )
    try:
        wrapper_path = project_mod._contained(project.root, wrapper_rel)
    except SocError as exc:
        raise SocError(exc.code, exc.message, stage="adapter", target="sk7z80")
    if not os.path.isfile(wrapper_path):
        raise SocError(
            "PROJECT_INVALID",
            f"Missing STAR wrapper: {wrapper_path}",
            stage="adapter",
            target="sk7z80",
        )
    orig_bytes = open(wrapper_path, "rb").read()
    orig_sha = hashlib.sha256(orig_bytes).hexdigest()
    wrapper_text = runner_mod.decode_output(orig_bytes)
    adapted = adapt_star_wrapper(wrapper_text, source_name=os.path.basename(wrapper_path))
    top_module, top_ports = _parse_top_module_ports(adapted["text"])
    if not top_module:
        raise SocError(
            "SIM_MISMATCH",
            "Cannot parse STAR wrapper top-level module declaration",
            stage="adapter",
        )
    # Build TB (custom protocol or generated)
    if tb_path:
        tb_src_text = (
            open(tb_path, "r", encoding="utf-8", errors="replace").read()
            if os.path.isfile(tb_path)
            else ""
        )
        if not tb_src_text:
            raise SocError(
                "BAD_ARGUMENT", f"TB file does not exist or is empty: {tb_path}", stage="tb"
            )
        if not re.search(r"\bmodule\s+tb_star\b", _mask_verilog(tb_src_text)):
            raise SocError(
                "SIM_MISMATCH",
                "Custom --tb must follow the agreed protocol: top-level module tb_star, providing uart_trace.txt and the SIM_DONE monitor marker",
                stage="tb",
            )
        tb_text = tb_src_text
        custom_tb = True
    else:
        tb_text = _generate_tb(top_module, top_ports, sim_end_ns=sim_end_ns)
        custom_tb = False

    run_id = artifacts.new_run_id()
    keep_dir = os.path.join(tempfile.gettempdir(), "hqbuddy", "arm_sim_runs", run_id)
    work_dir = os.path.join(keep_dir, "work")
    logs_dir = os.path.join(keep_dir, "logs")
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(logs_dir, exist_ok=True)
    # clean local modelsim.ini copy (never modify install tree)
    ms_root = ms.get("path", "")
    install_ini = os.path.join(ms_root, "modelsim.ini")
    ini_text = ""
    if os.path.isfile(install_ini):
        ini_text = open(install_ini, "r", encoding="utf-8", errors="replace").read()
    local_ini = os.path.join(work_dir, "modelsim.ini")
    with open(local_ini, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(ini_text)
    adapted_path = os.path.join(keep_dir, "xsIP_STAR_Processor_adapted.v")
    tb_work_path = os.path.join(keep_dir, "tb_star.v")
    with open(adapted_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(adapted["text"])
    with open(tb_work_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(tb_text)

    ms_env = tools_mod.make_local_env(
        [ms.get("bin_dir") or ""], base_env=os.environ, avoid_roots=[project.root, os.getcwd()]
    )
    ms_env["MODELSIM"] = local_ini
    warnings: list[str] = []
    step_logs: list[str] = []
    start_utc = artifacts.utc_now()

    def _step(name: str, argv: list[str], to: int) -> runner_mod.RunResult:
        lp = os.path.join(logs_dir, name + ".log")
        step_logs.append(lp)
        r = runner.run(argv, cwd=work_dir, env=ms_env, timeout=to, log_path=lp)
        if r.timed_out:
            raise SocError(
                "TIMEOUT",
                f"{name} timed out ({to}s), process tree terminated",
                stage=name,
                target="sk7z80",
                log=lp,
                mode=mode,
            )
        text = _read_log_text(lp) or (r.output or "")
        warnings.extend(_collect_warnings(text))
        errs = _log_has_error(text)
        if re.search(
            r"license checkout|unable to checkout|checkout failed|licen[cs]e error|FLEXnet",
            text,
            re.I,
        ):
            detail = errs[0] if errs else ((text.strip().splitlines() or [""])[-1][:200])
            raise SocError(
                "LICENSE_UNAVAILABLE",
                f"ModelSim license checkout failed ({name}): {detail}",
                stage=name,
                target="sk7z80",
                log=lp,
                mode=mode,
                next="Check ModelSim/QuestaSim licensing and license environment variables (commercial components are never installed automatically)",
                warnings=warnings,
            )
        if r.returncode != 0 or errs:
            raise SocError(
                "TOOL_FAILED",
                f"{name} failed (exit {r.returncode})" + (f": {errs[0]}" if errs else ""),
                stage=name,
                target="sk7z80",
                log=lp,
                mode=mode,
                warnings=warnings,
            )
        return r

    try:
        tools = ms.get("tools") or {}
        vlib = tools.get("vlib")
        vlog = tools.get("vlog")
        vopt = tools.get("vopt")
        vsim = tools.get("vsim")
        if not all((vlib, vlog, vopt, vsim)):
            raise SocError("TOOL_MISSING", "ModelSim tools are incomplete", stage="modelsim")
        _step("vlib", [vlib, "work"], 120)
        _step("vlog_wrapper", [vlog, "-work", "work", adapted_path], 300)
        _step("vlog_tb", [vlog, "-work", "work", tb_work_path], 300)
        # Explicit optimization step (checks exit code and transcript errors).
        opt_name = "sim_opt"
        _step(
            "vopt", [vopt, "-work", "work", "-L", "XiST_SHARK", "-o", opt_name, "work.tb_star"], 600
        )
        run_time_arg = time_str
        do_file = os.path.join(work_dir, "run_sim.do")
        with open(do_file, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(f"run {run_time_arg}\nquit -f\n")
        vsim_args = [
            vsim,
            "-c",
            "-t",
            "1ns",
            "-L",
            "XiST_SHARK",
            "+notimingchecks",
            opt_name,
            "-do",
            do_file,
        ]
        _step("vsim", vsim_args, timeout)
        trace_work = os.path.join(work_dir, "uart_trace.txt")
        trace_saved = os.path.join(keep_dir, "uart_trace.txt")
        if not os.path.isfile(trace_work):
            raise SocError(
                "ASSERTION_FAILED",
                "Simulation did not generate uart_trace.txt (TB did not follow the monitor protocol or did not run)",
                stage="vsim",
                target="sk7z80",
                mode=mode,
                log=os.path.join(logs_dir, "vsim.log"),
                warnings=warnings,
            )
        shutil.copyfile(trace_work, trace_saved)
        trace = _parse_trace_file(trace_saved)
        vsim_log = os.path.join(logs_dir, "vsim.log")
        vsim_text = _read_log_text(vsim_log)
        sim_done = [ln.strip() for ln in vsim_text.splitlines() if "SIM_DONE" in ln]
        # Assertions on smoke/firmware evidence
        reset_ns = trace.get("reset_release_ns")
        if not reset_ns or reset_ns <= 0:
            raise SocError(
                "ASSERTION_FAILED",
                "Simulation did not observe the reset release marker",
                stage="vsim",
                target="sk7z80",
                mode=mode,
                log=vsim_log,
                warnings=warnings,
            )
        clock_edges = trace.get("clock_edges")
        if not clock_edges or clock_edges <= 0:
            raise SocError(
                "ASSERTION_FAILED",
                f"Simulation clock is not running (clock_edges={clock_edges})",
                stage="vsim",
                target="sk7z80",
                mode=mode,
                log=vsim_log,
                warnings=warnings,
            )
        tb_end = trace.get("tb_end_ns")
        if tb_end is None or tb_end + 1e-6 < sim_end_ns:
            raise SocError(
                "ASSERTION_FAILED",
                f"Simulation did not reach the specified time (TB_END={tb_end}ns < target {sim_end_ns}ns, may have exited early)",
                stage="vsim",
                target="sk7z80",
                mode=mode,
                log=vsim_log,
                warnings=warnings,
            )
        if not sim_done:
            raise SocError(
                "ASSERTION_FAILED",
                "This vsim transcript is missing the SIM_DONE end marker (early exit or forged stale log)",
                stage="vsim",
                target="sk7z80",
                mode=mode,
                log=vsim_log,
                warnings=warnings,
            )
        tx_final = trace.get("tx_final", "x")
        if tx_final not in ("0", "1"):
            raise SocError(
                "ASSERTION_FAILED",
                f"Simulation final TX is {tx_final.upper()} (unknown four-state value, cannot pass smoke)",
                stage="vsim",
                target="sk7z80",
                mode=mode,
                log=vsim_log,
                warnings=warnings,
            )
        decode_baud = float(baud or _detect_wrapper_baud(wrapper_text))
        dec = decode_uart_8n1(trace["events"], baud=decode_baud, start_ns=reset_ns, end_ns=tb_end)
        # For this target, X/Z on TX after reset release is a verification failure.
        if dec.xz_events:
            raise SocError(
                "ASSERTION_FAILED",
                dec.errors[0] if dec.errors else "X/Z appeared on TX line",
                stage="uart",
                target="sk7z80",
                mode=mode,
                log=vsim_log,
                warnings=warnings,
                details={"uart": dec.to_dict()},
            )
        expected_sha = orig_sha
        post_orig_sha = hashlib.sha256(open(wrapper_path, "rb").read()).hexdigest()
        if post_orig_sha != expected_sha:
            raise SocError(
                "ASSERTION_FAILED",
                "Original wrapper file was modified during simulation (only a temporary copy should be adapted)",
                stage="adapter",
                target="sk7z80",
                mode=mode,
                log=vsim_log,
            )
        summary = {
            "schema": 1,
            "command": "sim",
            "target": "sk7z80",
            "mode": mode,
            "ok": True,
            "exit_code": 0,
            "code": "OK",
            "stage": "sim",
            "message": "Encrypted model smoke passed (smoke_pass; firmware_verified=false)"
            if mode == "smoke"
            else "",
            "smoke_pass": mode == "smoke",
            "firmware_verified": False,
            "timing_checked": False,
            "timing_note": TIMING_DISCLAIMER,
            "sim_time_ns": sim_end_ns,
            "reset_release_ns": reset_ns,
            "clock_edges": clock_edges,
            "tb_end_ns": tb_end,
            "tx_final": tx_final,
            "tb_custom": custom_tb,
            "tb_path": tb_work_path,
            "adapted_wrapper": {
                "source": wrapper_path.replace("\\", "/"),
                "original_sha256": orig_sha,
                "adapted_sha256": adapted["adapted_sha256"],
                "changed": adapted["changed"],
                "added_ports": adapted["added_ports"],
                "preserved_ports": adapted["preserved_ports"],
                "module": adapted["new_module"],
                "instance": adapted["instance"],
                "source_unchanged": True,
            },
            "model": {
                "path": model["path"],
                "sha256": model["sha256"],
                "family": "shark",
                "library": "XiST_SHARK",
                "binding": (
                    "Loaded module XiST_SHARK.xsSTAR from vopt log; temporary work library "
                    "contains no xsSTAR module"
                )
                if "Loading module XiST_SHARK.xsSTAR"
                in (_read_log_text(os.path.join(logs_dir, "vopt.log")) or "")
                else "work library contains no xsSTAR module; elaborated against XiST_SHARK via -L",
            },
            "uart": dec.to_dict(),
            "baud": decode_baud,
            "simlog": {
                "vlib": os.path.join(logs_dir, "vlib.log").replace("\\", "/"),
                "vlog_wrapper": os.path.join(logs_dir, "vlog_wrapper.log").replace("\\", "/"),
                "vlog_tb": os.path.join(logs_dir, "vlog_tb.log").replace("\\", "/"),
                "vopt": os.path.join(logs_dir, "vopt.log").replace("\\", "/"),
                "vsim": vsim_log.replace("\\", "/"),
                "trace": trace_saved.replace("\\", "/"),
                "manifest": os.path.join(keep_dir, "sim_manifest.json").replace("\\", "/"),
            },
            "started_at": start_utc,
            "finished_at": artifacts.utc_now(),
            "warnings": warnings,
            "log": os.path.join(keep_dir, "sim_manifest.json"),
            "tools": checks,
            "artifacts": [
                {
                    "path": trace_saved.replace("\\", "/"),
                    "size": os.path.getsize(trace_saved),
                    "sha256": artifacts.sha256_file(trace_saved),
                }
            ],
        }
        with open(os.path.join(keep_dir, "sim_manifest.json"), "w", encoding="utf-8") as fh:
            json.dump(summary, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        return summary
    finally:
        # Work library and temp adapted files are discarded; logs/trace/manifest kept.
        shutil.rmtree(work_dir, ignore_errors=True)


def _detect_wrapper_baud(wrapper_text: str) -> int:
    m = re.search(r"\bUART0_BR\s*=\s*(\d+)", wrapper_text)
    if m:
        try:
            v = int(m.group(1))
            if v > 0:
                return v
        except ValueError:
            pass
    return 115200


# placeholder alias expected by preflight
probe_preload = preload_capability
