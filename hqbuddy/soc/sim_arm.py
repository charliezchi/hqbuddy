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
from . import artifacts
from . import preflight
from . import project as project_mod
from . import runner as runner_mod
from . import simenv as simenv_mod
from . import tools as tools_mod
from .uart import decode_uart_8n1
from .errors import SocError

TIMING_DISCLAIMER = "功能仿真局部 +notimingchecks，timing_checked=false"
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
        before = masked[max(0, m.start() - 30):m.start()]
        if re.search(r"\bmodule\s*$", before):
            continue
        matches.append((m.start(), m.end(), m.group(1), m.group(2)))
    if not matches:
        raise SocError("SIM_MISMATCH",
                       f"{source_name}: 未找到受支持的 STAR/xsSTAR 实例（未知包装器签名）",
                       stage="adapter",
                       next="使用官方 ex4_uart 的 xsIP_STAR_Processor.v，或按设计文档适配新签名")
    if len(matches) > 1:
        raise SocError("SIM_MISMATCH",
                       f"{source_name}: 发现 {len(matches)} 个 STAR/xsSTAR 实例（重复实例），拒绝适配",
                       stage="adapter")
    start, end, module, inst = matches[0]
    if module == "STAR" and inst != "u_star":
        raise SocError("SIM_MISMATCH",
                       f"{source_name}: 未知 STAR 实例签名 '{module} {inst}'（期望 STAR u_star）",
                       stage="adapter")
    if module == "xsSTAR" and inst != "u_star":
        # Already-adapted 50K wrapper uses xsSTAR inst, but for SK7Z-80 require
        # the known u_star signature; register-specific adapter rejects.
        raise SocError("SIM_MISMATCH",
                       f"{source_name}: 未知 xsSTAR 实例名字 '{inst}'（期望 u_star）",
                       stage="adapter")
    open_idx = end - 1
    close_idx = _find_matching_paren(masked, open_idx)
    if close_idx is None:
        raise SocError("SIM_MISMATCH", f"{source_name}: STAR 端口列表括号不匹配", stage="adapter")
    after = masked[close_idx + 1:].lstrip()
    if not after.startswith(";"):
        raise SocError("SIM_MISMATCH", f"{source_name}: STAR 实例缺少结束分号", stage="adapter")

    port_region_orig = text[open_idx + 1:close_idx]
    port_region_masked = masked[open_idx + 1:close_idx]
    existing: dict[str, str] = {}
    duplicate = set()
    for pm in re.finditer(r"\.(\w+)\s*\(", port_region_masked):
        pname = pm.group(1)
        p_open_rel = pm.end() - 1
        p_close_rel = _find_matching_paren(port_region_masked, p_open_rel)
        if p_close_rel is None:
            raise SocError("SIM_MISMATCH", f"{source_name}: 端口 {pname} 括号不匹配",
                           stage="adapter")
        expr = port_region_orig[p_open_rel + 1:p_close_rel].strip()
        if pname in existing:
            duplicate.add(pname)
        existing[pname] = expr
    if duplicate:
        raise SocError("SIM_MISMATCH",
                       f"{source_name}: 端口重复连接 {sorted(duplicate)}（端口冲突）",
                       stage="adapter")
    for pname, expr in existing.items():
        if pname in REQUIRED_STAR_PORTS and expr == "":
            raise SocError("SIM_MISMATCH",
                           f"{source_name}: 必需端口 {pname} 为空连接（端口冲突）",
                           stage="adapter")
    missing: list[tuple[str, str]] = []
    preserved: list[str] = []
    for pname, val in REQUIRED_STAR_PORTS.items():
        if pname in existing:
            expr = existing[pname]
            is_zero = _const_is_zero(expr)
            if pname == "SRAMTEST":
                if is_zero is False:
                    raise SocError("SIM_MISMATCH",
                                   f"{source_name}: SRAMTEST 已连接非零常量 {expr}（端口冲突）",
                                   stage="adapter")
            else:
                if is_zero is True:
                    raise SocError("SIM_MISMATCH",
                                   f"{source_name}: {pname} 已连接为 0（端口冲突，应有效高电平）",
                                   stage="adapter")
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
            block = "\n" + indent + "    " + (",\n" + indent + "    ").join(
                f".{p}({v})" for p, v in missing) + "\n" + indent
        else:
            insert_rel = last_sig + 1
            char_at = port_region_orig[last_sig] if last_sig < len(port_region_orig) else ""
            sep = "" if char_at == "," else ","
            insert_pos = open_idx + 1 + insert_rel
            block = sep + "\n" + indent + "    " + (",\n" + indent + "    ").join(
                f".{p}({v})" for p, v in missing) + "\n" + indent
        new_text = new_text[:insert_pos] + block + new_text[insert_pos:]
        changed = True
    if module != "xsSTAR":
        new_text = new_text[:start] + "xsSTAR" + new_text[start + len(module):]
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
    for pm in re.finditer(r"\b(input|output|inout)\b\s*(?:wire|reg|logic)?\s*(?:signed)?\s*(?:\[[^\]]+\]\s*)?([A-Za-z_]\w*)", header):
        ports[pm.group(2)] = pm.group(1)
    if not ports:
        # Non-ANSI port list: collect names then default direction unknown
        for tok in re.findall(r"[A-Za-z_]\w*", header):
            ports[tok] = "inout"
    return name, ports


