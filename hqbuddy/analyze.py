# -*- coding: utf-8 -*-
"""Pre-implementation design analysis: hqbuddy -analyze.

Synthesizes the project in a throwaway hqfpga session (design.rtlsyn, no
P&R), then runs the netlist/timing report family and writes per-section
reports into <prj_dir>/analysis/ (cleared on rerun) plus a stdout digest:

  clocks.rpt    nl.clock.detect + ta.clock.list(-name [-uncst_only]) + ta.clock.report
  fanout.rpt    nl.stat.fanout all -n N [-detail]   (after nl.flatten -nmnc)
  clkdom.rpt    nl.clkdom.report [-detail]          (clock domains + CDC leads)
  hier.rpt      nl.hier.report                      (empty output on some versions)
  power.rpt     nl.power.report                     (needs an implemented design -> WARN)
  loop.rpt      nl.loop.report                      (combinational loops)

Every section is catch-guarded: a vendor command crash (e.g. nl.clkdom.report
on pre-synthesis netlists, FT110126) cannot take down the remaining sections.

Output formats are verified on 3.1.1 FT110126 (return-value commands are
puts()'d; print-style commands are captured as-is).
"""

import os
import re
import subprocess
import sys
import tempfile
import time

from . import launcher

SECTIONS = [
    # (marker, report file base name)
    ("CLKS", "clocks"),
    ("FANOUT", "fanout"),
    ("CLKDOM", "clkdom"),
    ("HIER", "hier"),
    ("POWER", "power"),
    ("LOOP", "loop"),
]

_MARK = "@@ANALYZE:"


def _usage() -> None:
    print(
        "Usage: hqbuddy -analyze [<.hqprj>] [--routed <routed.xpn>] [-n N] [-detail] "
        "[-toggle_rate X] [-o <dir>]"
    )
    print(
        "       default: synthesize once (no P&R), write pre-implementation design health report to <project root>/analysis/"
    )
    print("       --routed: analyze a routed XPN (power uses real data, skips synthesis)")
    print("  -n N           top N fanout entries (default 20)")
    print("  -detail        add per-net details to fanout/clock-domain reports")
    print(
        "  -toggle_rate X power toggle rate (0~1, default tool default; pre-implementation can only WARN, see README)"
    )
    print("  -o <dir>       report output directory (default <project root>/analysis/)")
    sys.exit(1)


def _parse_args(args: list) -> dict:
    """Position-independent: flags anywhere, .hqprj last (single positional)."""
    opt = {
        "hqprj": None,
        "n": 20,
        "detail": False,
        "toggle_rate": None,
        "outdir": None,
        "routed": None,
    }
    i = 0
    while i < len(args):
        a = args[i]
        if a == "-n" and i + 1 < len(args):
            try:
                opt["n"] = int(args[i + 1])
            except ValueError:
                print(f"Error: -n requires an integer, got: {args[i + 1]}")
                sys.exit(1)
            if opt["n"] < 1:
                print("Error: -n must be >= 1")
                sys.exit(1)
            i += 2
        elif a == "-detail":
            opt["detail"] = True
            i += 1
        elif a == "-toggle_rate" and i + 1 < len(args):
            try:
                opt["toggle_rate"] = float(args[i + 1])
            except ValueError:
                print(f"Error: -toggle_rate requires a number (0~1), got: {args[i + 1]}")
                sys.exit(1)
            i += 2
        elif a == "-o" and i + 1 < len(args):
            opt["outdir"] = args[i + 1]
            i += 2
        elif a == "--routed" and i + 1 < len(args):
            opt["routed"] = args[i + 1]
            i += 2
        elif a.startswith("-"):
            print(f"Error: unknown -analyze option: {a}")
            _usage()
        elif opt["hqprj"] is None:
            opt["hqprj"] = a
            i += 1
        else:
            print(f"Error: unexpected argument: {a}")
            _usage()
    return opt


def _read_project(hqprj: str) -> dict:
    from .hqprj_parser import parse_hqprj

    p = parse_hqprj(hqprj)
    return {
        "top": p["top"],
        "family": p["family"],
        "srcs": p["sources"],
        "sdc": p["tc"][-1] if p["tc"] else None,
        "work": p["work_dir"],
    }


