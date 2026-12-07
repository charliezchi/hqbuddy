"""CLI entry point for hqbuddy."""

import fnmatch
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time


from . import __version__
from . import config, launcher, build_selector, soc
from .utils import wait_process
from .hqprj_parser import extract_filelist
from .flow import run_flow, run_flow_bin_only, run_flow_looptdo, _check_bitstream
from .flow import _scan_flow_hooks
from .flow import run_seed_sweep
from .syncprj import run_sync_prj, prj_from_header
from .xpn import run_xpn, run_xpn_inspect
from .xpn2bin import run_xpn2bin
from .ffloc import run_ffloc
from .heatmap import run_heatmap
from .viewer import run_floorplan, run_routing
from .udev import run_udev
from .netlist import run_edf2v, run_netlist_build, run_vla_gen
from .analyze import run_analyze
from .doctor import run_doctor
from .synopt import run_synopt
from .pinplan import run_pinplan
from .pincsv import run_pin2csv, run_csv2upc, run_ucf2upc
from .pinmap import run_pinmap
from .autosdc import run_autosdc
from .bitinfo import run_bitinfo
from .ipdoc import run_ipdoc
from .eco import run_eco
from .gatesim import run_gatesim
from .serv import run_serv
from .tinysoc import cmd_tinysoc
from .docdl import cmd_doc
from .regression import run_regression
from .device import run_device
from .ipgen import run_ipgen
from .ipmgr import list_ip_files
from .simlib import run_simlib
from .insight import run_insight
from .vio import run_vio
from .report import run_report
from .encrypt import run_encrypt
from .hqip_gen import run_gen_hqip
from .ooc import run_ooc