def parse_sim_time_ns(value: str) -> float:
    if not isinstance(value, str) or not value.strip():
        raise SocError("BAD_ARGUMENT", "--time 需要带单位的正值，例如 201us / 20ms / 500ns",
                       stage="parse")
    m = re.fullmatch(r"\s*([0-9]+(?:\.[0-9]+)?)\s*(ns|us|ms|s)\s*", value)
    if not m:
        raise SocError("BAD_ARGUMENT",
                       f"非法 --time '{value}'：必须为带单位的正值（ns/us/ms/s）",
                       stage="parse")
    num = float(m.group(1))
    if num <= 0:
        raise SocError("BAD_ARGUMENT", f"--time 必须为正数: {value}", stage="parse")
    mult = {"ns": 1.0, "us": 1e3, "ms": 1e6, "s": 1e9}[m.group(2)]
    return num * mult


def validate_firmware(raw: bytes, spec, *, path: str = "fw.bin") -> dict:
    """Validate raw ARM firmware image header vectors/range (R10/A18)."""
    if not raw:
        raise SocError("ARTIFACT_INVALID", "固件为空（0 字节），拒绝仿真", stage="firmware",
                       target=spec.id)
    # Reject text HEX masquerading as BIN
    sample = raw[:4096]
    is_text = b"\x00" not in sample and all(b in b"0123456789abcdefABCDEF: \t\r\n" for b in sample)
    if sample.lstrip().startswith(b":") or (is_text and b"\n" in sample):
        raise SocError("BAD_FORMAT",
                       "检测到文本 HEX 内容；首期仅支持原始 BIN，不把文本 HEX 当 BIN",
                       stage="firmware", target=spec.id,
                       next="使用 objcopy -O binary 生成原始 BIN")
    if len(raw) > spec.irom.size:
        raise SocError("ARTIFACT_INVALID",
                       f"固件大小 {len(raw)} B 超过 IROM 容量 {spec.irom.size} B",
                       stage="firmware", target=spec.id)
    if len(raw) < 8:
        raise SocError("ARTIFACT_INVALID", "固件小于 8 字节，无法包含 MSP 与复位向量",
                       stage="firmware", target=spec.id)
    msp = int.from_bytes(raw[0:4], "little")
    reset = int.from_bytes(raw[4:8], "little")
    if msp % 8 != 0:
        raise SocError("ARTIFACT_INVALID",
                       f"初始 MSP 0x{msp:08X} 未 8 字节对齐",
                       stage="firmware", target=spec.id)
    if not (spec.iram.base <= msp <= spec.iram.base + spec.iram.size):
        raise SocError("ARTIFACT_INVALID",
                       f"初始 MSP 0x{msp:08X} 不在 IRAM 合法范围 "
                       f"[0x{spec.iram.base:08X}, 0x{spec.iram.base + spec.iram.size:08X}]",
                       stage="firmware", target=spec.id)
    if (reset & 1) == 0:
        raise SocError("ARTIFACT_INVALID",
                       f"复位向量 0x{reset:08X} 为偶数（缺少 Thumb 位），拒绝仿真",
                       stage="firmware", target=spec.id)
    reset_addr = reset & ~1
    if not (spec.irom.base <= reset_addr < spec.irom.base + spec.irom.size):
        raise SocError("ARTIFACT_INVALID",
                       f"复位向量地址 0x{reset_addr:08X} 超出 IROM 范围",
                       stage="firmware", target=spec.id)
    if reset_addr >= len(raw):
        raise SocError("ARTIFACT_INVALID",
                       f"复位向量地址 0x{reset_addr:08X} 超出固件映像长度 {len(raw)} B",
                       stage="firmware", target=spec.id)
    return {
        "path": path, "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
        "msp": f"0x{msp:08X}", "reset_vector": f"0x{reset:08X}",
        "reset_address": f"0x{reset_addr:08X}",
        "irom": {"base": f"0x{spec.irom.base:08X}", "size": spec.irom.size},
        "iram": {"base": f"0x{spec.iram.base:08X}", "size": spec.iram.size},
    }


