"""Workspace build lock, machine-global JTAG session lock, transaction logs.

Two lock scopes (P0-A7):
- build lock: one per workspace (hqins_run/.build.lock) — serializes
  instrument/implementation runs so two hqbuddy processes cannot interleave
  a rebuild with a capture;
- JTAG lock: shared across current-user hqbuddy processes in %TEMP%.
  The combined runtime holds it across each complete transaction.
  Vendor GUI and external cable processes do not participate.

Stale locks (holder pid no longer alive) are reported and reclaimed.  Every
JTAG transaction gets a session directory with the SVFs played, cable output,
svf.log copy and TDO values for reproduction.
"""

import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime
from threading import local


def _pid_alive(pid: int) -> bool:
    try:
        kernel32 = ctypes.windll.kernel32
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        kernel32.OpenProcess.restype = ctypes.c_void_p
        h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            # Access denied is not evidence that the holder exited.
            return kernel32.GetLastError() != 87  # ERROR_INVALID_PARAMETER
        kernel32.CloseHandle(ctypes.c_void_p(h))
        return True
    except Exception:
        return True  # cannot tell: be conservative, never steal


class Lock:
    def __init__(self, path: str, op: str, command: str | None = None):
        self.path = path
        self.op = op
        self.command = command or op
        self.acquired = False

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        deadline = time.monotonic() + 3
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                pass
            else:
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    json.dump(
                        dict(pid=os.getpid(), op=self.op, command=self.command, time=time.time()),
                        stream,
                    )
                self.acquired = True
                return self
            try:
                with open(self.path, encoding="utf-8") as stream:
                    holder = json.load(stream)
                pid = holder["pid"]
                if type(pid) is not int or not 0 < pid <= 0xFFFFFFFF:
                    raise ValueError("Invalid holder PID")
            except (OSError, ValueError, KeyError, TypeError):
                # Another process can still be publishing the record.
                if time.monotonic() < deadline:
                    time.sleep(0.1)
                    continue
                print(
                    f"Error: {self.op} lock metadata unreadable after 3s: {self.path}. "
                    "Check the owner before retrying."
                )
                sys.exit(1)
            if _pid_alive(pid):
                command = holder.get("command") or holder.get("op") or "unknown"
                try:
                    timestamp = float(holder["time"])
                    start = (
                        datetime.fromtimestamp(timestamp).astimezone().isoformat(timespec="seconds")
                    )
                    age = f"{max(0, time.time() - timestamp):.1f}s"
                except (KeyError, OSError, OverflowError, ValueError, TypeError):
                    start = age = "unknown"
                print(
                    f"Error: {self.op} lock is held: {self.path}. holder pid={pid} "
                    f"command={command} started={start} held={age}. Wait for it to finish."
                )
                sys.exit(1)
            print(
                f"Warning: reclaiming stale {self.op} lock (pid={pid} no longer exists): {self.path}"
            )
            try:
                os.unlink(self.path)
            except OSError:
                pass
            if time.monotonic() >= deadline:
                print(f"Error: cannot reclaim {self.op} lock: {self.path}")
                sys.exit(1)
            time.sleep(0.2)

    def __exit__(self, *exc):
        if self.acquired:
            try:
                os.unlink(self.path)
            except OSError:
                pass
        return False


def build_lock(proj: dict) -> Lock:
    return Lock(os.path.join(proj["hqins_dir"], ".build.lock"), "build")


_jtag_owner = local()


@contextmanager
def jtag_lock(version: dict, command: str | None = None):
    """Serialize the entire transaction, including nested SVF calls."""
    if getattr(_jtag_owner, "held", False):
        yield
        return
    directory = os.path.join(tempfile.gettempdir(), "hqbuddy")
    with Lock(os.path.join(directory, "jtag.lock"), "jtag", command):
        _jtag_owner.held = True
        try:
            yield
        finally:
            _jtag_owner.held = False


def combined_program_record(bin_hash: str | None = None, *, clear: bool = False) -> str | None:
    """Track the last combined FPGA download performed through hqbuddy."""
    path = os.path.join(tempfile.gettempdir(), "hqbuddy", "combined_programmed")
    if clear:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        return None
    if bin_hash is not None:
        with open(path, "w", encoding="ascii") as f:
            f.write(bin_hash)
        return bin_hash
    try:
        with open(path, encoding="ascii") as f:
            return f.read().strip()
    except (OSError, UnicodeError):
        return None


