"""Hardware transport for an accepted insight_x build. Caller owns the JTAG lock."""

import hashlib
import json
import re
from collections.abc import Callable
from pathlib import Path

from . import insight, jtag, launcher
from .native import digest, require, save_json


def bitstream(folder, m):
    return folder / "hq_run" / Path(m["outputs"]["bin"]).name


def verify(folder, m):
    out = m["outputs"]
    require(
        digest(bitstream(folder, m)) == out["bin_sha256"],
        "Bitstream verification failed; rebuild with build --rebuild.",
    )
    require(
        digest(folder / "hbix_debug.hqip") == out["vla"]["contract_sha256"],
        "Joint IP configuration verification failed; rebuild with build --rebuild.",
    )


def _parse_module_contract(v_path: str, module: str) -> dict:
    """Parse the wizard-generated module: declared port widths and the
    HQ_VLA0/HQ_VIO synthesis attributes (the RTL-side copy of the contract).
    The .v header is non-ANSI (names in the header, declarations after)."""
    try:
        txt = Path(v_path).read_text(encoding="utf8", errors="replace")
    except OSError:
        return {}
    m = re.search(rf"\bmodule\s+{re.escape(module)}\s*\(", txt)
    if not m:
        return {}
    body = txt[m.start() :]
    m_end = re.search(r"\bendmodule\b", body)
    if m_end:
        body = body[: m_end.end()]
    ports = {}
    for pm in re.finditer(r"\b(input|output|inout)\s+(?:\[(\d+):(\d+)\]\s*)?(\w+)\s*;", body):
        d, hi, lo, name = pm.group(1), pm.group(2), pm.group(3), pm.group(4)
        width = (int(hi) - int(lo) + 1) if hi is not None else 1
        ports[name] = (d, width)
    attrs = {}
    ma = re.search(r'HQ_VLA0="([^"]*)"', body)
    if ma:
        attrs["vla"] = ma.group(1)
    mv = re.search(r'HQ_VIO="([^"]*)"', body)
    if mv:
        attrs["vio"] = mv.group(1)
    return {"ports": ports, "attrs": attrs}


def validate_rtl(path, expected, spec):
    mod = _parse_module_contract(path, "hbix_debug")
    require(
        mod.get("ports") == expected,
        "Generated IP port directions or widths do not match the plan.",
    )
    la = {
        f"dep={spec['depth']}",
        f"pos={spec['position']}",
        "win_num=1",
        "trigger_level=1",
        "add_reg=True",
        "ram_full=True",
    }
    la.update(f"{p['port']}={p['width']}=0" for p in spec["probes"])
    width = spec["outputs"]
    io = {f"pi0={spec['inputs']}", f"po0={width}:{width}'h0"}
    require(
        la == set(mod["attrs"].get("vla", "").split())
        and io == set(mod["attrs"].get("vio", "").split()),
        "Generated joint IP attributes do not match the plan.",
    )


def _pad_la_command_frames(path: str, output_width: int, *, command_ir=0x32, drive=0) -> None:
    """Carry the VIO shift register through single-window LA commands."""
    with open(path, encoding="ascii") as f:
        text = f.read()
    commands = re.compile(r"(?im)^[ \t]*(SIR|SDR)\s+(\d+)\s+([^;]+);")
    ir = None
    count = 0

    def pad(match):
        nonlocal ir, count
        kind, bits, body = match.groups()
        if kind.upper() == "SIR":
            tdi = re.search(r"\bTDI\s*\(([0-9a-f]+)\)", body, re.I)
            ir = int(tdi[1], 16) if tdi else None
            return match[0]
        if ir != command_ir:
            return match[0]
        if int(bits) != 10 or not re.fullmatch(
            r"TDI\s*\([0-9a-f]+\)(?:\s+TDO\s*\([0-9a-f]+\)\s+MASK\s*\([0-9a-f]+\))?\s*", body, re.I
        ):
            raise ValueError(f"Unsupported joint LA command frame: {match[0]}")
        size = 10 + output_width
        digits = (size + 3) // 4

        def shifted(word):
            value = int(word[1], 16)
            if value >= 1 << 10:
                raise ValueError(f"Joint LA command exceeds 10 bits: {match[0]}")
            low = 0
            if word.start() == body.index("("):
                low = int(format(drive, f"0{output_width}b")[::-1], 2)
            return f"({(value << output_width) | low:0{digits}X})"

        body = re.sub(r"\(([0-9a-f]+)\)", shifted, body, flags=re.I)
        count += 1
        return f"SDR {size} {body};"

    if not 0 <= drive < (1 << output_width):
        raise ValueError("Drive value exceeds VIO width.")
    updated = commands.sub(pad, text)
    if not count:
        raise ValueError(f"No joint LA command frames found to pad: {path}")
    with open(path, "w", encoding="ascii") as f:
        f.write(updated)