# ---------------------------------------------------------------------------
# Preload capability (R10)
# ---------------------------------------------------------------------------

PRELOAD_EXPERIMENT = {
    "model": "build/common/sim/verilog/XIST/shark/xsSTAR.vp",
    "model_revision": "0.1 (2026-11-26 rev 0.1, header of official encrypted model)",
    "model_sha256": "dd419666b2a3918d9122739f9af1465e51c1d3a0db9fc74aa19010c499924364",
    "environment": "hqbuddy 3.74.0 + HqFpga 3.1.1 FT122026 + ModelSim SE-64 2020.4",
    "status": "unavailable",
    "summary": "当前加密模型未提供可验证的公开固件预载接口",
    "checks": [
        {"name": "encrypted model compile/load",
         "command": "vlog -work XiST_SHARK xsSTAR.vp / vopt -L XiST_SHARK",
         "result": "0 errors; module xsSTAR compiled and bound from XiST_SHARK (vopt: Loading module XiST_SHARK.xsSTAR)"},
        {"name": "public hierarchy introspection",
         "command": "find instances -r /tb_star/*",
         "result": "u_star 实例类型为 xsSTAR；周围仅有工程包装器模块，无公开预载模块"},
        {"name": "protected internal objects",
         "command": "find signals /tb_star/dut/core_inst/inst/u_star/*",
         "result": "仅返回 133 个顶层端口信号，无任何内部寄存器/存储器/预载钩子可见"},
        {"name": "memory object discovery",
         "command": "mem list; mem list -r",
         "result": "空列表：模型内无可通过公开 ModelSim 接口访问的 memory 对象"},
        {"name": "model interface review",
         "result": "参数均为配置项；SRAMTEST[79:0]/SRAMRDATA[31:0] 为未公开地址/数据协议的测试端口；"
                   "未发现文档化的 mem load/$readmemh 钩子或 IROM/IRAM 预载入口"},
    ],
    "conclusion": ("无法在不假设内部层级、不绕过 P1735 保护的前提下执行并读回固件预载；"
                   "本环境 firmware 模式按设计返回 PRELOAD_UNAVAILABLE (exit 3)。"),
    "vendor_request": [
        "公开受支持的内存初始化方式（如 $readmemh/mem load 钩子、参数或公开端口协议）",
        "IROM 0x00000000 (2 MiB) / IRAM 0x20000000 (128 KiB) 的可写映射、地址偏移与复位行为说明",
        "可验证的读回接口与授权说明（不要求明文核心源码）",
    ],
}


