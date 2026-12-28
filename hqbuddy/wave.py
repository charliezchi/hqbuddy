"""Host the installed HQWave in an independent process."""

import argparse
import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import launcher

PATTERNS = ("*.vcd", "hqins_run/hq_import/*.vcd", "hqins_x/run_*/capture_*/signals.vcd")


def selection(paths, pick=False):
    files = []
    root = Path.cwd()
    for item in paths:
        p = Path(item).resolve()
        if p.is_file() and p.suffix.lower() == ".vcd":
            files.append(p)
            root = files[0].parent
        elif len(paths) == 1 and (p.is_dir() or (p.is_file() and p.suffix.lower() == ".hqprj")):
            root = p if p.is_dir() else p.parent
        else:
            raise ValueError(
                f"Specify an existing VCD file, or a single project or directory. Got {item}"
            )
    if pick and files:
        raise ValueError("--pick only accepts a project or directory.")
    return dict(root=str(root), files=list(map(str, files)), pick=pick, patterns=PATTERNS)


# Frozen hqbuddy loads a different python3.dll. Start the vendor's CPython
# in a clean process. No filenames are interpolated into PowerShell.
_HOST = r"""
$ErrorActionPreference = 'Stop'
$i = [Environment]::CurrentDirectory
$env:PATH = "$i;$i\lib;$i\lib\PyQt5\Qt5\bin;$env:PATH"
$env:QT_PLUGIN_PATH = "$i\lib\PyQt5\Qt5\plugins"
Add-Type @'
using System;
using System.Runtime.InteropServices;
public class WaveHost {
    [DllImport("python36.dll", CallingConvention=CallingConvention.Cdecl)]
    public static extern void Py_SetPath(IntPtr path);
    [DllImport("python36.dll", CallingConvention=CallingConvention.Cdecl)]
    public static extern void Py_Initialize();
    [DllImport("python36.dll", CallingConvention=CallingConvention.Cdecl)]
    public static extern int PyRun_SimpleString(byte[] text);
}
'@
[WaveHost]::Py_SetPath([Runtime.InteropServices.Marshal]::StringToHGlobalUni("$i\lib\library.zip;$i\lib"))
[WaveHost]::Py_Initialize()
$stream = New-Object IO.MemoryStream
[Console]::OpenStandardInput().CopyTo($stream)
$stream.WriteByte(0)
exit [WaveHost]::PyRun_SimpleString($stream.ToArray())
"""


def launch(version, options):
    home = Path(version["path"]) / "build/HqInsight/instrumentor"
    for part in ("python36.dll", "lib/hqwave2/hqwave_manager.pyc", "lib/library.zip"):
        if not (home / part).is_file():
            raise ValueError(
                f"Missing HQWave runtime component {home / part}; switch the HqFPGA version."
            )
    host = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    viewer = Path(__file__).resolve().parents[1] / "templates/hqwave.py"
    with tempfile.TemporaryDirectory(prefix="hqwave_") as folder:
        ready = Path(folder) / "ready"
        options["ready"] = str(ready)
        code = "options = " + ascii(options) + "\n" + viewer.read_text(encoding="utf-8-sig")
        # PyInstaller changes the process DLL search directory. Inheriting it
        # pins the onefile extraction folder until the viewer is closed.
        bundle = getattr(sys, "_MEIPASS", None)
        if bundle:
            ctypes.windll.kernel32.SetDllDirectoryW(None)
        try:
            proc = subprocess.Popen(
                [host, "-NoProfile", "-NonInteractive", "-Command", _HOST],
                cwd=home,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        finally:
            if bundle:
                ctypes.windll.kernel32.SetDllDirectoryW(bundle)
        try:
            with proc.stdin:
                proc.stdin.write(code.encode())
        except BrokenPipeError:
            pass
        deadline = time.monotonic() + 30
        while not ready.exists() and proc.poll() is None:
            if time.monotonic() > deadline:
                proc.terminate()
                proc.wait()
                raise ValueError(
                    "HQWave startup timed out; check the installation and waveform size."
                )
            time.sleep(0.05)
        if not ready.exists():
            log = Path(folder) / "error"
            detail = (
                log.read_text(encoding="utf8")[-1000:]
                if log.exists()
                else f"exit code {proc.returncode}"
            )
            raise ValueError(f"HQWave failed to start. {detail}")
        return json.loads(ready.read_text(encoding="utf8"))


HELP_TEXT = """Usage: hqbuddy -wave [--pick] [project.hqprj | directory | file.vcd ...]
Opens the latest waveform by default; --pick selects files manually. Multiple VCD files can be opened at once.
Exits non-zero when none of the requested files can be opened.
Window shortcuts    Ctrl+O Add file    Ctrl+L Open latest    F5 Reload    Ctrl+W Close current tab"""


def help_text() -> str:
    return HELP_TEXT + "\n"


def run(args):
    text = HELP_TEXT
    if "-h" in args or "--help" in args:
        print(text)
        return
    parser = argparse.ArgumentParser(
        prog="hqbuddy -wave",
        formatter_class=lambda prog: argparse.HelpFormatter(prog, width=100),
        allow_abbrev=False,
    )
    parser.add_argument("paths", nargs="*")
    parser.add_argument("--pick", action="store_true")
    opts, unknown = parser.parse_known_intermixed_args(args)
    if unknown:
        sys.exit(f"Error: Unknown option {unknown[0]}\n{text}")
    try:
        options = selection(opts.paths, opts.pick)
        opened = launch(launcher.require_hqfpga_version(), options)
    except (ValueError, OSError) as exc:
        sys.exit(f"Error: {exc}")
    if options["files"] and not opened:
        sys.exit("Error: HQWave did not open any requested VCD file.")
    print("[OK] HQWave launched", *(opened or ["Please select a VCD file."]))