def _build_tcl(prj: dict, opt: dict) -> str:
    fanout_cmd = f"nl.stat.fanout all -n {opt['n']}"
    if opt["detail"]:
        fanout_cmd += " -detail"
    clkdom_cmd = "nl.clkdom.report -detail" if opt["detail"] else "nl.clkdom.report"
    power_cmd = (
        "nl.power.report -toggle_rate %g" % opt["toggle_rate"]
        if opt["toggle_rate"] is not None
        else "nl.power.report"
    )
    sdc_line = ""
    if prj["sdc"]:
        sdc_line = f'if {{[catch {{sdc.read {{{prj["sdc"]}}}}} e]}} {{ puts "SDC-ERROR: $e" }}\n'

    def guarded(cmd: str) -> str:
        return f'if {{[catch {{{cmd}}} e]}} {{ puts "SECTION-ERROR: $e" }}\n'

    def guarded_ret(cmd: str, tag: str) -> str:
        # return-value style command: puts() its result ourselves
        return (
            f'if {{[catch {{set r [{cmd}]; puts "{tag} $r"}} e]}} {{ puts "SECTION-ERROR: $e" }}\n'
        )

    if prj.get("routed_xpn"):
        tcl = f"""xpn.read {{{prj["routed_xpn"]}}}
"""
    else:
        tcl = f"""if {{[catch {{
{prj["synthesis"]}
}} emsg]}} {{ puts "SYNTH-ERROR: $emsg"; exit 1 }}
{sdc_line}
if {{[catch {{nl.flatten -nmnc}} e]}} {{ puts "FLATTEN-WARN: $e" }}
"""
    for mark, _ in SECTIONS:
        tcl += f'puts "{_MARK}{mark}@@"\n'
        if mark == "CLKS":
            tcl += guarded_ret("nl.clock.detect", "NETLIST-CLOCKS:")
            tcl += guarded_ret("ta.clock.list -name", "DEFINED-CLOCKS:")
            tcl += guarded_ret("ta.clock.list -name -uncst_only", "UNCST-CLOCKS:")
            tcl += guarded("ta.clock.report")
        elif mark == "FANOUT":
            tcl += guarded(fanout_cmd)
        elif mark == "CLKDOM":
            tcl += guarded(clkdom_cmd)
        elif mark == "HIER":
            tcl += guarded("nl.hier.report -inc_devcnt -inc_header -inc_level -inc_self")
        elif mark == "POWER":
            tcl += guarded(power_cmd)
        elif mark == "LOOP":
            tcl += guarded("nl.loop.report")
    tcl += f'puts "{_MARK}END@@"\n'
    return tcl


def _run(hqfpga_path: str, tcl_text: str, work: str) -> str:
    tf = tempfile.NamedTemporaryFile("w", suffix=".tcl", delete=False, encoding="gbk")
    tf.write(tcl_text)
    tf.close()
    try:
        proc = subprocess.run(
            launcher.side_session_cmd(hqfpga_path, tf.name),
            cwd=work,
            capture_output=True,
            text=True,
            encoding="gbk",
            errors="replace",
            timeout=1800,
        )
    except subprocess.TimeoutExpired:
        print("Error: hqfpga analyze timed out (1800s)--design may be too large or tool hung.")
        sys.exit(1)
    finally:
        try:
            os.unlink(tf.name)
        except OSError:
            pass
    if proc.returncode or "SYNTH-ERROR:" in (proc.stdout or ""):
        # design.rtlsyn failed (empty emsg happens): every section would only
        # print confusing FOBJ003 "Top view is NULL" — fail fast instead
        tail = "\n".join((proc.stdout + proc.stderr).splitlines()[-12:])
        print(f"Error: design analysis failed; tail of hqfpga output:\n{tail}")
        sys.exit(1)
    return proc.stdout or ""


def _section(out: str, mark: str) -> str:
    """Extract one marker-delimited section (empty string when absent)."""
    begin = f"{_MARK}{mark}@@"
    if begin not in out:
        return ""
    seg = out.split(begin, 1)[1]
    nxt = seg.find(_MARK)
    seg = seg[:nxt] if nxt >= 0 else seg
    stop = seg.find(f"{_MARK}END@@")
    return (seg[:stop] if stop >= 0 else seg).strip("\n")


