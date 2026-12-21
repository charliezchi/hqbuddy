"""Flow execution: generate temp TCL and launch hqfpga -cmd."""

import glob
import os
import re
import subprocess
import sys

from . import launcher
from .hqprj_parser import parse_hqprj
from .utils import wait_process

TCL_DIR = "hq_tcl"


def flow_dir(project: str) -> str:
    return os.path.join(os.path.dirname(os.path.abspath(project)), TCL_DIR)


def existing_script(base: str, name: str = "run_hqprj.tcl") -> str:
    preferred = os.path.join(base, TCL_DIR, name)
    return preferred if os.path.isfile(preferred) else os.path.join(base, name)


def _generate_temp_tcl(hqprj_path: str, output_tcl: str | None = None) -> str:
    """
    Generate a temporary TCL script in the dedicated flow directory.

    Args:
        hqprj_path: Path to the .hqprj file.
        output_tcl: Optional custom output TCL file name.

    Returns:
        Path to the generated temporary TCL file.
    """
    work_dir = flow_dir(hqprj_path)
    os.makedirs(work_dir, exist_ok=True)
    hqprj_abs = os.path.abspath(hqprj_path)

    # PID-qualified name: a fixed name breaks concurrent hqbuddy runs in the
    # same project directory (each overwrites the other's TCL)
    temp_tcl = os.path.join(work_dir, f"_hqbuddy_flow_temp_{os.getpid()}.tcl")

    # Use forward slashes in TCL to avoid backslash escaping issues
    hqprj_tcl = hqprj_abs.replace("\\", "/")

    if output_tcl:
        os.makedirs(os.path.dirname(os.path.join(work_dir, output_tcl)), exist_ok=True)
        output_tcl = output_tcl.replace("\\", "/")
        tcl_content = f"hqprj2tcl {{{hqprj_tcl}}} {{{output_tcl}}}\n"
    else:
        tcl_content = f"hqprj2tcl {{{hqprj_tcl}}}\n"

    with open(temp_tcl, "w", encoding="gbk") as f:
        f.write(tcl_content)

    return temp_tcl


# ---------------- flow debug hooks (::HQ.DEBUG.STEP.*) ----------------
# Official per-stage hook points (build/common/debug/step_dbg_sample.tcl);
# values are TCL scripts the engine runs before/after each stage.
HOOK_STEPS = (
    "BeforeAnalyzeHDL",
    "AfterAnalyzeHDL",
    "Sdb.Init",
    "SdbOpt.BeforeMuxOpt",
    "SdbOpt.AfterMuxOpt",
    "SdbOpt.BeforeFsmOpt",
    "SdbOpt.AfterFsmOpt",
    "SdbOpt.BeforeExprOpt",
    "SdbOpt.AfterExprOpt",
    "SdbOpt.BeforeResShare",
    "SdbOpt.AfterResShare",
    "SdbOpt.BeforeInferSrl",
    "SdbOpt.AfterInferSrl",
    "BeforeDesignEntry",
    "AfterDesignEntry",
    "BeforeTmap",
    "AfterTmap",
    "BeforePack",
    "AfterPack",
    "BeforePlace",
    "AfterCoreNplace",
    "AfterPlace",
    "BeforeRoute",
    "AfterRoute",
    "BeforeBitgen",
    "AfterBitgen",
)


def _scan_flow_hooks(args: list) -> tuple:
    """Shared -flow/-build hook scan: --hook STEP="script" (repeatable) and
    --hook-file <file.tcl> (whole file inserted at the TCL head).
    Returns (filtered_args, hooks, hook_file)."""
    hooks: list = []
    hook_file = None
    filtered = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--hook":
            if i + 1 >= len(args):
                print('Error: --hook requires STEP="script"')
                sys.exit(1)
            spec = args[i + 1]
            step, _, body = spec.partition("=")
            if step not in HOOK_STEPS or not body.strip():
                print(f"Error: bad --hook spec: {spec}")
                print(f"       STEP must be one of: {', '.join(HOOK_STEPS)}")
                sys.exit(1)
            if body.count("{") != body.count("}"):
                print(f"Error: --hook script braces unbalanced: {spec}")
                print("       (TCL braced script needs matching { })")
                sys.exit(1)
            hooks.append((step, body))
            i += 2
        elif a == "--hook-file":
            if i + 1 >= len(args):
                print("Error: --hook-file requires a value")
                sys.exit(1)
            hook_file = args[i + 1]
            if not os.path.isfile(hook_file):
                print(f"Error: file not found: {hook_file}")
                sys.exit(1)
            i += 2
        else:
            filtered.append(a)
            i += 1
    return filtered, hooks, hook_file