def context(prj):
    proj = insight.resolve_insight_project(prj, require_hqins=False)
    root = Path(prj).parent / "session"
    return dict(
        proj,
        hqins_dir=str(root),
        hqins=str(root / "hq_import.hqins"),
        ddf=str(root / "hq_import/_relocate_vla.ddf"),
    )


def _generate(ctx, op):
    version = launcher.require_hqfpga_version()
    name = op.split()[0]
    log = jtag.session_dir(ctx, name)
    path = str(Path(log) / (name + ".svf"))
    cmds = [
        f"insight.svf_generator.start -svf_file_path {{{insight._tcl_path(path)}}} -device_die {ctx['die']}",
        "insight.svf_generator." + op,
        "insight.svf_generator.write",
    ]
    insight._run_hqfpga_cmds(version["hqfpga_path"], cmds, cwd=log)
    return version, log, path


def transfer(ctx, op, generate_only=False):
    version, log, path = _generate(ctx, op)
    if generate_only:
        return Path(path).read_bytes()
    return insight._play_svf(version["cable_path"], path, session=log)


def read(prj, m):
    width = m["spec"]["inputs"]
    tdo = transfer(context(prj), f"vio_read -bit_length {width}")
    return _decode_read(width, tdo)


def _decode_read(width, tdo):
    vals = [v for v in tdo if v and re.fullmatch("[0-9a-fA-F]+", v)]
    require(vals, "No VIO readback data obtained; check the download and JTAG.")
    raw = int(vals[-1], 16)
    require(raw < 1 << width, "VIO readback value exceeds expected width.")
    return int(f"{raw:0{width}b}"[::-1], 2)


def prepare_reader(prj: str, width: int, *, manifest: dict | None = None) -> Callable[[], int]:
    """Reuse one vendor-generated read command within a locked polling session."""
    ctx = context(prj)
    op = f"vio_read -bit_length {width}"
    if manifest is None:
        version, log, path = _generate(ctx, op)
    else:
        version = launcher.require_hqfpga_version()
        data = _template(ctx, manifest, width, version["hqfpga_path"], "read")
        require(data, "Empty VIO read command.")
        log = jtag.session_dir(ctx, "vio_read")
        path = str(Path(log) / "vio_read.svf")
        Path(path).write_bytes(data)
    require(Path(path).stat().st_size, "Empty VIO read command.")
    cable = version["cable_path"]

    def replay() -> int:
        return _decode_read(width, insight._play_svf(cable, str(path), session=log))

    return replay


def write_op(width, value):
    require(0 <= value < 1 << width, "Drive value exceeds VIO width.")
    return (
        f"vio_write -value {width}'b{value:0{width}b} "
        "-radix_type Binary -is_vla_mode True -is_multi_window False"
    )


def write(prj, m, value):
    transfer(context(prj), write_op(m["spec"]["outputs"], value))


_TDI = re.compile(
    rb"(?im)^[ \t]*SDR\s+(\d+)\s+TDI\s*\(([0-9a-f]+)\)"
    rb"(?:\s+TDO\s*\((\2)\)\s+MASK\s*\(0+\))?[^;]*;"
)


def _patch_write(zero: bytes, width: int, value: int) -> bytes:
    """Patch the low, reversed VIO field only in a verified joint frame."""
    bits = int(f"{value:0{width}b}"[::-1], 2)

    def replace(match):
        if int(match[1]) != width + 10:
            return match[0]
        word = int(match[2], 16)
        if word >= 1 << (width + 10) or word & ((1 << width) - 1):
            return match[0]
        digits = f"{word | bits:0{len(match[2])}X}".encode()
        frame = match[0]
        # Some builds mirror TDI in a fully masked TDO. Preserve real comparisons.
        for group in (3, 2) if match[3] else (2,):
            start = match.start(group) - match.start()
            frame = frame[:start] + digits + frame[start + len(match[group]) :]
        return frame

    return _TDI.sub(replace, zero)


