"""Host the installed HQWave in an independent process."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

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
            raise ValueError(f"请指定已有的 VCD 文件，或单个工程、目录。收到 {item}")
    if pick and files:
        raise ValueError("--pick 仅接受工程或目录。")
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
            raise ValueError(f"缺少 HQWave 运行组件 {home / part}，请切换 HqFPGA 版本。")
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
            proc = subprocess.Popen([host, "-NoProfile", "-NonInteractive", "-Command", _HOST],
                                    cwd=home, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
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
                raise ValueError("HQWave 启动超时，请检查安装及波形大小。")
            time.sleep(0.05)
        if not ready.exists():
            log = Path(folder) / "error"
            detail = log.read_text(encoding="utf8")[-1000:] if log.exists() else f"退出码 {proc.returncode}"
            raise ValueError(f"HQWave 启动失败。{detail}")
        return json.loads(ready.read_text(encoding="utf8"))


def run(args):
    help_text = """Usage: hqbuddy -wave [--pick] [工程.hqprj | 目录 | 文件.vcd ...]
默认打开最新波形，--pick 手动选择文件。可一次打开多个 VCD。
窗口快捷键    Ctrl+O 添加文件    Ctrl+L 打开最新    F5 重载    Ctrl+W 关闭当前页"""
    if "-h" in args or "--help" in args:
        print(help_text)
        return
    parser = argparse.ArgumentParser(prog="hqbuddy -wave", allow_abbrev=False)
    parser.add_argument("paths", nargs="*")
    parser.add_argument("--pick", action="store_true")
    opts, unknown = parser.parse_known_intermixed_args(args)
    if unknown:
        sys.exit(f"Error: 无法识别选项 {unknown[0]}\n{help_text}")
    try:
        options = selection(opts.paths, opts.pick)
        opened = launch(launcher.require_hqfpga_version(), options)
    except (ValueError, OSError) as exc:
        sys.exit(f"Error: {exc}")
    print("[OK] HQWave 已启动", *(opened or ["请选择 VCD 文件。"]))