def _apply_flow_hooks(full_tcl: str, hooks: list, hook_file: str | None) -> None:
    """Insert set ::HQ.DEBUG.STEP.* lines at the top of a generated flow TCL
    (after the #[hqprj2tcl] marker, which must stay line 1)."""
    if not hooks and not hook_file:
        return
    with open(full_tcl, encoding="gbk", errors="replace") as f:
        lines = f.readlines()
    ins = ["# hqbuddy flow debug hooks", ""]
    if hook_file:
        ins += open(hook_file, encoding="utf-8", errors="replace").read().splitlines()
        ins.append("")
    for step, body in hooks:
        ins.append(f"set ::HQ.DEBUG.STEP.{step} {{ {body} }}")
    lines[1:1] = [ln + "\n" for ln in ins]
    with open(full_tcl, "w", encoding="gbk", newline="") as f:
        f.writelines(lines)
    for step, body in hooks:
        print(f"  [HOOK] {step}: {body}")
    if hook_file:
        print(f"  [HOOK] file: {hook_file}")


def _make_looptdo_tcl(
    full_tcl_path: str,
    *,
    jobs: int = 2,
    n: int = 1,
    timeout: int = 1800,
    slack: float = 0.0,
    hold_slack: float = 0.0,
    rundir: str = "looptdo_run",
) -> None:
    """
    Post-process the generated TCL for looptdo mode.

    Keeps synthesis section (everything through 'design.flatten') and
    appends the looptdo command.  The defaults are memory-conscious and
    explicitly bound (n=1 desired good result, j=2 jobs); callers can
    override all vendor parameters.  --rundir isolates vendor outputs.

    Args:
        full_tcl_path: Path to the TCL generated by hqprj2tcl.
    """
    with open(full_tcl_path, "r", encoding="gbk", errors="replace") as f:
        lines = f.readlines()

    kept = []
    found_flatten = False
    for line in lines:
        kept.append(line)
        if line.strip().startswith("design.flatten"):
            found_flatten = True
            break

    if not found_flatten:
        # Refuse instead of running the standard flow: the user asked for
        # looptdo, and a full pack/place/route/bitgen run is the wrong build.
        print("Error: could not locate synthesis section end (design.flatten)")
        print("       in the TCL generated by hqprj2tcl; cannot build the looptdo flow.")
        print("       The hqprj2tcl output format may have changed - run")
        print("       'hqbuddy -flow <prj>' once and check the generated TCL.")
        sys.exit(1)

    # Stage ASCII-safe constraint copies next to the script so the vendor
    # design.looptdo argument parser works even when the project path has
    # spaces, Chinese characters or brackets.
    script_dir = os.path.dirname(os.path.abspath(full_tcl_path))
    try:
        from .opt import _split_tcl_words, _stage_looptdo_constraints, _tcl_vars

        tcl_vals = _tcl_vars(kept)

        def _unwrap_list(raw):
            if not raw:
                return []
            return [w for w in _split_tcl_words(raw) if w]

        meta_constraints = {
            "SDC_FILE": _unwrap_list(tcl_vals.get("SDC_FILE", "")),
            "UPC_FILE": _unwrap_list(tcl_vals.get("UPC_FILE", "")),
        }
        staged = _stage_looptdo_constraints(
            meta_constraints, os.path.join(script_dir, "looptdo_constraints"), "ltd"
        )
    except Exception:
        staged = {}
    kept.append("\n# Staged ASCII-safe constraint copies for the vendor search\n")
    for key, value in staged.items():
        kept.append(f"set {key} {value}\n")
    kept.append("# Looptdo (randomized packing/placement/routing optimization)\n")
    kept.append(
        f"design.looptdo -sdc $SDC_FILE -upc $UPC_FILE "
        f"-slack {slack:g} -hold_slack {hold_slack:g} "
        f"-j {jobs} -n {n} -timeout {timeout} -rundir {{{rundir}}}\n"
    )

    with open(full_tcl_path, "w", encoding="gbk") as f:
        f.writelines(kept)

    print("Looptdo mode: synthesis preserved, pack/place/route/bitgen replaced with design.looptdo")


