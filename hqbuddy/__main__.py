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

from . import __version__, config, launcher


def show_help():
    """Print the compact main help."""
    from .cli.help import main_help

    print(main_help(), end="")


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
        if a == "-o":
            if i + 1 >= len(args) or args[i + 1].startswith("-"):
                print("Error: -o requires an output name")
                sys.exit(1)
            output_name = args[i + 1]
            i += 2
        elif a.startswith("-"):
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
    from .hqprj_parser import extract_filelist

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
        if a == "-looptdo":
            looptdo = True
            i += 1
        elif a == "-bin_only":
            bin_only = True
            nxt = args[i + 1] if i + 1 < len(args) else None
            if nxt and not nxt.startswith("-") and not nxt.lower().endswith(".hqprj"):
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
    from .flow import _scan_flow_hooks, run_flow, run_flow_bin_only, run_flow_looptdo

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
    from .flow import existing_script
    from .syncprj import prj_from_header, run_sync_prj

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
        base_dir = os.path.dirname(os.path.abspath(prj_arg)) if prj_arg else os.getcwd()
        tcl_arg = existing_script(base_dir)
    if not os.path.isfile(tcl_arg):
        print(f"Error: file not found: {tcl_arg}")
        print("Usage: hqbuddy -sync_prj [<tcl>] [<.hqprj>]")
        sys.exit(1)
    if prj_arg is None:
        try:
            prj_arg = prj_from_header(tcl_arg)
        except (ValueError, OSError) as exc:
            sys.exit(f"Error: Failed to read Tcl header: {exc}")
        if prj_arg:
            print(f"Project from TCL header: {prj_arg}")
    if prj_arg is None:
        print("Error: no .hqprj specified, none in cwd, and the TCL header carries no source path.")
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

        if confirm != "y":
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
    from .ipgen import run_ipgen
    from .ipmgr import list_ip_files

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
    if name.startswith("-"):
        print("Error: project name cannot start with '-'")
        sys.exit(1)

    # Check for -device option
    device = None
    i = 1
    while i < len(args):
        if args[i] == "-device" and i + 1 < len(args) and not args[i + 1].startswith("-"):
            device = args[i + 1]
            i += 2
        elif args[i] == "-device":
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

    from .projectedit import create

    create(name, device)


def cmd_project(first, args):
    from . import projectedit

    try:
        if first == "-new_prj":
            cmd_new_prj(args)
        elif first == "-prj":
            from .manifest import command

            command(args)
        else:
            action = {"-refresh_time": "refresh", "-set_top": "top"}.get(first, first[1:])
            projectedit.edit(args, action)
    except (OSError, ValueError, KeyError) as exc:
        sys.exit(f"Error: project operation failed: {exc}")


def cmd_copy_prj(args):
    """Copy a project (sources + constraints + .hqprj) to a new directory and
    rewrite every FILE_SRC/FILE_TC/FILE_PC to $WORK_DIR$/... of the copy, so
    the copied project builds from its own files (R29: absolute-path carry-over)."""
    from .soc.project import refresh_hqprj_times as _refresh_hqprj_times

    if not args or len(args) > 2 or args[0].startswith("-"):
        print("Usage: hqbuddy -copy_prj <src.hqprj> <dst_dir>")
        sys.exit(1)
    src_hqprj = os.path.abspath(args[0])
    dst_dir = os.path.abspath(
        args[1] if len(args) == 2 else os.path.splitext(os.path.basename(src_hqprj))[0] + "_copy"
    )
    if not os.path.isfile(src_hqprj):
        print(f"Error: file not found: {src_hqprj}")
        sys.exit(1)
    if os.path.abspath(os.path.dirname(src_hqprj)) == dst_dir:
        print("Error: destination directory equals source directory")
        sys.exit(1)

    src_lines = open(src_hqprj, encoding="utf-8", errors="replace").read().splitlines()
    src_work = os.path.dirname(src_hqprj)
    new_name = os.path.basename(dst_dir)

    copies = []  # (src_abs, new_rel)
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
                [os.path.normcase(path), os.path.normcase(src_work)]
            ) == os.path.normcase(src_work)
        except ValueError:
            inside = False  # different drives: can never be inside src_work
        rel = (
            os.path.relpath(path, src_work)
            if inside
            else os.path.join("_external", os.path.basename(path))
        )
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
        idx = max(
            (i for i, row in enumerate(final) if row.startswith(("FILE_TC=", "FILE_PC="))),
            default=None,
        )
        if idx is not None:
            for j, t in enumerate(time_cst):
                final.insert(idx + 1 + j, f"FILE_TIME_CST={t}")

    os.makedirs(dst_dir, exist_ok=True)
    dst_hqprj = os.path.join(dst_dir, new_name + ".hqprj")
    with open(dst_hqprj, "w", encoding="utf-8") as f:
        f.write(chr(10).join(final) + chr(10))
    _refresh_hqprj_times(dst_hqprj)
    print(f"[OK] Project copied: {src_hqprj}")
    print(f"     -> {dst_hqprj}  ({len(copies)} files)")
    for s_abs, d_abs in copies:
        print(f"     {s_abs}  ->  {d_abs}")
    print("Tip: run hqbuddy -filelist <dst.hqprj> to verify path resolution.")