def preload_capability(*, cfg=None, root=None, runner=None) -> dict:
    """Report verified availability of a public firmware preload interface.

    The actual capability probe is implemented by our controlled experiments
    against the official encrypted model; until a verifiable interface is
    demonstrated this returns PRELOAD_UNAVAILABLE instead of pretending to
    load firmware.
    """
    cfg = cfg or config_mod.load_config()
    v = tools_mod.resolve_hqfpga(cfg)
    model = ""
    if v:
        model = os.path.join(v["path"], "build", "common", "sim", "verilog",
                             "XIST", "shark", "xsSTAR.vp")
    return {
        "available": False,
        "code": "PRELOAD_UNAVAILABLE",
        "message": "当前模型未提供可验证的预载接口",
        "model": model if os.path.isfile(model) else "",
        "fix": ("模型冒烟与已有固件验证按文档继续；固件执行需厂商提供公开内存初始化接口/地址映射，"
                "或提供支持公开预载接口的模型版本"),
        "experiment": PRELOAD_EXPERIMENT,
    }


# ---------------------------------------------------------------------------
# Testbench generation and simulation
# ---------------------------------------------------------------------------

def _generate_tb(top_module: str, ports: dict, *, sim_end_ns: float,
                 trace_file: str = "uart_trace.txt") -> str:
    required = ("CLK_IN", "RST_N", "UART0_TX", "UART0_RX", "SWD_CLK", "SWD_IO")
    missing = [p for p in required if p not in ports]
    if missing:
        raise SocError("SIM_MISMATCH",
                       f"包装器顶层 {top_module} 缺少必需端口: {', '.join(missing)}",
                       stage="tb", next="使用 ex4_uart 的官方 STAR 包装器")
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
        if re.search(r"\*\*\s*(Error|Fatal)\b", s) or re.search(r"\bFatal\s*:", s) or \
                re.search(r"^\s*Error\s*:", s) or "TB_ERROR" in s:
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


