"""Out-of-context synthesis: hqbuddy -ooc.

Synthesizes a design into ONE Verilog netlist with no IO buffer inserted.
Only the synthesis part of the official flow TCL runs:

    design.analyze -> design.rtlsyn -top <top> -> design.tdomap -no_ioins -> nl.write

Input is either one .hqprj (file list, device and synthesis options come
from the project; -top defaults to TOP_MODULE) or one or more HDL files
together with -top/-device (converted through a throwaway project built on
templates/project.hqprj, so the synthesis options are the fresh-project
defaults).  Either way the flow TCL is produced by the official hqprj2tcl and
trimmed to the synthesis section; the trimmed TCL is kept next to the netlist
(it is self-contained: absolute paths) and can be re-run with -cmd.

Verified on 3.1.1 FT112926:
  - nl.write emits a FLAT netlist: one module named after the top, the
    sub-hierarchy inlined under escaped-name prefixes (\\u_inst/...).
  - design.tdomap = design.lo.timing + nl.ioinsertion + design.map.  -no_ioins
    (absent from the command's help, present in every hqprj2tcl flow) drops
    the IO insertion for top-level ports.  IO primitives the RTL instantiates
    itself (e.g. the DDR controller IP's xsIOBB/xsIOBO) are untouched, so
    "no IO buffer" cannot be read off a netlist as "zero IO cells".
  - "No IO buffer inserted" is therefore verified as "IO-cell count unchanged
    across design.tdomap": nl.report -ratio is taken right after
    design.rtlsyn (pre-map) and again after design.tdomap.  The pre-map count
    is exactly the RTL-instantiated set; a plain design.tdomap run shows the
    inserted xsIOBI/xsIOBO as a difference.  The count in the written netlist
    must agree too.  Any difference, or a check that cannot be completed,
    exits 1 (the netlist is kept for inspection but not reported as OK).
  - Undriven top-level inputs do not degenerate the netlist: the logic they
    feed is kept (verified on a submodule synthesized as its own top).
  - Synthesis is deterministic: separate sessions give byte-identical
    netlists (timestamp header aside).
"""

import glob
import os
import re
import subprocess
import sys
import time

from . import device, launcher
from .hqprj_parser import parse_hqprj
from .report import _read
from .stageflow import _first_word, _split_commands
from .utils import wait_process

# IO cells of the seal/sealion/shark primitive libraries
# (build/common/sim/verilog/XIST/<family>): xsIOBI/xsIOBO/xsIOBB/xsIOBT with
# _D/_C/_K/_PD/_PU variants, plus the differential xsIBUFDS*/xsOBUFLVDS*.
IO_CELL_RE = re.compile(r"^xs(?:IO|IBUF|OBUF)")
OUT_DIRNAME = "ooc_synth"
_IDENT_RE = re.compile(r"[A-Za-z_]\w*$")
_CELL_ROW_RE = re.compile(r"^\|\s*([A-Za-z_][\w$]*)\s*\|\s*(\d+)\s*\|\s*$", re.M)
_UTIL_ROW_RE = re.compile(r"^\|\s*(IO|LUT|Register)\s*\|\s*(\d+)\s*\|", re.M)


def _usage() -> None:
    print("Usage: hqbuddy -ooc [-top <module>] [-device <part>] [-I <dir>] [-o <file.v|dir>] <input>")
    print("       <input> = <工程>.hqprj（文件表/器件/综合选项取自工程，-top 缺省 TOP_MODULE）")
    print("                 或 一个/多个 .v 源文件（必须 -top；-device 缺省取当前目录的 .hqprj）")
    print("  -top <module>   顶层模块名（源文件输入时必填）")
    print("  -device <part>  目标器件，如 SA5T-100-D0-7FA676CI（仅源文件输入）")
    print("  -I <dir>        Verilog include 搜索目录（可重复）")
    print("  -o <path>       输出 .v 文件，或输出目录（目录内文件名 <top>_rtl.v）")
    print(f"       缺省输出 <工程目录|当前目录>/{OUT_DIRNAME}/<top>_rtl.v")
    print("       只执行流程的综合段并禁止插入 IO buffer（design.tdomap -no_ioins）；")
    print("       映射前后核对 IO 单元数，有插入则以非零退出。")
    sys.exit(1)