def show_help():
    """Print help message."""
    print("""Usage: hqbuddy [options]   (no args: launch HqFPGA GUI; <file>.hqprj: open in GUI)

Global:
  -h                      Show this help message
  -v                      Show version
  -root                   Print HqFPGA root directory path
  -build_sel              Interactive HqFPGA version selection
  -cfg                    Open config.json in an editor for manual management

Project:
  -filelist [<.hqprj>] [-o <file>]     Extract FILE_SRC filelist
  -flow [<.hqprj>] [-o <file>]         Generate TCL via hqprj2tcl
    -looptdo                            Looptdo mode (synthesis + looptdo)
    --hook STEP="script" [--hook-file f]  Inject official ::HQ.DEBUG.STEP.* debug hooks
    -bin_only [<name>]                  Bin-only mode (synthesis -> bitgen, no intermediate files)
  -sync_prj [<tcl>] [<.hqprj>]         Reverse-update .hqprj from a -flow TCL (edits in the TCL are
                                        written back to the project; .hqprj defaults to the path in
                                        the TCL header comment, .tcl to <prj_dir>/run_hqprj.tcl)
  -xpn [<.hqprj>] [-o <file>] [-no_open]
                                        Generate XPN from the PRODUCT flow route result
                                        (hq_run; run -build first).  -no_open skips
                                        auto-opening (agent/silent use)
    -ins [-from_src]                    From the INSIGHT flow result instead (hqins_impl;
                                        run -insight -run first).  -from_src auto-runs
                                        that flow when the route result is missing
                                        (source-to-XPN in one command; needs an existing
                                        HqInsight project with registered signals)
  -xpn inspect <file.xpn>              Parse an XPN physical netlist: design/device/
                                        component stats/IO list (single .xpn in
                                        cwd auto-detected when file omitted)
  -xpn2bin [<.xpn>] [-o <file>]        Convert XPN to BIN, then auto-download to board
                                        (multiple .xpn in cwd: convert all + report,
                                         then open the GUI downloader)
    -no_dl                              Only generate BIN, skip download
  -heatmap [<.xpn>] [-o <file>]        Routing heatmap: generate the rtheatmap
                                        viewer JSON from a routed XPN and open it
                                        (a single .xpn in cwd is used automatically;
                                         -no_open skips the viewer launch, agent use;
                                         -lang chs|eng, default chs)
  -floorplan [<.xpn>] [-o <prefix>]    Floorplan viewer: generate ChipEditor inputs
                                        (cdev/cexpn) from an XPN and open the layout
                                        GUI (options as -heatmap; -o sets the output
                                         prefix, placed-only XPN is fine)
  -routing [<.xpn>] [-o <file>]        Routing viewer: generate the rtviewer routing
                                        JSON from a routed XPN and open the routing
                                        GUI (options as -heatmap)
  -ffloc <clk_net> [<.xpn>] [-o <f>]   Extract SLICE FF physical locations of one
                                        clock domain to a text file (sloc + FF slot
                                        + net name; placement is enough)
  -get_device [<.hqprj>]                Show device part
  -set_device [<part>] [<.hqprj>]       Set device part (interactive if no part)
  -get_pin_bank <pin> [-device <part>]  Show the IO bank of a pin
                                        (device from .hqprj, or -device <part>)
  -udev [<part>|<.hqprj>] [--arch|--iotype|--pkg]
     [-o <dir>] [--fmt text|csv|html]   Device reports via native 'udev.*' — no
                                        design needed: --arch tile-architecture
                                        map (html colored map default; csv; text
                                        native dump), --iotype IO standards,
                                        --pkg package pins (+csv).  No target:
                                        single .hqprj in cwd, else interactive
                                        part picker (arrows + Enter)
  -new_prj <name> [-device <part>]     Create .hqprj project from template
  -new_soc <name> [-core cm3|star]     Scaffold a full SoC project (FPGA+MCU)
     [-preset <example>] [-dir <p>]      from a demo preset (-list_soc to see)
  -list_soc                            List available SoC presets
  -build [<.hqprj>] [-looptdo|-bin_only]
                                        Generate run_hqprj.tcl AND run the full
                                        FPGA implementation flow
  -mcu_build [-p <file.uvprojx>]       Build MCU_Prj firmware via Keil UV4 (headless)
  -mcu_build [MCU_Prj_dir...]          With "mcu_toolchain":"gcc" in config: build via
                                        arm-none-eabi-gcc + MCU_Prj/Makefile, then auto-merge
  -merge_bin <fpga.bin> <mcu.bin>      Merge FPGA+MCU bins for download (cable.exe)
     [-o <file>] [-model SA30K] [-remap] [-dl]  (-dl: download; -remap: MCU remap)
  -tinysoc <sub> [options]             Tiny_SoC (RISC-V, SL2S-22E/25E) embedded software:
                                        new/fw/bin/sim/list/ocd (-tinysoc 无参数看详情)
  -doclist [keyword ...]               官网技术文档目录(DocumentTracker 缓存;关键词过滤)
  -docget <关键词> [-o <dir>]          下载文档/附件(isilicontech.com 直链,magic 校验)
  -vla -gen [-name VLA] [-dir <dir>] [-device <part>] [--config x.hqip]
                                        Official VLA wizard (--config: regenerate an
                                        existing .hqip contract in an isolated dir)
  -vla -status [<.hqprj>] [-export]     Combined-IP discovery: .hqip contract,
                                        RTL instantiation cross-check, insight.check
                                        verdict from the accepted build, native -vlas export
  -vla -build [<.hqprj>]                Combined implementation: staged acceptance
                                        into OUT_DIR, insight.check captured,
                                        accepted-build manifest gates -gui
  -vla -gui [<.hqprj>]                  Native combined debugger (hq_ins --ipmode);
                                        gated on the accepted VLA build
  -vla -program [--allow-violation]     Download the accepted combined bitstream
                                        (hash gate + timing gate + init-value write)
  -vla -vio-read [-loop N] [-interval s]
                                        Read combined VIO input probes (live)
  -vla -vio-write <probe>=<val>[,...]   Drive combined VIO outputs (-is_vla_mode True;
                                        ALL outputs required, chain shifts as a whole)
  -vla -trig <probe> EQ <val>           Arm the combined LA trigger (relocated ddf)
  -vla -hier-build --la <signal>[hi:lo] [--vio-in <signal>[hi:lo]]
                                        [--vio-out <top_wire>] [--period-ns <ns>]
                                        Per-instance cross-hierarchy probing (release
                                        gate): reuses -insight instrumentation,
                                        generates the derived top adapter, endpoint
                                        map recorded in the build manifest
  -vla -capture [-force] [-timeout N] [-o prefix]
                                        Capture the combined LA waveform (VCD verified;
                                        default timeout 60s; overflow tail-window dumps
                                        report writer-synthesized trigger marker semantics)
  -edf2v <a.edif> [-o <file>]          Convert a third-party EDIF netlist to Verilog
     [-device <part>]                   (family SEAL, for gate-level sim)
  -netlist_build <a.edif> --upc <u.upc> --sdc <s.sdc>
     [-o <file>] [-device <part>]       Netlist P&R + bitgen (flatten before pack;
                                        needs .upc/.sdc, else bitgen BIT-11)
  -add <file1> [<file2> ...] [<.hqprj>] Add files to project, GUI-spec FILE blocks
                                        (.v/.vh->FILE_SRC .sdc->FILE_TC .upc->FILE_PC
                                         .f expanded; FILE_TIME/FILE_TIME_CST re-laid
                                         out and validated after every op)
  -remove <file...> [<.hqprj>]         Remove files from the project
  -disable <file...> [<.hqprj>]        Disable files (FILE_*_DISABLED, GUI parity)
  -enable <file...> [<.hqprj>]         Re-enable disabled files
  -refresh_time [<.hqprj>]             Rebuild FILE_TIME/FILE_TIME_CST entries
  -copy_prj <src.hqprj> <dst_dir>      Copy project+sources to dst, rewrite FILE paths to $WORK_DIR$
  -doctor [<.hqprj>] [--json]          Project health check: files/modules/timestamps/
                                        device+license/UPC-pin precheck/insight state
                                        (exit 1 on any FAIL)
  -synopt [<src.hqprj>] [-set k=<value> ... | -show | -clear]
                                       Per-project synthesis option overrides (injected
                                       into -flow/-build to match FILE_SRC/FILE_TC/FILE_PC);
                                       keys include rtl.set/lo.slo.set switches plus
                                       fsm_encoding (fsm.set -encoding) and
                                       postsyn_areaopt (postsyn.areaopt after synthesis)
  -pinmap [<.hqprj>|<.upc>] [-match <pattern>] [-bank <b[,b..]>]
     [-device <part>] [-o <out.html>] [-no_open]
                                      Pin location map (HTML): the UPC pins on the
                                        die IO rows (per-bank panels, hard tiles
                                        such as DDRCTRL in red) and in the package;
                                        differential N sides are drawn from the
                                        paired site. -match filters by signal
                                        prefix/glob, -bank keeps those banks
  -pinplan <src.hqprj> -board <board>  Pin plan skeleton: match ports to board nets (boards/*.md)
  -pin2csv [<.hqprj>] [-o <out.csv>]   UPC pin assignments + device package table ->
                                        fully joined CSV (Excel pin sheet: bank /
                                        pad/function/signal/IO attrs per pin)
  -csv2upc <in.csv> [-o <out.upc>]     CSV back to a phycst.pin.set UPC: consumes the
                                        [-device <part>]  -pin2csv format; balls validated against
                                        the device when resolvable (pair of -pin2csv)
  -ucf2upc <in.ucf> [-o <out.upc>]     Xilinx UCF pin constraints -> UPC (vendor ucf2upc;
                                        bus bits come out as name<bit>; no design needed)
  -autosdc <src.hqprj> [-period ns] [-o out.sdc]
                                        Auto-generate clock constraints SDC (tc.autogen).
                                        BROKEN on FT110126: tc.* is silently empty —
                                        use -analyze clocks.rpt and hand-write instead
  -analyze [<.hqprj>] [-n N] [-detail] Pre-implementation design analysis: synthesize once
                                        [-toggle_rate X] [-o <dir>]      (no P&R), write clock / fanout /
                                        clock-domain / hierarchy / power / loop reports
                                        to <prj_dir>/analysis/ + digest (clocks.rpt is the
                                        -autosdc alternative on FT110126)
  -ooc [-top <module>] [-device <part>] [-I <dir>] [-o <file.v|dir>] [<.hqprj> | <src.v>...]
                                        Out-of-context synthesis into ONE Verilog netlist with
                                        no IO buffer inserted: only the synthesis part of the
                                        flow runs (design.analyze -> rtlsyn -> tdomap
                                        -no_ioins -> nl.write). Input: one .hqprj (file list/
                                        device/options from the project, -top defaults to
                                        TOP_MODULE) or HDL files (-top required, -device or
                                        the .hqprj in cwd). Output defaults to
                                        <prj_dir|cwd>/ooc_synth/<top>_rtl.v; the IO-cell
                                        count is compared before/after mapping (exit 1 if
                                        any IO cell was inserted)
  -regression [--offline] [base_dir]   One-command regression suite (--offline skips
                                        board-dependent checks)
  -seed_sweep [-ins] [-no_dl] [<src.hqprj>] [-n N] [-j J]
                                       Multi-seed P&R sweep: synthesize once into a shared UDB,
                                       then N P&R runs (fixed effort, -seed varies) as up to J
                                       parallel hqfpga processes (default 4); per-seed reports,
                                       routed XPN and bin in seed_sweep/seed<N>/, summary in
                                       seed_sweep_summary.csv.
                                       -ins: sweep the HqInsight-instrumented design (VLA probes;
                                       refreshes hqins_impl via the official insight flow first),
                                       output in seed_sweep_ins/
                                       When done, the -dl downloader GUI opens in the sweep
                                       dir (previous notes cleared); -no_dl skips the GUI
                                       launch (agent/script mode; bins under seed_sweep/
                                       seed<K>/ for direct -cable download).
  -set_top <name> [<.hqprj>]           Set top module name (project: arg or cwd)
  -clean [-force|-f]                    Clean files/dirs listed in templates/clean_list.json

Tools:
  -ipgen [<.hqip>] [-lang <lang>]       Generate IP netlist via ipgen
  -gen_hqip [<meta.xml>] [-device <part>]  Generate default .hqip (interactive IP picker if omitted)
  -update_ip [<.hqprj>]                 Regenerate all IP netlists for project
  -encrypt [<files...>] [-d dir] [-m m] [-po]  Encrypt HDL sources (.v/.vh/.f, default: all .v in cwd)
  -simlib [<dir>]                       Compile XiST simulation library
  -bitinfo <file.bin> [...]             Parse XiST FPGA bitstream headers (design/device/date/size;
  -ipdoc <ip> [--list] [--no_open]      Locate & open an IP's UG user manual from the
  -eco <routed.xpn> --script <eco.tcl>  Batch ECO: xpn.read -> eco.init -> script ->
  -gatesim <routed.xpn> --tb <tb.v>     Gate-level timing sim
  -serv [REPL] | -serv -f <file.tcl>   Resident hqfpga session (eval server, one connection):
                                        state persists across commands; ASCII commands only
                                        (Chinese content: use -f with an ANSI/GBK file): export netlist+SDF,
                                        [--top n] [--sdf-instance p]     vlog+vsim SDF annotate (-sdfmax/min/typ),
                                        [--time dur] [--work dir]        run + SDF error report (needs XiST lib via -simlib)
                                        [-o <out.xpn>]            xpn.write -> eco.end (script = ECO
                                        modifications only; no eval server needed)
                                        ipdepot (fuzzy name match; full index in the skill)
                                        glob allowed; read-only, no hqfpga session)
  -cmd [<file>]                         Launch hqfpga CLI (with TCL script, or interactive if omitted)
  -cmd -e "<tcl>" [-q]                  Execute a single TCL command string
                                        (-q: hide banner and Info: lines)
  -dl                                   Open GUI downloader (recursive scan, FPGA bitstreams only, click to download; detached, non-blocking)
  -dl [-f <file>] [args...]             Launch hqdnload downloader (passthrough)
  -cable [args...]                      Launch cable.exe
  -wave [<file.vcd>]                    Open a captured waveform in GTKWave
                                        (auto-detects the latest insight VCD)

Debug:
  -insight [<.hqprj>]                   HqInsight online logic analyzer (status)
  -insight -trig [<expr>]               Set trigger condition (wizard if omitted)
                                        e.g. "sig EQ 5", "sig RANGE_C 1 10", "sig RISE",
                                        "state EQ 4 AND data_err RISE", NOT <cond>, --negate
                                        ops: EQ/GT/LT/NE/LE/GE, RANGE(_C/_LC/_RC) lo hi,
                                        RISE/FALL/BOTH/X; N-condition single-op chains OK
  -insight -capture [-force] [-timeout N] [-o prefix]
                                        Arm trigger and capture waveform to VCD
                                        (-force: capture immediately; default timeout 60s;
                                        -o: output prefix, default <top>_insight → <prefix>_0_ww.vcd)
  -insight -run [--reuse-only|--legacy] Instrument-if-stale + staged implementation:
                                        build-manifest freshness (sources/includes/IP/device/tool/
                                        probes/storage fingerprints), private build dir with per-stage
                                        acceptance (synth/pack/place/route/bitgen), publish-or-rollback;
                                        no downloader GUI. --reuse-only: strict reuse, nonzero on any
                                        input change; --legacy: official flow wrapper fallback
  -insight -program [--allow-violation] Download the accepted bin (hash-verified against the
                                        build manifest; refuses on timing violation unless
                                        --allow-violation) and record the programming stamp so
                                        -capture can verify the board runs this build
  -insight -sample-period <ns>          Explicitly set the sample-clock period (aligns ddf/hqins,
                                        fixes VCD time axis; auto-synced from SDC at -run)
  -insight -init                        Init HqInsight project (no GUI needed)
  -insight -refresh                     Rebuild insight_ip.v + hq_import_with_bscan.v
                                        in place, keeping probe selections and trigger
                                        conditions (GUI save equivalent). Always
                                        re-elaborates first, so RTL logic AND attribute
                                        changes are reliably picked up
  -insight -ls [keyword]                List design signals with hierarchy (* = selected)
  -insight -add <sig> [-clk c] [-type sample|trigger|both] [-module m]
                                        Add a signal to the HqInsight project
  -insight -del <sig>                   Remove a signal from the HqInsight project
  -vio [<.hqprj>]                       VIO runtime probes status (hqvla_vio/probes.json)
  -vio -gen [-module m] [-in w] [-out w]
                                        Generate VIO IP RTL module (probe_in/probe_out ports)
  -vio -reg -in name:w [-in ...] [-out name:w ...]
                                        Register named probes (bit order = registration order)
  -vio -read [-loop N] [-interval s]    Read input probes (hex/dec per probe)
  -vio -write <name>=<val>[,...]        Drive output probes (val: dec/0x/0b)
  -report [<dir>|<.hqprj>] [-paths N]   Digest main-flow reports: Fmax/WNS/utilization/bit files
                                        [--json] machine-readable; [--diff <dirB>] compare two
                                        (-paths N: extract N worst paths from slack report)
  -insight -selftest [-signal s] [-value N]
                                        Regression selftest: arm+capture, verify samples
                                        increment by 1 per cycle (deterministic counter design)
  -insight -depth N [-windows W] [-level L] [-position P]
                                        Sampling params (GUI 采样参数 dialog): write .hqins
                                        sections. N in 256..65536; depth/windows need -run
                                        +re-download to take effect (capture refuses on mismatch)
""")


def show_version():
    """Print version."""
    print(__version__)


def _find_hqprj() -> str | None:
    """Auto-detect the first .hqprj file in the current directory."""
    matches = sorted(glob.glob("*.hqprj"))
    return matches[0] if matches else None


def _resolve_hqprj(arg: str | None) -> str:
    """Resolve .hqprj path from argument or auto-detect."""
    if arg:
        return arg

    detected = _find_hqprj()
    if detected:
        return detected

    print("Error: no .hqprj file specified and none found in current directory.")
    sys.exit(1)


def _parse_args_with_output(args: list[str]) -> tuple[str | None, str | None]:
    """
    Parse args to extract hqprj path and -o output option.

    Flags and the project path may appear in any order (position-
    independent since 3.21.1); unknown flags and a valueless -o are
    rejected instead of being silently dropped.

    Returns:
        Tuple of (hqprj_path, output_name). Either may be None.
    """
    output_name = None
    hqprj_path = None
    i = 0
    while i < len(args):
        a = args[i]
        if a == '-o':
            if i + 1 >= len(args) or args[i + 1].startswith('-'):
                print("Error: -o requires an output name")
                sys.exit(1)
            output_name = args[i + 1]
            i += 2
        elif a.startswith('-'):
            print(f"Error: unknown option: {a}")
            sys.exit(1)
        elif hqprj_path is None:
            hqprj_path = a
            i += 1
        else:
            print(f"Error: unexpected argument: {a}")
            sys.exit(1)
    if hqprj_path is None:
        hqprj_path = _resolve_hqprj(None)
    return hqprj_path, output_name