def session_dir(proj: dict, op: str) -> str:
    """Create (or reuse) the transaction log directory for one operation."""
    base = os.path.join(proj["hqins_dir"], "hq_import", "sessions")
    ts = time.strftime("%Y%m%d_%H%M%S")
    path = os.path.join(base, f"{ts}_{op}")
    n = 1
    while os.path.isdir(path):
        n += 1
        path = os.path.join(base, f"{ts}_{op}_{n}")
    os.makedirs(path)
    return path


def _log(session: str | None, name: str, text: str) -> None:
    if not session:
        return
    try:
        with open(
            os.path.join(session, name), "a", encoding="utf-8", errors="replace", newline=""
        ) as f:
            f.write(text.rstrip("\r\n") + "\n")
    except OSError:
        pass


class CablePlaybackError(SystemExit):
    """Nonzero cable exit, distinct from stale data and timeouts."""


class CableTimeout(SystemExit):
    """Playback timed out with an unknown device state."""


def play_svf(
    cable_exe: str,
    svf_path: str,
    out_tdo: str = "366",
    timeout: int = 120,
    session: str | None = None,
    label: str = "play",
) -> list:
    """Play an SVF under the JTAG lock; return Received:TDO values.

    Every play is logged: cable stdout and the shared svf.log are copied into
    the session dir (when provided) so a failed transaction can be replayed
    and inspected.  A svf.log that was not refreshed by THIS play aborts the
    capture — the TDO values would be stale garbage from another process."""
    started = time.time()
    with jtag_lock({"cable_path": cable_exe}, "SVF playback"):
        log_path = os.path.join(os.path.dirname(cable_exe), "svf.log")
        _log(session, "transactions.log", f"=== {label} {time.strftime('%H:%M:%S')} svf={svf_path}")
        try:
            proc = subprocess.run(
                [cable_exe, "--svf", svf_path.replace(os.sep, "/"), "--outTDO", out_tdo, "--debug"],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            _log(session, "transactions.log", f"TIMEOUT after {timeout}s")
            print(
                f"Error: cable.exe timed out playing SVF ({timeout}s)--JTAG connection or board state abnormal."
            )
            print(f"       Session log: {session or '(no session directory)'}")
            raise CableTimeout(1)
        out = (proc.stdout or "") + (proc.stderr or "")
        _log(session, "transactions.log", f"exit={proc.returncode}")
        _log(session, "transactions.log", out)
        _log(session, "cable_output.txt", out)
        if proc.returncode != 0:
            print(f"Error: cable.exe failed to play SVF (code {proc.returncode}).")
            for ln in out.splitlines()[-15:]:
                print("  " + ln)
            raise CablePlaybackError(1)
        try:
            log_mtime = os.path.getmtime(log_path)
        except OSError:
            log_mtime = 0
        if log_mtime < started - 1:
            _log(session, "transactions.log", "SVF LOG STALE")
            print(f"Error: {log_path} was not updated by this play--")
            print(
                "       the cable install directory may be read-only, or another hqbuddy/GUI is using cable concurrently."
            )
            print(
                "       TDO readings are not trustworthy; aborting (check for other users and retry)."
            )
            sys.exit(1)
        try:
            log_txt = open(log_path, "r", encoding="utf-8", errors="replace").read()
        except OSError:
            log_txt = ""
        _log(session, "svf.log", log_txt)
        values = []
        for line in log_txt.splitlines():
            line = line.strip()
            if line.startswith("Received:TDO(") and line.endswith(")"):
                values.append(line[len("Received:TDO(") : -1])
        _log(session, "transactions.log", "TDO: " + " ".join(values))
        # keep a copy of the exact SVF that produced this TDO
        if session:
            try:
                dst = os.path.join(session, os.path.basename(svf_path))
                if os.path.abspath(svf_path) != os.path.abspath(dst):
                    shutil.copy2(svf_path, dst)
            except OSError:
                pass
        return values


def write_report(session: str | None, name: str, report: dict) -> None:
    """Write a JSON verification report into the session directory."""
    if not session:
        return
    try:
        with open(os.path.join(session, name), "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)
    except OSError:
        pass
