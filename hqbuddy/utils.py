"""Utility functions for version parsing, file reading and hashing."""

import hashlib
import os
import re
import subprocess
from typing import Optional, Sequence, Tuple


def read_text(
    path: str | os.PathLike[str],
    encoding: str = "utf-8",
    errors: str = "replace",
) -> str:
    """Read a whole text file with an explicit encoding and a closed handle."""
    with open(path, "r", encoding=encoding, errors=errors) as handle:
        return handle.read()


def read_text_fallback(
    path: str | os.PathLike[str],
    encodings: Sequence[str] = ("utf-8", "gbk"),
    *,
    errors: str = "strict",
) -> str:
    """Read text trying encodings in order; raise the last decode error."""
    last_error: Optional[UnicodeDecodeError] = None
    for encoding in encodings:
        try:
            return read_text(path, encoding=encoding, errors=errors)
        except UnicodeDecodeError as exc:
            last_error = exc
    if last_error is not None:
        raise last_error
    raise ValueError("encodings must not be empty")


def sha256_file(path: str | os.PathLike[str], *, chunk_size: int = 1 << 20) -> str:
    """Return the hex SHA-256 of a file without loading it whole into memory."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def wait_process(proc: subprocess.Popen, grace: int = 5) -> None:
    """proc.wait() with Ctrl+C handling shared by every foreground tool run.

    On KeyboardInterrupt: terminate, wait `grace` seconds, kill, then
    re-raise so the caller's own cleanup (temp files etc.) still runs."""
    try:
        proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
        try:
            proc.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        raise


def parse_version_info(dir_name: str) -> Optional[Tuple[int, str, str]]:
    """
    Parse directory name like 'hqv3_xist_3.1.1_FT041226_win64'.

    Returns:
        Tuple of (main_version, semver, build) or None if not matched.
    """
    pattern = r"^hqv(\d+)_xist_([\d.]+)_(.+)_win64$"
    m = re.match(pattern, dir_name)
    if m:
        return int(m.group(1)), m.group(2), m.group(3)
    return None


def semver_to_tuple(semver: str) -> Tuple[int, ...]:
    """Convert semver string '3.1.1' to tuple (3, 1, 1)."""
    parts = semver.split(".")
    return tuple(int(p) for p in parts)


def version_sort_key(v: dict) -> tuple:
    """
    Return a sort key for version dict.
    Sorts descending by: main_ver, semver tuple, build date.
    Build ID format: FTmmddyy -> sorted as yyyymmdd.
    """
    s = semver_to_tuple(v["semver"])
    padded = s + (0,) * (4 - len(s)) if len(s) < 4 else s[:4]

    build = v["build"]
    if build.startswith("FT") and len(build) == 8:
        mm = build[2:4]
        dd = build[4:6]
        yy = build[6:8]
        build_sort = f"20{yy}{mm}{dd}"
    else:
        build_sort = build

    return (v["main_ver"], padded, build_sort)
