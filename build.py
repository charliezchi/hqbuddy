#!/usr/bin/env python3
"""Build script for HqBuddy.

Usage:
    python build.py [--force]

Cleans build artifacts, builds hqbuddy.exe with PyInstaller,
copies it to %APPDATA%\\hqbuddy\\, registers it to the user PATH,
and installs the hqfpga and ipcreator skills to Kimi Code (~/.kimi-code/skills/),
Claude Code (~/.claude/skills/), OpenCode (~/.config/opencode/skills/),
ZCode (~/.zcode/skills/) and Codex (~/.agents/skills/).
"""

import argparse
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PROXY_DIR = os.path.join(os.environ.get("APPDATA", ""), "hqbuddy")

# ANSI colors (supported by Windows 10+ terminals)
CYAN = "\033[36m"
GREEN = "\033[32m"
RED = "\033[31m"
YELLOW = "\033[33m"
RESET = "\033[0m"


def info(msg):
    print(f"{CYAN}{msg}{RESET}")


def ok(msg):
    print(f"{GREEN}{msg}{RESET}")


def fail(msg):
    print(f"{RED}{msg}{RESET}")
    sys.exit(1)


def _remove(path):
    """Remove a file or directory if it exists."""
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
    elif os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass


def clean():
    info("Cleaning build artifacts and temporary files...")
    print()

    targets = [
        ("*.log", "log files"),
        ("*.dump", "dump files"),
        ("dist", "dist/"),
        ("build", "build/"),
        ("*.spec", "spec files"),
        ("_build_entry.py", "_build_entry.py"),
    ]

    for pattern, label in targets:
        matched = glob.glob(os.path.join(SCRIPT_DIR, pattern))
        if matched:
            for p in matched:
                _remove(p)
            ok(f"  [OK] Removed {label}")

    print()
    ok("Done.")


def _run(cmd, **kwargs):
    return subprocess.run(cmd, cwd=SCRIPT_DIR, **kwargs)


def _pyinstaller_command(entry_file: str, sep: str) -> list[str]:
    """Build the PyInstaller command, collecting modules loaded by the dispatch table."""
    return [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onefile",
        "--name",
        "hqbuddy",
        "--collect-submodules",
        "hqbuddy",
        "--add-data",
        f"templates{sep}templates",
        entry_file,
    ]


def build():
    info("========================================")
    info("  Building hqbuddy.exe")
    info("========================================")
    print()

    # Check Python (we are running on it, but verify subprocess works)
    try:
        subprocess.run(
            [sys.executable, "--version"],
            check=True,
            capture_output=True,
        )
    except (OSError, subprocess.CalledProcessError):
        fail("[FAIL] Python is not available.")

    # Check / install PyInstaller
    print("Checking PyInstaller...")
    r = _run([sys.executable, "-m", "PyInstaller", "--version"], capture_output=True, text=True)
    if r.returncode == 0:
        print(f"PyInstaller {r.stdout.strip()}")
    else:
        print("PyInstaller not found. Installing...")
        r = _run([sys.executable, "-m", "pip", "install", "pyinstaller"])
        if r.returncode != 0:
            fail("[FAIL] Failed to install PyInstaller.")

    # Create temporary entry point
    print()
    print("Preparing build entry point...")
    entry_file = os.path.join(SCRIPT_DIR, "_build_entry.py")
    with open(entry_file, "w", encoding="utf-8") as f:
        f.write("from hqbuddy.__main__ import main\nmain()\n")

    # Clean previous build artifacts
    print("Cleaning previous build artifacts...")
    for item in ("dist", "build", "hqbuddy.spec"):
        _remove(os.path.join(SCRIPT_DIR, item))

    # Build
    print()
    print("Building hqbuddy.exe...")
    sep = ";" if os.name == "nt" else ":"
    cmd = _pyinstaller_command(entry_file, sep)
    r = _run(cmd)
    if r.returncode != 0:
        print()
        _remove(entry_file)
        fail("[FAIL] Build failed.")

    # Install both copies from the fresh build, even if the project copy is busy.
    src = Path(SCRIPT_DIR) / "dist" / "hqbuddy.exe"
    try:
        _publish(src, Path(SCRIPT_DIR))
        register(src)
    except OSError as exc:
        fail(f"[FAIL] Cannot install hqbuddy.exe: {exc}")
    finally:
        _remove(entry_file)

    # Clean temporary files
    _remove(os.path.join(SCRIPT_DIR, "dist"))
    _remove(os.path.join(SCRIPT_DIR, "build"))
    _remove(os.path.join(SCRIPT_DIR, "hqbuddy.spec"))
    ok("[OK] Cleaned temporary files.")

    print()
    ok("========================================")
    ok("  Build Complete")
    ok("========================================")
    print()


