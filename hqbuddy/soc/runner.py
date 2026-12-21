# -*- coding: utf-8 -*-
"""Replaceable external-command runner for the SoC subsystem.

Business code passes an explicit argv list, working directory, a local
environment mapping and a timeout.  Nothing here mutates ``os.environ``,
the process cwd, or shells out through PowerShell.  On Windows the child
process tree is terminated with ``taskkill /T /F`` when a timeout hits.
"""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass
from typing import Optional, Sequence


@dataclass
class RunResult:
    argv: list
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False
    duration: float = 0.0
    log_path: Optional[str] = None
    stdout_bytes: bytes = b""
    stderr_bytes: bytes = b""

    @property
    def output(self) -> str:
        if self.stdout and self.stderr:
            return self.stdout + ("" if self.stdout.endswith("\n") else "\n") + self.stderr
        return self.stdout or self.stderr

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out


def decode_output(data: bytes) -> str:
    """Decode tool output robustly (UTF-8 first, then GBK, then replacement)."""
    if data is None:
        return ""
    if isinstance(data, str):
        return data
    for enc in ("utf-8", "gbk", "mbcs"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def _kill_tree(proc: subprocess.Popen) -> None:
    """Terminate the child and its descendants without a shell."""
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:
            pass
    else:
        try:
            os.killpg(os.getpgid(proc.pid), 9)
        except Exception:
            pass
    try:
        proc.kill()
    except Exception:
        pass


class Runner:
    """Default subprocess runner; tests replace this object via set_runner."""

    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: Optional[str] = None,
        env: Optional[dict] = None,
        timeout: Optional[float] = None,
        log_path: Optional[str] = None,
        input_text: Optional[str] = None,
        encoding: Optional[str] = None,
        console: bool = False,
    ) -> RunResult:
        args = [str(a) for a in argv]
        if not args:
            raise ValueError("empty argv")
        started = time.time()
        kwargs = {}
        if cwd:
            kwargs["cwd"] = cwd
        if env is not None:
            kwargs["env"] = env
        if input_text is not None:
            kwargs["stdin"] = subprocess.PIPE
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            kwargs["start_new_session"] = True
        if console:
            kwargs["stdout"] = None
            kwargs["stderr"] = None
            proc = subprocess.Popen(args, **kwargs)
        else:
            kwargs["stdout"] = subprocess.PIPE
            kwargs["stderr"] = subprocess.PIPE
            proc = subprocess.Popen(args, **kwargs)
        timed_out = False
        stdout_b = stderr_b = b""
        try:
            if console:
                proc.wait(timeout=timeout)
                rc = proc.returncode if proc.returncode is not None else 0
            else:
                out, err = proc.communicate(
                    input=input_text.encode("utf-8") if isinstance(input_text, str) else input_text,
                    timeout=timeout,
                )
                stdout_b, stderr_b = out or b"", err or b""
                rc = proc.returncode if proc.returncode is not None else 0
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill_tree(proc)
            try:
                out, err = proc.communicate(timeout=10)
                stdout_b, stderr_b = out or b"", err or b""
            except Exception:
                pass
            # Normalise timeout to a non-success marker; callers use timed_out.
            rc = -9
        except KeyboardInterrupt:
            _kill_tree(proc)
            try:
                proc.wait(timeout=5)
            except Exception:
                pass
            raise
        duration = time.time() - started
        if encoding:
            stdout = (
                stdout_b.decode(encoding, errors="replace") if isinstance(stdout_b, bytes) else ""
            )
            stderr = (
                stderr_b.decode(encoding, errors="replace") if isinstance(stderr_b, bytes) else ""
            )
        else:
            stdout = decode_output(stdout_b) if isinstance(stdout_b, bytes) else ""
            stderr = decode_output(stderr_b) if isinstance(stderr_b, bytes) else ""
        if log_path:
            try:
                parent = os.path.dirname(os.path.abspath(log_path))
                if parent:
                    os.makedirs(parent, exist_ok=True)
                with open(log_path, "wb") as fh:
                    fh.write(b"$ " + " ".join(args).encode("utf-8", "replace") + b"\n")
                    if isinstance(stdout_b, bytes) and stdout_b:
                        fh.write(stdout_b)
                    if isinstance(stderr_b, bytes) and stderr_b:
                        if stdout_b and not stdout_b.endswith(b"\n"):
                            fh.write(b"\n")
                        fh.write(stderr_b)
            except OSError:
                pass
        return RunResult(
            argv=args,
            returncode=rc,
            stdout=stdout,
            stderr=stderr,
            timed_out=timed_out,
            duration=duration,
            log_path=log_path,
            stdout_bytes=stdout_b if isinstance(stdout_b, bytes) else b"",
            stderr_bytes=stderr_b if isinstance(stderr_b, bytes) else b"",
        )


_default_runner = Runner()


def get_runner() -> Runner:
    return _default_runner


def set_runner(r: Runner) -> None:
    global _default_runner
    _default_runner = r


def run(argv: Sequence[str], **kwargs) -> RunResult:
    return get_runner().run(argv, **kwargs)