def cmd_build_fpga(args):
    """Run the full FPGA implementation flow (generate run_hqprj.tcl, execute)."""
    from .flow import (
        _check_bitstream,
        _scan_flow_hooks,
        flow_dir,
        run_flow,
        run_flow_bin_only,
        run_flow_looptdo,
    )

    looptdo, bin_only, bin_name, filtered = _scan_flow_mode(args)
    if looptdo:
        from .opt import command_looptdo_build

        sys.exit(command_looptdo_build(args))
    filtered, hooks, hook_file = _scan_flow_hooks(filtered)
    if bin_only and looptdo:
        print("Error: -looptdo and -bin_only cannot be used together")
        sys.exit(1)

    hqprj_path, output_tcl = _parse_args_with_output(filtered)
    work_dir = flow_dir(hqprj_path)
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
    from .flow import _run_hqfpga

    _run_hqfpga(version["hqfpga_path"], flow_tcl, work_dir)
    _check_bitstream(work_dir, started)


def cmd_heatmap(args):
    """Generate the routing-heatmap viewer JSON from a routed XPN.

    Position-independent flags like -xpn: -no_open, -lang <chs|eng>;
    one positional .xpn (single .xpn in cwd auto-detected); -o <file>."""
    from .heatmap import run_heatmap

    open_viewer = "-no_open" not in args
    lang = "chs"
    xpn_path = None
    output_name = None

    i = 0
    while i < len(args):
        a = args[i]
        if a == "-no_open":
            i += 1
        elif a == "-lang":
            if i + 1 >= len(args):
                print("Error: -lang requires a value (chs|eng)")
                sys.exit(1)
            lang = args[i + 1].lower()
            i += 2
        elif a == "-o":
            if i + 1 >= len(args):
                print("Error: -o requires an output name")
                sys.exit(1)
            output_name = args[i + 1]
            i += 2
        elif a.startswith("-o"):
            output_name = a[2:]
            i += 1
        elif a.startswith("-"):
            print(f"Error: unknown -heatmap option(s): {a}")
            print("  (supported: -no_open -lang <chs|eng> -o <file> [<.xpn>])")
            sys.exit(1)
        elif xpn_path is None:
            xpn_path = a
            i += 1
        else:
            print(f"Error: unexpected argument: {a}")
            sys.exit(1)

    if lang not in ("chs", "eng"):
        print(f"Error: unsupported -lang value '{lang}' (chs|eng)")
        sys.exit(1)

    run_heatmap(xpn_path, output_name, open_viewer=open_viewer, lang=lang)


def _parse_viewer_args(args, cmd):
    """Shared flag parsing for -floorplan/-routing (same surface as -heatmap).

    Position-independent flags: -no_open, -lang <chs|eng>, -o <out>;
    one positional .xpn (single .xpn in cwd auto-detected).
    Returns (xpn_path, output, open_viewer, lang)."""
    open_viewer = "-no_open" not in args
    lang = "chs"
    xpn_path = None
    output = None

    i = 0
    while i < len(args):
        a = args[i]
        if a == "-no_open":
            i += 1
        elif a == "-lang":
            if i + 1 >= len(args):
                print("Error: -lang requires a value (chs|eng)")
                sys.exit(1)
            lang = args[i + 1].lower()
            i += 2
        elif a == "-o":
            if i + 1 >= len(args):
                print("Error: -o requires an output name")
                sys.exit(1)
            output = args[i + 1]
            i += 2
        elif a.startswith("-o"):
            output = a[2:]
            i += 1
        elif a.startswith("-"):
            print(f"Error: unknown {cmd} option(s): {a}")
            print("  (supported: -no_open -lang <chs|eng> -o <out> [<.xpn>])")
            sys.exit(1)
        elif xpn_path is None:
            xpn_path = a
            i += 1
        else:
            print(f"Error: unexpected argument: {a}")
            sys.exit(1)

    if lang not in ("chs", "eng"):
        print(f"Error: unsupported -lang value '{lang}' (chs|eng)")
        sys.exit(1)

    return xpn_path, output, open_viewer, lang