def _replace_pending(directory: Path) -> bool:
    # All retries consume the same slot. An older worker can never restore
    # its original build after a newer build has published to this slot.
    pending = directory / "hqbuddy.pending.exe"
    target = directory / "hqbuddy.exe"
    try:
        os.replace(pending, target)
    except FileNotFoundError:
        if pending.exists() or not target.is_file():
            raise
        # Another worker already installed the pending file.
    except PermissionError as exc:
        if getattr(exc, "winerror", None) not in (5, 32, 33) or not target.is_file():
            raise
        if not os.access(target, os.W_OK):
            raise
        return False
    return True


def _wait_for_release(directory: Path) -> int:
    deadline = time.monotonic() + 24 * 60 * 60
    try:
        while not _replace_pending(directory):
            if time.monotonic() >= deadline:
                print("[FAIL] Timed out after 24 hours. Pending executable retained.")
                return 1
            time.sleep(2)
    except OSError as exc:
        print(f"[FAIL] Update failed: {exc}")
        return 1
    print(f"[OK] Update completed at {time.strftime('%Y-%m-%d %H:%M:%S')}")
    return 0


def _publish(source: Path, directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    pending = directory / "hqbuddy.pending.exe"
    with tempfile.NamedTemporaryFile(dir=directory, prefix="hqbuddy-", delete=False) as f:
        stage = Path(f.name)
    try:
        shutil.copy2(source, stage)
        os.replace(stage, pending)
    finally:
        stage.unlink(missing_ok=True)
    if _replace_pending(directory):
        ok(f"[OK] Installed {directory / 'hqbuddy.exe'}")
        return

    log = directory / "hqbuddy-update.log"
    with log.open("a", encoding="utf-8") as output:
        subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-X",
                "utf8",
                os.path.abspath(__file__),
                "--apply-pending",
                str(directory),
            ],
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
            close_fds=True,
        )
    print(
        f"[PENDING] {directory / 'hqbuddy.exe'} is busy. Retrying in the background "
        f"every 2 seconds for up to 24 hours. Log: {log}"
    )


def _get_user_path():
    """Read the persistent user PATH from the registry (Windows)."""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as key:
            value, _ = winreg.QueryValueEx(key, "Path")
            return value
    except OSError:
        return ""


def _set_user_path(value):
    """Write the persistent user PATH to the registry (Windows)."""
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment", 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ, value)
    # Notify running apps that the environment changed
    try:
        import ctypes

        ctypes.windll.user32.SendMessageTimeoutW(
            0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000, None
        )
    except Exception:
        pass


def register(source: Path | None = None) -> None:
    info("Registering hqbuddy to user PATH...")
    _publish(source or Path(SCRIPT_DIR) / "hqbuddy.exe", Path(PROXY_DIR))

    if os.name != "nt":
        print("[WARN] Automatic PATH registration is only supported on Windows.")
        print("       Please add the following path to your PATH manually:")
        print(f"       {PROXY_DIR}")
        return

    user_path = _get_user_path()
    path_parts = [p for p in user_path.split(";") if p.strip()]

    def _same_dir(entry: str) -> bool:
        # REG_EXPAND_SZ values come back unexpanded; tolerate %VAR%,
        # quotes and trailing slashes so duplicates are not appended
        p = os.path.normpath(os.path.expandvars(entry.strip().strip('"').rstrip("\\/")))
        return os.path.normcase(p) == os.path.normcase(os.path.normpath(PROXY_DIR))

    if any(_same_dir(p) for p in path_parts):
        ok("[OK] Already in user PATH.")
        return

    new_path = f"{user_path};{PROXY_DIR}" if user_path else PROXY_DIR
    try:
        _set_user_path(new_path)
        ok("[OK] Added to user PATH.")
    except OSError:
        print(f"{YELLOW}[WARN] Failed to update PATH automatically.{RESET}")
        print(f"{YELLOW}       Please add the following path to your PATH manually:{RESET}")
        print(f"{YELLOW}       {PROXY_DIR}{RESET}")
        return

    print()
    info("Please restart your terminal to use 'hqbuddy'.")


