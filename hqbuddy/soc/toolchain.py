# -*- coding: utf-8 -*-
"""Pure-Python toolchain installer / manager (design R08, R13).

Installs verified xPack Windows x64 packages into the shared managed root
(``%APPDATA%/hqbuddy/toolchains`` by default), one isolated directory per
component and version:

    toolchains/arm-gcc/<version>/...
    toolchains/riscv-gcc/<version>/...
    toolchains/make/<version>/...

Features: detect-only, offline install, SHA-256 verification, staging +
compile probe before atomic publish, reuse of verified versions, upgrade
retention, failure recovery and per-component locking.  No PowerShell, no
global PATH modification, no automatic privilege elevation.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
import re
import shutil
import tempfile
import time
from typing import Optional
from urllib.request import urlopen
from zipfile import BadZipFile, ZipFile

from . import runner as runner_mod
from . import tools as tools_mod
from .errors import SocError

TARGET_COMPONENTS = {
    "arm": ["arm", "make"],
    "tinysoc": ["riscv", "make"],
    "all": ["arm", "riscv", "make"],
}

# Official XiST Tiny_SoC offline packages (offline-only; never auto-downloaded
# over plain HTTP).  Contents verified by probing the extracted tools.
VENDOR_PACKAGES = {
    "riscv": {"archive": "toolchain.zip", "name": "xist-tinysoc-toolchain"},
    "make": {"archive": "build_tools.zip", "name": "xist-tinysoc-build-tools"},
}

# Trusted digests for official vendor offline archives.  These were verified
# against packages obtained from the official XiST Tiny_SoC IP resource
# directory (UG00034).  ``--vendor`` install refuses to run anything extracted
# from an archive whose digest is neither listed here nor explicitly trusted
# with ``--expect-sha256``; computing a digest from the just-downloaded file
# alone is never treated as trust (P1 round 2, R2-05).
VENDOR_TRUSTED_SHA256 = {
    "toolchain.zip": "9df57e706d849ff0352ef316d6eac882cd3d36ee7c61dd3a1066346ee1028c85",
    "build_tools.zip": "dbca2851f5dda7b696cdb66780920d6af25eaf2244976a62c99c5ba8d494869d",
    "openocd.zip": "3b7519298317d8500c754cf4a440608750a5f8dab9eaefa189c6033bf83ace26",
}


def vendor_trust_check(zip_path: str, *,
                       trusted_map: Optional[dict] = None,
                       expect_sha256: Optional[str] = None) -> str:
    """Verify a vendor offline archive *before* executing anything in it.

    Trust sources, in order: explicit ``--expect-sha256`` for this install,
    the built-in UG00034 verified digest list, then an optional user-provided
    ``trusted_sha256.json`` next to the archive (``{"toolchain.zip": "<hex>"}``
    or ``{"<archive>": {"sha256": "<hex>", "source": "..."}}``).

    Returns the verified digest.  Raises ``CHECKSUM_FAILED`` on mismatch and
    ``UNTRUSTED_PACKAGE`` when no trust anchor exists.
    """
    digest = hashlib.sha256()
    with open(zip_path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    actual = digest.hexdigest()
    name = os.path.basename(zip_path)
    expected = None
    source_desc = ""
    if expect_sha256:
        expected = expect_sha256.strip().lower()
        source_desc = "--expect-sha256"
    else:
        trusted = dict(VENDOR_TRUSTED_SHA256)
        if trusted_map:
            trusted.update({k.lower(): str(v).strip().lower()
                            for k, v in trusted_map.items()})
        if name.lower() in trusted:
            expected = trusted[name.lower()]
            source_desc = ("built-in UG00034 verified list"
                           if name.lower() in {k.lower() for k in VENDOR_TRUSTED_SHA256}
                           else "trusted_sha256.json")
    if expected is None:
        raise SocError(
            "UNTRUSTED_PACKAGE",
            f"官方离线包缺少可信摘要: {zip_path}（SHA-256 {actual}）",
            stage="install",
            next=("将该官方 ZIP 的 SHA-256 与智多晶官方渠道核对后，用 "
                  "--expect-sha256 <hex> 显式信任，或在离线目录放 "
                  "trusted_sha256.json；未校验的包不会被执行"))
    if actual.lower() != expected:
        raise SocError(
            "CHECKSUM_FAILED",
            f"官方离线包 SHA-256 校验失败: {zip_path}（期望 {expected}, 实际 {actual}）",
            stage="install",
            next="重新从官方渠道获取完整 ZIP；失败不影响已安装版本")
    return actual


def install_vendor_component(key: str, *, root: Optional[str] = None,
                             offline: Optional[str] = None, runner=None,
                             expect_sha256: Optional[str] = None) -> dict:
    """Install an official XiST Tiny_SoC offline package (toolchain/build tools)."""
    if key not in VENDOR_PACKAGES:
        raise SocError("BAD_ARGUMENT", f"官方离线包不支持组件 {key}", stage="install")
    if not offline or not os.path.isdir(offline):
        raise SocError("MISSING_OFFLINE_PACKAGE",
                       "--vendor 安装需要 --offline <目录> 提供官方 toolchain.zip/build_tools.zip",
                       stage="install",
                       next="从智多晶官方目录下载并核验 ZIP 放入离线目录（不会自动 HTTP 下载执行）")
    pkg = VENDOR_PACKAGES[key]
    zip_path = os.path.join(os.path.abspath(offline), pkg["archive"])
    if not os.path.isfile(zip_path):
        raise SocError("MISSING_OFFLINE_PACKAGE",
                       f"离线包缺失: {zip_path}（需要 {pkg['archive']}）",
                       stage="install",
                       next="将官方 ZIP 放入离线目录，文件名保持不变")
    root_abs = tools_mod.get_managed_root(root)
    runner = runner or runner_mod.get_runner()
    # P1 round 2: verify the archive digest against a trusted anchor BEFORE
    # extracting/running anything from it.  A digest computed from the
    # just-read file alone is not proof of origin.
    trust_file = os.path.join(os.path.abspath(offline), "trusted_sha256.json")
    trusted_map = None
    if os.path.isfile(trust_file):
        try:
            with open(trust_file, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                trusted_map = {}
                for k, v in data.items():
                    if isinstance(v, dict):
                        v = v.get("sha256")
                    if isinstance(v, str):
                        trusted_map[k] = v
        except (OSError, ValueError):
            raise SocError("UNTRUSTED_PACKAGE",
                           f"trusted_sha256.json 不是合法 JSON: {trust_file}",
                           stage="install",
                           next="修正离线目录中的 trusted_sha256.json 或删除它")
    existing = _find_existing_managed(key, root_abs, runner)
    if existing and str(existing.get("source", "")).startswith("vendor-offline:"):
        return existing
    layout = tools_mod.MANAGED_LAYOUT[key]
    with _InstallLock(root_abs, key):
        verified_sha = vendor_trust_check(zip_path, trusted_map=trusted_map,
                                          expect_sha256=expect_sha256)
        staging_root = os.path.join(root_abs, ".staging")
        os.makedirs(staging_root, exist_ok=True)
        stage = tempfile.mkdtemp(prefix=f"{key}-vendor-", dir=staging_root)
        try:
            actual_sha = verified_sha
            extracted = os.path.join(stage, "extracted")
            safe_extract_zip(zip_path, extracted)
            exe = tools_mod.find_exe_in_tree(key, extracted, max_depth=8)
            if not exe:
                raise SocError("VERIFY_FAILED",
                               f"官方离线包内未找到 {key} 可执行文件: {pkg['archive']}",
                               stage="install")
            if key == "make":
                probe = tools_mod.probe_make(exe, runner=runner)
            else:
                probe = tools_mod.probe_gcc(key, exe, runner=runner, compile_probe=True)
            if not probe.get("ok"):
                raise SocError(probe.get("reason_code") or "VERIFY_FAILED",
                               f"官方离线包工具校验失败: {probe.get('message', '')}",
                               stage="install", next="核对官方包完整性与 Windows x64 适用性")
            vers = probe.get("version", "")
            mver = re.search(r"(\d+\.\d+(?:\.\d+)?)", vers)
            short = mver.group(1) if mver else "unknown"
            version = f"vendor-{short}"
            rel_exe = os.path.relpath(probe["exe"], extracted).replace("\\", "/")
            marker = {
                "schema": 1, "component": key, "package": pkg["name"],
                "version": version, "stem": pkg["archive"], "sha256": actual_sha,
                "size": os.path.getsize(zip_path),
                "source": "vendor-offline:" + zip_path.replace("\\", "/"),
                "installed_at": _utc_now(), "prefix": probe.get("prefix", ""),
                "exe": rel_exe, "exe_version": vers,
                "dumpmachine": probe.get("dumpmachine", ""),
                "objcopy": (os.path.relpath(probe["objcopy"], extracted).replace("\\", "/")
                            if probe.get("objcopy") else ""),
                "probe_ok": bool(probe.get("probe_ok", False)),
                "origin": "official-xist-offline",
            }
            _write_marker(extracted, marker)
            final_dir = os.path.join(root_abs, layout, version)
            _publish_dir(extracted, final_dir, root_abs, key)
            final_exe = os.path.join(final_dir, rel_exe.replace("/", os.sep))
            return {
                "key": key, "ok": True, "reused": False, "installed": True,
                "dir": final_dir, "exe": final_exe,
                "bin_dir": os.path.dirname(final_exe),
                "prefix": probe.get("prefix", ""), "version": vers,
                "package_version": version, "sha256": actual_sha,
                "source": marker["source"], "size": marker["size"],
                "probe_ok": bool(probe.get("probe_ok", False)),
            }
        finally:
            _rmtree(stage)


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _win_long_path(path: str) -> str:
    """Return an extended-length path for Windows filesystem operations.

    xPack toolchains contain include trees whose paths exceed MAX_PATH once
    staged under a long APPDATA/--root path; using ``\\\\?\\`` avoids
    FileNotFoundError without changing the published directory layout.
    """
    p = os.path.abspath(path)
    if os.name != "nt" or p.startswith("\\\\?\\"):
        return p
    if p.startswith("\\\\"):
        return "\\\\?\\UNC\\" + p[2:]
    return "\\\\?\\" + p


def _rmtree(path: str) -> None:
    target = _win_long_path(path) if os.name == "nt" else path
    shutil.rmtree(target, ignore_errors=True)


def safe_extract_zip(zip_path: str, dest_dir: str) -> None:
    """Extract a zip rejecting absolute paths, traversal, links and collisions."""
    dest_abs = os.path.abspath(dest_dir)
    os.makedirs(_win_long_path(dest_abs), exist_ok=True)
    seen = set()
    try:
        with ZipFile(zip_path) as zf:
            for info in zf.infolist():
                name = info.filename.replace("\\", "/")
                if not name:
                    continue
                if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
                    raise SocError("INVALID_PACKAGE", f"压缩包包含绝对路径条目: {info.filename}",
                                   stage="install", next="使用官方原始压缩包")
                parts = [p for p in name.split("/") if p not in ("", ".")]
                if any(p == ".." for p in parts):
                    raise SocError("INVALID_PACKAGE", f"压缩包包含越界路径: {info.filename}",
                                   stage="install", next="使用官方原始压缩包")
                mode = (info.external_attr >> 16) & 0o170000
                if mode == 0o120000:
                    raise SocError("INVALID_PACKAGE", f"压缩包包含符号链接: {info.filename}",
                                   stage="install", next="使用官方原始压缩包")
                norm = "/".join(parts).lower()
                if norm in seen:
                    raise SocError("INVALID_PACKAGE", f"压缩包包含重复/大小写碰撞条目: {info.filename}",
                                   stage="install")
                seen.add(norm)
                if not parts:
                    continue
                target = os.path.normpath(os.path.join(dest_abs, *parts))
                if os.path.commonpath([dest_abs, os.path.abspath(target)]) != dest_abs:
                    raise SocError("INVALID_PACKAGE", f"压缩包路径越界: {info.filename}",
                                   stage="install")
                target_fs = _win_long_path(target) if os.name == "nt" else target
                if info.is_dir():
                    os.makedirs(target_fs, exist_ok=True)
                    continue
                os.makedirs(os.path.dirname(target_fs), exist_ok=True)
                with zf.open(info) as src, open(target_fs, "wb") as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
    except BadZipFile as exc:
        raise SocError("VERIFY_FAILED", f"不是有效的 ZIP 压缩包: {zip_path}: {exc}",
                       stage="install", next="重新获取完整安装包并核对 SHA-256")
    except SocError:
        raise
    except OSError as exc:
        raise SocError("INSTALL_FAILED", f"解压失败: {zip_path}: {exc}",
                       stage="install", next="检查磁盘空间与目录权限")


class _InstallLock:
    def __init__(self, root: str, key: str, timeout: float = 180.0):
        self.lock_dir = os.path.join(root, ".locks", key + ".lock")
        self.timeout = timeout

    @staticmethod
    def _pid_alive(pid: int) -> bool:
        if not pid or pid <= 0:
            return False
        if os.name == "nt":
            try:
                import ctypes
                from ctypes import wintypes
                k32 = ctypes.windll.kernel32
                SYNCHRONIZE = 0x00100000
                h = k32.OpenProcess(SYNCHRONIZE, False, pid)
                if not h:
                    return False
                try:
                    return k32.WaitForSingleObject(h, 0) == 0x00000102  # WAIT_TIMEOUT
                finally:
                    k32.CloseHandle(h)
            except Exception:
                return True
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except OSError:
            return True

    def _recover_stale(self) -> None:
        """Remove the lock when its owner process is provably dead (killed
        installer must not poison later installs)."""
        owner_file = os.path.join(self.lock_dir, "owner")
        try:
            with open(owner_file, "r", encoding="utf-8") as fh:
                pid = int((fh.read() or "0").strip())
        except (OSError, ValueError):
            pid = 0
        if self._pid_alive(pid):
            return
        try:
            shutil.rmtree(self.lock_dir, ignore_errors=True)
        except OSError:
            pass

    def __enter__(self):
        try:
            os.makedirs(os.path.dirname(self.lock_dir), exist_ok=True)
        except OSError as exc:
            raise SocError("INSTALL_FAILED", f"无法创建锁定目录: {exc}",
                           stage="install", next="检查工具链根目录的写权限")
        deadline = time.time() + self.timeout
        recovered = False
        while True:
            try:
                os.mkdir(self.lock_dir)
                try:
                    with open(os.path.join(self.lock_dir, "owner"), "w", encoding="utf-8") as fh:
                        fh.write(str(os.getpid()))
                except OSError:
                    pass
                return self
            except FileExistsError:
                if not recovered:
                    self._recover_stale()
                    recovered = True  # only one recovery attempt per wait cycle
                if time.time() >= deadline:
                    raise SocError("INSTALL_FAILED",
                                   f"等待安装锁超时: {self.lock_dir}",
                                   stage="install",
                                   next="等待另一个安装进程结束后重试；确认无残留 .locks 目录")
                time.sleep(0.25)
            except OSError as exc:
                raise SocError("INSTALL_FAILED", f"无法获取安装锁: {exc}",
                               stage="install", next="检查目录权限")

    def __exit__(self, exc_type, exc, tb):
        try:
            shutil.rmtree(self.lock_dir, ignore_errors=True)
        except Exception:
            pass
        return False


def _read_marker(vdir: str, key: str) -> Optional[dict]:
    marker = os.path.join(vdir, tools_mod.MARKER_NAME)
    if not os.path.isfile(marker):
        return None
    try:
        with open(marker, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return None
    if not isinstance(data, dict) or data.get("component") != key:
        return None
    return data


def _write_marker(vdir: str, data: dict) -> None:
    path = os.path.join(vdir, tools_mod.MARKER_NAME)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")


def _find_existing_managed(key: str, root: str, runner) -> Optional[dict]:
    """Return a verified managed component dict, or None."""
    for vdir, marker in tools_mod._managed_candidates(root, key):
        exe = tools_mod._resolve_marker_exe(vdir, marker, key)
        if not exe:
            continue
        info = tools_mod._probe_for_key(key, exe, runner, False)
        if info.get("ok"):
            return {
                "key": key,
                "ok": True,
                "reused": True,
                "installed": False,
                "dir": vdir,
                "exe": info["exe"],
                "bin_dir": info["bin_dir"],
                "prefix": info.get("prefix", ""),
                "version": info.get("version", ""),
                "package_version": marker.get("version", ""),
                "sha256": marker.get("sha256", ""),
                "source": marker.get("source", ""),
                "probe_ok": info.get("probe_ok", False),
            }
    return None


def _download(url: str, dest: str, digest, timeout: int = 60) -> int:
    total = 0
    try:
        with urlopen(url, timeout=timeout) as source, open(dest, "wb") as out:
            while True:
                chunk = source.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
                out.write(chunk)
                total += len(chunk)
    except Exception as exc:
        try:
            os.remove(dest)
        except OSError:
            pass
        if isinstance(exc, PermissionError):
            raise SocError("INSTALL_FAILED", f"下载写入失败（权限不足）: {dest}: {exc}",
                           stage="install",
                           next="检查工具链目录写权限，或用 --root 指定可写目录") from exc
        raise SocError("INSTALL_FAILED", f"下载失败: {url}: {exc}",
                       stage="install",
                       next="检查网络后重试，或先用 --offline <目录> 提供已核验 ZIP") from exc
    return total


def _publish_dir(stage_dir: str, final_dir: str, root: str, key: str) -> None:
    os.makedirs(os.path.dirname(final_dir), exist_ok=True)
    backup = None
    if os.path.exists(final_dir):
        backup = os.path.join(root, ".backup", f"{key}-{int(time.time())}-{os.getpid()}")
        os.makedirs(os.path.dirname(backup), exist_ok=True)
        try:
            os.replace(final_dir, backup)
        except OSError as exc:
            raise SocError("INSTALL_FAILED",
                           f"无法替换既有托管版本 {final_dir}: {exc}",
                           stage="install",
                           next="确认没有进程占用旧版本；已有可用版本保持不变") from exc
    try:
        os.replace(stage_dir, final_dir)
    except OSError as exc:
        if backup and not os.path.exists(final_dir):
            try:
                os.replace(backup, final_dir)
            except OSError:
                pass
        code = "INSTALL_FAILED"
        if isinstance(exc, PermissionError):
            code = "INSTALL_PERMISSION_DENIED"
        raise SocError(code,
                       f"无法发布新版本到 {final_dir}: {exc}",
                       stage="install",
                       next="检查磁盘空间与目录权限；原可用版本已保留") from exc
    if backup:
        _rmtree(backup)


def install_component(key: str, *, root: Optional[str] = None,
                      offline: Optional[str] = None,
                      runner=None,
                      timeout: int = 120) -> dict:
    """Install (or reuse) one managed component; failures leave old versions intact."""
    if key not in tools_mod.PACKAGES:
        raise SocError("BAD_ARGUMENT", f"未知工具链组件: {key}", stage="install")
    pkg = tools_mod.PACKAGES[key]
    if offline is not None and not os.path.isdir(offline):
        raise SocError("MISSING_OFFLINE_PACKAGE",
                       f"--offline 目录不存在: {offline}",
                       stage="install",
                       next="传入包含已核验 ZIP 的目录")
    root_abs = tools_mod.get_managed_root(root)
    layout = tools_mod.MANAGED_LAYOUT[key]
    version = pkg["version"]
    final_dir = os.path.join(root_abs, layout, version)
    runner = runner or runner_mod.get_runner()

    # Fast path: already verified managed version.
    existing = _find_existing_managed(key, root_abs, runner)
    if existing:
        return existing

    with _InstallLock(root_abs, key):
        existing = _find_existing_managed(key, root_abs, runner)
        if existing:
            return existing
        staging_root = os.path.join(root_abs, ".staging")
        try:
            os.makedirs(staging_root, exist_ok=True)
        except OSError as exc:
            raise SocError("INSTALL_FAILED", f"无法创建暂存目录: {staging_root}: {exc}",
                           stage="install", next="检查工具链目录写权限与磁盘空间")
        stage = tempfile.mkdtemp(prefix=f"{key}-{version}-", dir=staging_root)
        try:
            archive = os.path.join(stage, pkg["stem"] + ".zip")
            digest = hashlib.sha256()
            if offline is not None:
                src_zip = os.path.join(os.path.abspath(offline), pkg["stem"] + ".zip")
                if not os.path.isfile(src_zip):
                    # Also accept the plain filename variants present on disk? No:
                    # exact stem is required to avoid mixing vendor/xPack packages.
                    raise SocError(
                        "MISSING_OFFLINE_PACKAGE",
                        f"离线包缺失: {src_zip}（需要 {pkg['stem']}.zip）",
                        stage="install",
                        next="将已核验 ZIP 放入离线目录，文件名保持不变",
                    )
                try:
                    with open(src_zip, "rb") as fin, open(archive, "wb") as fout:
                        while True:
                            chunk = fin.read(1024 * 1024)
                            if not chunk:
                                break
                            digest.update(chunk)
                            fout.write(chunk)
                except OSError as exc:
                    raise SocError("INSTALL_FAILED", f"读取离线包失败: {src_zip}: {exc}",
                                   stage="install", next="检查文件权限/磁盘空间")
                source_desc = "offline:" + src_zip
            else:
                _download(pkg["url"], archive, digest, timeout=timeout)
                source_desc = pkg["url"]
            actual = digest.hexdigest()
            if actual.lower() != pkg["sha256"].lower():
                raise SocError(
                    "CHECKSUM_FAILED",
                    f"SHA-256 校验失败，未解压: {pkg['stem']}.zip "
                    f"(期望 {pkg['sha256']}, 实际 {actual})",
                    stage="install",
                    next="删除损坏包后重新获取官方发布包；失败不会生成半安装版本",
                )
            size = os.path.getsize(archive)
            extracted = os.path.join(stage, "extracted")
            safe_extract_zip(archive, extracted)
            if key == "make":
                exe = tools_mod.find_exe_in_tree("make", extracted, max_depth=6)
            else:
                exe = tools_mod.find_exe_in_tree(key, extracted, max_depth=6)
            if not exe:
                raise SocError("VERIFY_FAILED", f"安装包内未找到 {key} 可执行文件: {pkg['stem']}.zip",
                               stage="install", next="确认使用官方 md5 对应的 ZIP")
            if key == "make":
                probe = tools_mod.probe_make(exe, runner=runner)
            else:
                probe = tools_mod.probe_gcc(key, exe, runner=runner, compile_probe=True)
            if not probe.get("ok"):
                raise SocError(
                    probe.get("reason_code") or "VERIFY_FAILED",
                    f"安装包工具校验失败: {probe.get('message', '')}",
                    stage="install",
                    next="确认系统为 Windows x64 且安装包未被篡改；失败不会发布",
                )
            rel_exe = os.path.relpath(probe["exe"], extracted).replace("\\", "/")
            marker = {
                "schema": 1,
                "component": key,
                "package": pkg["name"],
                "version": version,
                "stem": pkg["stem"],
                "sha256": pkg["sha256"],
                "size": size,
                "source": source_desc,
                "installed_at": _utc_now(),
                "prefix": probe.get("prefix", ""),
                "exe": rel_exe,
                "exe_version": probe.get("version", ""),
                "dumpmachine": probe.get("dumpmachine", ""),
                "objcopy": (os.path.relpath(probe["objcopy"], extracted).replace("\\", "/")
                            if probe.get("objcopy") else ""),
                "probe_ok": bool(probe.get("probe_ok", False)),
            }
            _write_marker(extracted, marker)
            _publish_dir(extracted, final_dir, root_abs, key)
            final_exe = os.path.join(final_dir, rel_exe.replace("/", os.sep))
            return {
                "key": key,
                "ok": True,
                "reused": False,
                "installed": True,
                "dir": final_dir,
                "exe": final_exe,
                "bin_dir": os.path.dirname(final_exe),
                "prefix": probe.get("prefix", ""),
                "version": probe.get("version", ""),
                "package_version": version,
                "sha256": pkg["sha256"],
                "source": source_desc,
                "size": size,
                "probe_ok": bool(probe.get("probe_ok", False)),
            }
        except SocError:
            raise
        except OSError as exc:
            code = "INSTALL_FAILED"
            if isinstance(exc, PermissionError):
                code = "INSTALL_PERMISSION_DENIED"
            raise SocError(code,
                           f"安装 {key} 失败: {exc}",
                           stage="install",
                           next="检查磁盘空间与工具链目录权限；已有版本不受影响") from exc
        finally:
            _rmtree(stage)
            try:
                if os.path.isdir(staging_root) and not os.listdir(staging_root):
                    os.rmdir(staging_root)
            except OSError:
                pass


def setup_components(target: str, *, install: bool = False,
                     offline: Optional[str] = None,
                     root: Optional[str] = None,
                     runner=None,
                     progress=None,
                     vendor: bool = False,
                     expect_sha256: Optional[str] = None) -> dict:
    """Detect or install components for ``arm`` / ``tinysoc`` / ``all``.

    Without ``--install`` only detection runs (no download, no config write).
    With ``--install`` the managed copy is always ensured (never skipped just
    because PATH happens to contain a same-named tool).
    """
    if target not in TARGET_COMPONENTS:
        raise SocError("BAD_ARGUMENT", f"setup 目标必须是 arm|tinysoc|all，实际 '{target}'",
                       stage="parse", next="hqbuddy -soc setup arm|tinysoc|all")
    keys = list(TARGET_COMPONENTS[target])
    managed_root = tools_mod.get_managed_root(root)
    events: list[dict] = []
    results: dict = {}
    install_error: Optional[SocError] = None

    def note(kind: str, message: str, **extra):
        ev = {"type": kind, "message": message}
        ev.update(extra)
        events.append(ev)
        if progress:
            progress(ev)

    missing = False
    for key in keys:
        if install:
            try:
                if vendor and key in VENDOR_PACKAGES:
                    note("install_begin", f"确保官方离线组件 {key} ({VENDOR_PACKAGES[key]['archive']})",
                         component=key)
                    # reuse an already verified managed component first (public xpack or vendor)
                    existing = _find_existing_managed(key, managed_root, runner or runner_mod.get_runner())
                    item = existing or install_vendor_component(key, root=root, offline=offline,
                                                                runner=runner,
                                                                expect_sha256=expect_sha256)
                else:
                    note("install_begin", f"确保托管组件 {key} ({tools_mod.PACKAGES[key]['version']})",
                         component=key)
                    item = install_component(key, root=root, offline=offline, runner=runner)
            except SocError as exc:
                missing = True
                install_error = exc
                note("install_failed",
                     f"安装 {key} 失败 ({exc.code}): {exc.message}",
                     component=key, reason_code=exc.code, fix=exc.next or exc.message)
                # Keep already-installed components; abort the remaining keys so
                # the caller sees a single clear failure (old versions intact).
                break
            if item.get("reused"):
                note("reuse", f"复用已验证托管版本 {key}: {item.get('dir')}",
                     component=key, path=item.get("dir"))
            else:
                note("installed", f"已安装 {key}: {item.get('dir')}",
                     component=key, path=item.get("dir"))
            item["status"] = "ok"
            item["source"] = "managed"
            results[key] = item
        else:
            info = tools_mod.resolve_component(key, root=root, runner=runner,
                                               verify_compile=False)
            results[key] = info
            if info.get("ok"):
                note("ok", f"{key}: {info.get('exe')} ({info.get('version', '')})",
                     component=key, path=info.get("exe"), source=info.get("source"))
            else:
                missing = True
                note("missing", f"缺少可用工具 {key}: {info.get('message')}",
                     component=key, fix=info.get("fix"), reason_code=info.get("reason_code"))

    if install:
        # Probe the resolved managed component after publishing (fresh terminal view).
        for key, item in results.items():
            if not item.get("exe"):
                # install failed for this component; keep the failure record
                missing = True
                continue
            if key == "make":
                probe = tools_mod.probe_make(item["exe"], runner=runner or runner_mod.get_runner())
            else:
                probe = tools_mod.probe_gcc(key, item["exe"],
                                            runner=runner or runner_mod.get_runner(),
                                            compile_probe=True)
            item["verify_ok"] = bool(probe.get("ok"))
            item["probe"] = {
                "dumpmachine": probe.get("dumpmachine", ""),
                "version": probe.get("version", ""),
                "objcopy": probe.get("objcopy", ""),
                "probe_ok": probe.get("probe_ok", False),
            }
            if not probe.get("ok"):
                missing = True
                item["ok"] = False
                item["status"] = "invalid"
                note("missing", f"安装后复检失败 {key}: {probe.get('message', '')}",
                     component=key)

    code = 0
    if missing:
        code = 3 if not install else 4
    if install_error is not None:
        # Surface the first install failure to CLI error rendering with events
        # (install path: exit 4 with actionable fix; detect-only stays exit 3).
        raise SocError(install_error.code, install_error.message,
                       exit_code=code,
                       stage="install", next=install_error.next,
                       details={"events": events})
    return {
        "ok": code == 0,
        "exit_code": code,
        "target": target,
        "install": install,
        "offline": offline,
        "managed_root": managed_root,
        "vendor": bool(vendor),
        "components": results,
        "events": events,
    }