def _make_bin_only_tcl(full_tcl_path: str, bin_name: str | None = None) -> None:
    """
    Post-process the generated TCL for bin-only mode.

    Keeps synthesis through bitgen, but removes intermediate file writes
    (netlist dumps, XPN files, timing reports). If bin_name is provided,
    the final design.bitgen target is replaced with <bin_name>.<original_ext>;
    otherwise the original target is kept.

    Args:
        full_tcl_path: Path to the TCL generated by hqprj2tcl.
        bin_name: Optional user-specified base name for the final bitstream.
    """
    with open(full_tcl_path, "r", encoding="gbk", errors="replace") as f:
        lines = f.readlines()

    # Commands that write intermediate files we want to drop
    drop_prefixes = (
        "nl.write",
        "nl.report",
        "xpn.write",
        "ta.report",
        "ta.fmax.report",
    )

    kept = []
    bitgen_ext = None
    bitgen_idx = None

    for i, line in enumerate(lines):
        stripped = line.strip()

        # Drop intermediate file output commands
        if any(stripped.startswith(p) for p in drop_prefixes):
            continue

        # Locate design.bitgen and extract original extension
        if stripped.startswith("design.bitgen"):
            parts = stripped.split()
            if len(parts) >= 2:
                original_target = parts[1]
                _, ext = os.path.splitext(original_target)
                if ext:
                    bitgen_ext = ext  # e.g. ".bit" or ".bin"
            bitgen_idx = len(kept)
            kept.append(line)
            continue

        kept.append(line)

    if bitgen_idx is None:
        print("Error: could not locate design.bitgen command in generated TCL")
        sys.exit(1)

    if not bitgen_ext:
        print("Warning: could not detect bitgen extension; defaulting to .bit")
        bitgen_ext = ".bit"

    if bin_name is not None:
        # Normalize user-provided name: strip any known bitstream extension,
        # then append the original script extension
        known_exts = (".bit", ".bin")
        clean_name = bin_name
        for ext in known_exts:
            if clean_name.lower().endswith(ext):
                clean_name = clean_name[: -len(ext)]
                break
        final_target = f"{clean_name}{bitgen_ext}"

        # Rewrite design.bitgen line, preserving any extra arguments.
        # Lambda replacement inserts the target verbatim (a replacement
        # string would re-process its backslashes as escapes); braces keep
        # names with spaces a single TCL word.
        original_line = kept[bitgen_idx]
        kept[bitgen_idx] = re.sub(
            r"(design\.bitgen\s+)\S+",
            lambda m: m.group(1) + "{" + final_target + "}",
            original_line,
        )
    else:
        # Keep original bitgen target
        original_line = kept[bitgen_idx].strip()
        parts = original_line.split()
        final_target = parts[1] if len(parts) >= 2 else "<unknown>"

    with open(full_tcl_path, "w", encoding="gbk") as f:
        f.writelines(kept)

    print(f"Bin-only mode: intermediate file writes removed; bitgen target -> {final_target}")