def _tcl_path(path: str) -> str:
    """Forward-slash absolute path for TCL consumption."""
    return os.path.abspath(path).replace(os.sep, "/")


def _braced(path: str) -> str:
    """TCL brace-quoted absolute path.  A path carrying braces cannot be
    quoted safely in TCL, so refuse it instead of emitting a broken script."""
    p = _tcl_path(path)
    if "{" in p or "}" in p:
        print(f"Error: 路径不能包含花括号（TCL 无法安全引用）: {p}")
        sys.exit(1)
    return "{" + p + "}"


def _parse_args(args: list) -> dict:
    """Position-independent (flags anywhere, inputs anywhere); unknown flags
    and valueless options are rejected instead of being silently dropped."""
    keymap = {"-top": "top", "-device": "device", "-o": "out", "-I": "incdirs"}
    opt = {"top": None, "device": None, "out": None, "incdirs": [], "inputs": []}
    i = 0
    while i < len(args):
        a = args[i]
        if a in keymap:
            if i + 1 >= len(args) or args[i + 1].startswith("-"):
                print(f"Error: {a} requires a value")
                sys.exit(1)
            key = keymap[a]
            if key == "incdirs":
                opt["incdirs"].append(args[i + 1])
            else:
                opt[key] = args[i + 1]
            i += 2
        elif a.startswith("-"):
            print(f"Error: unknown -ooc option: {a}")
            _usage()
        else:
            opt["inputs"].append(a)
            i += 1
    return opt


def _cwd_hqprj() -> str | None:
    """The single .hqprj in the current directory, if there is exactly one."""
    cands = sorted(glob.glob("*.hqprj"))
    return cands[0] if len(cands) == 1 else None


def _resolve_inputs(opt: dict) -> dict:
    """Project mode (one .hqprj) or source mode (HDL files); never both."""
    inputs = opt["inputs"]
    hqprjs = [p for p in inputs if p.lower().endswith(".hqprj")]
    if hqprjs and len(inputs) > 1:
        print("Error: .hqprj 不能与源文件混用作为输入——二选一：一个 .hqprj，或若干 .v 源文件")
        sys.exit(1)
    if not inputs:
        # auto-detect: the (single) .hqprj in the current directory
        cands = sorted(glob.glob("*.hqprj"))
        if len(cands) > 1:
            print("Error: 当前目录有多个 .hqprj，请显式指定一个:")
            for cand in cands:
                print(f"  {cand}")
            sys.exit(1)
        hqprjs = cands
    if hqprjs:
        hqprj = os.path.abspath(hqprjs[0])
        if not os.path.isfile(hqprj):
            print(f"Error: file not found: {hqprj}")
            sys.exit(1)
        return {"mode": "project", "hqprj": hqprj}
    sources = []
    for f in inputs:
        p = os.path.abspath(f)
        if not os.path.isfile(p):
            print(f"Error: file not found: {f}")
            sys.exit(1)
        sources.append(p)
    if not sources:
        print("Error: 未指定输入——给一个 .hqprj，或一个/多个 .v 源文件")
        _usage()
    if not opt["top"]:
        print("Error: 源文件输入必须用 -top 指定顶层模块名")
        print("       （以 .hqprj 为输入时可省略，缺省取工程 TOP_MODULE）")
        sys.exit(1)
    return {"mode": "sources", "sources": sources}