def cmd_floorplan(args):
    """Generate ChipEditor inputs from an XPN and open the floorplan viewer.

    Position-independent flags like -heatmap: -no_open, -lang <chs|eng>;
    one positional .xpn; -o <prefix> for the cdev/cexpn output prefix."""
    from .viewer import run_floorplan

    xpn_path, output, open_viewer, lang = _parse_viewer_args(args, "-floorplan")
    run_floorplan(xpn_path, output, open_viewer=open_viewer, lang=lang)


def cmd_routing(args):
    """Generate the rtviewer routing JSON from a routed XPN and open it.

    Position-independent flags like -heatmap: -no_open, -lang <chs|eng>;
    one positional .xpn; -o <file>."""
    from .viewer import run_routing

    xpn_path, output, open_viewer, lang = _parse_viewer_args(args, "-routing")
    run_routing(xpn_path, output, open_viewer=open_viewer, lang=lang)


def cmd_ffloc(args):
    """Extract SLICE FF locations of a clock domain from an XPN.

    Positional: <clk_net> then optional .xpn (single .xpn in cwd
    auto-detected); -o <file>."""
    from .ffloc import run_ffloc

    clk = None
    xpn_path = None
    output_name = None

    i = 0
    while i < len(args):
        a = args[i]
        if a == "-o":
            if i + 1 >= len(args):
                print("Error: -o requires an output name")
                sys.exit(1)
            output_name = args[i + 1]
            i += 2
        elif a.startswith("-o"):
            output_name = a[2:]
            i += 1
        elif a.startswith("-"):
            print(f"Error: unknown -ffloc option(s): {a}")
            print("  (supported: -o <file> <clk_net> [<.xpn>])")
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
    -o <dir>, --fmt text|csv|html (arch rendering, html default),
    --json (emit one summary JSON object on stdout; report files are still written)."""
    from .udev import run_udev

    sections = []
    out_dir = None
    fmt = "html"
    target = None
    as_json = False

    i = 0
    while i < len(args):
        a = args[i]
        if a in ("--arch", "--iotype", "--pkg"):
            name = a[2:]
            if name not in sections:
                sections.append(name)
            i += 1
        elif a == "--json":
            as_json = True
            i += 1
        elif a == "-o":
            if i + 1 >= len(args):
                print("Error: -o requires an output directory")
                sys.exit(1)
            out_dir = args[i + 1]
            i += 2
        elif a.startswith("-o") and len(a) > 2:
            out_dir = a[2:]
            i += 1
        elif a == "--fmt":
            if i + 1 >= len(args):
                print("Error: --fmt requires a value (text|csv|html)")
                sys.exit(1)
            fmt = args[i + 1].lower()
            i += 2
        elif a.startswith("--fmt"):
            fmt = a[5:].lower()
            i += 1
        elif a.startswith("-"):
            print(f"Error: unknown -udev option(s): {a}")
            print(
                "  (supported: --arch --iotype --pkg -o <dir> "
                "--fmt <text|csv|html> --json [<part>|<.hqprj>])"
            )
            sys.exit(1)
        elif target is None:
            target = a
            i += 1
        else:
            print(f"Error: unexpected argument: {a}")
            sys.exit(1)

    if fmt not in ("text", "csv", "html"):
        print(f"Error: unsupported --fmt value '{fmt}' (text|csv|html)")
        sys.exit(1)
    if not sections:
        sections = ["arch", "iotype", "pkg"]

    result = run_udev(target, sections, out_dir=out_dir, arch_fmt=fmt, as_json=as_json)
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))


def cmd_edf2v(args):
    """Convert a third-party EDIF netlist to a Verilog netlist."""
    from .netlist import run_edf2v

    edif_path = None
    output_v = None
    device = None
    i = 0
    while i < len(args):
        if args[i] == "-o" and i + 1 < len(args) and not args[i + 1].startswith("-"):
            output_v = args[i + 1]
            i += 2
        elif args[i] == "-device" and i + 1 < len(args) and not args[i + 1].startswith("-"):
            device = args[i + 1]
            i += 2
        elif args[i] in ("-o", "-device"):
            print(f"Error: {args[i]} requires a value")
            sys.exit(1)
        elif not args[i].startswith("-") and edif_path is None:
            edif_path = args[i]
            i += 1
        else:
            print(f"Error: unknown -edf2v argument: {args[i]}")
            sys.exit(1)
    run_edf2v(edif_path, output_v, device)


def cmd_netlist_build(args):
    """Run netlist P&R + bitgen for a third-party EDIF netlist."""
    from .netlist import run_netlist_build

    edif_path = None
    upc_path = None
    sdc_path = None
    output_bin = None
    device = None
    i = 0
    while i < len(args):
        if args[i] in ("--upc", "-upc") and i + 1 < len(args) and not args[i + 1].startswith("-"):
            upc_path = args[i + 1]
            i += 2
        elif args[i] in ("--sdc", "-sdc") and i + 1 < len(args) and not args[i + 1].startswith("-"):
            sdc_path = args[i + 1]
            i += 2
        elif args[i] == "-o" and i + 1 < len(args) and not args[i + 1].startswith("-"):
            output_bin = args[i + 1]
            i += 2
        elif args[i] == "-device" and i + 1 < len(args) and not args[i + 1].startswith("-"):
            device = args[i + 1]
            i += 2
        elif args[i] in ("--upc", "-upc", "--sdc", "-sdc", "-o", "-device"):
            print(f"Error: {args[i]} requires a value")
            sys.exit(1)
        elif not args[i].startswith("-") and edif_path is None:
            edif_path = args[i]
            i += 1
        else:
            print(f"Error: unknown -netlist_build argument: {args[i]}")
            sys.exit(1)
    run_netlist_build(edif_path, upc_path, sdc_path, output_bin, device)


def cmd_get_device(args):
    """Show device part of an .hqprj."""
    from .device import run_device

    hqprj_path = _resolve_hqprj(args[0] if args else None)
    run_device(hqprj_path, None)


def cmd_set_device(args):
    """Set device part of an .hqprj (interactive picker if no part given)."""
    from .device import get_device, pick_device_interactive, run_device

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
    if os.path.isfile(first) and first.lower().endswith(".hqprj"):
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
    """Show which IO bank one or more package pins belong to (batch, optional JSON)."""
    from .device import get_device, get_pin_banks

    as_json = "--json" in args
    args = [a for a in args if a != "--json"]
    device_part = None
    pins = []
    i = 0
    while i < len(args):
        if args[i] == "-device":
            if i + 1 >= len(args):
                print("Error: -device requires a part name")
                sys.exit(1)
            device_part = args[i + 1]
            i += 2
        elif args[i].startswith("-"):
            print(f"Error: unknown -get_pin_bank argument: {args[i]}")
            sys.exit(1)
        else:
            pins.append(args[i])
            i += 1
    if not pins:
        msg = "Usage: hqbuddy -get_pin_bank <pin> [<pin> ...] [-device <part>] [--json]"
        if as_json:
            print(json.dumps({"device": device_part, "error": msg}, ensure_ascii=False))
        else:
            print(msg)
        sys.exit(1)
    if not device_part:
        if not _find_hqprj():
            msg = (
                "Error: no .hqprj file found in current directory; "
                "pass -device <part> (e.g. hqbuddy -get_pin_bank A4 -device SA5Z-30-D0-8U324C)."
            )
            if as_json:
                print(json.dumps({"device": None, "error": msg}, ensure_ascii=False))
            else:
                print(msg)
            sys.exit(1)
        hqprj_path = _resolve_hqprj(None)
        device_part = get_device(hqprj_path)
    from .device import normalize_part

    device_part = normalize_part(device_part) if device_part else None
    try:
        if as_json:
            import contextlib
            import io

            with contextlib.redirect_stdout(io.StringIO()):
                banks = get_pin_banks(device_part, pins) if device_part else {}
        else:
            banks = get_pin_banks(device_part, pins) if device_part else {}
    except SystemExit:
        msg = "pin bank query failed (HqFPGA not configured or dv.setup failed)"
        if as_json:
            print(json.dumps({"device": device_part, "error": msg}, ensure_ascii=False))
        else:
            print(f"Error: {msg}")
        sys.exit(1)
    except (ValueError, RuntimeError) as exc:
        if as_json:
            print(json.dumps({"device": device_part, "error": str(exc)}, ensure_ascii=False))
        else:
            print(f"Error: {exc}")
        sys.exit(1)

    if as_json:
        print(json.dumps({"device": device_part, "banks": banks}, ensure_ascii=False, indent=2))
    else:
        missing = [p for p, b in banks.items() if not b]
        for p in missing:
            print(
                f"Error: no bank reported for pin {p} (check the pin name against the device package)."
            )
        if not missing:
            if len(pins) == 1:
                print(f"Bank: {banks[pins[0]]}")
            else:
                for p in pins:
                    print(f"{p}: {banks[p]}")
    if any(not b for b in banks.values()):
        sys.exit(1)


def cmd_simlib(args):
    """Compile XiST simulation library."""
    from .simlib import run_simlib

    hqfpga_root = None
    if args:
        hqfpga_root = args[0]
    run_simlib(hqfpga_root)


def cmd_build():
    """Interactive build selection."""
    from . import build_selector

    build_selector.run_build_selector()


def cmd_gui(args):
    """Launch hqfpga GUI (hqui)."""
    version = launcher.require_hqfpga_version()
    launcher.launch_tool(version, "hqui", args)


def _quiet_filter_output(text: str) -> list:
    """Quiet-mode filter for hqfpga output: strip the startup banner
    (everything before the first 'Info:' line) and all 'Info:' lines,
    keeping only command results and warnings/errors."""
    lines = []
    seen_first_info = False
    for line in text.splitlines():
        if not seen_first_info:
            if line.startswith("Info:"):
                seen_first_info = True
            else:
                continue
        if line.startswith("Info:"):
            continue
        if line.strip():
            lines.append(line)
    return lines


def _run_hqfpga_cmd(version: dict, tool_args: list, quiet: bool) -> None:
    """Run 'hqfpga -cmd ...' for inline (-e) commands. Without -q, stream
    output as-is; with -q, capture output and print only the filtered result."""
    if not quiet:
        launcher.launch_tool(version, "hqfpga", tool_args)
        return
    exe_path = version["hqfpga_path"]
    proc = subprocess.run(
        [exe_path] + tool_args,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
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
    src = first[len(marker) :].strip()
    if not src or not os.path.isfile(src):
        return
    try:
        if os.path.getmtime(src) > os.path.getmtime(tcl_path):
            print(
                f"Warning: {os.path.basename(tcl_path)} is older than its source project "
                f"{os.path.basename(src)} — regenerate with hqbuddy -flow so project "
                f"changes (added files/constraints) take effect.",
                flush=True,
            )
    except OSError:
        pass


def cmd_launch_cmd(args):
    """Launch hqfpga CLI: interactively (no args), with a TCL script,
    or with an inline command string via '-e'.

    '-q' (quiet) is only supported with '-e': it filters the banner and
    all 'Info:' lines from the output."""
    from .flow import TCL_DIR, existing_script

    version = launcher.require_hqfpga_version()

    if args and args[0] == "-e":
        # Inline command: write to a temp TCL file and run it.
        # '-q' may appear anywhere after -e.
        quiet = "-q" in args[1:]
        command = " ".join(a for a in args[1:] if a != "-q").strip()
        if not command:
            print("Error: -cmd -e requires a TCL command string")
            sys.exit(1)
        fd, tmp = tempfile.mkstemp(suffix=".tcl", prefix="hqbuddy_cmd_")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(command + "\n")
            _run_hqfpga_cmd(version, ["-cmd", tmp], quiet)
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        return

    if args and args[0].lower().endswith(".tcl"):
        path = args[0]
        if not os.path.dirname(path) and (
            path.lower() == "run_hqprj.tcl" or not os.path.isfile(path)
        ):
            path = existing_script(os.getcwd(), path)
        if os.path.basename(os.path.abspath(os.path.dirname(path))).lower() == TCL_DIR:
            from .flow import _run_hqfpga

            path = os.path.abspath(path)
            _warn_stale_flow_tcl(path)
            _run_hqfpga(version["hqfpga_path"], path, os.path.dirname(path), args[1:])
            return
        args = [path, *args[1:]]
    if args and args[0].lower().endswith(".tcl") and os.path.isfile(args[0]):
        _warn_stale_flow_tcl(args[0])

    tool_args = ["-cmd"] + args if args else []
    launcher.launch_tool(version, "hqfpga", tool_args)


def cmd_dl(args):
    """Download FPGA bitstreams: GUI picker (no args) or hqdnload passthrough."""
    version = launcher.require_hqfpga_version()

    if args:
        # Passthrough to hqdnload (e.g. -dl -f <file>), auto-deriving
        # -family from the bitstream header when the user did not give one.
        if "-family" not in args:
            from .downloader import derive_family_for_bit

            for a in args:
                if a.lower().endswith(".bin") and os.path.isfile(a):
                    fam = derive_family_for_bit(a)
                    if fam:
                        print(f"[i] bitstream device -> -family {fam}")
                        args = ["-family", fam] + list(args)
                    break
        launcher.launch_tool(version, "hqdnload", list(args))
        return

    # No args: spawn the GUI downloader detached so the terminal is not blocked
    cable = version.get("cable_path")
    if not version.get("has_cable") or not os.path.isfile(cable):
        print("Error: cable.exe not found in this HqFpga installation.")
        sys.exit(1)
    from . import downloader

    downloader.spawn_gui_detached()
    print("Downloader GUI launched (detached).")


def cmd_dl_gui():
    """Internal entry: run the downloader GUI in-process (spawned by -dl)."""
    version = launcher.require_hqfpga_version()
    cable = version.get("cable_path")
    if not version.get("has_cable") or not os.path.isfile(cable):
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
    if "--sealion" in args:
        model = None
        for i, a in enumerate(args):
            if a == "--model" and i + 1 < len(args):
                model = args[i + 1]
                break
        if model:
            import re

            cable = version.get("cable_path")
            if not cable or not os.path.isfile(cable):
                print("Error: cable.exe not found in this HqFpga installation.")
                sys.exit(1)
            try:
                r = subprocess.run(
                    [cable, "--detect_model"],
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=60,
                )
            except subprocess.TimeoutExpired:
                print(
                    "Error: cable.exe --detect_model timed out (60s) - is the board/JTAG connected?"
                )
                sys.exit(1)
            m = re.search(r"Device Model\s*:\s*(\S+)", r.stdout or "")
            detected = m.group(1) if m else None
            if detected and detected != model:
                print(f"Error: --model {model} does not match the actual board model {detected}!")
                print(
                    "       Downloading with the wrong model programs another bitstream into this board (cable does not verify the model),"
                )
                print(
                    f"       subsequent LA triggers/waveform captures will all be wrong. Use --model {detected} instead."
                )
                sys.exit(1)
            if detected:
                print(f"[OK] board model verified: {detected}")
    from . import jtag

    with jtag.jtag_lock(version, "-cable"):
        if any(
            a.split("=", 1)[0] in ("--sealion", "--svf", "--initFPGA", "--tcl", "--cmd")
            for a in args
        ):
            jtag.combined_program_record(clear=True)
        launcher.launch_tool(version, "cable", args)


def _ensure_console_utf8():
    """Configure Windows console/stderr/stdout for UTF-8 output."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
    except Exception:
        pass
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _dispatch(args: list[str]) -> None:
    """Dispatch parsed command lines after help interception."""
    first = args[0]

    # Handle file association: first arg is a .hqprj file path
    if not first.startswith("-") and first.lower().endswith(".hqprj") and os.path.isfile(first):
        cmd_gui([first])
        return

    # Unified SoC command family.
    if first == "-soc":
        from .soc.cli import soc_main

        raise SystemExit(soc_main(args[1:]))

    # Explicit HqFPGA GUI launch
    if first == "-hqui":
        cmd_gui(args[1:])
        return

    if first in ("-xpn", "-xpn2bin", "-eco"):
        from .xpn import run

        run(first, args[1:])
        return

    if first == "-vcd":
        from .vcd import run

        run(args[1:])
        return

    if first == "-wave":
        from .wave import run

        run(args[1:])
        return

    if first == "-insight_x":
        from .insight_x import run

        run(args[1:])
        return

    if first == "-fsm":
        from .fsm import run

        return run(args[1:])

    if first == "-rtl":
        from .rtl import run

        return run(args[1:])

    # Version
    if first == "-v":
        show_version()
        return

    # Root path
    if first == "-root":
        selection = launcher.resolve_selection(config.load_config())
        version = selection.get("version")
        if version:
            print(version["path"])
            return
        print(
            "Error: " + selection.get("message", "No HqFpga installation found."), file=sys.stderr
        )
        if selection.get("next"):
            print("Next: " + selection["next"], file=sys.stderr)
        raise SystemExit(3)

    # Build selector
    if first == "-build_sel":
        cmd_build()
        return

    # Clean
    if first == "-clean":
        force = "-force" in args or "-f" in args
        cmd_clean(force)
        return

    # New project
    if first in (
        "-prj",
        "-new_prj",
        "-add",
        "-remove",
        "-disable",
        "-enable",
        "-set_top",
        "-refresh_time",
    ):
        cmd_project(first, args[1:])
        return

    # Full FPGA implementation flow
    if first == "-native":
        from .native import command

        command(args[1:])
        return

    if first == "-build":
        cmd_build_fpga(args[1:])
        return

    # Eval-board power management chip over UART
    if first == "-pmic":
        from .pmic import run_pmic

        run_pmic(args[1:])
        return

    # Official website document/attachment catalog + download
    if first in ("-doclist", "-docget"):
        from .docdl import cmd_doc

        cmd_doc([first[1:]] + args[1:])
        return

    # Third-party EDIF netlist -> Verilog
    if first == "-edf2v":
        cmd_edf2v(args[1:])
        return

    # Third-party netlist P&R + bitgen
    if first == "-netlist_build":
        cmd_netlist_build(args[1:])
        return

    # Copy project to a new directory (rewrite FILE paths)
    if first == "-copy_prj":
        cmd_copy_prj(args[1:])
        return

    # Project health check
    if first == "-doctor":
        from .doctor import run_doctor

        run_doctor(args[1:])
        return

    # Synthesis option overrides
    if first == "-synopt":
        from .synopt import run_synopt

        run_synopt(args[1:])
        return

    # Pin planning helper
    if first == "-pinplan":
        from .pinplan import run_pinplan

        run_pinplan(args[1:])
        return

    # Pin location map on the die IO rows / package (HTML)
    if first == "-io":
        from .ioexplorer import run_io

        run_io(args[1:])
        return

    if first == "-ddrcheck":
        from .ddrreport import run_ddrcheck

        run_ddrcheck(args[1:])
        return

    if first == "-pinmap":
        from .pinmap import run_pinmap

        run_pinmap(args[1:])
        return

    # Pin table exchange: UPC <-> CSV
    if first == "-pin2csv":
        from .pincsv import run_pin2csv

        run_pin2csv(args[1:])
        return

    if first == "-csv2upc":
        from .pincsv import run_csv2upc

        run_csv2upc(args[1:])
        return

    # Xilinx UCF -> UPC migration (vendor ucf2upc wrapper)
    if first == "-ucf2upc":
        from .pincsv import run_ucf2upc

        run_ucf2upc(args[1:])
        return

    # Auto-generate SDC from elaborated design
    if first == "-autosdc":
        from .autosdc import run_autosdc

        run_autosdc(args[1:])
        return

    # Pre-implementation design analysis (synthesize once, report family)
    if first == "-analyze":
        from .analyze import run_analyze

        run_analyze(args[1:])
        return

    # Out-of-context synthesis: one Verilog netlist, no IO buffer inserted
    if first == "-ooc":
        from .ooc import run_ooc

        run_ooc(args[1:])
        return

    # Bitstream header info (pure python, no hqfpga session)
    if first == "-bitinfo":
        from .bitinfo import run_bitinfo

        run_bitinfo(args[1:])
        return

    # IP manual locator (ipdepot UG*.pdf)
    if first == "-ipdoc":
        from .ipdoc import run_ipdoc

        run_ipdoc(args[1:])
        return

    # Gate-level timing simulation (SDF annotate via ModelSim)
    if first == "-gatesim":
        from .gatesim import run_gatesim

        run_gatesim(args[1:])
        return

    # Resident hqfpga session (eval-server channel)
    if first == "-serv":
        from .serv import run_serv

        run_serv(args[1:])
        return

    # Regression suite
    if first == "-regression":
        from .regression import run_regression

        run_regression(args[1:])
        return

    # Multi-seed P&R sweep (unified hq_opt workspace)
    if first == "-seed_sweep":
        from .opt import command_seed_sweep

        sys.exit(command_seed_sweep(args[1:]))

    # Unified optimization workspace inspection/selection/cleanup
    if first == "-opt":
        from .opt import command_opt

        sys.exit(command_opt(args[1:]))

    # Config management
    if first == "-cfg":
        from .cli.config_cmd import run_cfg

        code = run_cfg(args[1:])
        if code:
            raise SystemExit(code)
        return

    # Filelist
    if first == "-filelist":
        cmd_filelist(args[1:])
        return

    # Flow
    if first == "-flow":
        cmd_flow(args[1:])
        return

    # Reverse-update .hqprj from a -flow TCL
    if first == "-sync_prj":
        cmd_sync_prj(args[1:])
        return

    # Routing heatmap viewer JSON from routed XPN
    if first == "-heatmap":
        cmd_heatmap(args[1:])
        return

    # ChipEditor floorplan viewer from XPN
    if first == "-floorplan":
        cmd_floorplan(args[1:])
        return

    # rtviewer routing viewer from routed XPN
    if first == "-routing":
        cmd_routing(args[1:])
        return

    # Clock-domain SLICE FF location extraction
    if first == "-ffloc":
        cmd_ffloc(args[1:])
        return

    # Native device reports ('udev.*), no design needed
    if first == "-udev":
        cmd_udev(args[1:])
        return

    # Device
    if first == "-get_device":
        cmd_get_device(args[1:])
        return

    if first == "-set_device":
        cmd_set_device(args[1:])
        return

    if first == "-get_pin_bank":
        cmd_get_pin_bank(args[1:])
        return

    # IP generation
    if first == "-ipgen":
        hqip_arg = None
        lang = "chs"
        i = 1
        while i < len(args):
            if args[i] == "-lang" and i + 1 < len(args):
                lang = args[i + 1]
                i += 2
            elif args[i] == "-lang":
                print("Error: -lang requires a value")
                sys.exit(1)
            elif not args[i].startswith("-") and hqip_arg is None:
                hqip_arg = args[i]
                i += 1
            else:
                print(f"Error: unknown -ipgen argument: {args[i]}")
                sys.exit(1)
        from .ipgen import run_ipgen

        sys.exit(run_ipgen(hqip_arg, lang))

    # Update all IP netlists for project
    if first == "-update_ip":
        cmd_update_ip(args[1:])
        return

    # Simlib
    if first == "-simlib":
        cmd_simlib(args[1:])
        return

    # HDL encryption
    if first == "-encrypt":
        from .encrypt import run_encrypt

        run_encrypt(args[1:])
        return

    # Generate default .hqip from IP meta XML
    if first == "-gen_hqip":
        from .hqip_gen import run_gen_hqip

        run_gen_hqip(args[1:])
        return

    # Cmd
    if first == "-cmd":
        cmd_launch_cmd(args[1:])
        return

    # Downloader
    if first == "-dl":
        cmd_dl(args[1:])
        return

    # Downloader GUI, in-process (internal: spawned detached by -dl)
    if first == "-dl_gui":
        cmd_dl_gui()
        return

    # Cable
    if first == "-cable":
        cmd_cable(args[1:])
        return

    # HqInsight
    if first == "-insight":
        from .insight import run_insight

        run_insight(args[1:])
        return

    # Main-flow report digest
    if first == "-status":
        from .report import run_report

        run_report(["status", *args[1:]])
        return
    if first == "-report":
        from .report import run_report

        run_report(args[1:])
        return

    print(f"Error: unknown option: {first}")
    show_help()
    sys.exit(1)