def _run_hqfpga(hqfpga_path: str, temp_tcl: str, work_dir: str, extra=()) -> None:
    """Run hqfpga with the given temp TCL in the work directory."""
    # The vendor CLI splits even a quoted absolute path containing spaces.
    try:
        script = os.path.relpath(temp_tcl, work_dir)
    except ValueError:  # different drive
        script = temp_tcl
    cmd = [hqfpga_path, "-cmd", script, *extra]
    print(f"[FPGA] Working directory: {work_dir}, command: {' '.join(cmd)}", flush=True)
    proc = subprocess.Popen(cmd, cwd=work_dir)
    wait_process(proc)

    if proc.returncode != 0:
        print("")
        print(f"Error: hqfpga exited abnormally with return code {proc.returncode}")
        # normalize: crash codes like 0xFFFFFFFF are meaningless to shells
        sys.exit(proc.returncode if 0 < proc.returncode < 256 else 1)


def _remove_stale_tcl(path: str) -> None:
    """Delete a leftover flow TCL from an earlier run so the isfile checks
    below cannot mistake it for the output of a failed hqprj2tcl run."""
    if os.path.isfile(path):
        try:
            os.remove(path)
            print(f"Removed stale flow TCL from a previous run: {path}")
        except OSError as e:
            print(f"Error: could not remove stale flow TCL {path}: {e}")
            sys.exit(1)


def _cleanup_temp_tcl(path: str) -> None:
    """Best-effort temp-TCL removal (AV/indexer locks are routine on Windows)."""
    if not os.path.exists(path):
        return
    try:
        os.remove(path)
        print("")
        print(f"Cleaned up temp TCL: {path}")
    except OSError as e:
        print(f"Warning: could not remove temp TCL {path}: {e}")


def _inject_synopt_if_present(flow_tcl: str, hqprj_path: str) -> None:
    """Apply -synopt sidecar overrides to a freshly generated flow TCL."""
    from .synopt import inject_synopt, load_overrides

    if os.path.isfile(flow_tcl) and load_overrides(hqprj_path):
        lines = open(flow_tcl, encoding="gbk", errors="replace").read().splitlines()
        lines = inject_synopt(lines, hqprj_path)
        with open(flow_tcl, "w", encoding="gbk", newline="") as f:
            f.write(chr(10).join(lines) + chr(10))


def _resolve_hqfpga() -> str:
    """Resolve hqfpga path or exit with error."""
    version = launcher.require_hqfpga_version()
    return version["hqfpga_path"]


def _bitstream_dirs(work_dir: str, hqprj_path: str | None = None) -> list:
    """Directories a flow may drop its bitstream in: the project dir itself,
    the default hq_run/, and the project's own OUT_DIR when known (a custom
    OUT_DIR in the .hqprj is where the GUI flow actually writes)."""
    dirs = [work_dir, os.path.join(work_dir, "hq_run")]
    if hqprj_path and os.path.isfile(hqprj_path):
        try:
            dirs.append(parse_hqprj(hqprj_path)["out_dir_abs"])
        except OSError:
            pass
    uniq: list = []
    seen = set()
    for d in dirs:
        key = os.path.normcase(os.path.normpath(d))
        if key not in seen:
            seen.add(key)
            uniq.append(d)
    return uniq


def _fresh_bitstream(work_dir: str, since: float, hqprj_path: str | None = None) -> str | None:
    """Return the newest .bin/.bit produced after `since`, or None. The flow
    can exit 0 while bitgen actually failed, so the artifact (not the exit
    code) is truth."""
    candidates = []
    for d in _bitstream_dirs(work_dir, hqprj_path):
        for pat in ("*.bin", "*.bit"):
            candidates.extend(glob.glob(os.path.join(d, pat)))
    fresh = [p for p in candidates if os.path.getmtime(p) >= since and os.path.getsize(p)]
    if not fresh:
        return None
    return max(fresh, key=os.path.getmtime)


def _check_bitstream(work_dir: str, since: float, hqprj_path: str | None = None) -> None:
    """Verify a fresh bitstream was produced; the flow can exit 0 while
    bitgen actually failed, so the artifact (not the exit code) is truth."""
    if _fresh_bitstream(work_dir, since, hqprj_path) is None:
        print("")
        print(
            "Error: flow finished but no fresh .bin/.bit was produced "
            "(bitgen likely failed). Check hqfpga.log and the .rpt reports."
        )
        sys.exit(1)