def install_skill():
    """Install the hqfpga skill via install_skill.py (non-fatal on failure)."""
    print()
    info("Installing hqfpga skill...")
    r = _run([sys.executable, os.path.join(SCRIPT_DIR, "install_skill.py")])
    if r.returncode != 0:
        print(
            f"{YELLOW}[WARN] Skill installation failed; run "
            f"'python install_skill.py' manually.{RESET}"
        )


def first_run_reminder():
    """After a fresh build, show the unified selection status and -cfg hints."""
    print()
    info("========================================")
    info("  First-run configuration check")
    info("========================================")

    selection = None
    try:
        # Build is launched from the source tree, so the package is importable.
        sys.path.insert(0, SCRIPT_DIR)
        from hqbuddy import config, scanner  # noqa: PLC0415

        selection = scanner.resolve_selection(config.load_config())
    except Exception:
        selection = None

    if selection and selection.get("ok"):
        version = selection.get("version") or {}
        print(
            f"[OK] Selected HqFpga: {version.get('path')} "
            f"({version.get('semver')}, build {version.get('build')})"
        )
        print("     If that is not the installation you want, run:")
        print("       hqbuddy -cfg show")
        print("       hqbuddy -cfg use <path>")
    elif selection is not None:
        print()
        print(f"{YELLOW}[WARN] {selection.get('message', 'No HqFpga installation found.')}{RESET}")
        print("Configure hqbuddy without editing JSON:")
        print("  1) hqbuddy -cfg scan              bounded discovery of installations")
        print("  2) hqbuddy -cfg add <directory>   register a parent or install directory")
        print("  3) hqbuddy -cfg use <path>        optional: pin a specific installation")
        print("  4) hqbuddy -root                  verify the selected root")
    else:
        print("If hqbuddy cannot find your HqFpga, run 'hqbuddy -cfg scan' or")
        print("'hqbuddy -cfg add <directory>', then verify with 'hqbuddy -root'.")
    print()
    info("Next: open a new terminal, then run  hqbuddy -root  (or hqbuddy -build_sel).")
    print()


def _check_installed_version(source: str) -> None:
    exe = Path(PROXY_DIR) / "hqbuddy.exe"
    if not exe.is_file():
        return
    try:
        result = subprocess.run(
            [str(exe.resolve()), "-v"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        fail(f"[FAIL] Cannot query {exe}: {exc}. Use --force to override.")
    installed = result.stdout.strip()
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", installed):
        fail(f"[FAIL] Invalid version from {exe}: {installed!r}. Use --force to override.")
    if tuple(map(int, installed.split("."))) >= tuple(map(int, source.split("."))):
        fail(
            f"[SKIP] Installed hqbuddy {installed} is the same as or newer than source {source}. "
            "Run 'python build.py --force' to overwrite it."
        )


def main(argv: list[str] | None = None) -> None:
    from hqbuddy import __version__

    parser = argparse.ArgumentParser(description="Build and install HqBuddy.", allow_abbrev=False)
    parser.add_argument(
        "--force",
        "-force",
        action="store_true",
        help="Skip the installed version check and allow reinstallation or downgrade.",
    )
    args = parser.parse_args(argv)
    if not args.force:
        _check_installed_version(__version__)
    clean()
    build()
    install_skill()
    first_run_reminder()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--apply-pending":
        raise SystemExit(_wait_for_release(Path(sys.argv[2])))
    main()