def _resolve_device(opt: dict) -> tuple[str, str, str]:
    """(part, family, provenance) for source mode: -device, else the device
    of the single .hqprj in the current directory (same rule as
    -get_pin_bank)."""
    src = opt["device"]
    note = "-device"
    if not src:
        hqprj = _cwd_hqprj()
        if not hqprj:
            print("Error: 源文件输入需要目标器件：加 -device <part>"
                  "（如 SA5T-100-D0-7FA676CI），或在含 .hqprj 的工程目录下运行以沿用其器件")
            sys.exit(1)
        src = device.get_device(hqprj)
        note = f"当前目录工程 {os.path.basename(hqprj)}"
    part = device.normalize_part(src)
    if not device._DEVICE_PART_RE.match(part):
        print(f"Error: invalid device part: {part}")
        print("Format: DIE-SPEEDPACKAGE-CONDITION (e.g. SA5T-100-D0-7H676CI)")
        sys.exit(1)
    family = device.get_family_for_device(part)
    if not family:
        print(f"Error: device not found: {part}")
        print("Please use a valid device from 'hqbuddy -set_device'")
        sys.exit(1)
    return part, family, note


def _output_path(opt: dict, base_dir: str, top: str) -> str:
    """Resolve -o: a name ending in .v is the netlist file, anything else is
    the output directory (created).  Defaults to <base>/ooc_synth/<top>_rtl.v."""
    out = opt["out"]
    if not out:
        out_v = os.path.join(base_dir, OUT_DIRNAME, f"{top}_rtl.v")
    elif out.lower().endswith(".v"):
        out_v = os.path.abspath(out)
    else:
        out_v = os.path.join(os.path.abspath(out), f"{top}_rtl.v")
    return os.path.normpath(out_v)


def _write_throwaway_project(path: str, part: str, family: str,
                             top: str, sources: list) -> None:
    """Minimal .hqprj for loose sources, on the bundled template (same
    substitutions as -new_prj): hqprj2tcl then yields the fresh-project
    synthesis options and the device setup."""
    m = device._DEVICE_PART_RE.match(part)
    tpl = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "templates", "project.hqprj")
    if not os.path.isfile(tpl):
        print(f"Error: template not found: {tpl}")
        sys.exit(1)
    repl = {"PROJ_NAME": f"ooc_{top}", "FAMILY": family,
            "DIE": m.group("die"), "PACKAGES": m.group("package"),
            "SPEEDS": m.group("speed"), "CONDITION": m.group("condition"),
            "TOP_MODULE": top}
    out = []
    for ln in open(tpl, encoding="utf-8").read().splitlines():
        key = ln.split("=", 1)[0]
        if key in repl:
            out.append(f"{key}={repl[key]}")
        elif key in ("FILE_SRC", "FILE_TIME"):
            continue  # the template's FILE_SRC=NONE placeholder
        else:
            out.append(ln)
    out += [f"FILE_SRC={_tcl_path(s)}" for s in sources]
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write("\n".join(out) + "\n")


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _hqprj2tcl(hqfpga_path: str, hqprj: str, out_dir: str) -> list[str]:
    """Official conversion with cwd=out_dir, so its run_hqprj.tcl never lands
    in the project directory.  Returns the flow TCL lines."""
    flow = os.path.join(out_dir, "_ooc_flow.tcl")
    gen = os.path.join(out_dir, f"_ooc_gen_{os.getpid()}.tcl")
    _remove(flow)
    with open(gen, "w", encoding="gbk") as f:
        f.write(f"hqprj2tcl {_braced(hqprj)} {os.path.basename(flow)}\n")
    try:
        proc = subprocess.run([hqfpga_path, "-cmd", gen], cwd=out_dir,
                              capture_output=True, text=True, encoding="gbk",
                              errors="replace", timeout=300)
    except subprocess.TimeoutExpired:
        print("Error: hqprj2tcl 超时（300s）——工具可能挂起，未生成流程 TCL")
        sys.exit(1)
    finally:
        _remove(gen)
    if proc.returncode != 0 or not os.path.isfile(flow):
        tail = ((proc.stdout or "") + (proc.stderr or "")).splitlines()[-12:]
        print("Error: hqprj2tcl 未能生成流程 TCL，输出尾部:")
        for ln in tail:
            print("  " + ln)
        sys.exit(1)
    lines = open(flow, encoding="gbk", errors="replace").read().splitlines()
    if not lines or not lines[0].startswith("#[hqprj2tcl]") or \
            not any(ln.startswith("set DEV_") for ln in lines[:50]):
        print("Error: hqprj2tcl 输出看起来不完整（标记/器件变量块缺失，转换可能崩溃）")
        sys.exit(1)
    _remove(flow)  # intermediate; the trimmed TCL is what is kept
    return lines


