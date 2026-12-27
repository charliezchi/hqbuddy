# -*- coding: utf-8 -*-
"""Auto-generate clock constraints for projects without an SDC:
hqbuddy -autosdc <src.hqprj> [-period <ns>] [-o out.sdc]

Elaborates the design, runs tc.autogen -print to capture the auto clock
constraint TCL lines, and writes them to a .sdc file ready for -flow/-build.
"""

import math
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from . import launcher, projectfile
from .native import write


def _checked_output(proc: subprocess.CompletedProcess) -> str:
    text = proc.stdout or ""
    if proc.returncode:
        tail = (proc.stderr or text).strip().splitlines()[-6:]
        sys.exit(f"Error: hqfpga exited with code {proc.returncode}.\n" + "\n".join(tail))
    return text


def _constraints(segment: str) -> list[str]:
    lines = []
    clocks = 0
    for raw in segment.splitlines():
        line = raw.strip()
        if not line or re.match(r"^(?:WARN(?:ING)?|INFO)(?:\(|:)", line, re.I):
            continue
        if line.startswith("#"):
            lines.append(line)
            continue
        command = line.split()[0]
        if command == "create_clock":
            match = re.search(r"(?:^|\s)-period\s+(\S+)", line)
            try:
                value = float(match[1]) if match else 0
            except ValueError:
                value = 0
            if not math.isfinite(value) or value <= 0:
                sys.exit("Error: Invalid create_clock period in tc.autogen output.")
            clocks += 1
        elif command not in {
            "ta.set",
            "create_generated_clock",
            "set_input_delay",
            "set_output_delay",
        }:
            sys.exit(f"Error: Unexpected tc.autogen output: {line[:160]}")
        lines.append(line)
    return lines if clocks else []