def cmd_filelist(args):
    """Extract and save FILE_SRC filelist."""
    hqprj_path, output_file = _parse_args_with_output(args)

    if not os.path.isfile(hqprj_path):
        print(f"Error: file not found: {hqprj_path}")
        sys.exit(1)

    files = extract_filelist(hqprj_path)

    if not output_file:
        work_dir = os.path.dirname(os.path.abspath(hqprj_path))
        output_file = os.path.join(work_dir, "filelist.f")

    with open(output_file, "w", encoding="utf-8") as f:
        for path in files:
            f.write(path + "\n")
    print(f"Filelist saved to: {os.path.abspath(output_file)} ({len(files)} files)")


def _scan_flow_mode(args: list) -> tuple:
    """Shared -flow/-build mode scan: -looptdo / -bin_only [name].

    The optional bin name is consumed only when it cannot be confused with
    a flag or the project path (flags-first convention: the .hqprj may
    follow the flags, so a .hqprj after -bin_only is the project, not the
    bitstream name)."""
    looptdo = bin_only = False
    bin_name = None
    filtered = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == '-looptdo':
            looptdo = True
            i += 1
        elif a == '-bin_only':
            bin_only = True
            nxt = args[i + 1] if i + 1 < len(args) else None
            if nxt and not nxt.startswith('-') and not nxt.lower().endswith('.hqprj'):
                bin_name = nxt
                i += 2
            else:
                i += 1
        else:
            filtered.append(a)
            i += 1
    return looptdo, bin_only, bin_name, filtered


def cmd_flow(args):
    """Run hqprj2tcl flow via hqfpga."""
    looptdo, bin_only_mode, bin_only_name, filtered = _scan_flow_mode(args)
    filtered, hooks, hook_file = _scan_flow_hooks(filtered)

    if looptdo and bin_only_mode:
        print("Error: -looptdo and -bin_only cannot be used together")
        sys.exit(1)

    hqprj_path, output_tcl = _parse_args_with_output(filtered)

    if looptdo:
        run_flow_looptdo(hqprj_path, output_tcl, hooks, hook_file)
    elif bin_only_mode:
        run_flow_bin_only(hqprj_path, bin_only_name, output_tcl, hooks, hook_file)
    else:
        run_flow(hqprj_path, output_tcl, hooks, hook_file)


def cmd_sync_prj(args):
    """Reverse-update .hqprj from a hqprj2tcl-generated flow TCL."""
    tcl_arg = next((a for a in args if a.lower().endswith(".tcl")), None)
    prj_arg = next((a for a in args if a.lower().endswith(".hqprj")), None)
    unknown = [a for a in args if a not in (tcl_arg, prj_arg)]
    if unknown:
        print(f"Error: unexpected argument(s): {' '.join(unknown)}")
        print("Usage: hqbuddy -sync_prj [<tcl>] [<.hqprj>]")
        sys.exit(1)
    if prj_arg is None:
        prj_arg = _find_hqprj()
    if tcl_arg is None:
        base_dir = (os.path.dirname(os.path.abspath(prj_arg))
                    if prj_arg else os.getcwd())
        tcl_arg = os.path.join(base_dir, "run_hqprj.tcl")
    if not os.path.isfile(tcl_arg):
        print(f"Error: file not found: {tcl_arg}")
        print("Usage: hqbuddy -sync_prj [<tcl>] [<.hqprj>]")
        sys.exit(1)
    if prj_arg is None:
        prj_arg = prj_from_header(tcl_arg)
        if prj_arg:
            print(f"Project from TCL header: {prj_arg}")
    if prj_arg is None:
        print("Error: no .hqprj specified, none in cwd, and the TCL header "
              "carries no source path.")
        sys.exit(1)
    if not os.path.isfile(prj_arg):
        print(f"Error: file not found: {prj_arg}")
        sys.exit(1)
    run_sync_prj(tcl_arg, prj_arg)


def _get_resource_path(relative_path):
    """Locate a bundled resource file relative to the hqbuddy package root."""
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, relative_path)


def _remove_empty_dirs(root: str) -> int:
    """Recursively remove empty directories under root; return count deleted."""
    deleted = 0
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        # Do not remove the project root itself
        if os.path.samefile(dirpath, root):
            continue
        try:
            if not os.listdir(dirpath):
                os.rmdir(dirpath)
                print(f"  [EMPTY DIR] {os.path.relpath(dirpath, root)}")
                deleted += 1
        except Exception as e:
            print(f"  [FAIL] {os.path.relpath(dirpath, root)}: {e}")
    return deleted