def _set_target(cmd: str, braced_target: str) -> str:
    """Replace the file argument of a vendor command (first non-flag word
    after the command name) with braced_target (already TCL-quoted)."""
    toks = cmd.split()
    for k in range(1, len(toks)):
        if not toks[k].startswith("-"):
            toks[k] = braced_target
            break
    else:
        toks.insert(1, braced_target)
    return " ".join(toks)


def _synth_tcl(flow_lines: list, origin: str, hqprj: str | None, top: str,
               out_v: str, stem: str, incdirs: list) -> str:
    """Trim an hqprj2tcl flow to its synthesis section and pin it to one
    top/output: preamble settings verbatim, then analyze -> rtlsyn -top ->
    (pre-map census) -> tdomap -no_ioins -> nl.write -> (post-map census).
    Everything from impl.guide.unset/design.flatten on is dropped.  origin
    names the project the flow was converted from (header comment only)."""
    cmds = _split_commands("\n".join(flow_lines))
    idx: dict = {}
    for i, c in enumerate(cmds):
        w = _first_word(c)
        if w in ("design.analyze", "design.rtlsyn", "design.tdomap") and w not in idx:
            idx[w] = i
    # the synthesis dump: the first nl.write after design.tdomap
    if "design.tdomap" in idx:
        idx["nl.write"] = next((i for i in range(idx["design.tdomap"] + 1, len(cmds))
                                if _first_word(cmds[i]) == "nl.write"), None)
    need = ("design.analyze", "design.rtlsyn", "design.tdomap", "nl.write")
    missing = [n for n in need if idx.get(n) is None]
    order = [idx.get(n) for n in need]
    if missing or order != sorted(order):
        print(f"Error: 无法在 hqprj2tcl 生成的流程 TCL 中定位综合段（缺 {', '.join(missing) or '顺序异常'}）"
              "——hqprj2tcl 输出格式可能已变化，请先跑 hqbuddy -flow 查看生成的 TCL")
        sys.exit(1)
    a, r, t, w = order

    pre = list(cmds[:a])
    for i, c in enumerate(pre):
        if c.strip().startswith("set TOP_MODULE"):
            pre[i] = f"set TOP_MODULE {top}"
    rtlsyn = cmds[r]
    if re.search(r"\s-top\s+\S+", rtlsyn):
        rtlsyn = re.sub(r"\s-top\s+\S+", lambda m: " -top " + top, rtlsyn, count=1)
    else:
        rtlsyn += f" -top {top}"
    tdomap = cmds[t]
    if "-no_ioins" not in tdomap.split():
        tdomap += " -no_ioins"

    lines = [f"#[hqbuddy -ooc] synthesis-only flow (no IO insertion), top={top}",
             f"# extracted from the hqprj2tcl flow of {origin}. Re-run from this directory.",
             ""]
    lines += pre
    lines += [f"rtl.incpath.add {_braced(d)}" for d in incdirs]
    lines += ["",
              cmds[a],
              rtlsyn,
              f"nl.report -ratio -file {{{stem}_pre.rpt}}",
              tdomap,
              _set_target(cmds[w], _braced(out_v)),
              f"nl.report -ratio -file {{{stem}.rpt}}",
              ""]

    # per-project synthesis option overrides (-synopt sidecar), same as -flow
    if hqprj:
        from .synopt import inject_synopt, load_overrides
        if load_overrides(hqprj):
            lines = inject_synopt("\n".join(lines).splitlines(), hqprj)
    return "\n".join(lines) + "\n"


