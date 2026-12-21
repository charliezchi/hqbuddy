"""Configuration storage for hqbuddy.

The file is ``%APPDATA%/hqbuddy/config.json``.  Reads are strict: invalid
JSON, non-object roots and wrong field types raise :class:`ConfigError`
instead of silently falling back to defaults (which could overwrite user
data).  Writes are transactional: a per-file lock serializes concurrent
updates, the latest on-disk content is re-read inside the lock, unknown keys
are preserved, and replacement uses a temp file in the same directory.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
import time
from typing import Any, Callable, Iterator, Optional

DEFAULT_CONFIG: dict[str, Any] = {
    "scan_path": [],
    "selected_build": None,
    "selected_path": None,
}

_LEGACY_SCAN_ROOTS = "scan_roots"
_LOCK_SUFFIX = ".lock"
_LOCK_STALE_SECONDS = 120.0
_LOCK_TIMEOUT_SECONDS = 15.0


class ConfigError(Exception):
    """Configuration read, validation or write failure with a precise message."""

    def __init__(
        self,
        message: str,
        *,
        path: Optional[str] = None,
        line: Optional[int] = None,
        column: Optional[int] = None,
    ):
        self.path = path
        self.line = line
        self.column = column
        self.message = message
        if path and not message.startswith(path):
            location = str(path)
            if line is not None and column is not None:
                location += ":%d:%d" % (line, column)
            message = location + ": " + message
        super().__init__(message)


def get_config_dir() -> str:
    """Get the configuration directory path."""
    appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(appdata, "hqbuddy")


def get_config_path() -> str:
    """Get the full path to the config file."""
    return os.path.join(get_config_dir(), "config.json")


def _fresh_default() -> dict[str, Any]:
    return {
        "scan_path": [],
        "selected_build": None,
        "selected_path": None,
    }


def _validate_path_list(value: Any, key: str, path: Optional[str]) -> list[str]:
    if not isinstance(value, list):
        raise ConfigError("field %r must be a list of directory strings" % key, path=path)
    cleaned = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            raise ConfigError(
                "field %r entry %d must be a non-empty string" % (key, index), path=path
            )
        cleaned.append(item)
    return list(cleaned)


def _validate_optional_string(value: Any, key: str, path: Optional[str]) -> Optional[str]:
    if value is not None and not isinstance(value, str):
        raise ConfigError("field %r must be a string or null" % key, path=path)
    if isinstance(value, str) and not value.strip():
        raise ConfigError("field %r must not be empty" % key, path=path)
    return value


def _canonicalize(data: dict, path: Optional[str]) -> dict:
    if not isinstance(data, dict):
        raise ConfigError("configuration root must be a JSON object", path=path)
    result = dict(data)
    legacy = result.pop(_LEGACY_SCAN_ROOTS, None)
    if "scan_path" in result:
        result["scan_path"] = _validate_path_list(result["scan_path"], "scan_path", path)
        if legacy is not None:
            # Validate the legacy field too so malformed data is not hidden.
            _validate_path_list(legacy, _LEGACY_SCAN_ROOTS, path)
    elif legacy is not None:
        result["scan_path"] = _validate_path_list(legacy, _LEGACY_SCAN_ROOTS, path)
    else:
        result["scan_path"] = []
    result["selected_build"] = _validate_optional_string(
        result.get("selected_build"), "selected_build", path
    )
    result["selected_path"] = _validate_optional_string(
        result.get("selected_path"), "selected_path", path
    )
    return result


def parse_config_text(text: str, *, path: Optional[str] = None) -> dict:
    """Parse config JSON and validate/migrate known fields.

    ``scan_roots`` is migrated to ``scan_path`` in memory.  Unknown keys are
    preserved verbatim.  Read-only callers do not write the migrated text;
    the next explicit write persists the canonical form.
    """
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError(
            "invalid JSON: %s" % exc.msg, path=path, line=exc.lineno, column=exc.colno
        ) from None
    if not isinstance(data, dict):
        raise ConfigError("configuration root must be a JSON object", path=path)
    return _canonicalize(data, path)


def load_config(path: Optional[str] = None) -> dict:
    """Load configuration; missing files yield defaults without creating anything."""
    config_path = path or get_config_path()
    if not os.path.exists(config_path):
        return _fresh_default()
    try:
        with open(config_path, "rb") as handle:
            raw = handle.read()
    except OSError as exc:
        raise ConfigError("cannot read configuration: %s" % exc, path=config_path) from None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ConfigError("configuration is not valid UTF-8: %s" % exc, path=config_path) from None
    return parse_config_text(text, path=config_path)


def _serialize_config(cfg: dict, path: Optional[str]) -> str:
    canonical = _canonicalize(cfg, path)
    try:
        try:
            text = json.dumps(canonical, indent=2, ensure_ascii=False, allow_nan=False)
        except ValueError as exc:
            raise ConfigError("cannot serialize configuration: %s" % exc, path=path) from None
    except TypeError as exc:
        raise ConfigError("cannot serialize configuration: %s" % exc, path=path) from None
    return text + "\n"


def _atomic_write(path: str, text: str) -> None:
    directory = os.path.dirname(os.path.abspath(path)) or "."
    try:
        os.makedirs(directory, exist_ok=True)
    except OSError as exc:
        raise ConfigError("cannot create configuration directory: %s" % exc, path=path) from None
    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(prefix=".config-", suffix=".tmp", dir=directory)
        with os.fdopen(fd, "wb") as handle:
            handle.write(text.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
        tmp_path = None
    except OSError as exc:
        raise ConfigError("cannot write configuration: %s" % exc, path=path) from None
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def save_config(cfg: dict, path: Optional[str] = None) -> None:
    """Validate and atomically save a full configuration mapping."""
    config_path = path or get_config_path()
    text = _serialize_config(cfg, config_path)
    _atomic_write(config_path, text)


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
            kernel32.GetExitCodeProcess.restype = ctypes.c_int
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle.restype = ctypes.c_int
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong(0)
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return False
                return exit_code.value == 259  # STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return True


def _lock_is_stale(lock_path: str) -> bool:
    try:
        stat = os.stat(lock_path)
        age = time.time() - stat.st_mtime
        with open(lock_path, "r", encoding="ascii", errors="replace") as handle:
            body = handle.read().strip()
        parts = body.split()
        if parts and parts[0].isdigit():
            pid = int(parts[0])
            if not _pid_alive(pid):
                return True
            if age > _LOCK_STALE_SECONDS:
                return True
        if age > 5.0 and not body:
            return True
        if age > _LOCK_STALE_SECONDS:
            return True
    except OSError:
        return False
    return False


@contextlib.contextmanager
def _config_lock(config_path: str, timeout: float = _LOCK_TIMEOUT_SECONDS) -> Iterator[None]:
    lock_path = config_path + _LOCK_SUFFIX
    directory = os.path.dirname(os.path.abspath(config_path)) or "."
    try:
        os.makedirs(directory, exist_ok=True)
    except OSError as exc:
        raise ConfigError(
            "cannot create configuration directory: %s" % exc, path=config_path
        ) from None
    deadline = time.monotonic() + timeout
    fd = None
    while True:
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            if _lock_is_stale(lock_path):
                try:
                    os.unlink(lock_path)
                except OSError:
                    pass
                continue
            if time.monotonic() >= deadline:
                raise ConfigError(
                    "configuration is locked by another process; retry later", path=lock_path
                ) from None
            time.sleep(0.05)
        except OSError as exc:
            raise ConfigError(
                "cannot lock configuration for writing: %s" % exc, path=config_path
            ) from None
    try:
        try:
            os.write(fd, ("%d %.3f\n" % (os.getpid(), time.time())).encode("ascii"))
        except OSError:
            pass
        yield
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(lock_path)
        except OSError:
            pass


def mutate_config(
    mutator: Callable[[dict], tuple[dict, bool]],
    path: Optional[str] = None,
    *,
    timeout: float = _LOCK_TIMEOUT_SECONDS,
) -> tuple[dict, bool]:
    """Apply ``mutator`` to the latest config under a lock and atomically save.

    ``mutator`` receives a fresh canonical dict and returns ``(cfg, changed)``.
    When ``changed`` is false nothing is written and no file is created.
    """
    config_path = path or get_config_path()
    with _config_lock(config_path, timeout):
        cfg = load_config(config_path)
        new_cfg, changed = mutator(cfg)
        if not changed:
            return cfg, False
        text = _serialize_config(new_cfg, config_path)
        _atomic_write(config_path, text)
        return _canonicalize(new_cfg, config_path), True