def cmd_clean(force: bool = False):
    """Clean current directory using templates/clean_list.json."""
    cwd = os.getcwd()

    # Check if .hqprj exists
    hqprj_files = glob.glob(os.path.join(cwd, "*.hqprj"))
    if not hqprj_files:
        print(f"Error: no .hqprj file found in {cwd}")
        print("Tip: -clean only works in a project directory with .hqprj files.")
        sys.exit(1)

    # Load clean list
    clean_list_path = _get_resource_path(os.path.join("templates", "clean_list.json"))
    try:
        with open(clean_list_path, "r", encoding="utf-8") as f:
            clean_list = json.load(f)
    except Exception as e:
        print(f"Error: cannot load clean list from {clean_list_path}: {e}")
        sys.exit(1)

    dirs_to_clean = clean_list.get("dir", [])
    file_patterns = clean_list.get("file", [])

    to_delete = []

    # Match directories
    for entry in sorted(os.listdir(cwd)):
        full_path = os.path.join(cwd, entry)
        if os.path.isdir(full_path) and entry in dirs_to_clean:
            to_delete.append(entry)

    # Match files by pattern (fnmatch includes hidden dotfiles)
    for pattern in file_patterns:
        for entry in os.listdir(cwd):
            if fnmatch.fnmatch(entry, pattern):
                full_path = os.path.join(cwd, entry)
                if os.path.isfile(full_path) and entry not in to_delete:
                    to_delete.append(entry)

    if not to_delete:
        print("Nothing to clean — no matching files or directories found.")
        # Still remove empty directories even if no listed items match
        empty_deleted = _remove_empty_dirs(cwd)
        if empty_deleted:
            print(f"Deleted {empty_deleted} empty directory/directories.")
        return

    print(f"The following will be deleted from {cwd}:")
    for entry in to_delete:
        full_path = os.path.join(cwd, entry)
        if os.path.isdir(full_path):
            print(f"  [DIR]  {entry}")
        else:
            print(f"  [FILE] {entry}")

    if not force:
        try:
            confirm = input(f"\nDelete {len(to_delete)} item(s)? (y/N): ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("")
            print("Cancelled.")
            return

        if confirm != 'y':
            print("Cancelled.")
            return

    deleted = 0
    for entry in to_delete:
        full_path = os.path.join(cwd, entry)
        try:
            if os.path.isdir(full_path):
                shutil.rmtree(full_path)
            else:
                os.remove(full_path)
            deleted += 1
        except Exception as e:
            print(f"  [FAIL] {entry}: {e}")

    print(f"Deleted {deleted}/{len(to_delete)} item(s).")

    # Remove any empty directories left behind
    empty_deleted = _remove_empty_dirs(cwd)
    if empty_deleted:
        print(f"Deleted {empty_deleted} empty directory/directories.")


def cmd_update_ip(args):
    """Regenerate IP netlists for all .hqip files referenced by the project."""
    hqprj_path = _resolve_hqprj(args[0] if args else None)

    if not os.path.isfile(hqprj_path):
        print(f"Error: file not found: {hqprj_path}")
        sys.exit(1)

    ip_files = list_ip_files(hqprj_path)
    if not ip_files:
        print("No .hqip files referenced by this project.")
        return

    print(f"Updating {len(ip_files)} IP file(s) for: {os.path.abspath(hqprj_path)}")
    print("")
    sys.stdout.flush()

    failed = 0
    for i, hqip_path in enumerate(ip_files, 1):
        print(f"[{i}/{len(ip_files)}] {os.path.abspath(hqip_path)}")
        sys.stdout.flush()
        try:
            if run_ipgen(hqip_path) != 0:
                failed += 1
        except SystemExit as e:
            # run_ipgen exits on fatal errors; count it and continue
            if e.code != 0:
                failed += 1
        except Exception as e:
            print(f"  [FAIL] {e}")
            failed += 1
        print("")
        sys.stdout.flush()

    print(f"Done. {len(ip_files) - failed}/{len(ip_files)} IP file(s) updated successfully.")
    if failed:
        sys.exit(1)


def cmd_new_prj(args):
    """Create a new .hqprj project from template."""
    if not args:
        print("Error: -new_prj requires a project name")
        print("Usage: hqbuddy -new_prj <name> [-device <part>]")
        sys.exit(1)

    name = args[0]
    if name.startswith('-'):
        print("Error: project name cannot start with '-'")
        sys.exit(1)
    if name.lower().endswith('.hqprj'):
        name = name[:-6]

    # Check for -device option
    device = None
    i = 1
    while i < len(args):
        if args[i] == '-device' and i + 1 < len(args) and not args[i + 1].startswith('-'):
            device = args[i + 1]
            i += 2
        elif args[i] == '-device':
            print("Error: -device requires a part name")
            sys.exit(1)
        else:
            print(f"Error: unknown -new_prj argument: {args[i]}")
            sys.exit(1)

    # If no device specified, launch interactive picker
    if not device:
        from .device import pick_device_interactive
        device = pick_device_interactive()
        if not device:
            return

    # Validate and parse device part
    from .device import _DEVICE_PART_RE, get_family_for_device, normalize_part
    device = normalize_part(device)
    match = _DEVICE_PART_RE.match(device)
    if not match:
        print(f"Error: invalid device part: {device}")
        print("Format: DIE-SPEEDPACKAGE-CONDITION (e.g. SA5T-100-D0-7H676CI)")
        sys.exit(1)

    die = match.group("die")
    speed = match.group("speed")
    package = match.group("package")
    condition = match.group("condition")

    # Look up family from dv_list.xml
    family = get_family_for_device(device)
    if not family:
        print(f"Error: device not found: {device}")
        print("Please use a valid device from 'hqbuddy -set_device'")
        sys.exit(1)

    # Read template
    template_path = _get_resource_path(os.path.join("templates", "project.hqprj"))
    try:
        with open(template_path, "r", encoding="utf-8") as f:
            content = f.read()
    except FileNotFoundError:
        print(f"Error: template not found: {template_path}")
        sys.exit(1)

    # Replace fields
    content = content.replace("PROJ_NAME=hqfpga_project", f"PROJ_NAME={name}")
    content = content.replace("FAMILY=SEAL", f"FAMILY={family}")
    content = content.replace("DIE=SA5Z-30-D0", f"DIE={die}")
    content = content.replace("PACKAGES=U324", f"PACKAGES={package}")
    content = content.replace("SPEEDS=8", f"SPEEDS={speed}")
    content = content.replace("CONDITION=C", f"CONDITION={condition}")

    # Write file
    output = os.path.join(os.getcwd(), f"{name}.hqprj")
    if os.path.exists(output):
        try:
            confirm = input(f"Overwrite {output}? (y/N): ").strip().lower()
            if confirm != 'y':
                print("Cancelled.")
                return
        except (EOFError, KeyboardInterrupt):
            print("")
            print("Cancelled.")
            return

    with open(output, "w", encoding="utf-8") as f:
        f.write(content)
    print(f"Project created: {output} (device: {device})")


def _pf_ops(args, op):
    """Spec-compliant .hqprj FILE-block operations (GUI-serialization parity).

    op: add | remove | disable | enable.  Usage:
      -add <file...> [<.hqprj>]     (.v/.vh -> FILE_SRC, .sdc -> FILE_TC,
                                     .upc -> FILE_PC, .f expanded)
      -remove <file...> [<.hqprj>]
      -disable <file...> [<.hqprj>]
      -enable <file...> [<.hqprj>]
    After every operation the FILE blocks are re-laid out per the GUI
    serializer (block order / NONE placeholders / FILE_TIME & FILE_TIME_CST
    counts and mtimes) and validated."""
    from . import projectfile as pf
    from .hqprj_parser import parse_hqprj
    hqprj_arg = next((a for a in args if a.lower().endswith(".hqprj")), None)
    file_args = [a for a in args if a is not hqprj_arg]
    if hqprj_arg:
        hqprj = os.path.abspath(hqprj_arg)
    else:
        hqprj = _find_hqprj()
    if not hqprj or not os.path.isfile(hqprj):
        print("Error: no .hqprj found" + (": " + hqprj_arg if hqprj_arg else
                                          " in current directory"))
        sys.exit(1)
    hqprj = os.path.abspath(hqprj)
    work_dir = os.path.dirname(hqprj)
    lines = pf.read_lines(hqprj)

    adds = []
    for f in file_args:
        if op != "add":
            # match against any kind by lookup
            adds.append((os.path.abspath(f), None))
            continue
        ext = os.path.splitext(f)[1].lower()
        ap = os.path.abspath(f)
        if ext == ".f":
            fl = os.path.join(work_dir, f) if not os.path.isabs(f) else f
            if not os.path.isfile(fl):
                print(f"Error: filelist not found: {f}")
                sys.exit(1)
            for ln in open(fl, encoding="utf-8", errors="replace"):
                ln = ln.strip()
                if ln and not ln.startswith("#"):
                    ap2 = ln if os.path.isabs(ln) else os.path.abspath(
                        os.path.join(os.path.dirname(fl), ln))
                    adds.append((ap2, "src"))
        elif ext in (".v", ".vh", ".sdc", ".upc"):
            if not os.path.isfile(ap):
                print(f"Error: 文件不存在: {f}")
                sys.exit(1)
            adds.append((ap, {"v": "src", "vh": "src",
                              "sdc": "tc", "upc": "pc"}[ext.lstrip(".")]))
        else:
            print(f"Error: unsupported file type: {f} (.v/.vh/.f/.sdc/.upc)")
            sys.exit(1)

    add_pairs = [(p, k) for p, k in adds if k] if op == "add" else []
    match_pairs = []
    for p, _k in (adds if op != "add" else []):
        # a bare filename may have been given relative to the PROJECT dir
        if not os.path.isfile(p):
            cand = os.path.join(work_dir, os.path.basename(p))
            if os.path.isfile(cand):
                p = cand
        hit = None
        pf_parsed = pf.parse(lines, work_dir)
        for kind in ("src", "tc", "pc"):
            for e in pf_parsed[kind]:
                if e.path == pf._norm(p):
                    hit = kind
                    break
            if hit:
                break
        if not hit:
            print(f"Error: 文件不在工程中: {os.path.basename(p)}")
            sys.exit(1)
        match_pairs.append((p, hit))

    kw = {"add": dict(adds=add_pairs, removes=[], disable=[], enable=[]),
          "remove": dict(adds=[], removes=match_pairs, disable=[], enable=[]),
          "disable": dict(adds=[], removes=[], disable=match_pairs, enable=[]),
          "enable": dict(adds=[], removes=[], disable=[], enable=match_pairs)}[op]

    out, report = pf.add_remove_disable(lines, work_dir, **kw)
    ok, problems, out = pf.validate(out, work_dir, fix=True)
    pf.write_lines(hqprj, out)
    for ln in report:
        print("  " + ln)
    if ok:
        print(f"[OK] .hqprj FILE 区块符合 GUI 序列化规范: {hqprj}")
    else:
        print(f"[OK] .hqprj 已更新并按规范重排: {hqprj}")
        for pr in problems:
            print(f"  [FIX] {pr}")
    print(pf.summary(pf.read_lines(hqprj), work_dir))


def cmd_remove(args):
    """Remove source/constraint files from the .hqprj project."""
    if not args:
        print("Usage: hqbuddy -remove <file...> [<.hqprj>]")
        sys.exit(1)
    _pf_ops(args, "remove")


def cmd_disable(args):
    """Disable files (kept in the project but excluded from synthesis:
    FILE_SRC_DISABLED lines, GUI-serialization parity)."""
    if not args:
        print("Usage: hqbuddy -disable <file...> [<.hqprj>]")
        sys.exit(1)
    _pf_ops(args, "disable")


def cmd_enable(args):
    """Re-enable disabled files."""
    if not args:
        print("Usage: hqbuddy -enable <file...> [<.hqprj>]")
        sys.exit(1)
    _pf_ops(args, "enable")


def cmd_copy_prj(args):
    """Copy a project (sources + constraints + .hqprj) to a new directory and
    rewrite every FILE_SRC/FILE_TC/FILE_PC to $WORK_DIR$/... of the copy, so
    the copied project builds from its own files (R29: absolute-path carry-over)."""
    if not args or len(args) > 2 or args[0].startswith('-'):
        print("Usage: hqbuddy -copy_prj <src.hqprj> <dst_dir>")
        sys.exit(1)
    src_hqprj = os.path.abspath(args[0])
    dst_dir = os.path.abspath(args[1] if len(args) == 2
                              else os.path.splitext(os.path.basename(src_hqprj))[0] + "_copy")
    if not os.path.isfile(src_hqprj):
        print(f"Error: file not found: {src_hqprj}")
        sys.exit(1)
    if os.path.abspath(os.path.dirname(src_hqprj)) == dst_dir:
        print("Error: destination directory equals source directory")
        sys.exit(1)

    src_lines = open(src_hqprj, encoding="utf-8", errors="replace").read().splitlines()
    src_work = os.path.dirname(src_hqprj)
    new_name = os.path.basename(dst_dir)

    copies = []   # (src_abs, new_rel)
    out_lines = []
    time_src, time_cst = [], []

    def rewrite(rel_line_kind, raw):
        """Copy one referenced file under dst_dir; return new $WORK_DIR$ entry."""
        path = raw.replace("$WORK_DIR$", src_work + os.sep)
        path = os.path.normpath(path)
        if not os.path.isfile(path):
            print(f"Warning: referenced file missing, skipped: {raw}")
            return raw
        try:
            inside = os.path.commonpath(
                [os.path.normcase(path), os.path.normcase(src_work)]) == \
                os.path.normcase(src_work)
        except ValueError:
            inside = False  # different drives: can never be inside src_work
        rel = (os.path.relpath(path, src_work) if inside
               else os.path.join("_external", os.path.basename(path)))
        dst_file = os.path.join(dst_dir, rel)
        os.makedirs(os.path.dirname(dst_file), exist_ok=True)
        shutil.copyfile(path, dst_file)
        copies.append((path, dst_file))
        new_rel = rel.replace(os.sep, "/")
        stamp = str(int(os.path.getmtime(path)))
        (time_src if rel_line_kind == "FILE_SRC" else time_cst).append(stamp)
        return f"{rel_line_kind}=$WORK_DIR${new_rel}"

    for ln in src_lines:
        st = ln.strip()
        if st.startswith("FILE_SRC=") and st != "FILE_SRC=NONE":
            out_lines.append(rewrite("FILE_SRC", st.split("=", 1)[1]))
        elif st.startswith("FILE_TC=") and st != "FILE_TC=NONE":
            out_lines.append(rewrite("FILE_TC", st.split("=", 1)[1]))
        elif st.startswith("FILE_PC=") and st != "FILE_PC=NONE":
            out_lines.append(rewrite("FILE_PC", st.split("=", 1)[1]))
        elif st.startswith("FILE_TIME"):
            continue  # re-emitted below with fresh counts
        elif st.startswith("PROJ_NAME="):
            out_lines.append(f"PROJ_NAME={new_name}")
        else:
            out_lines.append(ln)

    # re-insert time entries after the last FILE_SRC/TC/PC line
    final = []
    for ln in out_lines:
        final.append(ln)
        if ln.startswith("FILE_SRC=") or ln.startswith("FILE_TC=") or ln.startswith("FILE_PC="):
            last = ln
    if time_src:
        for t in time_src:
            final.insert(final.index(last) + 1, f"FILE_TIME={t}")
    # find position after constraint entries (FILE_TC/PC block end) for FILE_TIME_CST
    if time_cst:
        idx = max((i for i, l in enumerate(final)
                   if l.startswith(("FILE_TC=", "FILE_PC="))), default=None)
        if idx is not None:
            for j, t in enumerate(time_cst):
                final.insert(idx + 1 + j, f"FILE_TIME_CST={t}")

    os.makedirs(dst_dir, exist_ok=True)
    dst_hqprj = os.path.join(dst_dir, new_name + ".hqprj")
    with open(dst_hqprj, "w", encoding="utf-8") as f:
        f.write(chr(10).join(final) + chr(10))
    soc.refresh_hqprj_times(dst_hqprj)
    print(f"[OK] Project copied: {src_hqprj}")
    print(f"     -> {dst_hqprj}  ({len(copies)} files)")
    for s_abs, d_abs in copies:
        print(f"     {s_abs}  ->  {d_abs}")
    print("Tip: 运行 hqbuddy -filelist <dst.hqprj> 验证路径解析。")


def cmd_refresh_time(args):
    """Refresh FILE_TIME/FILE_TIME_CST entries to match FILE_SRC/FILE_TC/FILE_PC.

    The hqfpga GUI requires one FILE_TIME per FILE_SRC and one FILE_TIME_CST
    per constraint file (FILE_TC + FILE_PC); fix any mismatch so the project
    opens again.
    """
    hqprj_path = _resolve_hqprj(args[0] if args else None)

    if not os.path.isfile(hqprj_path):
        print(f"Error: file not found: {hqprj_path}")
        sys.exit(1)
    hqprj_abs = os.path.abspath(hqprj_path)
    work_dir = os.path.dirname(hqprj_abs)
    from . import projectfile as pf
    lines = pf.read_lines(hqprj_abs)
    parsed = pf.parse(lines, work_dir)
    # spec writer: re-lays the FILE_* blocks and re-stats every mtime while
    # keeping disabled entries (and their FILE_TIME) intact (R11-D2)
    out = pf.relayout(lines, work_dir, parsed=parsed)
    _ok, problems, out = pf.validate(out, work_dir, fix=True)
    pf.write_lines(hqprj_abs, out)
    n_src = len(parsed["src"])
    n_cst = len(parsed["tc"]) + len(parsed["pc"])
    dis_src = sum(1 for e in parsed["src"] if e.disabled)
    dis_cst = sum(1 for e in parsed["tc"] + parsed["pc"] if e.disabled)
    print(f"  [SET] FILE_TIME x{n_src}（含禁用 {dis_src}）")
    print(f"  [SET] FILE_TIME_CST x{n_cst}（含禁用 {dis_cst}）")
    for pr in problems:
        print(f"  [FIX] {pr}")
    print(f"Updated: {hqprj_abs}")


def cmd_build_fpga(args):
    """Run the full FPGA implementation flow (generate run_hqprj.tcl, execute)."""
    looptdo, bin_only, bin_name, filtered = _scan_flow_mode(args)
    filtered, hooks, hook_file = _scan_flow_hooks(filtered)
    if looptdo and bin_only:
        print("Error: -looptdo and -bin_only cannot be used together")
        sys.exit(1)

    hqprj_path, output_tcl = _parse_args_with_output(filtered)
    work_dir = os.path.dirname(os.path.abspath(hqprj_path))
    flow_tcl = os.path.join(work_dir, output_tcl or "run_hqprj.tcl")

    if looptdo:
        run_flow_looptdo(hqprj_path, output_tcl, hooks, hook_file)
    elif bin_only:
        run_flow_bin_only(hqprj_path, bin_name, output_tcl, hooks, hook_file)
    else:
        run_flow(hqprj_path, output_tcl, hooks, hook_file)

    if not os.path.isfile(flow_tcl):
        print(f"Error: flow TCL not generated: {flow_tcl}")
        sys.exit(1)

    version = launcher.require_hqfpga_version()
    print("")
    print(f"Running implementation flow: {os.path.basename(flow_tcl)}")
    print("")
    started = time.time()
    proc = subprocess.Popen([version['hqfpga_path'], '-cmd', flow_tcl], cwd=work_dir)
    wait_process(proc)
    if proc.returncode != 0:
        print("")
        print(f"Error: hqfpga exited with code {proc.returncode}")
        # normalize: crash codes like 0xFFFFFFFF are meaningless to shells
        sys.exit(proc.returncode if 0 < proc.returncode < 256 else 1)
    _check_bitstream(work_dir, started, hqprj_path)


def cmd_set_top(args):
    """Set TOP_MODULE in the .hqprj project."""
    if not args:
        print("Error: -set_top requires a module name")
        sys.exit(1)
    top = args[0]
    if top.startswith('-'):
        print("Error: module name cannot start with '-'")
        sys.exit(1)

    if len(args) > 1:
        if args[1].lower().endswith(".hqprj"):
            hqprj_path = args[1]
        else:
            print(f"Error: unexpected extra argument: {args[1]} (usage: -set_top <name> [<.hqprj>])")
            sys.exit(1)
    else:
        hqprj_path = _find_hqprj()
    if not hqprj_path:
        print("Error: no .hqprj file found in current directory.")
        sys.exit(1)
    hqprj_abs = os.path.abspath(hqprj_path)

    with open(hqprj_abs, "r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()

    found = False
    for i, line in enumerate(lines):
        if line.strip().startswith("TOP_MODULE="):
            lines[i] = f"TOP_MODULE={top}\n"
            found = True
            break
    if not found:
        lines.append(f"TOP_MODULE={top}\n")

    with open(hqprj_abs, "w", encoding="utf-8") as f:
        f.writelines(lines)
    print(f"  [SET] TOP_MODULE={top}")
    print(f"Updated: {hqprj_abs}")


def cmd_xpn(args):
    """Generate XPN file from routed design.

    All flags (-ins/-no_open/-from_src) are position-independent; a project
    path may appear anywhere.  Unknown flags are rejected instead of silently
    dropped (a silently-ignored -ins used to fall back to product-flow mode
    and mislead the user into debugging the wrong database)."""
    hqinsight = False
    open_file = '-no_open' not in args
    from_src = '-from_src' in args
    rest = []
    for a in args:
        if a == '-ins':
            hqinsight = True
        elif a in ('-no_open', '-from_src'):
            pass
        else:
            rest.append(a)

    unknown = [a for a in rest if a.startswith('-') and a != '-o'
               and not a.startswith('-o')]
    if unknown:
        print(f"Error: unknown -xpn option(s): {' '.join(unknown)}")
        print("  (flags are position-independent; supported: -ins -no_open -from_src -o <file> [<.hqprj>])")
        sys.exit(1)

    hqprj_path, output_name = _parse_args_with_output(rest)
    run_xpn(hqprj_path, output_name, hqinsight, open_file=open_file, from_src=from_src)


def cmd_xpn2bin(args):
    """Convert XPN file(s) to BIN file(s)."""
    xpn_path = None
    bin_path = None
    download = True

    i = 0
    while i < len(args):
        a = args[i]
        if a == '-no_dl':
            download = False
            i += 1
        elif a == '-o':
            if i + 1 >= len(args):
                print("Error: -o requires an output name")
                sys.exit(1)
            bin_path = args[i + 1]
            i += 2
        elif a.startswith('-o'):
            bin_path = a[2:]
            i += 1
        elif a.startswith('-'):
            print(f"Error: unknown option: {a}")
            sys.exit(1)
        elif xpn_path is None:
            xpn_path = a
            i += 1
        else:
            print(f"Error: unexpected argument: {a}")
            sys.exit(1)

    if bin_path and not xpn_path:
        print("Error: -o requires an explicit .xpn file "
              "(batch mode converts all .xpn with default names)")
        sys.exit(1)

    run_xpn2bin(xpn_path, bin_path, download)


def cmd_heatmap(args):
    """Generate the routing-heatmap viewer JSON from a routed XPN.

    Position-independent flags like -xpn: -no_open, -lang <chs|eng>;
    one positional .xpn (single .xpn in cwd auto-detected); -o <file>."""
    open_viewer = '-no_open' not in args
    lang = "chs"
    xpn_path = None
    output_name = None

    i = 0
    while i < len(args):
        a = args[i]
        if a == '-no_open':
            i += 1
        elif a == '-lang':
            if i + 1 >= len(args):
                print("Error: -lang requires a value (chs|eng)")
                sys.exit(1)
            lang = args[i + 1].lower()
            i += 2
        elif a == '-o':
            if i + 1 >= len(args):
                print("Error: -o requires an output name")
                sys.exit(1)
            output_name = args[i + 1]
            i += 2
        elif a.startswith('-o'):
            output_name = a[2:]
            i += 1
        elif a.startswith('-'):
            print(f"Error: unknown -heatmap option(s): {a}")
            print("  (supported: -no_open -lang <chs|eng> -o <file> [<.xpn>])")
            sys.exit(1)
        elif xpn_path is None:
            xpn_path = a
            i += 1
        else:
            print(f"Error: unexpected argument: {a}")
            sys.exit(1)

    if lang not in ('chs', 'eng'):
        print(f"Error: unsupported -lang value '{lang}' (chs|eng)")
        sys.exit(1)

    run_heatmap(xpn_path, output_name, open_viewer=open_viewer, lang=lang)


def _parse_viewer_args(args, cmd):
    """Shared flag parsing for -floorplan/-routing (same surface as -heatmap).

    Position-independent flags: -no_open, -lang <chs|eng>, -o <out>;
    one positional .xpn (single .xpn in cwd auto-detected).
    Returns (xpn_path, output, open_viewer, lang)."""
    open_viewer = '-no_open' not in args
    lang = "chs"
    xpn_path = None
    output = None

    i = 0
    while i < len(args):
        a = args[i]
        if a == '-no_open':
            i += 1
        elif a == '-lang':
            if i + 1 >= len(args):
                print(f"Error: -lang requires a value (chs|eng)")
                sys.exit(1)
            lang = args[i + 1].lower()
            i += 2
        elif a == '-o':
            if i + 1 >= len(args):
                print(f"Error: -o requires an output name")
                sys.exit(1)
            output = args[i + 1]
            i += 2
        elif a.startswith('-o'):
            output = a[2:]
            i += 1
        elif a.startswith('-'):
            print(f"Error: unknown {cmd} option(s): {a}")
            print(f"  (supported: -no_open -lang <chs|eng> -o <out> [<.xpn>])")
            sys.exit(1)
        elif xpn_path is None:
            xpn_path = a
            i += 1
        else:
            print(f"Error: unexpected argument: {a}")
            sys.exit(1)

    if lang not in ('chs', 'eng'):
        print(f"Error: unsupported -lang value '{lang}' (chs|eng)")
        sys.exit(1)

    return xpn_path, output, open_viewer, lang


def cmd_floorplan(args):
    """Generate ChipEditor inputs from an XPN and open the floorplan viewer.

    Position-independent flags like -heatmap: -no_open, -lang <chs|eng>;
    one positional .xpn; -o <prefix> for the cdev/cexpn output prefix."""
    xpn_path, output, open_viewer, lang = _parse_viewer_args(args, '-floorplan')
    run_floorplan(xpn_path, output, open_viewer=open_viewer, lang=lang)


def cmd_routing(args):
    """Generate the rtviewer routing JSON from a routed XPN and open it.

    Position-independent flags like -heatmap: -no_open, -lang <chs|eng>;
    one positional .xpn; -o <file>."""
    xpn_path, output, open_viewer, lang = _parse_viewer_args(args, '-routing')
    run_routing(xpn_path, output, open_viewer=open_viewer, lang=lang)


def cmd_ffloc(args):
    """Extract SLICE FF locations of a clock domain from an XPN.

    Positional: <clk_net> then optional .xpn (single .xpn in cwd
    auto-detected); -o <file>."""
    clk = None
    xpn_path = None
    output_name = None

    i = 0
    while i < len(args):
        a = args[i]
        if a == '-o':
            if i + 1 >= len(args):
                print(f"Error: -o requires an output name")
                sys.exit(1)
            output_name = args[i + 1]
            i += 2
        elif a.startswith('-o'):
            output_name = a[2:]
            i += 1
        elif a.startswith('-'):
            print(f"Error: unknown -ffloc option(s): {a}")
            print(f"  (supported: -o <file> <clk_net> [<.xpn>])")
            sys.exit(1)
        elif clk is None:
            clk = a
            i += 1
        elif xpn_path is None:
            xpn_path = a
            i += 1
        else:
            print(f"Error: unexpected argument: {a}")
            sys.exit(1)

    if clk is None:
        print("Error: -ffloc requires a clock net name")
        print("  usage: hqbuddy -ffloc <clk_net> [<.xpn>] [-o <file>]")
        sys.exit(1)

    run_ffloc(clk, xpn_path, output_name)


def cmd_udev(args):
    """Native device reports ('udev.*), no design netlist needed.

    Positional: part or .hqprj (omitted: single .hqprj in cwd, else
    interactive part picker).  Flags: --arch/--iotype/--pkg (default all),
    -o <dir>, --fmt text|csv|html (arch rendering, html default)."""
    sections = []
    out_dir = None
    fmt = "html"
    target = None

    i = 0
    while i < len(args):
        a = args[i]
        if a in ('--arch', '--iotype', '--pkg'):
            name = a[2:]
            if name not in sections:
                sections.append(name)
            i += 1
        elif a == '-o':
            if i + 1 >= len(args):
                print("Error: -o requires an output directory")
                sys.exit(1)
            out_dir = args[i + 1]
            i += 2
        elif a.startswith('-o') and len(a) > 2:
            out_dir = a[2:]
            i += 1
        elif a == '--fmt':
            if i + 1 >= len(args):
                print("Error: --fmt requires a value (text|csv|html)")
                sys.exit(1)
            fmt = args[i + 1].lower()
            i += 2
        elif a.startswith('--fmt'):
            fmt = a[5:].lower()
            i += 1
        elif a.startswith('-'):
            print(f"Error: unknown -udev option(s): {a}")
            print("  (supported: --arch --iotype --pkg -o <dir> "
                  "--fmt <text|csv|html> [<part>|<.hqprj>])")
            sys.exit(1)
        elif target is None:
            target = a
            i += 1
        else:
            print(f"Error: unexpected argument: {a}")
            sys.exit(1)

    if fmt not in ('text', 'csv', 'html'):
        print(f"Error: unsupported --fmt value '{fmt}' (text|csv|html)")
        sys.exit(1)
    if not sections:
        sections = ['arch', 'iotype', 'pkg']

    run_udev(target, sections, out_dir=out_dir, arch_fmt=fmt)


def cmd_edf2v(args):
    """Convert a third-party EDIF netlist to a Verilog netlist."""
    edif_path = None
    output_v = None
    device = None
    i = 0
    while i < len(args):
        if args[i] == '-o' and i + 1 < len(args) and not args[i + 1].startswith('-'):
            output_v = args[i + 1]
            i += 2
        elif args[i] == '-device' and i + 1 < len(args) and not args[i + 1].startswith('-'):
            device = args[i + 1]
            i += 2
        elif args[i] in ('-o', '-device'):
            print(f"Error: {args[i]} requires a value")
            sys.exit(1)
        elif not args[i].startswith('-') and edif_path is None:
            edif_path = args[i]
            i += 1
        else:
            print(f"Error: unknown -edf2v argument: {args[i]}")
            sys.exit(1)
    run_edf2v(edif_path, output_v, device)


def cmd_netlist_build(args):
    """Run netlist P&R + bitgen for a third-party EDIF netlist."""
    edif_path = None
    upc_path = None
    sdc_path = None
    output_bin = None
    device = None
    i = 0
    while i < len(args):
        if args[i] in ('--upc', '-upc') and i + 1 < len(args) and not args[i + 1].startswith('-'):
            upc_path = args[i + 1]
            i += 2
        elif args[i] in ('--sdc', '-sdc') and i + 1 < len(args) and not args[i + 1].startswith('-'):
            sdc_path = args[i + 1]
            i += 2
        elif args[i] == '-o' and i + 1 < len(args) and not args[i + 1].startswith('-'):
            output_bin = args[i + 1]
            i += 2
        elif args[i] == '-device' and i + 1 < len(args) and not args[i + 1].startswith('-'):
            device = args[i + 1]
            i += 2
        elif args[i] in ('--upc', '-upc', '--sdc', '-sdc', '-o', '-device'):
            print(f"Error: {args[i]} requires a value")
            sys.exit(1)
        elif not args[i].startswith('-') and edif_path is None:
            edif_path = args[i]
            i += 1
        else:
            print(f"Error: unknown -netlist_build argument: {args[i]}")
            sys.exit(1)
    run_netlist_build(edif_path, upc_path, sdc_path, output_bin, device)


def cmd_get_device(args):
    """Show device part of an .hqprj."""
    hqprj_path = _resolve_hqprj(args[0] if args else None)
    run_device(hqprj_path, None)


def cmd_set_device(args):
    """Set device part of an .hqprj (interactive picker if no part given)."""
    from .device import pick_device_interactive, get_device
    if not args:
        # No part/hqprj given: launch interactive device picker
        # Detect current device from auto-detected .hqprj
        current = None
        try:
            hqprj = _find_hqprj()
            if hqprj:
                current = get_device(hqprj)
        except SystemExit:
            pass
        part = pick_device_interactive(current)
        if part is None:
            return
        hqprj_path = _resolve_hqprj(None)
        run_device(hqprj_path, part)
        return
    first = args[0]
    rest = args[1:]
    # If the first argument is an existing .hqprj file, treat it as the
    # project path and launch the interactive picker (no part provided).
    if os.path.isfile(first) and first.lower().endswith('.hqprj'):
        current = None
        try:
            current = get_device(first)
        except SystemExit:
            pass
        part = pick_device_interactive(current)
        if part is None:
            return
        hqprj_path = _resolve_hqprj(first)
        run_device(hqprj_path, part)
    else:
        # first is a part name
        part = first
        hqprj_path = _resolve_hqprj(rest[0] if rest else None)
        run_device(hqprj_path, part)


def cmd_get_pin_bank(args):
    """Show which IO bank a pin belongs to."""
    from .device import get_pin_bank, get_device, _DEVICE_PART_RE

    if not args:
        print("Usage: hqbuddy -get_pin_bank <pin> [-device <part>]")
        sys.exit(1)
    pin = args[0]
    if pin.startswith('-'):
        print("Error: pin name cannot start with '-'")
        sys.exit(1)
    device_part = None
    i = 1
    while i < len(args):
        if args[i] == '-device' and i + 1 < len(args):
            device_part = args[i + 1]
            i += 2
        else:
            print(f"Error: unknown -get_pin_bank argument: {args[i]}")
            sys.exit(1)
    if not device_part:
        if not _find_hqprj():
            print("Error: no .hqprj file found in current directory.")
            print("Tip: pass -device <part> to query without a project "
                  "(e.g. hqbuddy -get_pin_bank A4 -device SA5Z-30-D0-8U324C).")
            sys.exit(1)
        hqprj_path = _resolve_hqprj(None)
        device_part = get_device(hqprj_path)
    if device_part:
        from .device import normalize_part
        device_part = normalize_part(device_part)
    get_pin_bank(device_part, pin)


def cmd_simlib(args):
    """Compile XiST simulation library."""
    hqfpga_root = None
    if args:
        hqfpga_root = args[0]
    run_simlib(hqfpga_root)


def cmd_build():
    """Interactive build selection."""
    build_selector.run_build_selector()


def cmd_gui(args):
    """Launch hqfpga GUI (hqui)."""
    version = launcher.require_hqfpga_version()
    launcher.launch_tool(version, 'hqui', args)


def _quiet_filter_output(text: str) -> list:
    """Quiet-mode filter for hqfpga output: strip the startup banner
    (everything before the first 'Info:' line) and all 'Info:' lines,
    keeping only command results and warnings/errors."""
    lines = []
    seen_first_info = False
    for line in text.splitlines():
        if not seen_first_info:
            if line.startswith('Info:'):
                seen_first_info = True
            else:
                continue
        if line.startswith('Info:'):
            continue
        if line.strip():
            lines.append(line)
    return lines


def _run_hqfpga_cmd(version: dict, tool_args: list, quiet: bool) -> None:
    """Run 'hqfpga -cmd ...' for inline (-e) commands. Without -q, stream
    output as-is; with -q, capture output and print only the filtered result."""
    if not quiet:
        launcher.launch_tool(version, 'hqfpga', tool_args)
        return
    exe_path = version['hqfpga_path']
    proc = subprocess.run(
        [exe_path] + tool_args,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, errors='replace',
    )
    for line in _quiet_filter_output(proc.stdout):
        print(line)
    if proc.returncode != 0:
        sys.exit(proc.returncode)


def _warn_stale_flow_tcl(tcl_path: str) -> None:
    """Warn when a flow TCL (hqprj2tcl marker line) is older than its source
    .hqprj: files/constraints added after generation are not in the script."""
    try:
        with open(tcl_path, encoding="gbk", errors="replace") as f:
            first = f.readline().strip()
    except OSError:
        return
    marker = "#[hqprj2tcl] Converted from "
    if not first.startswith(marker):
        return
    src = first[len(marker):].strip()
    if not src or not os.path.isfile(src):
        return
    try:
        if os.path.getmtime(src) > os.path.getmtime(tcl_path):
            print(f"Warning: {os.path.basename(tcl_path)} is older than its source project "
                  f"{os.path.basename(src)} — regenerate with hqbuddy -flow so project "
                  f"changes (added files/constraints) take effect.", flush=True)
    except OSError:
        pass


def cmd_launch_cmd(args):
    """Launch hqfpga CLI: interactively (no args), with a TCL script,
    or with an inline command string via '-e'.

    '-q' (quiet) is only supported with '-e': it filters the banner and
    all 'Info:' lines from the output."""
    version = launcher.require_hqfpga_version()

    if args and args[0] == '-e':
        # Inline command: write to a temp TCL file and run it.
        # '-q' may appear anywhere after -e.
        quiet = '-q' in args[1:]
        command = ' '.join(a for a in args[1:] if a != '-q').strip()
        if not command:
            print("Error: -cmd -e requires a TCL command string")
            sys.exit(1)
        fd, tmp = tempfile.mkstemp(suffix='.tcl', prefix='hqbuddy_cmd_')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                f.write(command + '\n')
            _run_hqfpga_cmd(version, ['-cmd', tmp], quiet)
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        return

    if args and args[0].lower().endswith('.tcl') and os.path.isfile(args[0]):
        _warn_stale_flow_tcl(args[0])

    tool_args = ['-cmd'] + args if args else []
    launcher.launch_tool(version, 'hqfpga', tool_args)


def cmd_dl(args):
    """Download .bin files: GUI picker (no args) or hqdnload passthrough."""
    version = launcher.require_hqfpga_version()

    if args:
        # Passthrough to hqdnload (e.g. -dl -f <file>), auto-deriving
        # -family from the bitstream header when the user did not give one.
        if '-family' not in args:
            from .downloader import derive_family_for_bit
            for a in args:
                if a.lower().endswith('.bin') and os.path.isfile(a):
                    fam = derive_family_for_bit(a)
                    if fam:
                        print(f"[i] bitstream device -> -family {fam}")
                        args = ['-family', fam] + list(args)
                    break
        launcher.launch_tool(version, 'hqdnload', list(args))
        return

    # No args: spawn the GUI downloader detached so the terminal is not blocked
    cable = version.get('cable_path')
    if not version.get('has_cable') or not os.path.isfile(cable):
        print("Error: cable.exe not found in this HqFpga installation.")
        sys.exit(1)
    from . import downloader
    downloader.spawn_gui_detached()
    print("Downloader GUI launched (detached).")


def cmd_dl_gui():
    """Internal entry: run the downloader GUI in-process (spawned by -dl)."""
    version = launcher.require_hqfpga_version()
    cable = version.get('cable_path')
    if not version.get('has_cable') or not os.path.isfile(cable):
        print("Error: cable.exe not found in this HqFpga installation.")
        sys.exit(1)
    from . import downloader
    downloader.run_gui(cable)


def cmd_cable(args):
    """Launch cable.exe with passthrough arguments.

    Safety net for -insight workflows: when downloading a bit with
    --sealion/--model, verify --model matches the detected board first —
    a model/board mismatch silently programs the wrong design and every
    subsequent trigger/capture reads garbage."""
    version = launcher.require_hqfpga_version()
    if '--sealion' in args:
        model = None
        for i, a in enumerate(args):
            if a == '--model' and i + 1 < len(args):
                model = args[i + 1]
                break
        if model:
            import re
            cable = version.get('cable_path')
            if not cable or not os.path.isfile(cable):
                print("Error: cable.exe not found in this HqFpga installation.")
                sys.exit(1)
            try:
                r = subprocess.run([cable, '--detect_model'],
                                   capture_output=True, text=True, errors='replace',
                                   timeout=60)
            except subprocess.TimeoutExpired:
                print("Error: cable.exe --detect_model timed out (60s) - "
                      "is the board/JTAG connected?")
                sys.exit(1)
            m = re.search(r'Device Model\s*:\s*(\S+)', r.stdout or '')
            detected = m.group(1) if m else None
            if detected and detected != model:
                print(f"Error: --model {model} 与板上实际型号 {detected} 不符！")
                print(f"       用错误型号下载会把别的 bit 编进这块板（cable 不校验型号），")
                print(f"       之后 LA 触发/抓波形会全部异常。请改用 --model {detected}。")
                sys.exit(1)
            if detected:
                print(f"[OK] 板上型号校验通过: {detected}")
    from . import jtag
    with jtag.jtag_lock(version):
        if any(a.split('=', 1)[0] in ('--sealion', '--svf', '--initFPGA', '--tcl', '--cmd')
               for a in args):
            jtag.combined_program_record(clear=True)
        launcher.launch_tool(version, 'cable', args)


def cmd_wave(args):
    """Open a captured VCD waveform in the bundled GTKWave."""
    version = launcher.require_hqfpga_version()
    gtkwave = version.get('gtkwave_path')
    if not gtkwave or not os.path.isfile(gtkwave):
        print("Error: GTKWave not found in this HqFpga installation "
              "(build/HqInsight/tools/gtkwave).")
        sys.exit(1)

    vcd = None
    if args:
        vcd = args[0]
        if not os.path.isfile(vcd):
            print(f"Error: file not found: {vcd}")
            sys.exit(1)
    else:
        # Auto-detect: newest *insight* VCD under hqins_run, else any *.vcd
        # (skip our own *_flat.vcd copies)
        def _is_flat(f: str) -> bool:
            return f.lower().endswith("_flat.vcd")
        cands = []
        for base, _dirs, files in os.walk('.'):
            # exact path segments: 'hqins_run' in base would also match
            # look-alike directories (hqins_run_backup etc.)
            segs = os.path.normpath(base).split(os.sep)
            if 'hqins_run' in segs and 'hq_import' in segs:
                for f in files:
                    if f.endswith('.vcd') and not _is_flat(f):
                        cands.append(os.path.join(base, f))
        if not cands:
            cands = [f for f in os.listdir('.')
                     if f.lower().endswith('.vcd') and not _is_flat(f)]
        if not cands:
            print("Error: no .vcd file found. Pass one explicitly: hqbuddy -wave <file.vcd>")
            sys.exit(1)
        cands.sort(key=lambda f: os.path.getmtime(f), reverse=True)
        vcd = cands[0]
        print(f"Auto-selected waveform: {vcd}")

    print(f"Opening {vcd} with GTKWave ...")
    # Already-flattened copies are opened as-is; anything else is copied and
    # its signal names shortened to the last hierarchy segment.
    if os.path.basename(vcd).lower().endswith("_flat.vcd"):
        flat = vcd
    else:
        flat = _flatten_vcd(vcd)
    # Auto-add every signal to the trace via a GTKWave startup script.
    tcl = _auto_add_tcl(flat)
    subprocess.Popen([gtkwave, "-S", tcl, flat],
                     creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def _auto_add_tcl(flat: str) -> str:
    """Write a GTKWave startup script that appends all VCD signals to the
    trace, clock_cycle first, trigger_event second, then the rest in their
    VCD declaration order. Returns the script path."""
    names = []
    with open(flat, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            if line.startswith("$var"):
                parts = line.split()
                if len(parts) >= 6:  # $var type size id name $end
                    names.append(parts[4])
    tcl = f"{os.path.splitext(flat)[0]}.tcl"
    def _key(n: str) -> tuple:
        return (0, 0) if n == "clock_cycle" else (1, 0) if n == "trigger_event" else (2, 0)
    ordered = sorted(names, key=_key)
    sigs = " ".join("{%s}" % n.replace("{", "").replace("}", "") for n in ordered)
    lines = [f"gtkwave::addSignalsFromList {{{sigs}}}"]
    if "trigger_event" in names:
        # Select trigger_event and jump to its first real rising edge: the
        # initial $dumpvars sample at t=0 counts as an edge, so two skips.
        lines += ["gtkwave::highlightSignalsFromList {{trigger_event}}",
                  "gtkwave::findNextEdge",
                  "gtkwave::findNextEdge"]
    lines.append("gtkwave::/Time/Zoom/Zoom_Full")
    with open(tcl, "w", encoding="gbk") as f:
        f.write("\n".join(lines) + "\n")
    return tcl


def _flatten_vcd(vcd: str) -> str:
    """Copy the VCD next to the original with signal names shortened to
    their last hierarchy segment (e.g. 'top/u_inst/foo[3:0]' -> 'foo[3:0]'),
    so the GTKWave signal list stays readable. Returns the copy path."""
    stem, ext = os.path.splitext(vcd)
    flat = f"{stem}_flat{ext}"
    out = []
    with open(vcd, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            if line.startswith("$var"):
                parts = line.split()
                if len(parts) >= 6:  # $var type size id name $end
                    parts[4] = parts[4].rsplit("/", 1)[-1]
                    line = " ".join(parts) + "\n"
            out.append(line)
    with open(flat, "w", encoding="utf-8") as f:
        f.write("".join(out))
    print(f"Shortened signal names -> {flat}")
    return flat


def cmd_config(args):
    """Open config.json in the system editor for manual management."""
    if args:
        print("Usage: hqbuddy -cfg")
        sys.exit(1)
    cfg_path = config.get_config_path()

    # Validate an existing file before opening; never touch a broken file.
    if os.path.exists(cfg_path):
        try:
            with open(cfg_path, 'r', encoding='utf-8') as f:
                config.parse_config_text(f.read())
        except ValueError as e:
            print(f"Error: {cfg_path} is not valid JSON: {e}")
            print("Fix the file first; hqbuddy will not overwrite it.")
            sys.exit(1)
    else:
        config.save_config(config.DEFAULT_CONFIG)

    print(f"Config file: {cfg_path}")

    if sys.platform == 'win32':
        opened = _open_with_default_app(cfg_path)
        if not opened:
            subprocess.Popen(["notepad", cfg_path])
    else:
        subprocess.Popen(["xdg-open", cfg_path])


def _open_with_default_app(path: str) -> bool:
    """Open with the OS default association; returns False if it failed."""
    try:
        os.startfile(path)  # noqa: S606 - Windows only
        return True
    except (OSError, AttributeError):
        return False


def _ensure_console_utf8():
    """Configure Windows console/stderr/stdout for UTF-8 output."""
    if sys.platform != 'win32':
        return
    try:
        import ctypes
        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
    except Exception:
        pass
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass


def main():
    """Main entry point."""
    _ensure_console_utf8()
    args = sys.argv[1:]

    # No arguments: launch HqFPGA GUI
    if not args:
        cmd_gui([])
        return

    # Handle file association: first arg is a .hqprj file path
    first = args[0]
    if not first.startswith('-') and first.lower().endswith('.hqprj') and os.path.isfile(first):
        cmd_gui([first])
        return

    # Help (anywhere: 'hqbuddy -build -h' shows help instead of
    # treating -h as a project path)
    if '-h' in args or '--help' in args:
        show_help()
        return

    # Version
    if first == '-v':
        show_version()
        return

    # Root path
    if first == '-root':
        root = launcher.resolve_hqfpga_root()
        if root:
            print(root)
        else:
            print("Error: no HqFPGA versions found.")
            print("Tip: Use 'hqbuddy -cfg' to edit the scan roots in config.json.")
        return

    # Build selector
    if first == '-build_sel':
        cmd_build()
        return

    # Clean
    if first == '-clean':
        force = '-force' in args or '-f' in args
        cmd_clean(force)
        return

    # New project
    if first == '-new_prj':
        cmd_new_prj(args[1:])
        return

    # SoC scaffold / list
    if first == '-new_soc':
        soc.cmd_new_soc(args[1:])
        return

    if first == '-list_soc':
        soc.cmd_list_soc(args[1:])
        return

    # Full FPGA implementation flow
    if first == '-build':
        cmd_build_fpga(args[1:])
        return

    # MCU (Keil) headless build
    if first == '-mcu_build':
        soc.cmd_mcu_build(args[1:])
        return

    # FPGA+MCU bin merge (+ optional download)
    if first == '-merge_bin':
        soc.cmd_merge_bin(args[1:])
        return

    # Tiny_SoC (RISC-V) embedded software support
    if first == '-tinysoc':
        cmd_tinysoc(args[1:])
        return

    # Official website document/attachment catalog + download
    if first in ('-doclist', '-docget'):
        cmd_doc([first[1:]] + args[1:])
        return

    # Third-party EDIF netlist -> Verilog
    if first == '-vla':
        from .vla import run_vla
        run_vla(args[1:])
        return

    if first == '-edf2v':
        cmd_edf2v(args[1:])
        return

    # Third-party netlist P&R + bitgen
    if first == '-netlist_build':
        cmd_netlist_build(args[1:])
        return

    # Add files
    if first == '-add':
        _pf_ops(args[1:], "add")
        return

    # Remove files
    if first == '-remove':
        cmd_remove(args[1:])
        return

    # Disable / enable files
    if first == '-disable':
        cmd_disable(args[1:])
        return
    if first == '-enable':
        cmd_enable(args[1:])
        return

    # Refresh timestamps
    if first == '-refresh_time':
        cmd_refresh_time(args[1:])
        return

    # Copy project to a new directory (rewrite FILE paths)
    if first == '-copy_prj':
        cmd_copy_prj(args[1:])
        return

    # Project health check
    if first == '-doctor':
        run_doctor(args[1:])
        return

    # Synthesis option overrides
    if first == '-synopt':
        run_synopt(args[1:])
        return

    # Pin planning helper
    if first == '-pinplan':
        run_pinplan(args[1:])
        return

    # Pin location map on the die IO rows / package (HTML)
    if first == '-pinmap':
        run_pinmap(args[1:])
        return

    # Pin table exchange: UPC <-> CSV
    if first == '-pin2csv':
        run_pin2csv(args[1:])
        return

    if first == '-csv2upc':
        run_csv2upc(args[1:])
        return

    # Xilinx UCF -> UPC migration (vendor ucf2upc wrapper)
    if first == '-ucf2upc':
        run_ucf2upc(args[1:])
        return

    # Auto-generate SDC from elaborated design
    if first == '-autosdc':
        run_autosdc(args[1:])
        return

    # Pre-implementation design analysis (synthesize once, report family)
    if first == '-analyze':
        run_analyze(args[1:])
        return

    # Out-of-context synthesis: one Verilog netlist, no IO buffer inserted
    if first == '-ooc':
        run_ooc(args[1:])
        return

    # Bitstream header info (pure python, no hqfpga session)
    if first == '-bitinfo':
        run_bitinfo(args[1:])
        return

    # IP manual locator (ipdepot UG*.pdf)
    if first == '-ipdoc':
        run_ipdoc(args[1:])
        return

    # Batch ECO on a routed XPN (vendor eco.* family, no eval server)
    if first == '-eco':
        run_eco(args[1:])
        return

    # Gate-level timing simulation (SDF annotate via ModelSim)
    if first == '-gatesim':
        run_gatesim(args[1:])
        return

    # Resident hqfpga session (eval-server channel)
    if first == '-serv':
        run_serv(args[1:])
        return

    # Regression suite
    if first == '-regression':
        run_regression(args[1:])
        return

    # Multi-seed P&R sweep
    if first == '-seed_sweep':
        src = None
        n = 3
        j = 4
        ins = False
        no_dl = False
        i = 1
        while i < len(args):
            if args[i] == '-n':
                if i + 1 >= len(args):
                    print("Error: -n requires a value")
                    sys.exit(1)
                try:
                    n = int(args[i + 1])
                except ValueError:
                    print(f"Error: -n expects an integer, got: {args[i + 1]}")
                    sys.exit(1)
                i += 2
            elif args[i] == '-j':
                if i + 1 >= len(args):
                    print("Error: -j requires a value")
                    sys.exit(1)
                try:
                    j = int(args[i + 1])
                except ValueError:
                    print(f"Error: -j expects an integer, got: {args[i + 1]}")
                    sys.exit(1)
                i += 2
            elif args[i] == '-ins':
                ins = True; i += 1
            elif args[i] == '-no_dl':
                no_dl = True; i += 1
            elif args[i].startswith('-'):
                print(f"Error: unknown -seed_sweep option: {args[i]}")
                sys.exit(1)
            elif src is None:
                src = args[i]; i += 1
            else:
                print(f"Error: unexpected argument: {args[i]}")
                sys.exit(1)
        if n < 1 or j < 1:
            print("Error: -n and -j must be >= 1")
            sys.exit(1)
        if src and os.path.isdir(src):
            matches = sorted(glob.glob(os.path.join(src, "*.hqprj")))
            if not matches:
                print(f"Error: no .hqprj found in directory: {src}")
                sys.exit(1)
            src = matches[0]
        run_seed_sweep(_resolve_hqprj(src), n, j, ins, no_dl)
        return

    # Set top module
    if first == '-set_top':
        cmd_set_top(args[1:])
        return

    # Config management
    if first == '-cfg':
        cmd_config(args[1:])
        return

    # Filelist
    if first == '-filelist':
        cmd_filelist(args[1:])
        return

    # Flow
    if first == '-flow':
        cmd_flow(args[1:])
        return

    # Reverse-update .hqprj from a -flow TCL
    if first == '-sync_prj':
        cmd_sync_prj(args[1:])
        return

    # XPN (normal and hqinsight modes)
    if first == '-xpn':
        if args[1:] and args[1] == 'inspect':
            if len(args) < 3:
                print("Usage: hqbuddy -xpn inspect <file.xpn>")
                print("       (no file: works when exactly one .xpn is in cwd)")
                cands = sorted(glob.glob("*.xpn"))
                if len(cands) == 1:
                    run_xpn_inspect(cands[0])
                else:
                    sys.exit(1)
            else:
                run_xpn_inspect(args[2])
            return
        cmd_xpn(args[1:])
        return

    # XPN to BIN
    if first == '-xpn2bin':
        cmd_xpn2bin(args[1:])
        return

    # Routing heatmap viewer JSON from routed XPN
    if first == '-heatmap':
        cmd_heatmap(args[1:])
        return

    # ChipEditor floorplan viewer from XPN
    if first == '-floorplan':
        cmd_floorplan(args[1:])
        return

    # rtviewer routing viewer from routed XPN
    if first == '-routing':
        cmd_routing(args[1:])
        return

    # Clock-domain SLICE FF location extraction
    if first == '-ffloc':
        cmd_ffloc(args[1:])
        return

    # Native device reports ('udev.*), no design needed
    if first == '-udev':
        cmd_udev(args[1:])
        return

    # Device
    if first == '-get_device':
        cmd_get_device(args[1:])
        return

    if first == '-set_device':
        cmd_set_device(args[1:])
        return

    if first == '-get_pin_bank':
        cmd_get_pin_bank(args[1:])
        return

    # IP generation
    if first == '-ipgen':
        hqip_arg = None
        lang = "chs"
        i = 1
        while i < len(args):
            if args[i] == '-lang' and i + 1 < len(args):
                lang = args[i + 1]
                i += 2
            elif args[i] == '-lang':
                print("Error: -lang requires a value")
                sys.exit(1)
            elif not args[i].startswith('-') and hqip_arg is None:
                hqip_arg = args[i]
                i += 1
            else:
                print(f"Error: unknown -ipgen argument: {args[i]}")
                sys.exit(1)
        sys.exit(run_ipgen(hqip_arg, lang))

    # Update all IP netlists for project
    if first == '-update_ip':
        cmd_update_ip(args[1:])
        return

    # Simlib
    if first == '-simlib':
        cmd_simlib(args[1:])
        return

    # HDL encryption
    if first == '-encrypt':
        run_encrypt(args[1:])
        return

    # Generate default .hqip from IP meta XML
    if first == '-gen_hqip':
        run_gen_hqip(args[1:])
        return

    # Cmd
    if first == '-cmd':
        cmd_launch_cmd(args[1:])
        return

    # Downloader
    if first == '-dl':
        cmd_dl(args[1:])
        return

    # Downloader GUI, in-process (internal: spawned detached by -dl)
    if first == '-dl_gui':
        cmd_dl_gui()
        return

    # Cable
    if first == '-cable':
        cmd_cable(args[1:])
        return

    # Open captured waveform
    if first == '-wave':
        cmd_wave(args[1:])
        return

    # HqInsight
    if first == '-insight':
        run_insight(args[1:])
        return

    # VIO runtime probes
    if first == '-vio':
        run_vio(args[1:])
        return

    # Main-flow report digest
    if first == '-report':
        run_report(args[1:])
        return

    print(f"Error: unknown option: {first}")
    show_help()
    sys.exit(1)


if __name__ == '__main__':
    main()