def _run(hqfpga_path: str, tcl: str, work: str) -> tuple[int, list[str]]:
    """hqfpga -cmd with cwd=work: output streamed to the console and captured
    (the exit code alone does not reflect TCL errors)."""
    print("")
    print(f"Launching: {hqfpga_path} -cmd {tcl}")
    sys.stdout.flush()
    proc = subprocess.Popen([hqfpga_path, "-cmd", tcl], cwd=work,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="gbk", errors="replace")
    lines: list = []
    for raw in proc.stdout:
        sys.stdout.write(raw)
        lines.append(raw.rstrip("\r\n"))
    wait_process(proc)
    return proc.returncode, lines


def _cells(rpt: str) -> dict:
    """Cell table of the first [Netlist Report] in rpt: cell name -> count."""
    txt = _read(rpt)
    a = txt.find("[Netlist Report]")
    if a < 0:
        return {}
    b = txt.find("[Resource Utilization Report]", a)
    block = txt[a:b if b >= 0 else None]
    return {m.group(1): int(m.group(2)) for m in _CELL_ROW_RE.finditer(block)
            if m.group(1) != "Sum"}


def _io_total(cells: dict) -> int:
    return sum(n for k, n in cells.items() if IO_CELL_RE.match(k))


def _io_breakdown(cells: dict) -> str:
    parts = [f"{k} x{n}" for k, n in sorted(cells.items()) if IO_CELL_RE.match(k)]
    return ", ".join(parts) if parts else "none"


def _io_instances_in_netlist(path: str) -> int:
    """IO cells instantiated in the written netlist.  nl.write puts the cell
    type on its own line, the instance name on the next, '(' on the third."""
    lines = _read(path).splitlines()
    n = 0
    for i in range(len(lines) - 1):
        m = re.match(r"^\s+(\S+)\s+\S", lines[i])
        if m and IO_CELL_RE.match(m.group(1)) and lines[i + 1].strip() == "(":
            n += 1
    return n


def _fmt_rc(rc: int) -> str:
    """Crash codes such as 0xFFFFFFFF carry no meaning for shells; show them
    in hex."""
    return str(rc) if 0 <= rc < 256 else f"0x{rc & 0xFFFFFFFF:X}"


