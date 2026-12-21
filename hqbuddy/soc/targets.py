# -*- coding: utf-8 -*-
"""Target capability table for the unified SoC subsystem.

Every target (sa5z30, sa5z50, sk7z80, tinysoc) is described here once:
DIE matching, device family, CPU core, GCC flags/memory layout, preset source,
merge model and stage capabilities.  Capability values are one of
``supported`` / ``experimental`` / ``unsupported``; local availability
(missing tool / model) is computed separately by the doctor/preflight code.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Optional

from .errors import SocError

# Capability states
SUPPORTED = "supported"
EXPERIMENTAL = "experimental"
UNSUPPORTED = "unsupported"


@dataclass(frozen=True)
class MemorySpec:
    name: str
    base: int
    size: int


@dataclass(frozen=True)
class TargetSpec:
    id: str
    display: str
    family: str  # HqFpga family token (SEAL / SHARK / SEALION)
    core: str  # cm3 / star / riscv
    die_prefixes: tuple[str, ...]
    gcc_component: Optional[str]  # "arm" / "riscv" / None
    gcc_flags: tuple[str, ...]
    irom: MemorySpec
    iram: MemorySpec
    merge_model: Optional[str]
    preset_source: str  # "bundled:cm3" / "bundled:star" / "vendor-zip:sk7z80" / "builtin:tinysoc"
    gcc_supported_presets: tuple[str, ...]
    capabilities: dict = field(default_factory=dict)
    sim_library: Optional[str] = None
    wrapper_relpath: Optional[str] = None
    notes: str = ""

    def capability(self, stage: str) -> str:
        return self.capabilities.get(stage, UNSUPPORTED)

    def matches_die(self, die: str) -> bool:
        up = normalize_device_part(die).upper()
        return any(up == p.upper() or up.startswith(p.upper() + "-") for p in self.die_prefixes)


def normalize_device_part(part: str) -> str:
    """Canonicalize a part like ``SA5Z-50-D0-7F484-C`` -> ``...7F484C``."""
    part = (part or "").strip()
    return re.sub(r"-([A-Za-z]+)$", r"\1", part)


# Order matters for list output.
TARGET_ORDER = ("sa5z30", "sa5z50", "sk7z80", "tinysoc")

TARGETS: dict[str, TargetSpec] = {
    "sa5z30": TargetSpec(
        id="sa5z30",
        display="SA5Z-30 (Cortex-M3)",
        family="SEAL",
        core="cm3",
        die_prefixes=("SA5Z-30",),
        gcc_component="arm",
        gcc_flags=("-mcpu=cortex-m3", "-mthumb", "-mfloat-abi=soft"),
        irom=MemorySpec("IROM", 0x00000000, 0x00040000),  # 256 KiB
        iram=MemorySpec("IRAM", 0x20000000, 0x00020000),  # 128 KiB
        merge_model="SA30K",
        preset_source="bundled:cm3",
        gcc_supported_presets=("ex4_uart",),
        capabilities={
            "new": SUPPORTED,
            "fpga": SUPPORTED,
            "mcu": SUPPORTED,
            "build_all": SUPPORTED,
            "merge": SUPPORTED,
            "sim_smoke": UNSUPPORTED,  # not yet verified for 30K
            "sim_firmware": UNSUPPORTED,
            "download": UNSUPPORTED,  # no implicit download via -soc
        },
        sim_library="XiST_SEAL",
        notes="Known download model is SA30K; same-named star across 80K/30K/50K is not reused between families.",
    ),
    "sa5z50": TargetSpec(
        id="sa5z50",
        display="SA5Z-50 (Cortex-M33 STAR)",
        family="SEAL",
        core="star",
        die_prefixes=("SA5Z-50",),
        gcc_component="arm",
        gcc_flags=("-mcpu=cortex-m33", "-mthumb", "-mfloat-abi=soft"),
        irom=MemorySpec("IROM", 0x00000000, 0x00200000),  # 2 MiB
        iram=MemorySpec("IRAM", 0x20000000, 0x00020000),  # 128 KiB
        merge_model="SA50K",
        preset_source="bundled:star",
        gcc_supported_presets=("ex4_uart",),
        capabilities={
            "new": SUPPORTED,
            "fpga": SUPPORTED,
            "mcu": SUPPORTED,
            "build_all": SUPPORTED,
            "merge": SUPPORTED,
            "sim_smoke": UNSUPPORTED,
            "sim_firmware": UNSUPPORTED,
            "download": UNSUPPORTED,
        },
        sim_library="XiST_SEAL",
        notes="Known download model is SA50K.",
    ),
    "sk7z80": TargetSpec(
        id="sk7z80",
        display="SK7Z-80 (STAR Cortex-M33 / SHARK)",
        family="SHARK",
        core="star",
        die_prefixes=("SK7Z-80",),
        gcc_component="arm",
        gcc_flags=("-mcpu=cortex-m33", "-mthumb", "-mfloat-abi=soft"),
        irom=MemorySpec("IROM", 0x00000000, 0x00200000),  # 2 MiB
        iram=MemorySpec("IRAM", 0x20000000, 0x00020000),  # 128 KiB
        merge_model=None,
        preset_source="vendor-zip:sk7z80",
        gcc_supported_presets=("ex4_uart",),
        capabilities={
            "new": SUPPORTED,
            "fpga": UNSUPPORTED,  # requires independent evidence
            "mcu": SUPPORTED,
            "build_all": UNSUPPORTED,
            "merge": UNSUPPORTED,  # must never borrow SA50K parameters
            "sim_smoke": SUPPORTED,  # encrypted xsSTAR.vp via XiST_SHARK
            "sim_firmware": SUPPORTED,  # requires verified preload interface
            "download": UNSUPPORTED,
        },
        sim_library="XiST_SHARK",
        wrapper_relpath="FPGA_Prj/ipcore_dir/STAR_Processor/xsIP_STAR_Processor.v",
        notes="Does not inherit SA50K IP, library, board type, merge or download parameters.",
    ),
    "tinysoc": TargetSpec(
        id="tinysoc",
        display="Tiny_SoC (XiST RISC-V soft-core)",
        family="SEALION",
        core="riscv",
        die_prefixes=(),  # determined by manifest/IP type, not DIE
        gcc_component="riscv",
        gcc_flags=("-march=rv32i", "-mabi=ilp32"),
        irom=MemorySpec("OnChipRAM", 0xF0000000, 0x00080000),  # up to 512 KiB
        iram=MemorySpec("OnChipRAM", 0xF0000000, 0x00080000),
        merge_model=None,
        preset_source="builtin:tinysoc",
        gcc_supported_presets=("ex4_uart",),
        capabilities={
            "new": SUPPORTED,
            "fpga": SUPPORTED,
            "mcu": SUPPORTED,
            "build_all": SUPPORTED,  # fw -> 4 lanes -> IP regen -> FPGA
            "merge": UNSUPPORTED,  # firmware is embedded in IP, no cable merge
            "sim_smoke": SUPPORTED,
            "sim_firmware": SUPPORTED,
            "download": UNSUPPORTED,
        },
        sim_library="XiST_SEALION",
        notes="Resolved from manifest and IP type, not from DIE CPU inference; no ARM cable merge.",
    ),
}

TARGET_ALIASES = {
    "sa5z-30": "sa5z30",
    "30k": "sa5z30",
    "cm3": "sa5z30",
    "sa5z-50": "sa5z50",
    "50k": "sa5z50",
    "star": "sa5z50",
    "sk7z-80": "sk7z80",
    "80k": "sk7z80",
    "tiny": "tinysoc",
    "tiny_soc": "tinysoc",
    "tiny-soc": "tinysoc",
}


def get_target(target_id: str) -> TargetSpec:
    key = (target_id or "").strip().lower()
    key = TARGET_ALIASES.get(key, key)
    if key not in TARGETS:
        raise SocError(
            "UNKNOWN_TARGET",
            f"unknown target '{target_id}'; available targets: {', '.join(TARGET_ORDER)}",
            stage="parse",
            next="hqbuddy -soc list",
        )
    return TARGETS[key]


def target_for_project(target_id: str) -> TargetSpec:
    return get_target(target_id)


def target_from_die(die: str, *, ip_names: Optional[list[str]] = None) -> TargetSpec:
    """Bind a hardware target from DIE and (for Tiny_SoC) associated IPs.

    A same-named ``star`` core in SA5Z-50 and SK7Z-80 maps to different
    targets purely by full DIE prefix; an unknown DIE is rejected.
    """
    if ip_names and any("tiny_soc" in (n or "").lower().replace("-", "_") for n in ip_names):
        return TARGETS["tinysoc"]
    up = normalize_device_part(die).upper()
    matches = [t for t in TARGETS.values() if t.id != "tinysoc" and t.matches_die(up)]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise SocError(
            "UNKNOWN_TARGET",
            f"cannot identify a supported SoC target from DIE '{die}' (SA5Z-30/SA5Z-50/SK7Z-80)",
            stage="project",
            next="check the DIE in .hqprj or add a soc.json manifest to the project",
        )
    raise SocError(
        "TARGET_MISMATCH",
        f"DIE '{die}' matches multiple targets: {', '.join(t.id for t in matches)}",
        stage="project",
    )


def list_capabilities(spec: Optional[TargetSpec] = None) -> list[dict]:
    specs = [spec] if spec else [TARGETS[k] for k in TARGET_ORDER]
    rows = []
    for s in specs:
        for stage in ("new", "fpga", "mcu", "build_all", "merge", "sim_smoke", "sim_firmware"):
            rows.append(
                {
                    "target": s.id,
                    "stage": stage,
                    "status": s.capabilities.get(stage, UNSUPPORTED),
                }
            )
    return rows


def target_stage_capability(spec: TargetSpec, stage: str) -> str:
    return spec.capabilities.get(stage, UNSUPPORTED)


# ---------------------------------------------------------------------------
# Tiny_SoC per-device family resolution (P0 round 2)
# ---------------------------------------------------------------------------

# CPU soft-core families must not be hard-bound to the target table: Tiny_SoC
# is deployed on both SEAL (SA5Z/SA5T) and SEALION (SL2...) FPGAs.  These are
# the only two FPGA families the official Tiny_SoC IP supports today; anything
# else is rejected instead of guessed (R03: unknown family is an error).
TINY_SUPPORTED_FAMILIES = {
    "SEAL": "XiST_SEAL",
    "SEALION": "XiST_SEALION",
}


def family_for_tiny_device(device: str) -> str:
    """Resolve the HqFpga family token for a Tiny_SoC target device.

    Priority: the installed HqFpga device database (dv_list.xml, same data
    every other command uses) -> explicit prefix map for parts the database
    may not cover -> error.  ``SHARK``/unknown prefixes are rejected.
    """
    dev = normalize_device_part(device or "").upper()
    if not dev:
        raise SocError("BAD_ARGUMENT", "Tiny_SoC device part is empty", stage="create")
    try:
        from ... import device as device_mod

        fam = device_mod.get_family_for_device(dev)
        if fam and fam.upper() in TINY_SUPPORTED_FAMILIES:
            return fam.upper()
        if fam:
            raise SocError(
                "UNKNOWN_TARGET",
                f"Tiny_SoC does not support device '{device}' (device-database family {fam} is not "
                f"within SEAL/SEALION support)",
                stage="project",
            )
    except ImportError:
        pass
    # Device database unavailable: fall back to an explicit prefix map so
    # unsupported prefixes (SHARK/SL3/...) still fail instead of guessing.
    if dev.startswith(("SA5Z", "SA5T")):
        return "SEAL"
    if dev.startswith("SL2"):
        return "SEALION"
    raise SocError(
        "UNKNOWN_TARGET",
        f"cannot determine the FPGA family for Tiny_SoC device '{device}' (supported: SA5Z/SA5T -> SEAL, "
        f"SL2 series -> SEALION)",
        stage="project",
        next="use the full DIE-SPEEDPACKAGE-CONDITION part number, e.g. SL2S-25E-8U213C or "
        "SA5Z-30-D1-8U213C",
    )


def sim_library_for_tiny_device(device: str) -> str:
    """ModelSim library for a Tiny_SoC target device (family must be resolved)."""
    fam = family_for_tiny_device(device)
    return TINY_SUPPORTED_FAMILIES[fam]


def project_root_from_hqprj(hqprj: str) -> str:
    """Return the SoC project root for a .hqprj in either known layout."""
    d = os.path.dirname(os.path.abspath(hqprj))
    if os.path.basename(d) == "hq_prj":
        fpga = os.path.dirname(d)
        if os.path.basename(fpga).lower().startswith("fpga_prj"):
            return os.path.dirname(fpga)
    if os.path.basename(d).lower().startswith("fpga_prj"):
        return os.path.dirname(d)
    return d
