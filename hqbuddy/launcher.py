"""Launch HqFpga tools and resolve the selected installation."""

import os
import subprocess
import sys
import tempfile

from . import config, scanner
from .utils import wait_process


def side_log_dir() -> str:
    """Fixed directory for internal side-session hqfpga logs.

    Without -outdir hqfpga writes hqfpga.log into the user's cwd for wrapped
    side sessions (doctor/udev/device/pincsv/...), which polluted every
    project the tool touched.
    """
    d = os.path.join(tempfile.gettempdir(), "hqbuddy", "hq_logs")
    os.makedirs(d, exist_ok=True)
    return d


def side_session_cmd(hqfpga_path: str, tcl_path: str) -> list:
    """Command line for internal side sessions.

    The session log goes to %TEMP%/hqbuddy/hq_logs/hqfpga.log instead of the
    user's cwd.  Only for capture-and-parse sessions; product flows (-build,
    -flow, -cmd passthrough) keep native cwd semantics.
    """
    return [hqfpga_path, "-outdir", side_log_dir(), "-log", "hqfpga.log", "-cmd", tcl_path]


def resolve_selection(cfg: dict | None = None) -> dict:
    """Return the full unified selection result for the current configuration."""
    return scanner.resolve_selection(cfg)


def resolve_hqfpga_version(cfg: dict | None = None) -> dict | None:
    """Resolve the selected installation version dict, or None when unavailable."""
    if cfg is None:
        cfg = config.load_config()
    return scanner.resolve_selected_version(cfg)


def resolve_hqfpga_root() -> str | None:
    """Resolve the selected HqFpga install root path."""
    v = resolve_hqfpga_version()
    return v["path"] if v else None


def selection_error() -> tuple[str, str]:
    """Return ``(message, next)`` for the currently failing selection."""
    try:
        selection = scanner.resolve_selection(config.load_config())
    except config.ConfigError as exc:
        return str(exc), "hqbuddy -cfg edit"
    return (
        selection.get("message") or "No HqFpga installation found.",
        selection.get("next") or "hqbuddy -cfg scan",
    )


def die_no_versions() -> None:
    """Print the standard selection failure and exit non-zero."""
    message, next_step = selection_error()
    print("Error: " + message, file=sys.stderr)
    if next_step:
        print("Next: " + next_step, file=sys.stderr)
    sys.exit(1)


def require_hqfpga_version() -> dict:
    """resolve_hqfpga_version() or exit with the standard error."""
    version = resolve_hqfpga_version()
    if not version:
        die_no_versions()
    return version


def launch_tool(version: dict, tool: str, extra_args: list) -> None:
    """Launch hqfpga, hqui, hqdnload, or cable for a given version.

    Args:
        version: Version dict from scanner.
        tool: 'hqfpga', 'hqui', 'hqdnload', or 'cable'.
        extra_args: Additional command-line arguments to pass to the tool.
    """
    tool_key = f"{tool}_path"
    has_key = f"has_{tool}"

    if tool_key not in version:
        print(f"Error: Unknown tool '{tool}'", file=sys.stderr)
        sys.exit(1)

    if not version.get(has_key, False):
        print(f"Error: {tool}.exe not found in {version['path']}", file=sys.stderr)
        sys.exit(1)

    exe_path = version[tool_key]
    if not os.path.exists(exe_path):
        print(f"Error: Executable not found: {exe_path}", file=sys.stderr)
        sys.exit(1)

    cmd = [exe_path] + extra_args

    try:
        if tool in ("hqui", "hqdnload"):
            # Electron can reattach to the parent's console after DETACHED_PROCESS.
            # Give HQUI a hidden console and explicit NUL handles instead.
            if tool == "hqui":
                subprocess.Popen(
                    cmd,
                    creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                )
            else:
                creationflags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
                subprocess.Popen(cmd, creationflags=creationflags, close_fds=True)
            print(f"Launched {tool} v{version['semver']} (build {version['build']})")
        else:
            # CLI tool: run in foreground, inherit stdin/stdout/stderr
            proc = subprocess.Popen(cmd)
            wait_process(proc)
    except Exception as e:
        print(f"Error launching {tool}: {e}", file=sys.stderr)
        sys.exit(1)