def run_flow(
    hqprj_path: str,
    output_tcl: str | None = None,
    hooks: list | None = None,
    hook_file: str | None = None,
) -> None:
    """
    Run the flow command: generate temp TCL and execute via hqfpga (normal mode).

    Args:
        hqprj_path: Path to the .hqprj file.
        output_tcl: Optional custom output TCL file name.
    """
    if not os.path.isfile(hqprj_path):
        print(f"Error: file not found: {hqprj_path}")
        sys.exit(1)

    work_dir = flow_dir(hqprj_path)
    os.makedirs(work_dir, exist_ok=True)
    hqfpga_path = _resolve_hqfpga()
    full_tcl = os.path.join(work_dir, output_tcl or "run_hqprj.tcl")
    _remove_stale_tcl(full_tcl)

    # Generate temporary TCL
    temp_tcl = _generate_temp_tcl(hqprj_path, output_tcl)

    try:
        print(f"Generated temp TCL: {temp_tcl}")
        _run_hqfpga(hqfpga_path, temp_tcl, work_dir)
    finally:
        _cleanup_temp_tcl(temp_tcl)

    if not os.path.isfile(full_tcl):
        print(f"Error: hqprj2tcl did not generate expected TCL: {full_tcl}")
        sys.exit(1)
    # a crashed hqprj2tcl can leave a header-only file behind — require the
    # marker AND the device-variable block before trusting it
    with open(full_tcl, encoding="gbk", errors="replace") as f:
        head = [f.readline() for _ in range(50)]
    if not head[0].startswith("#[hqprj2tcl]") or not any(ln.startswith("set DEV_") for ln in head):
        print(
            f"Error: {full_tcl} looks like a partial hqprj2tcl output "
            f"(marker/device block missing; conversion likely crashed) "
            f"— delete it and retry."
        )
        sys.exit(1)

    if hooks or hook_file:
        _apply_flow_hooks(full_tcl, hooks, hook_file)

    # per-project synthesis option overrides (-synopt sidecar)
    _inject_synopt_if_present(full_tcl, hqprj_path)


def run_flow_looptdo(
    hqprj_path: str,
    output_tcl: str | None = None,
    hooks: list | None = None,
    hook_file: str | None = None,
) -> None:
    """
    Run the flow in looptdo mode.

    Generates the full TCL via hqprj2tcl, then post-processes it to keep
    only the synthesis section and adds the looptdo command.

    Args:
        hqprj_path: Path to the .hqprj file.
        output_tcl: Optional custom output TCL file name.
    """
    if not os.path.isfile(hqprj_path):
        print(f"Error: file not found: {hqprj_path}")
        sys.exit(1)

    work_dir = flow_dir(hqprj_path)
    os.makedirs(work_dir, exist_ok=True)
    hqfpga_path = _resolve_hqfpga()
    # looptdo scripts get their own default name so generating them never
    # clobbers the normal -flow/-build script in hq_tcl/.
    flow_tcl = os.path.join(work_dir, output_tcl or "run_looptdo.tcl")
    _remove_stale_tcl(flow_tcl)

    # Generate the full TCL via hqprj2tcl first
    temp_tcl = _generate_temp_tcl(hqprj_path, output_tcl or "run_looptdo.tcl")

    try:
        print(f"Generated temp TCL: {temp_tcl}")

        # Run hqprj2tcl to generate the full flow TCL
        _run_hqfpga(hqfpga_path, temp_tcl, work_dir)

        if not os.path.isfile(flow_tcl):
            print(f"Error: hqprj2tcl did not generate expected TCL: {flow_tcl}")
            sys.exit(1)

        # Post-process for looptdo
        _make_looptdo_tcl(flow_tcl)
        print(f"Looptdo TCL ready: {os.path.abspath(flow_tcl)}")

    finally:
        _cleanup_temp_tcl(temp_tcl)

    # per-project synthesis option overrides (-synopt sidecar)
    _inject_synopt_if_present(flow_tcl, hqprj_path)
    print(f'Run: hqbuddy -cmd "{os.path.abspath(flow_tcl)}"')
    print(f"     (working directory: {work_dir})")
    print(f'Or isolated search: hqbuddy -build -looptdo "{os.path.abspath(hqprj_path)}"')