def run_autosdc(args: list) -> None:
    """Entry for 'hqbuddy -autosdc <src.hqprj> [--detect] [-period ns] [-o out.sdc]'."""
    detect = "--detect" in args
    args = [a for a in args if a != "--detect"]
    hqprj = None
    period = None
    out = None
    i = 0
    while i < len(args):
        a = args[i]
        if a == "-period" and i + 1 < len(args):
            period = args[i + 1]
            i += 2
        elif a == "-o" and i + 1 < len(args):
            out = args[i + 1]
            i += 2
        elif hqprj is None:
            hqprj = a
            i += 1
        else:
            print(f"Error: unexpected argument: {a}")
            sys.exit(1)
    if not hqprj:
        print("Usage: hqbuddy -autosdc <src.hqprj> [--detect] [-period ns] [-o out.sdc]")
        print("       --detect: clock skeleton mode (nl.clock.detect -> create_clock skeleton;")
        print(
            "       fallback when tc.autogen is unavailable on FT110126; review skeleton periods manually)"
        )
        sys.exit(1)
    hqprj = os.path.abspath(hqprj)
    if not os.path.isfile(hqprj):
        print(f"Error: file not found: {hqprj}")
        sys.exit(1)
    work = os.path.dirname(hqprj)

    top = None
    family = None
    srcs = []
    for ln in projectfile.read_lines(hqprj):
        ln = ln.strip()
        if ln.startswith("TOP_MODULE="):
            top = ln.split("=", 1)[1]
        elif ln.startswith("FAMILY="):
            family = ln.split("=", 1)[1]
        elif ln.startswith("FILE_SRC=") and ln != "FILE_SRC=NONE":
            srcs.append(ln.split("=", 1)[1].replace("$WORK_DIR$", work.replace(os.sep, "/") + "/"))
    if not top or top == "NONE":
        print("Error: .hqprj has no TOP_MODULE; cannot elaborate.")
        sys.exit(1)
    if period is not None:
        try:
            if not math.isfinite(float(period)) or float(period) <= 0:
                raise ValueError
        except ValueError:
            print(f"Error: -period must be positive and finite (ns), got: {period}")
            sys.exit(1)

    version = launcher.require_hqfpga_version()
    hqfpga_path = version["hqfpga_path"]

    vlines = "\n".join(f"lappend vfiles {{{s}}}" for s in srcs)

    if detect:
        # Clock-skeleton mode: nl.clock.detect (FT110126-verified) instead of
        # the broken tc.autogen.  Port-like names become create_clock
        # candidates; hierarchical names are listed for manual review.
        tcl = (
            f"set vfiles {{}}\n{vlines}\n"
            f"dv.setup -synlib_only {family or 'SEAL'}\n"
            f"design.analyze $vfiles\n"
            f"design.rtlsyn -top {top}\n"
            f'puts "===CK-DETECT==="\n'
            f'if {{[catch {{puts [nl.clock.detect]}} e]}} {{ puts "CK-ERR: $e" }}\n'
            f'puts "===CK-END==="\n'
        )
        tf = tempfile.NamedTemporaryFile("w", suffix=".tcl", delete=False, encoding="gbk")
        tf.write(tcl)
        tf.close()
        try:
            proc = subprocess.run(
                launcher.side_session_cmd(hqfpga_path, tf.name),
                cwd=work,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=600,
            )
        except subprocess.TimeoutExpired:
            print("Error: hqfpga elaborate timed out (600s).")
            sys.exit(1)
        finally:
            try:
                os.unlink(tf.name)
            except OSError:
                pass
        out_txt = _checked_output(proc)
        if "===CK-DETECT===" not in out_txt or "===CK-END===" not in out_txt:
            print(
                "Error: nl.clock.detect produced no output. Tail:\n"
                + "\n".join(out_txt.splitlines()[-6:])
            )
            sys.exit(1)
        seg = out_txt.split("===CK-DETECT===", 1)[1].split("===CK-END===", 1)[0]
        names = [
            n
            for n in seg.replace("\r", "").split("\n")
            for n in ([n] if n.strip() else [])
            for n in n.split()
        ]
        if "CK-ERR" in seg or not names:
            print("Error: nl.clock.detect detected no clocks (or failed).")
            sys.exit(1)
        per = period or "10.0"
        out_path = out or os.path.join(work, "clock_skeleton.sdc")
        port_like, internal = [], []
        for n in names:
            (internal if re.search(r"[./]", n) else port_like).append(n)
        with open(out_path, "w", encoding="utf-8", newline="\n") as f:
            f.write("# Clock skeleton by hqbuddy -autosdc --detect (nl.clock.detect)\n")
            f.write(f"# top={top}  clocks={len(names)}  period={per}ns (REVIEW BEFORE USE)\n")
            f.write(
                "# Skeleton periods are placeholders--edit to match actual clock specs before use!\n\n"
            )
            for n in port_like:
                f.write(f"create_clock -name {n} -period {per} [get_ports {{{n}}}]\n")
            if internal:
                f.write(
                    "\n# Internal/derived clock candidates (hierarchical names; confirm source and clock definition manually):\n"
                )
                for n in internal:
                    f.write(f"# create_clock -name {n} -period {per} [get_nets {{{n}}}]\n")
        print(f"[OK] clock skeleton written: {out_path}")
        print(
            f"      {len(port_like)} port clocks -> create_clock skeleton; "
            f"{len(internal)} internal/derived -> commented for manual review"
        )
        print("Next: review periods, then attach with hqbuddy -add <sdc>.")
        return

    auto_line = f"tc.autogen -period {period} -print" if period else "tc.autogen -print"
    tcl = (
        f"set WORK_DIR {{{work.replace(os.sep, '/')}}}\n"
        f"set vfiles {{}}\n{vlines}\n"
        f"dv.setup -synlib_only {family or 'SEAL'}\n"
        f"rtl.analyze $vfiles\n"
        f"rtl.elaborate -top {top}\n"
        f'puts "===SDC-BEgin==="\n'
        f"{auto_line}\n"
        f'puts "===SDC-End==="\n'
    )

    tf = tempfile.NamedTemporaryFile("w", suffix=".tcl", delete=False, encoding="gbk")
    tf.write(tcl)
    tf.close()
    try:
        proc = subprocess.run(
            launcher.side_session_cmd(hqfpga_path, tf.name),
            cwd=work,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=600,
        )
    except subprocess.TimeoutExpired:
        print("Error: hqfpga elaborate timed out (600s)--design may be too large or the tool hung.")
        sys.exit(1)
    finally:
        try:
            os.unlink(tf.name)
        except OSError:
            pass
    out_txt = _checked_output(proc)

    if "===SDC-BEgin===" not in out_txt or "===SDC-End===" not in out_txt:
        tail = "\n".join(out_txt.splitlines()[-8:])
        print(f"Error: tc.autogen produced no constraint lines. Tail of hqfpga output:\n{tail}")
        sys.exit(1)

    seg = out_txt.split("===SDC-BEgin===", 1)[1].split("===SDC-End===", 1)[0]
    sdc_lines = _constraints(seg)
    if not sdc_lines:
        print("Error: tc.autogen produced no constraint lines.")
        print("       FT110126 observation: tc.* commands silently produce no output in batch")
        print(
            "       sessions (-cmd scripts) on this version (differs from earlier versions/manuals;"
        )
        print("       suspected vendor change). Alternatives:")
        print(
            "       use hqbuddy -analyze <project> to view the clock list and write SDC manually,"
        )
        print("       or report to XiST.")
        sys.exit(1)

    out_path = out or os.path.join(work, "auto_generated.sdc")
    content = [
        "# Auto-generated by hqbuddy -autosdc (tc.autogen)",
        f"# top={top}  period={period or 'auto'}",
        *sdc_lines,
        "",
    ]
    write(Path(out_path), os.linesep.join(content).encode("utf-8"))
    print(f"[OK] SDC written: {out_path} ({len(sdc_lines)} lines)")
    print("Next: hqbuddy -add <sdc>, or add to FILE_TC and then -build.")