def _verify(top: str, out_v: str, started: float, rc: int, log: list,
            rpt_pre: str, rpt_post: str, loose: bool = False) -> bool:
    """Artifact + no-IO-insertion verdict for one run.  Prints the outcome
    and returns True only when the netlist is fresh AND the IO-cell count is
    unchanged across design.tdomap.  loose: the inputs were bare HDL files
    (only what was listed gets analyzed), which shapes the error hints."""
    ok = True
    errs = [ln.strip() for ln in log if "ERROR(" in ln]
    if rc != 0 or errs:
        ok = False
        print("")
        print(f"Error: 综合失败（hqfpga 退出码 {_fmt_rc(rc)}），ERROR 行如下:")
        for e in errs[:12]:
            print(f"  {e}")
        if any("ELAB-E-116" in e for e in errs):
            print(f"       顶层模块 {top} 不在输入源文件中——检查 -top 拼写")
        elif any("`include" in e or "FILE004" in e for e in errs):
            print("       include 文件找不到——用 -I <dir> 指定 include 搜索目录（可重复）")
        elif loose and any("SFE-E-34" in e for e in errs):
            print("       标识符未声明——裸 .v 输入只按给定顺序分析给出的文件："
                  "宏/参数若来自其它文件的 `include，请把那些文件一并列入输入，"
                  "并排在引用它的文件之前")
        elif not errs:
            print("       (输出中没有 ERROR 行，请查看上方 hqfpga 输出与输出目录下的 hqfpga.log)")

    if not os.path.isfile(out_v):
        if not errs and rc == 0:
            print("")
            print(f"Error: 未产出综合网表 {out_v}（见上方 hqfpga 输出与输出目录下的 hqfpga.log）")
        return False
    if os.path.getmtime(out_v) < started or os.path.getsize(out_v) == 0:
        print("")
        print(f"Error: {out_v} 不是本次运行产出的有效网表（文件过旧或为空）")
        return False
    mods = re.findall(r"^\s*module\s+(\w+)", _read(out_v), re.M)
    if not mods:
        print("")
        print(f"Error: {out_v} 不含任何 module 定义，不是有效的综合网表")
        return False

    if not ok:
        print(f"       网表已保留供排查: {out_v}")
        return False

    cells_pre, cells_post = _cells(rpt_pre), _cells(rpt_post)
    if not cells_pre or not cells_post:
        print("")
        print("Error: 无法完成 IO buffer 校验——映射前/后的 nl.report 未产出网表单元表，"
              "不能证明未插入 IO buffer")
        print(f"       报告: {rpt_pre} / {rpt_post}")
        print(f"       网表已保留供人工核对: {out_v}")
        return False
    io_pre, io_post = _io_total(cells_pre), _io_total(cells_post)
    io_file = _io_instances_in_netlist(out_v)
    util = {m.group(1): int(m.group(2))
            for m in _UTIL_ROW_RE.finditer(_read(rpt_post))}

    print("")
    if io_post > io_pre or io_file > io_pre:
        # fail-closed: this is the one property the command promises
        print(f"Error: IO buffer 校验失败——网表已生成，但 design.tdomap 仍插入了 IO 单元："
              f"映射前 {io_pre}，映射后 {io_post}（网表文件内 {io_file}）")
        print(f"       映射前（RTL 显式例化）: {_io_breakdown(cells_pre)}")
        print(f"       映射后: {_io_breakdown(cells_post)}")
        print(f"       网表已保留供排查，不作为可用产物: {out_v}")
        return False
    print(f"[OK] 综合网表（未插入 IO buffer）: {out_v} ({os.path.getsize(out_v)} bytes)")
    if mods != [top]:
        print(f"Warning: 网表内的 module 为 {mods}，期望仅 [{top}]")
    if io_post != io_pre or io_file != io_post:
        print(f"Warning: IO 单元计数不一致（映射前 {io_pre} / 映射后 {io_post} / 网表内 {io_file}），"
              "请人工核对网表端口")
    elif io_pre:
        print(f"     IO 单元校验: 映射前后 {io_pre} -> {io_post}（网表内 {io_file}），未插入 IO buffer；"
              f"这 {io_pre} 个是 RTL 显式例化的 IO 原语，原样保留: {_io_breakdown(cells_pre)}")
    else:
        print("     IO 单元校验: 映射前后 0 -> 0（网表内 0），未插入 IO buffer")
    if "IO" in util and util["IO"] != io_post:
        print(f"Warning: 器件 IO 资源行为 {util['IO']}，与 IO 单元计数 {io_post} 不一致——"
              "该器件家族可能存在未识别的 IO 单元类型，请人工核对")
    res = "  ".join(f"{k} {util[k]}" for k in ("LUT", "Register", "IO") if k in util)
    if res:
        print(f"     资源: {res}")
    return True