def run_flow_bin_only(
    hqprj_path: str,
    bin_name: str | None = None,
    output_tcl: str | None = None,
    hooks: list | None = None,
    hook_file: str | None = None,
) -> None:
    """
    Run the flow in bin-only mode.

    Generates the full TCL via hqprj2tcl, then trims it to remove all
    intermediate file writes. If bin_name is provided, the final bitgen
    target is replaced with that name; otherwise the original target is kept.

    Args:
        hqprj_path: Path to the .hqprj file.
        bin_name: Optional user-specified base name for the final bitstream.
        output_tcl: Optional custom output TCL file name.
    """
    if not os.path.isfile(hqprj_path):
        print(f"Error: file not found: {hqprj_path}")
        sys.exit(1)

    work_dir = flow_dir(hqprj_path)
    os.makedirs(work_dir, exist_ok=True)
    hqfpga_path = _resolve_hqfpga()
    flow_tcl = os.path.join(work_dir, output_tcl or "run_hqprj.tcl")
    _remove_stale_tcl(flow_tcl)

    # Generate the full TCL via hqprj2tcl first
    temp_tcl = _generate_temp_tcl(hqprj_path, output_tcl)

    try:
        print(f"Generated temp TCL: {temp_tcl}")

        # Run hqprj2tcl to generate the full flow TCL
        _run_hqfpga(hqfpga_path, temp_tcl, work_dir)

        if not os.path.isfile(flow_tcl):
            print(f"Error: hqprj2tcl did not generate expected TCL: {flow_tcl}")
            sys.exit(1)

        # Post-process for bin-only mode
        _make_bin_only_tcl(flow_tcl, bin_name)
        print(f"Bin-only TCL ready: {os.path.abspath(flow_tcl)}")

    finally:
        _cleanup_temp_tcl(temp_tcl)

    # per-project synthesis option overrides (-synopt sidecar)
    _inject_synopt_if_present(flow_tcl, hqprj_path)


def _extract_sweep_parts(lines: list) -> dict:
    """Pull the pieces out of an hqprj2tcl flow script for seed sweep mode:
    the synthesis section (everything through design.flatten), the constraint
    block (tc.clear + sdc/upc foreach sitting between flatten and pack), and
    the P&R/report/bitgen commands kept verbatim. Per-seed TCLs re-emit the
    P&R commands unchanged — their writers all take cwd-relative filenames,
    and each seed runs with cwd=<its own seed dir>."""
    flatten_idx = next(
        (i for i, ln in enumerate(lines) if ln.strip().startswith("design.flatten")), None
    )
    pack_idx = next(
        (i for i, ln in enumerate(lines) if ln.strip().startswith(("design.pack", "impl.pack"))),
        None,
    )
    if flatten_idx is None or pack_idx is None or flatten_idx >= pack_idx:
        print(
            "Error: cannot split synthesis from P&R in generated TCL "
            "(need design.flatten followed by design.pack)"
        )
        sys.exit(1)

    def _last_cmd(*prefixes: str) -> str | None:
        for ln in reversed(lines):
            s = ln.strip()
            if any(s.startswith(p) for p in prefixes):
                return s
        return None

    pack_cmd = _last_cmd("design.pack", "impl.pack")
    place_cmd = _last_cmd("design.place", "impl.place")
    route_cmd = _last_cmd("design.route", "impl.route")
    bitgen_cmd = _last_cmd("design.bitgen", "impl.bitgen")
    fmax_cmd = _last_cmd("ta.fmax.report")
    ta_cmd = _last_cmd("ta.report")  # the post-route one
    # routed physical netlist: the flow's LAST xpn.write (after design.route;
    # earlier ones dump the packed/placed netlist and stay dropped)
    xpn_cmd = _last_cmd("xpn.write")
    # place utilization report: the nl.report line carrying -location
    place_rpt_cmd = next(
        (ln.strip() for ln in lines if ln.strip().startswith("nl.report") and "-location" in ln),
        None,
    )

    if not all((place_cmd, route_cmd, bitgen_cmd, ta_cmd)):
        print("Error: could not locate place/route/bitgen/timing-report steps in generated TCL")
        sys.exit(1)

    # the sweep owns -seed; strip any fixed value so seeds really differ
    place_cmd = re.sub(r"\s+-seed\s+\S+", "", place_cmd)

    return {
        "synth_lines": lines[: flatten_idx + 1],
        "constraint_block": lines[flatten_idx + 1 : pack_idx],
        "constraint_sets": [
            ln
            for ln in lines[: flatten_idx + 1]
            if ln.strip().startswith(("set SDC_FILE", "set UPC_FILE", "set TOP_MODULE"))
        ],
        "pack_cmd": pack_cmd,
        "place_cmd": place_cmd,
        "route_cmd": route_cmd,
        "bitgen_cmd": bitgen_cmd,
        "fmax_cmd": fmax_cmd,
        "ta_cmd": ta_cmd,
        "xpn_cmd": xpn_cmd,
        "place_rpt_cmd": place_rpt_cmd,
    }


