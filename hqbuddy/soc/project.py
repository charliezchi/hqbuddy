# -*- coding: utf-8 -*-
"""SoC project manifest (``soc.json``) and discovery.

R03: prefer an explicit ``--project`` root/manifest, otherwise walk up from
the current directory to the nearest manifest or legacy project layout.
Legacy projects (no ``soc.json``) are discovered read-only; never modified.
Ambiguous or conflicting candidates produce an argument/project error (2)
listing every reason and a fix hint -- never pick by mtime.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import glob
import json
import os
import re
import tempfile
import time
from typing import Optional

from .errors import SocError
from . import targets as targets_mod
from .targets import TargetSpec

SCHEMA = 1
MANIFEST_NAME = "soc.json"
STATE_DIRNAME = ".hqbuddy"
MANIFEST_KEYS_OPTIONAL = {
    "device", "hqip", "ram_size", "peripherals", "source", "importer",
    "gcc_supported", "notes", "wrapper", "ip",
}


def refresh_hqprj_times(hqprj_abs: str) -> tuple[int, int]:
    """Rebuild FILE_TIME/FILE_TIME_CST entries to match FILE_SRC/FILE_TC/FILE_PC.

    Kept for existing generic project commands (e.g. ``-copy_prj``).
    """
    with open(hqprj_abs, "r", encoding="utf-8") as f:
        lines = f.readlines()
    now = str(int(time.time()))
    out = []
    src_count = cst_count = 0
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("FILE_TIME_CST=") or stripped.startswith("FILE_TIME="):
            continue
        out.append(line)
        if stripped.startswith("FILE_SRC=") and stripped != "FILE_SRC=NONE":
            src_count += 1
            out.append(f"FILE_TIME={now}\n")
        elif stripped.startswith("FILE_TC=") and stripped != "FILE_TC=NONE":
            cst_count += 1
        elif stripped.startswith("FILE_PC=") and stripped != "FILE_PC=NONE":
            cst_count += 1
    for _ in range(cst_count):
        out.append(f"FILE_TIME_CST={now}\n")
    with open(hqprj_abs, "w", encoding="utf-8") as f:
        f.writelines(out)
    return src_count, cst_count


def parse_hqprj_fields(hqprj_path: str) -> dict:
    """Read the simple key=value fields of a .hqprj without resolving paths."""
    fields: dict = {"FILE_SRC": [], "FILE_TC": [], "FILE_PC": []}
    try:
        with open(hqprj_path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                s = line.strip()
                if not s or s.startswith("#") or "=" not in s:
                    continue
                k, v = s.split("=", 1)
                k = k.strip()
                v = v.strip()
                if k in ("FILE_SRC", "FILE_TC", "FILE_PC"):
                    if v != "NONE":
                        fields[k].append(v)
                elif k not in fields:
                    fields[k] = v
    except OSError:
        pass
    return fields


def resolve_hqprj_path(hqprj_path: str) -> str:
    """Resolve $WORK_DIR$ references the same way hqprj_parser does."""
    work_dir = os.path.dirname(os.path.abspath(hqprj_path))
    fields = parse_hqprj_fields(hqprj_path)
    resolved: dict = {}
    for key in ("FILE_SRC", "FILE_TC", "FILE_PC"):
        out = []
        for raw in fields.get(key, []):
            p = raw.replace("$WORK_DIR$", work_dir + os.sep)
            p = os.path.normpath(p)
            if not os.path.isabs(p):
                p = os.path.normpath(os.path.join(work_dir, p))
            out.append(p)
        resolved[key] = out
    fields["RESOLVED"] = resolved
    return fields


def _contained(root: str, rel: str) -> str:
    """Resolve a manifest relative path and reject absolute/escaping paths."""
    if not isinstance(rel, str) or not rel.strip():
        raise SocError(
            "PROJECT_PATH_ESCAPE",
            f"清单路径为空或不是字符串: {rel!r}",
            stage="project",
            next="修正 soc.json 中的相对路径",
        )
    norm = rel.replace("\\", "/")
    if os.path.isabs(rel) or re.match(r"^[A-Za-z]:", norm):
        raise SocError(
            "PROJECT_PATH_ESCAPE",
            f"清单路径必须是相对路径，不能使用绝对路径: {rel}",
            stage="project",
            next="将 soc.json 的路径改为工程内相对路径",
        )
    if ".." in norm.split("/"):
        raise SocError(
            "PROJECT_PATH_ESCAPE",
            f"清单路径包含越界片段 '..': {rel}",
            stage="project",
            next="改为工程根目录内的相对路径",
        )
    joined = os.path.normpath(os.path.join(root, rel))
    try:
        real_root = os.path.realpath(root)
        real_joined = os.path.realpath(joined) if os.path.exists(joined) else joined
        if os.path.commonpath([real_root, real_joined]) != real_root:
            raise SocError(
                "PROJECT_PATH_ESCAPE",
                f"清单路径解析到工程根目录之外: {rel}",
                stage="project",
                next="改为工程根目录内的相对路径",
            )
    except ValueError:
        raise SocError(
            "PROJECT_PATH_ESCAPE",
            f"清单路径不在同一盘符或越界: {rel}",
            stage="project",
        )
    return joined


@dataclass
class Project:
    root: str
    manifest_path: Optional[str]
    data: dict
    spec: TargetSpec
    hqprj: Optional[str]
    mcu_dir: Optional[str]
    legacy: bool = False
    warnings: list = field(default_factory=list)
    root_source: str = "manifest"   # manifest | legacy | explicit

    @property
    def target_id(self) -> str:
        return self.spec.id

    @property
    def fpga_dir(self) -> Optional[str]:
        return os.path.dirname(self.hqprj) if self.hqprj else None

    @property
    def preset(self) -> str:
        return str(self.data.get("preset") or "")

    @property
    def project_name(self) -> str:
        if self.hqprj:
            fields = parse_hqprj_fields(self.hqprj)
            return fields.get("PROJ_NAME") or os.path.splitext(os.path.basename(self.hqprj))[0]
        return os.path.basename(self.root)

    @property
    def state_dir(self) -> str:
        return os.path.join(self.root, STATE_DIRNAME)

    @property
    def hqip(self) -> Optional[str]:
        rel = self.data.get("hqip") or self.data.get("ip")
        if rel:
            try:
                return _contained(self.root, rel)
            except SocError:
                return None
        return None

    @property
    def device(self) -> Optional[str]:
        return (self.data.get("device") or "").strip() or None

    def tiny_device(self) -> Optional[str]:
        """Device for the Tiny_SoC target: manifest, else .hqip device key."""
        if self.target_id != "tinysoc":
            return None
        if self.device:
            return self.device
        hqip = self.hqip
        if hqip:
            from . import tiny as tiny_mod
            return tiny_mod.read_hqip_value(hqip, "device") or None
        return None

    def tiny_sim_library(self) -> Optional[str]:
        """ModelSim sim library bound to the Tiny_SoC target device.

        The FPGA family is resolved per device (SEAL for SA5Z/SA5T,
        SEALION for SL2...); the CPU soft-core itself is family-independent.
        Returns None when the device cannot be resolved (caller reports the
        precise error).
        """
        if self.target_id != "tinysoc":
            return None
        dev = self.tiny_device()
        if not dev:
            return None
        from . import targets as targets_mod
        try:
            return targets_mod.sim_library_for_tiny_device(dev)
        except SocError:
            return None

    def fpga_bin_path(self) -> Optional[str]:
        """Scripted -build output path: hq_tcl/<工程名>.bin (R06)."""
        if not self.hqprj:
            return None
        return os.path.join(self.fpga_dir or "", "hq_tcl", f"{self.project_name}.bin")

    def merged_bin_path(self) -> Optional[str]:
        if not self.hqprj:
            return None
        return os.path.join(self.fpga_dir or "", f"{self.project_name}_merged.bin")

    def mcu_bin_path(self) -> str:
        return os.path.join(self.mcu_dir or os.path.join(self.root, "MCU_Prj"),
                            "build", "fw.bin")

    def mcu_elf_path(self) -> str:
        return os.path.join(self.mcu_dir or os.path.join(self.root, "MCU_Prj"),
                            "build", "fw.elf")


def _read_manifest_data(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except OSError as exc:
        raise SocError("PROJECT_INVALID", f"无法读取清单 {path}: {exc}",
                       stage="project", next="检查 soc.json 是否存在且可读")
    except (ValueError, UnicodeDecodeError) as exc:
        raise SocError("PROJECT_INVALID", f"清单不是合法 JSON: {path}: {exc}",
                       stage="project", next="修复 soc.json 的 JSON 语法")
    if not isinstance(data, dict):
        raise SocError("PROJECT_INVALID", f"清单根节点必须是对象: {path}",
                       stage="project")
    schema = data.get("schema")
    if schema != SCHEMA or isinstance(schema, bool):
        raise SocError(
            "UNKNOWN_SCHEMA",
            f"不支持的清单 schema={schema!r}（期望 {SCHEMA}）: {path}",
            stage="project",
            next="使用当前 hqbuddy 创建新工程或按迁移文档更新清单",
        )
    return data


def _ip_names_for_project(root: str, hqprj: Optional[str]) -> list[str]:
    names: list[str] = []
    if hqprj:
        fields = resolve_hqprj_path(hqprj)
        for p in fields["RESOLVED"]["FILE_SRC"]:
            base = os.path.splitext(os.path.basename(p))[0].lower().replace("-", "_")
            names.append(base)
            cand = os.path.splitext(p)[0] + ".hqip"
            if os.path.isfile(cand):
                names.append(os.path.basename(cand).lower().replace("-", "_"))
    fpga_prj = os.path.join(root, "FPGA_Prj")
    if os.path.isdir(fpga_prj):
        for dirpath, _dirnames, filenames in os.walk(fpga_prj):
            for fn in filenames:
                if fn.lower().endswith(".hqip"):
                    names.append(fn.lower().replace("-", "_"))
    return names


def _discover_legacy(root: str) -> Optional[dict]:
    """Find legacy FPGA_Prj/hq_prj/*.hqprj or FPGA_Prj/*.hqprj at *root*."""
    fpga_prj = os.path.join(root, "FPGA_Prj")
    if not os.path.isdir(fpga_prj):
        return None
    candidates: list[str] = []
    nested_dir = os.path.join(fpga_prj, "hq_prj")
    if os.path.isdir(nested_dir):
        candidates.extend(sorted(glob.glob(os.path.join(nested_dir, "*.hqprj"))))
    candidates.extend(sorted(glob.glob(os.path.join(fpga_prj, "*.hqprj"))))
    # de-duplicate while preserving order
    seen = set()
    uniq = []
    for c in candidates:
        key = os.path.normcase(os.path.abspath(c))
        if key not in seen:
            seen.add(key)
            uniq.append(os.path.abspath(c))
    if not uniq:
        return None
    if len(uniq) > 1:
        raise SocError(
            "PROJECT_AMBIGUOUS",
            "发现多个 .hqprj 候选，拒绝按时间猜测: " + "; ".join(uniq),
            stage="project",
            next="删除多余工程文件，或创建 soc.json 显式指定 fpga 路径",
        )
    hqprj = uniq[0]
    mcu = os.path.join(root, "MCU_Prj")
    if not os.path.isdir(mcu):
        # Keep discovery but let stage-specific checks report the missing MCU.
        mcu_rel = None
    else:
        mcu_rel = "MCU_Prj"
    fields = parse_hqprj_fields(hqprj)
    die = fields.get("DIE", "")
    ip_names = _ip_names_for_project(root, hqprj)
    spec = targets_mod.target_from_die(die, ip_names=ip_names)
    rel_fpga = os.path.relpath(hqprj, root).replace("\\", "/")
    return {
        "schema": SCHEMA,
        "target": spec.id,
        "preset": "",
        "fpga": rel_fpga,
        "mcu": mcu_rel or "MCU_Prj",
        "_legacy_mcu_present": mcu_rel is not None,
        "_die": die,
    }


def _validate_manifest_paths(root: str, data: dict, spec: TargetSpec,
                             manifest_path: str) -> tuple[Optional[str], Optional[str], list]:
    warnings: list = []
    fpga_rel = data.get("fpga")
    hqprj = None
    if fpga_rel in (None, ""):
        if spec.id != "tinysoc":
            raise SocError("PROJECT_INVALID", f"清单缺少 fpga 字段: {manifest_path}",
                           stage="project", next="在 soc.json 添加 FPGA 工程相对路径")
    else:
        hqprj = _contained(root, fpga_rel)
        if not os.path.isfile(hqprj):
            raise SocError(
                "PROJECT_INVALID",
                f"清单指定的 FPGA 工程不存在: {hqprj}",
                stage="project",
                next="修复 soc.json 的 fpga 路径",
            )
    mcu_rel = data.get("mcu")
    mcu_dir = None
    if mcu_rel in (None, ""):
        if spec.id in ("sa5z30", "sa5z50", "sk7z80", "tinysoc"):
            raise SocError("PROJECT_INVALID", f"清单缺少 mcu 字段: {manifest_path}",
                           stage="project", next="在 soc.json 添加 MCU 目录")
    else:
        mcu_dir = _contained(root, mcu_rel)
        if not os.path.isdir(mcu_dir):
            raise SocError("PROJECT_INVALID", f"清单指定的 MCU 目录不存在: {mcu_dir}",
                           stage="project", next="修复 soc.json 的 mcu 路径")
    # DIE / IP consistency
    if hqprj:
        fields = parse_hqprj_fields(hqprj)
        die = fields.get("DIE", "")
        if spec.id != "tinysoc":
            if die and not spec.matches_die(die):
                raise SocError(
                    "PROJECT_CONFLICT",
                    f"清单 target={spec.id} 与工程 DIE={die} 冲突（{hqprj}）",
                    stage="project",
                    next="核对 soc.json 的 target 或工程的 DIE",
                )
        else:
            # Tiny_SoC must be identified by IP type, not merely DIE.
            ip_names = _ip_names_for_project(root, hqprj)
            if not any("tiny_soc" in n.replace("-", "_") for n in ip_names) and \
               not data.get("hqip") and not data.get("ip"):
                warnings.append("Tiny_SoC 清单未声明 .hqip，按目标类型继续")
        for key in ("device",):
            dev = data.get(key)
            if dev and die and spec.id != "tinysoc":
                # device may include suffix; compare die prefix only if full part given
                norm_dev = targets_mod.normalize_device_part(dev)
                if not die.upper().startswith(norm_dev.upper()[:len(die)]) and \
                   not norm_dev.upper().startswith(die.upper()):
                    warnings.append(f"清单 device={dev} 与工程 DIE={die} 可能不一致")
    return hqprj, mcu_dir, warnings


def load_project(path: str, *, explicit: bool = False) -> Project:
    """Load a project from a ``soc.json`` file or project root directory."""
    p = os.path.abspath(path)
    manifest_path = None
    root = None
    if os.path.isfile(p) and os.path.basename(p).lower() == MANIFEST_NAME:
        manifest_path = p
        root = os.path.dirname(p)
    elif os.path.isdir(p):
        root = p
        cand = os.path.join(root, MANIFEST_NAME)
        if os.path.isfile(cand):
            manifest_path = cand
        else:
            legacy = _discover_legacy(root)
            if legacy is not None:
                spec = targets_mod.get_target(legacy["target"])
                hqprj = os.path.join(root, legacy["fpga"].replace("/", os.sep))
                mcu_dir = os.path.join(root, legacy["mcu"].replace("/", os.sep))
                warnings = []
                if not legacy.get("_legacy_mcu_present"):
                    warnings.append("旧工程缺少 MCU_Prj 目录（只读发现）")
                return Project(root=root, manifest_path=None, data=legacy, spec=spec,
                               hqprj=hqprj, mcu_dir=mcu_dir, legacy=True,
                               warnings=warnings, root_source="legacy")
            if explicit:
                raise SocError(
                    "PROJECT_NOT_FOUND",
                    f"目录中未找到 soc.json 或旧版 SoC 工程结构: {root}",
                    stage="project",
                    next="传入包含 soc.json 的工程根目录，或先用 hqbuddy -soc new 创建",
                )
            raise SocError(
                "PROJECT_NOT_FOUND",
                f"目录中未找到 soc.json 或旧版 SoC 工程结构: {root}",
                stage="project",
                next="传入包含 soc.json 的工程根目录，或用 --project 指定",
            )
    elif os.path.exists(p):
        raise SocError("PROJECT_INVALID", f"--project 既不是目录也不是 soc.json: {p}",
                       stage="project")
    else:
        raise SocError("PROJECT_NOT_FOUND", f"工程路径不存在: {p}",
                       stage="project", next="检查 --project 参数")

    data = _read_manifest_data(manifest_path)
    target_id = data.get("target")
    if not isinstance(target_id, str) or not target_id:
        raise SocError("PROJECT_INVALID", f"清单缺少 target 字段: {manifest_path}",
                       stage="project")
    spec = targets_mod.get_target(target_id)
    hqprj, mcu_dir, warnings = _validate_manifest_paths(root, data, spec, manifest_path)
    return Project(root=root, manifest_path=manifest_path, data=data, spec=spec,
                   hqprj=hqprj, mcu_dir=mcu_dir, legacy=False,
                   warnings=warnings, root_source="manifest")


def find_project(start: Optional[str] = None, explicit: Optional[str] = None,
                 *, required: bool = True) -> Optional[Project]:
    """Resolve the current project from ``--project`` or by walking upward."""
    if explicit:
        return load_project(explicit, explicit=True)
    cur = os.path.abspath(start or os.getcwd())
    if os.path.isfile(cur):
        cur = os.path.dirname(cur)
    seen = []
    while True:
        seen.append(cur)
        if os.path.isfile(os.path.join(cur, MANIFEST_NAME)):
            return load_project(cur)
        try:
            legacy = _discover_legacy(cur)
        except SocError:
            raise
        if legacy is not None:
            return load_project(cur)
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    if not required:
        return None
    raise SocError(
        "PROJECT_NOT_FOUND",
        "当前目录及上级目录未找到 SoC 工程（soc.json 或 FPGA_Prj）",
        stage="project",
        next="在工程根目录运行，或使用 --project <DIR> 指定",
    )


def save_manifest(root: str, data: dict) -> str:
    """Atomically write a versioned soc.json (used only by ``-soc new``)."""
    path = os.path.join(root, MANIFEST_NAME)
    body = dict(data)
    body.setdefault("schema", SCHEMA)
    fd, tmp = tempfile.mkstemp(prefix=".soc_", suffix=".json", dir=root)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(body, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return path


def legacy_project_fix_hint(project: Project) -> str:
    if project.legacy:
        return "旧工程仅只读发现；请按迁移文档添加 GCC Makefile/链接脚本，或重新 -soc new"
    return ""