def run_ooc(args: list) -> None:
    """Entry for 'hqbuddy -ooc [-top <module>] [-device <part>] [-I <dir>]
    [-o <file.v|dir>] (<.hqprj> | <src.v>...)'."""
    if not args or args[0] in ("-h", "--help"):
        _usage()
    opt = _parse_args(args)
    if opt["top"] and not _IDENT_RE.match(opt["top"]):
        print(f"Error: 顶层模块名不是合法标识符: {opt['top']}")
        sys.exit(1)
    inp = _resolve_inputs(opt)
    if inp["mode"] == "project":
        hqprj: str | None = inp["hqprj"]
        prj = parse_hqprj(hqprj)
        top = opt["top"] or prj["top"]
        if not top:
            print("Error: .hqprj 未设置 TOP_MODULE——用 -top <module> 指定顶层")
            sys.exit(1)
        if not prj["sources"]:
            print("Error: .hqprj 无 FILE_SRC（没有源文件），无法综合")
            sys.exit(1)
        if prj["missing"]:
            print(f"Error: {len(prj['missing'])} 个源文件不存在（工程引用路径无法解析）:")
            for s in prj["missing"]:
                print(f"  {s}")
            sys.exit(1)
        if opt["device"]:
            print("Error: -device 仅用于源文件输入；以 .hqprj 为输入时器件取自工程")
            sys.exit(1)
        base_dir = os.path.dirname(hqprj)
        part, family = device.get_device(hqprj), prj["family"]
        dev_note = ""
        src_count = len(prj["sources"])
        label = hqprj
        # the flow comes straight from this project
        origin, conv_prj = hqprj, hqprj
    else:
        hqprj = None
        top = opt["top"]
        part, family, dev_note = _resolve_device(opt)
        base_dir = os.getcwd()
        src_count = len(inp["sources"])
        label = f"{src_count} source file(s)"
        origin = "a throwaway project built on templates/project.hqprj"
    for d in opt["incdirs"]:
        if not os.path.isdir(d):
            print(f"Error: -I 目录不存在: {d}")
            sys.exit(1)

    out_v = _output_path(opt, base_dir, top)
    protected = set(inp.get("sources", [])) | ({inp["hqprj"]} if hqprj else set())
    if os.path.normcase(os.path.abspath(out_v)) in \
            {os.path.normcase(os.path.abspath(p)) for p in protected}:
        print(f"Error: 输出文件不能是输入文件之一: {out_v}（换一个 -o 路径）")
        sys.exit(1)
    out_dir = os.path.dirname(out_v)
    os.makedirs(out_dir, exist_ok=True)
    stem = os.path.splitext(os.path.basename(out_v))[0]
    rpt_pre = os.path.join(out_dir, f"{stem}_pre.rpt")
    rpt_post = os.path.join(out_dir, f"{stem}.rpt")
    tcl = os.path.join(out_dir, f"{stem}.tcl")
    for stale in (rpt_pre, rpt_post):
        _remove(stale)

    print("OOC synthesis (no IO insertion)")
    print(f"  input  : {label}")
    print(f"  top    : {top}")
    print(f"  device : {part} ({family})")
    if dev_note and dev_note != "-device":
        print(f"           (器件取自{dev_note})")
    print(f"  sources: {src_count} file(s)")
    print(f"  output : {os.path.abspath(out_v)}")

    hqfpga_path = launcher.require_hqfpga_version()["hqfpga_path"]

    # 1. official hqprj2tcl -> flow TCL (throwaway project for loose sources)
    if hqprj is None:
        conv_prj = os.path.join(out_dir, f"_ooc_{os.getpid()}.hqprj")
        _write_throwaway_project(conv_prj, part, family, top, inp["sources"])
    try:
        flow_lines = _hqprj2tcl(hqfpga_path, conv_prj, out_dir)
    finally:
        if hqprj is None:
            _remove(conv_prj)

    # 2. trim to the synthesis section, pinned to this top/output
    with open(tcl, "w", encoding="gbk", newline="") as f:
        f.write(_synth_tcl(flow_lines, origin, hqprj, top, out_v, stem,
                           [os.path.abspath(d) for d in opt["incdirs"]]))

    # 3. run, then judge by the artifacts (not the exit code alone)
    started = time.time()
    rc, log = _run(hqfpga_path, tcl, out_dir)
    elapsed = time.time() - started
    ok = _verify(top, out_v, started, rc, log, rpt_pre, rpt_post,
                 loose=hqprj is None)
    if ok:
        print(f"     资源报告: {rpt_post}")
        print(f"     执行脚本: {tcl}")
        print(f"Done in {elapsed:.0f}s.")
    else:
        sys.exit(1)