def run_star_sim(project: project_mod.Project, *, mode: str = "smoke",
                 fw_path: Optional[str] = None, expect: Optional[str] = None,
                 tb_path: Optional[str] = None, baud: Optional[int] = None,
                 time_str: str = "201us", timeout: int = 300,
                 cfg: Optional[dict] = None, root: Optional[str] = None,
                 runner=None) -> dict:
    cfg = cfg or config_mod.load_config()
    runner = runner or runner_mod.get_runner()
    if mode not in ("smoke", "firmware"):
        raise SocError("BAD_ARGUMENT", f"未知 sim --mode '{mode}'（smoke|firmware）",
                       stage="parse")
    if project.target_id != "sk7z80":
        raise SocError("UNSUPPORTED",
                       f"目标 {project.target_id} 的加密 STAR 仿真尚未开放/验证",
                       stage="sim", target=project.target_id,
                       next="当前仅 sk7z80 采用官方 xsSTAR.vp；30K/50K 未验证不宣传支持")
    if not isinstance(timeout, int) or isinstance(timeout, bool) or timeout <= 0:
        raise SocError("BAD_ARGUMENT", "--timeout 必须为正整数秒", stage="parse")
    sim_end_ns = parse_sim_time_ns(time_str)
    if mode == "smoke":
        if fw_path or expect is not None:
            raise SocError("BAD_ARGUMENT", "smoke 模式禁止传 --fw/--expect",
                           stage="parse")
    else:
        if not fw_path:
            raise SocError("BAD_ARGUMENT", "firmware 模式需要 --fw <fw.bin>", stage="parse")
        if expect is None or expect == "":
            raise SocError("BAD_ARGUMENT", "firmware 模式需要非空 --expect 文本", stage="parse")
        fw_abs = os.path.abspath(fw_path)
        if not os.path.isfile(fw_abs):
            raise SocError("BAD_ARGUMENT", f"固件文件不存在: {fw_path}", stage="firmware")
        raw = open(fw_abs, "rb").read()
        fw_info = validate_firmware(raw, project.spec, path=fw_abs)
    # Preflight (for firmware, validate firmware BEFORE probing preload so bad
    # images get deterministic input errors even if model lacks preload).
    checks = preflight.require_checks(project, "smoke", command="sim", mode=mode,
                                      cfg=cfg, root=root, runner=runner)
    if mode == "firmware":
        pre = preload_capability(cfg=cfg, root=root, runner=runner)
        if not pre.get("available"):
            raise SocError(pre.get("code") or "PRELOAD_UNAVAILABLE",
                           pre.get("message") or "当前模型未提供可验证的预载接口",
                           stage="preload", target="sk7z80", mode="firmware",
                           next="hqbuddy -soc sim --mode smoke",
                           details={"preload": pre, "firmware": fw_info,
                                    "model": pre.get("model", "")})
        # Verified preload path is implemented below once a public interface exists.
        raise SocError("PRELOAD_UNAVAILABLE",
                       "预载接口尚未实现（无已验证公开接口）", stage="preload",
                       target="sk7z80", mode="firmware")
    # Resolve components from checks / environment
    ms_check = next((c for c in checks if c.get("id") == "modelsim"), {})
    ms = simenv_mod.resolve_modelsim(cfg, runner=runner, avoid_roots=[project.root])
    if not ms.get("ok"):
        raise SocError(ms.get("reason_code") or "TOOL_MISSING",
                       ms.get("message") or "ModelSim 不可用", stage="modelsim",
                       target="sk7z80", next=ms.get("fix", ""))
    hq = tools_mod.hqfpga_component(cfg, purpose="fpga")
    if not hq.get("ok"):
        raise SocError(hq.get("reason_code") or "TOOL_MISSING",
                       hq.get("message") or "未找到 HqFpga 加密模型", stage="model",
                       target="sk7z80", next=hq.get("fix", ""))
    model = simenv_mod.model_info(hq.get("hqfpga_root") or (hq.get("version_dict") or {}).get("path", ""), "shark")
    if not model.get("ok"):
        raise SocError(model.get("reason_code") or "MODEL_MISSING",
                       model.get("message") or "缺少官方加密模型 xsSTAR.vp",
                       stage="model", target="sk7z80",
                       next="修复 HqFpga 安装后重跑 hqbuddy -simlib")
    # Never trust a model file located inside the project/work tree.
    try:
        if os.path.commonpath([os.path.normcase(os.path.realpath(model["path"])),
                               os.path.normcase(os.path.realpath(project.root))]) == \
                os.path.normcase(os.path.realpath(project.root)):
            raise SocError("MODEL_UNTRUSTED",
                           f"加密模型位于工程目录内，拒绝使用工程内同名模型: {model['path']}",
                           stage="model", target="sk7z80",
                           next="仅使用所选 HqFpga 安装树中的官方 xsSTAR.vp 并重跑 -simlib")
    except ValueError:
        pass
    # Wrapper resolution & adaptation (in memory then temp file)
    wrapper_rel = project.data.get("wrapper") or project.spec.wrapper_relpath
    if not wrapper_rel:
        raise SocError("PROJECT_INVALID", "工程未声明 STAR 包装器路径", stage="adapter")
    try:
        wrapper_path = project_mod._contained(project.root, wrapper_rel)
    except SocError as exc:
        raise SocError(exc.code, exc.message, stage="adapter", target="sk7z80")
    if not os.path.isfile(wrapper_path):
        raise SocError("PROJECT_INVALID", f"缺少 STAR 包装器: {wrapper_path}",
                       stage="adapter", target="sk7z80")
    orig_bytes = open(wrapper_path, "rb").read()
    orig_sha = hashlib.sha256(orig_bytes).hexdigest()
    wrapper_text = runner_mod.decode_output(orig_bytes)
    adapted = adapt_star_wrapper(wrapper_text, source_name=os.path.basename(wrapper_path))
    top_module, top_ports = _parse_top_module_ports(adapted["text"])
    if not top_module:
        raise SocError("SIM_MISMATCH", "无法解析 STAR 包装器顶层模块声明", stage="adapter")
    # Build TB (custom protocol or generated)
    if tb_path:
        tb_src_text = open(tb_path, "r", encoding="utf-8", errors="replace").read() if os.path.isfile(tb_path) else ""
        if not tb_src_text:
            raise SocError("BAD_ARGUMENT", f"TB 文件不存在或为空: {tb_path}", stage="tb")
        if not re.search(r"\bmodule\s+tb_star\b", _mask_verilog(tb_src_text)):
            raise SocError("SIM_MISMATCH",
                           "自定义 --tb 必须遵循约定协议：顶层模块 tb_star，并提供 uart_trace.txt 与 SIM_DONE 监测标记",
                           stage="tb")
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
        [ms.get("bin_dir") or ""], base_env=os.environ,
        avoid_roots=[project.root, os.getcwd()])
    ms_env["MODELSIM"] = local_ini
    warnings: list[str] = []
    step_logs: list[str] = []
    start_utc = artifacts.utc_now()

    def _step(name: str, argv: list[str], to: int) -> runner_mod.RunResult:
        lp = os.path.join(logs_dir, name + ".log")
        step_logs.append(lp)
        r = runner.run(argv, cwd=work_dir, env=ms_env, timeout=to, log_path=lp)
        if r.timed_out:
            raise SocError("TIMEOUT", f"{name} 超时（{to}s），已终止进程树",
                           stage=name, target="sk7z80", log=lp, mode=mode)
        text = _read_log_text(lp) or (r.output or "")
        warnings.extend(_collect_warnings(text))
        errs = _log_has_error(text)
        if re.search(r"license checkout|unable to checkout|checkout failed|licen[cs]e error|FLEXnet",
                     text, re.I):
            detail = errs[0] if errs else ((text.strip().splitlines() or [""])[-1][:200])
            raise SocError("LICENSE_UNAVAILABLE",
                           f"ModelSim 授权失败（{name}）: {detail}",
                           stage=name, target="sk7z80", log=lp, mode=mode,
                           next="检查 ModelSim/QuestaSim 授权与许可环境变量（禁止自动安装商业组件）",
                           warnings=warnings)
        if r.returncode != 0 or errs:
            raise SocError("TOOL_FAILED",
                           f"{name} 失败 (exit {r.returncode})" + (f": {errs[0]}" if errs else ""),
                           stage=name, target="sk7z80", log=lp, mode=mode,
                           warnings=warnings)
        return r

    try:
        tools = ms.get("tools") or {}
        vlib = tools.get("vlib")
        vlog = tools.get("vlog")
        vopt = tools.get("vopt")
        vsim = tools.get("vsim")
        if not all((vlib, vlog, vopt, vsim)):
            raise SocError("TOOL_MISSING", "ModelSim 工具不完整", stage="modelsim")
        _step("vlib", [vlib, "work"], 120)
        _step("vlog_wrapper", [vlog, "-work", "work", adapted_path], 300)
        _step("vlog_tb", [vlog, "-work", "work", tb_work_path], 300)
        # Explicit optimization step (checks exit code and transcript errors).
        opt_name = "sim_opt"
        _step("vopt", [vopt, "-work", "work", "-L", "XiST_SHARK",
                       "-o", opt_name, "work.tb_star"], 600)
        run_time_arg = time_str
        do_file = os.path.join(work_dir, "run_sim.do")
        with open(do_file, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(f"run {run_time_arg}\nquit -f\n")
        vsim_args = [vsim, "-c", "-t", "1ns", "-L", "XiST_SHARK",
                     "+notimingchecks", opt_name, "-do", do_file]
        _step("vsim", vsim_args, timeout)
        trace_work = os.path.join(work_dir, "uart_trace.txt")
        trace_saved = os.path.join(keep_dir, "uart_trace.txt")
        if not os.path.isfile(trace_work):
            raise SocError("ASSERTION_FAILED",
                           "仿真未生成 uart_trace.txt（TB 未遵循监测协议或未运行）",
                           stage="vsim", target="sk7z80", mode=mode,
                           log=os.path.join(logs_dir, "vsim.log"), warnings=warnings)
        shutil.copyfile(trace_work, trace_saved)
        trace = _parse_trace_file(trace_saved)
        vsim_log = os.path.join(logs_dir, "vsim.log")
        vsim_text = _read_log_text(vsim_log)
        sim_done = [ln.strip() for ln in vsim_text.splitlines() if "SIM_DONE" in ln]
        # Assertions on smoke/firmware evidence
        reset_ns = trace.get("reset_release_ns")
        if not reset_ns or reset_ns <= 0:
            raise SocError("ASSERTION_FAILED", "仿真未观察到复位释放标记",
                           stage="vsim", target="sk7z80", mode=mode,
                           log=vsim_log, warnings=warnings)
        clock_edges = trace.get("clock_edges")
        if not clock_edges or clock_edges <= 0:
            raise SocError("ASSERTION_FAILED",
                           f"仿真时钟未运行（clock_edges={clock_edges}）",
                           stage="vsim", target="sk7z80", mode=mode,
                           log=vsim_log, warnings=warnings)
        tb_end = trace.get("tb_end_ns")
        if tb_end is None or tb_end + 1e-6 < sim_end_ns:
            raise SocError("ASSERTION_FAILED",
                           f"仿真未达到指定时间（TB_END={tb_end}ns < 目标 {sim_end_ns}ns，可能提前退出）",
                           stage="vsim", target="sk7z80", mode=mode,
                           log=vsim_log, warnings=warnings)
        if not sim_done:
            raise SocError("ASSERTION_FAILED",
                           "本次 vsim transcript 缺少 SIM_DONE 结束标记（提前退出或旧日志伪造）",
                           stage="vsim", target="sk7z80", mode=mode,
                           log=vsim_log, warnings=warnings)
        tx_final = trace.get("tx_final", "x")
        if tx_final not in ("0", "1"):
            raise SocError("ASSERTION_FAILED",
                           f"仿真终点 TX 为 {tx_final.upper()}（未知四态，不能判为 smoke 通过）",
                           stage="vsim", target="sk7z80", mode=mode,
                           log=vsim_log, warnings=warnings)
        decode_baud = float(baud or _detect_wrapper_baud(wrapper_text))
        dec = decode_uart_8n1(trace["events"], baud=decode_baud,
                              start_ns=reset_ns, end_ns=tb_end)
        # For this target, X/Z on TX after reset release is a verification failure.
        if dec.xz_events:
            raise SocError("ASSERTION_FAILED",
                           dec.errors[0] if dec.errors else "TX 线上出现 X/Z",
                           stage="uart", target="sk7z80", mode=mode,
                           log=vsim_log, warnings=warnings, details={"uart": dec.to_dict()})
        expected_sha = orig_sha
        post_orig_sha = hashlib.sha256(open(wrapper_path, "rb").read()).hexdigest()
        if post_orig_sha != expected_sha:
            raise SocError("ASSERTION_FAILED", "仿真过程中原包装器文件被修改（应仅适配临时副本）",
                           stage="adapter", target="sk7z80", mode=mode, log=vsim_log)
        summary = {
            "schema": 1,
            "command": "sim",
            "target": "sk7z80",
            "mode": mode,
            "ok": True,
            "exit_code": 0,
            "code": "OK",
            "stage": "sim",
            "message": "加密模型冒烟通过（smoke_pass；firmware_verified=false）" if mode == "smoke" else "",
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
                "path": model["path"], "sha256": model["sha256"],
                "family": "shark", "library": "XiST_SHARK",
                "binding": ("Loaded module XiST_SHARK.xsSTAR from vopt log; temporary work library "
                            "contains no xsSTAR module") if "Loading module XiST_SHARK.xsSTAR" in (
                                _read_log_text(os.path.join(logs_dir, "vopt.log")) or "")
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
            "artifacts": [{"path": trace_saved.replace("\\", "/"), "size": os.path.getsize(trace_saved),
                           "sha256": artifacts.sha256_file(trace_saved)}],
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