def _version_notice(args: list[str]) -> None:
    """Announce an installed version once without changing command output."""
    if not getattr(sys, "frozen", False) or sys.stderr is None:
        return
    if "--json" in args or args[:1] in (["-v"], ["--version"], ["-dl_gui"], ["-vcd"]):
        return
    directory = config.get_config_dir()
    if os.path.normcase(os.path.dirname(sys.executable)) != os.path.normcase(directory):
        return
    try:
        notices = os.path.join(directory, ".notices")
        os.makedirs(notices, exist_ok=True)
        # Exclusive creation lets concurrent agent invocations claim the notice once.
        with open(os.path.join(notices, __version__), "x", encoding="utf-8"):
            print(f"[hqbuddy] Version {__version__} is now active.", file=sys.stderr)
    except OSError:
        pass


def main():
    """Main entry point with early help routing and config error handling."""
    _ensure_console_utf8()
    from .cli.help import route_help

    args = sys.argv[1:]
    try:
        request = route_help(args)
        if request is not None:
            rc, text = request
            stream = sys.stdout if rc == 0 else sys.stderr
            stream.write(text)
            stream.flush()
            if rc:
                raise SystemExit(rc)
            return
        _version_notice(args)
        _dispatch(args)
    except config.ConfigError as exc:
        print("Error: " + str(exc), file=sys.stderr)
        print("Next: hqbuddy -cfg edit", file=sys.stderr)
        raise SystemExit(4)
    except KeyboardInterrupt:
        print("Error: interrupted", file=sys.stderr)
        raise SystemExit(130)
    except SystemExit:
        raise
    except Exception as exc:  # pragma: no cover - defensive wrapper
        print(f"Error: unexpected failure ({type(exc).__name__}: {exc})", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    raise SystemExit(main())