def _template(ctx: dict, m: dict, width: int, exe: str, action: str) -> bytes | None:
    """Accept the patch rule only after exact comparison with vendor outputs."""
    cache = Path(ctx["hqins_dir"]) / f"vio_{action}_template.json"
    key = [
        2 if action == "write" else 1,
        action,
        m["build_id"],
        m["outputs"]["vla"]["contract_sha256"],
        ctx["die"],
        width,
        exe,
        Path(exe).stat().st_mtime_ns,
    ]
    try:
        record = json.loads(cache.read_text(encoding="utf8"))
        data = bytes.fromhex(record["data"])
        if record["key"] == key and hashlib.sha256(data).hexdigest() == record["sha256"]:
            return data or None
    except (OSError, KeyError, TypeError, ValueError):
        pass

    if action == "read":
        data = transfer(ctx, f"vio_read -bit_length {width}", generate_only=True)
        require(data, "Empty VIO read command.")
    else:
        data = _verify_writer(ctx, width)
    cache.parent.mkdir(parents=True, exist_ok=True)
    save_json(cache, dict(key=key, data=data.hex(), sha256=hashlib.sha256(data).hexdigest()))
    return data or None


def _verify_writer(ctx: dict, width: int) -> bytes:
    def generate(value):
        return transfer(ctx, write_op(width, value), generate_only=True)

    zero = generate(0)
    # Give each bit a distinct signature across the test vectors.
    patterns = [(1 << width) - 1]
    for shift in range((width - 1).bit_length()):
        patterns.append(sum(1 << bit for bit in range(width) if bit & (1 << shift)))
    for value in patterns:
        patched = _patch_write(zero, width, value)
        if not zero or patched == zero or patched != generate(value):
            return b""
    return zero


def prepare_writer(prj: str, m: dict, value: int) -> Callable[[], None]:
    """Prepare one concrete write for guarded playback under the caller's JTAG lock."""
    ctx = context(prj)
    width = m["spec"]["outputs"]
    op = write_op(width, value)
    version = launcher.require_hqfpga_version()
    zero = _template(ctx, m, width, version["hqfpga_path"], "write")
    if zero is None:
        version, log, path = _generate(ctx, op)
    else:
        log = jtag.session_dir(ctx, "vio_write")
        path = str(Path(log) / "vio_write.svf")
        Path(path).write_bytes(_patch_write(zero, width, value))

    def replay() -> None:
        insight._play_svf(version["cable_path"], path, session=log)

    return replay


def session(prj, m):
    ctx = context(prj)
    spec = m["spec"]
    root = Path(ctx["hqins_dir"])
    work = root / "hq_import"
    work.mkdir(parents=True, exist_ok=True)
    init = root / "vio_init.svf"
    if not init.exists():
        init.write_bytes(transfer(ctx, write_op(spec["outputs"], 0), generate_only=True))
    if Path(ctx["hqins"]).exists() and Path(ctx["ddf"]).exists():
        return ctx
    top = ctx["top"]

    def entry(name, hi):
        suffix = "" if name == "ref_clk" else f"[{hi}:0]"
        return dict(
            ip_signal_name=f"{name}__INS_{top}__INS0",
            lsb=0,
            msb=hi,
            module_name=top,
            raw_signal_name=name,
            show_hier_name=f"{top}/{name}{suffix}",
            show_name=name,
        )

    probes = [entry(p["port"], p["width"] - 1) for p in spec["probes"]]
    order = [p["ip_signal_name"] for p in probes]
    la = dict(
        la_list=[
            dict(
                clk_list=[entry("ref_clk", 0)],
                s_list=[],
                t_list=[],
                st_list=probes,
                data_in_order=order,
                trig_in_order=order,
            )
        ]
    )
    data = dict(
        module_name=top,
        sample_list=[],
        trigger_list=[],
        sample_and_trigger_list=[p["show_name"] for p in probes],
        normal_signals=[
            dict(
                signal_name=p["show_name"],
                sample_type=4,
                raw_lsb=0,
                raw_msb=p["msb"],
                slice_lsb=0,
                slice_msb=p["msb"],
            )
            for p in probes
        ],
    )
    sig = dict(
        version="0.0.3",
        module_sample_list=[
            dict(clk_module_name=top, clk_signal_name="ref_clk", modules_sample_data=[data])
        ],
    )
    for stale in work.glob("trigger_*.json"):
        stale.unlink()
    Path(ctx["hqins"]).write_text(insight._initial_hqins(ctx, []), encoding="utf8")
    insight._rewrite_hqins_sections(ctx, sig, la)
    for section, value in (
        ("MEMORY DEPTH INFO", spec["depth"]),
        ("TRIGGER POSITION", spec["position"]),
        ("TRIGGER LEVEL", 1),
    ):
        insight._rewrite_hqins_section_value(ctx, section, f"0_LA:{value}")
    insight.sync_sample_freq(ctx, explicit_period=spec["period_ns"])
    insight._write_ddf_from_la(ctx, la)
    return ctx