def _tcl_brace(path: str) -> str:
    return "{" + os.path.abspath(path).replace("\\", "/") + "}"


def _build_synth_tcl(parts: dict, udb_abs: str) -> str:
    """Synthesis-only TCL: run synthesis once, then design.save the
    post-flatten design into a shared UDB for the per-seed P&R runs."""
    return "".join(parts["synth_lines"]) + "\n" + f"design.save {_tcl_brace(udb_abs)}\n"


def _build_seed_tcl(parts: dict, seed: int, udb_abs: str) -> str:
    """Per-seed P&R TCL. design.load clears ALL in-memory design data before
    reloading the UDB, so every seed starts from the same post-synthesis
    state (a bare re-pack would accumulate placement state and fail with
    e.g. PHY-PLA-665 OSC capacity overflow). UDB does not store timing
    constraints, so the SDC/UPC block is re-emitted; effort stays fixed,
    only -seed varies. Reports/bitstream land in the seed's own cwd."""
    lines = [
        "# hqbuddy seed sweep: P&R for one seed; synthesis is shared via the UDB\n",
    ]
    lines += parts["constraint_sets"]
    lines += ["\n", f"design.load {_tcl_brace(udb_abs)}\n", "\n"]
    lines += parts["constraint_block"]
    lines += [
        f"{parts['pack_cmd']}\n",
        f"{parts['place_cmd']} -seed {seed}\n",
    ]
    if parts["place_rpt_cmd"]:
        lines.append(f"{parts['place_rpt_cmd']}\n")
    lines.append(f"{parts['route_cmd']}\n")
    if parts["xpn_cmd"]:
        lines.append(f"{parts['xpn_cmd']}\n")
    if parts["fmax_cmd"]:
        lines.append(f"{parts['fmax_cmd']}\n")
    lines.append(f"{parts['ta_cmd']}\n")
    lines.append(f"{parts['bitgen_cmd']}\n")
    return "".join(lines)


def run_seed_sweep(
    hqprj_path: str,
    n: int = 3,
    j: int = 2,
    ins: bool = False,
    no_dl: bool = False,
    ins_x: bool = False,
) -> dict:
    """Compatibility wrapper: multi-seed sweep in the unified hq_opt workspace."""
    from . import opt

    flow = "insight_x" if ins_x else ("insight" if ins else "main")
    result = opt.run_seed_sweep(hqprj_path, n=n, j=j, flow=flow, no_dl=no_dl)
    if isinstance(result, dict) and result.get("summary"):
        opt._human_run(result)
    return result