def _digest(out_dir: str, secs: dict, opt: dict) -> None:
    print("")
    print("=" * 64)
    print(
        "Design analysis summary (routed database)"
        if opt.get("_routed")
        else "Design analysis summary (pre-implementation: synthesized, not placed/routed)"
    )
    print("=" * 64)

    # clocks
    c = secs.get("CLKS", "")
    det = re.search(r"NETLIST-CLOCKS: (.*)", c)
    defined = re.search(r"DEFINED-CLOCKS: (.*)", c)
    uncst = re.search(r"UNCST-CLOCKS: (.*)", c)
    if "SDC-ERROR" in c:
        print("[clocks] SDC load failed; clock constraint check unavailable")
    elif det is None:
        print(
            "[clocks] nl.clock.detect produced no output (command yields no data on this version/netlist)"
        )
    else:
        nets = det.group(1).split()
        names = defined.group(1).split() if defined else []
        unc = uncst.group(1).split() if uncst else []
        print(f"[clocks] netlist detected {len(nets)} clocks: {' '.join(nets) or '-'}")
        if not opt.get("_has_sdc"):
            print(
                "[clocks] project has no FILE_TC (no timing constraints)--constraint check skipped; "
                "use hqbuddy -autosdc to generate clock constraints"
            )
        else:
            print(
                f"[clocks] SDC defines {len(names)}; unconstrained "
                f"{len(unc)}{'  <-- missing constraints!' if unc else ' (OK)'}"
            )
            if unc:
                print("[clocks] unconstrained list:")
                for u in unc:
                    print(f"         - {u}")

    # fanout
    f = secs.get("FANOUT", "")
    for ln in f.splitlines():
        m = re.match(r"(Data|Control|Clock|Mixed|Const)\s+(\d+)\s+(\d+)\s+(\d+)", ln.strip())
        if m:
            typ, cnt, total, mx = m.group(1), int(m.group(2)), int(m.group(3)), int(m.group(4))
            print(f"[fanout] {typ:<8} top-max {mx:>5}  (top {cnt}, total sinks {total})")
    if "SECTION-ERROR" in f:
        print("[fanout] nl.stat.fanout failed, see fanout.rpt")

    # clock domains
    cd = secs.get("CLKDOM", "")
    doms = re.findall(r"Resources in (?:MULTIPLE )?clock domains? <([^>]*)>", cd)
    multi = cd.count("Resources in MULTIPLE clock domains")
    if doms:
        print(
            f"[clkdom] {len(doms)} domains; cross-domain (MULTIPLE) resource groups: {multi}"
            f"{'  <-- CDC investigation lead, see clkdom.rpt' if multi else ''}"
        )
        if multi:
            print(
                "[hint] fixing cross-domain: prefer hand-written RTL synchronizer chains (-synopt -set cdc_sync=on relies on vendor "
                "commands that silently no-op in FT110126 batch sessions)"
            )
    elif "SECTION-ERROR" in cd:
        print("[clkdom] nl.clkdom.report failed, see clkdom.rpt")

    # hierarchy
    h = secs.get("HIER", "")
    if h.strip():
        print(f"[hier] report generated ({len(h.splitlines())} lines)")
    else:
        print(
            "[hier] nl.hier.report produced no output (this version yields no report for this netlist; skipped)"
        )

    # power
    p = secs.get("POWER", "")
    if "PWR001" in p:
        print(
            "[power] requires a routed design to estimate--skipped this run"
            f"{' (--routed mode should not warn; please report)' if opt.get('_routed') else ' (use --routed <routed.xpn> for real data)'}"
        )
    elif p.strip():
        print(f"[power] report generated ({len(p.splitlines())} lines)")

    # loops
    lp = secs.get("LOOP", "")
    m = re.search(r"there is (\d+) combinational loop", lp)
    if m:
        n = int(m.group(1))
        print(
            f"[loop] {n} combinational loops{'  <-- action needed! see loop.rpt' if n else ' (OK)'}"
        )
    elif lp.strip():
        print("[loop] report generated")

    print("-" * 64)
    print(f"Detailed reports: {os.path.abspath(out_dir)}")
    if not opt.get("_routed"):
        print(
            "Note: this is post-synthesis (not placed/routed) data; fanout/loop conclusions may change after P&R."
        )


def run_analyze(args: list) -> None:
    """Entry for 'hqbuddy -analyze [<.hqprj>] [--routed <xpn>] [-n N] [-detail] [-toggle_rate X] [-o dir]'."""
    if not args or args[0] in ("-h", "--help"):
        _usage()
    opt = _parse_args(args)

    # --routed mode: the .hqprj is optional context; the routed XPN is the
    # design input (no synthesis chain runs)
    if opt["routed"]:
        xpn = os.path.abspath(opt["routed"])
        if not os.path.isfile(xpn):
            print(f"Error: file not found: {xpn}")
            sys.exit(1)
        hqprj = opt["hqprj"]
        work = (
            os.path.dirname(os.path.abspath(hqprj))
            if hqprj and os.path.isfile(hqprj)
            else os.path.dirname(xpn)
        )
        prj = (
            _read_project(hqprj)
            if hqprj and os.path.isfile(hqprj)
            else {"top": None, "family": None, "srcs": [], "sdc": None, "work": work}
        )
        prj["routed_xpn"] = xpn.replace("\\", "/")
        out_dir = os.path.abspath(opt["outdir"] or os.path.join(work, "analysis"))
        version = launcher.require_hqfpga_version()
        tcl = _build_tcl(prj, opt)
        print(f"Analyzing (routed): {xpn}")
        print(f"  Report directory: {out_dir}")
        sys.stdout.flush()
        started = time.time()
        out = _run(version["hqfpga_path"], tcl, work)
        elapsed = time.time() - started
        secs = _write_reports(out_dir, out)
        opt["_routed"] = True
        _digest(out_dir, secs, opt)
        print(f"Done in {elapsed:.0f}s.")
        return

    hqprj = opt["hqprj"]
    if not hqprj:
        import glob

        cands = sorted(glob.glob("*.hqprj"))
        if not cands:
            print("Error: no .hqprj specified and no project file in current directory")
            sys.exit(1)
        if len(cands) > 1:
            print("Error: multiple .hqprj files in current directory; specify one explicitly:")
            for cand in cands:
                print(f"  {cand}")
            sys.exit(1)
        hqprj = cands[0]
    hqprj = os.path.abspath(hqprj)
    if not os.path.isfile(hqprj):
        print(f"Error: file not found: {hqprj}")
        sys.exit(1)

    prj = _read_project(hqprj)
    if not prj["top"] or prj["top"] == "NONE":
        print("Error: .hqprj has no TOP_MODULE; cannot synthesize.")
        sys.exit(1)
    if not prj["srcs"]:
        print("Error: .hqprj has no FILE_SRC (no source files); cannot synthesize.")
        sys.exit(1)
    missing = [s for s in prj["srcs"] if not os.path.isfile(s)]
    if missing:
        print(
            f"Error: {len(missing)} source files do not exist (project reference paths cannot be resolved):"
        )
        for s in missing:
            print(f"  {s}")
        sys.exit(1)
    opt["_has_sdc"] = bool(prj["sdc"])
    if prj["sdc"] and not os.path.isfile(prj["sdc"]):
        print(
            f"Warning: FILE_TC does not exist; clock constraint section will have no data: {prj['sdc']}"
        )

    out_dir = os.path.abspath(opt["outdir"] or os.path.join(prj["work"], "analysis"))

    version = launcher.require_hqfpga_version()
    from .rtl import options, setup

    try:
        _, prj["synthesis"] = setup(options(["resources", hqprj]), synthesis=True)
    except (OSError, ValueError) as exc:
        print(f"Error: cannot configure synthesis: {exc}")
        sys.exit(1)
    tcl = _build_tcl(prj, opt)

    print(f"Analyzing: {hqprj}")
    print(
        f"  top={prj['top']}  family={prj['family'] or 'SEAL'}  "
        f"srcs={len(prj['srcs'])}  sdc={'yes' if prj['sdc'] else 'no'}"
    )
    print(f"  Report directory: {out_dir}")
    print("  (synthesizing, no P&R--please wait)")
    sys.stdout.flush()
    started = time.time()
    with tempfile.TemporaryDirectory(prefix="hq_analyze_") as temp:
        out = _run(version["hqfpga_path"], tcl, temp)
    elapsed = time.time() - started
    secs = _write_reports(out_dir, out)

    _digest(out_dir, secs, opt)
    if "SECTION-ERROR" in out and not any(s.strip() for s in secs.values()):
        print(
            "Error: all analysis sections failed; report the output above to the vendor or check the tool version."
        )
        sys.exit(1)
    print(f"Done in {elapsed:.0f}s.")


def _write_reports(out_dir: str, out: str) -> dict:
    """Clear-rebuild this tool's own .rpt files into out_dir and return the
    section dict.  Never rmtree: a `-o` pointing at user content must not
    lose data (unknown files in the directory are kept and reported)."""
    our_rpts = {f"{base}.rpt" for _, base in SECTIONS}
    if os.path.isdir(out_dir):
        stale = os.listdir(out_dir)
        for f in stale:
            if f in our_rpts:
                try:
                    os.remove(os.path.join(out_dir, f))
                except OSError as e:
                    print(f"Warning: could not remove stale report {f}: {e}")
        unknown = [f for f in stale if f not in our_rpts]
        if unknown:
            print(
                f"Note: {len(unknown)} non-tool files kept in report directory: "
                f"{', '.join(sorted(unknown)[:5])}{' ...' if len(unknown) > 5 else ''}"
            )
    os.makedirs(out_dir, exist_ok=True)

    secs = {}
    for mark, base in SECTIONS:
        seg = _section(out, mark)
        secs[mark] = seg
        path = os.path.join(out_dir, f"{base}.rpt")
        with open(path, "w", encoding="utf-8") as f:
            if not seg.strip():
                f.write(f"(no output — {base} report produced nothing this run)\n")
            else:
                f.write(seg.rstrip() + "\n")
    return secs
