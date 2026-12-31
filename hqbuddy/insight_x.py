"""Standalone, project-local LA + VIO workflow."""

import argparse
import contextlib
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from decimal import Decimal
from pathlib import Path

from . import buildman, device, insight, jtag, launcher, projectfile, stageflow
from . import xhardware as hw
from .hqprj_parser import parse_hqprj
from .native import digest, require, save_json
from .xinstrument import hierarchy, instrument, plan, signals

# Vendor cable output may use a full-width colon after "error" or "fail".
_ERROR_RE = re.compile(r"\b(error|fail(?:ed)?)\b\s*[:" + chr(0xFF1A) + r"]", re.I)
# Legacy Chinese wording still emitted by the insight workflow (matched verbatim).
_TIMEOUT_TEXT = "".join(chr(c) for c in (0x89E6, 0x53D1, 0x8D85, 0x65F6))
_FORCE_HINT = chr(0x52A0) + " -force"
_FORCE_HINT_FIXED = chr(0x52A0) + " --force"


def load(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, f"Duplicate JSON field: {key}")
            result[key] = value
        return result

    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)


def fingerprint(project, version, config):
    inputs = buildman.compute_inputs(
        {"hqprj": str(project), "work_dir": str(project.parent)}, version, [], config, shadow=True
    )
    require(not inputs["missing_sources"], f"Missing source file: {inputs['missing_sources']}")
    project_data = parse_hqprj(str(project))
    for path in project_data["tc"] + project_data["pc"]:
        require(Path(path).is_file(), f"Missing constraint file: {path}")
    inputs["includes"] = [
        entry
        for entry in inputs["includes"]
        if not Path(entry["path"]).is_relative_to(project.parent / "hqins_x")
    ]
    inputs["schema"] = 2
    return hashlib.sha256(json.dumps(inputs, ensure_ascii=False).encode()).hexdigest()


def dependencies(folder):
    # rtl.srcfiles.list includes files nested via Verilog include directives.
    names = (folder / "hqins_run/hq_srcfile.f").read_text(encoding="utf-8-sig").splitlines()
    files = [Path(n.strip()) for n in names if n.strip()]
    require(
        files and all(f.is_absolute() and f.is_file() for f in files),
        "Expanded file list is incomplete.",
    )
    return {str(f): digest(f) for f in files}


def fresh_build(project, version, config, manifest):
    deps = manifest.get("dependencies")
    return (
        manifest["project"] == str(project)
        and bool(deps)
        and manifest["fingerprint"] == fingerprint(project, version, config)
        and all(Path(p).is_file() and digest(Path(p)) == h for p, h in deps.items())
    )


def shadow(project, folder):
    """Resolve product inputs against their original root, isolate every output."""
    lines = []
    for line in projectfile.read_lines(str(project)):
        key, _, value = line.strip().partition("=")
        if key == "OUT_DIR":
            continue
        if key in {
            "FILE_SRC",
            "FILE_TC",
            "FILE_PC",
            "FILE_SRC_DISABLED",
            "RTL_9",
        } and value not in ("NONE", ""):
            path = project.parent / value.replace("$WORK_DIR$", "")
            line = key + "=" + path.resolve().as_posix()
        lines.append(line.rstrip())
    target = folder / project.name
    target.write_text("\n".join([*lines, "OUT_DIR=hq_run", ""]), encoding="utf8")
    return insight.resolve_insight_project(str(target), require_hqins=False)


def generate(folder, version, spec, part):
    base = Path(version["path"]) / "build"
    depot = base / "ipcreator/sup_files/ipdepot/vla"
    exe = depot / "_ipgen_/hq_vla_ins.exe"
    util = base / "common/util"
    ip = folder / "hbix_debug.hqip"
    rtl = ip.with_suffix(".v")
    ports = "\n".join(
        f"probe_port_{n}:{p['width']}:Sample and Trigger" for n, p in enumerate(spec["probes"])
    )
    ow = spec["outputs"]
    settings = f"""[General]
LA_NUM:1
VLA_0={{
probe_num:{len(spec["probes"])}
sample_depth:{spec["depth"]}
window_num:1
add_reg:True
trig_pos:{spec["position"]}
ram_full:True
generate_net:False
trigger_level:1
{ports}
 }}

VIO={{
input_count=1
output_count=1
probe_in={{
probe_in0:{spec["inputs"]}
 }}
probe_out={{
probe_out0:{ow}:{ow}'h0
 }}
 }}

[File]
output_module=hbix_debug

[IP]
device={part}
meta_file={depot.as_posix()}/vla/VLA.xml
"""
    ip.write_text(settings, encoding="utf8")
    # The vendor GUI generator may stay resident after finishing its output.
    # Use the documented two-stage workflow in this new build directory only.
    marker = folder / ".debug.txt"
    marker.touch(exist_ok=False)
    try:
        with subprocess.Popen(
            [exe, "-lang", "eng", "-gen", ip, "-hq_exe", version["hqfpga_path"]],
            cwd=folder,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as proc:
            try:
                deadline = time.monotonic() + 60
                while not rtl.exists() or not rtl.read_bytes().rstrip().endswith(
                    b"`pragma protect end"
                ):
                    require(
                        time.monotonic() < deadline,
                        f"Joint IP generation timed out (generator may have rejected config): {ip}",
                    )
                    time.sleep(0.2)
            finally:
                if proc.poll() is None:
                    proc.terminate()
        subprocess.run(
            [util / "hq_ipencrypt.exe", "-f", rtl, "-po", "-r", "-pk", util / "keys.txt"],
            cwd=folder,
            capture_output=True,
            timeout=45,
            check=True,
        )
        require(b"end_protected" in rtl.read_bytes(), "Joint IP protection section is incomplete.")
    finally:
        marker.unlink(missing_ok=True)
        if rtl.exists() and b"end_protected" not in rtl.read_bytes():
            rtl.unlink()

    def fields(text):
        return [line.strip().lower() for line in text.splitlines() if line.strip()]

    require(
        fields(ip.read_text(encoding="utf8")) == fields(settings),
        "Generator modified the joint IP configuration.",
    )
    expected = {p["port"]: ("input", p["width"]) for p in spec["probes"]}
    expected.update(
        ref_clk=("input", 1), probe_in0=("input", spec["inputs"]), probe_out0=("output", ow)
    )
    hw.validate_rtl(rtl, expected, spec)
    return rtl, ip


def prepare(project, folder, config, version, listing=None):
    proj = shadow(project, folder)
    with (folder / "elaborate.log").open("wb") as log:
        insight.run_init(proj, log=log)
    tree = hierarchy(insight._load_dump_json(proj), proj["top"])
    if listing is not None:
        return [s for s in signals(tree) if listing.lower() in s["path"].lower()]
    spec = plan(tree, config)
    tag = int.from_bytes(os.urandom(2), "big") or 1
    source = folder / "hqins_run/hq_import/hq_import_parser_staticelab_dump.v"
    derived = folder / "hbix_design.v"
    derived.write_text(
        instrument(source.read_text(encoding="utf8"), tree, spec, tag), encoding="utf8"
    )
    save_json(folder / "plan.json", spec)
    return proj, spec, tag, derived


def build(project, root, config, version, folder, dry=False):
    key = fingerprint(project, version, config)
    proj, spec, tag, rtl = prepare(project, folder, config, version)
    if dry:
        return spec
    deps = dependencies(folder)
    ip, contract = generate(folder, version, spec, device.get_device(str(project)))
    build_id = folder.name
    out = stageflow.run_stage_build(
        proj,
        version["hqfpga_path"],
        build_id,
        main_mode=True,
        post_route_check=True,
        file_src_override=[str(rtl), str(ip)],
    )
    require(
        out["vla_check"].get("vla") in ("1", "true", "True"),
        f"VLA not detected after place and route: {out['vla_check']}",
    )
    require(
        key == fingerprint(project, version, config) and deps == dependencies(folder),
        "Inputs changed during build; rebuild required.",
    )
    out["vla"] = dict(module="hbix_debug", contract_sha256=digest(contract))
    manifest = dict(
        kind="insight_x",
        build_id=build_id,
        outputs=out,
        config=config,
        spec=spec,
        fingerprint=key,
        tag=tag,
        project=str(project),
        dependencies=deps,
    )
    path = folder / "hq_run/.build_manifest.json"
    save_json(path, manifest)
    record = dict(id=build_id, sha256=digest(path))
    save_json(folder / "accepted.json", record)
    save_json(root / "current.json", record)
    return dict(build=build_id, bin=out["bin"], timing=out.get("timing"), spec=spec)


def current(root, index="current.json"):
    record = load(root / index)
    require(re.fullmatch(r"run_\w+", record["id"]), "Invalid build index.")
    folder = root / record["id"]
    path = folder / "hq_run/.build_manifest.json"
    require(digest(path) == record["sha256"], "Build manifest changed; refusing to use it.")
    manifest = load(path)
    require(manifest["build_id"] == folder.name, "Build ID mismatch.")
    return folder, manifest


def _select_run(root, opts):
    if opts.command == "program":
        if not opts.id:
            return current(root)
        require(re.fullmatch(r"run_\w+", opts.id), "Invalid run ID.")
        for index in ("current.json", "programmed.json", f"{opts.id}/accepted.json"):
            if (root / index).exists() and load(root / index)["id"] == opts.id:
                return current(root, index)
        raise ValueError("No verified manifest index for this run. Rebuild before programming.")
    if (root / "programmed.json").exists():
        folder, manifest = current(root, "programmed.json")
        record = load(root / "programmed.json")
        out = manifest["outputs"]
        contract = out["vla"]["contract_sha256"]
        require(
            record.get("contract_sha256", contract) == contract, "Programmed contract mismatch."
        )
        if "bin_sha256" in record:
            require(re.fullmatch("[0-9a-f]{64}", record["bin_sha256"]), "Invalid BIN digest.")
            manifest = dict(manifest, programmed_bin=record["bin_sha256"])
        return folder, manifest
    return current(root)


def _fresh(project, root, version, m):
    try:
        return fresh_build(project, version, load(root / "config.json"), m)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _matches_device(original: str, candidate: str) -> bool:
    """Standalone XPN bitgen may omit the letters after the package pin count."""
    if not original or not candidate:
        return False
    bare = re.sub(r"(-\d+[A-Za-z]+\d+)[A-Za-z]+$", r"\1", original)
    return candidate in (original, bare)


def _external_bin(path, base):
    from .downloader import read_bitstream_header

    candidate = read_bitstream_header(str(path))
    original = read_bitstream_header(str(base))
    require(
        path.suffix.lower() == ".bin"
        and original
        and candidate
        and candidate["size"] > 512
        and candidate["status"].startswith("Final")
        and _matches_device(original["device"], candidate["device"])
        and all(original[k] and original[k] == candidate[k] for k in ("design", "architecture")),
        "Expected a Final BIN matching the accepted design, device and architecture.",
    )
    return digest(path)


def decode(spec, raw, tag):
    outputs = spec["outputs"]
    drive = raw & ((1 << outputs) - 1)
    raw >>= outputs
    values = {}
    for pin in reversed(spec["probes"]):
        values[pin["alias"]] = raw & ((1 << pin["width"]) - 1)
        raw >>= pin["width"]
    require(
        raw == tag,
        f"Hardware ID mismatch (expected {tag:04x}, read {raw:04x}); verify the board and program again.",
    )
    active = {}
    for pin in spec["probes"]:
        if pin["role"] == "drive":
            val = drive >> pin["offset"]
            if val & (1 << pin["width"]):
                active[pin["alias"]] = val & ((1 << pin["width"]) - 1)
    return dict(values=values, active=active, vector=drive)


def update(spec, word, assignments, release=False):
    controls = {p["alias"]: p for p in spec["probes"] if p["role"] == "drive"}
    require(controls, "No drive ports configured.")
    require(assignments or release, "A name=value assignment is required.")
    seen = set()
    for token in assignments or controls:
        name, sep, value = token.partition("=")
        require(
            name in controls and name not in seen and bool(sep) != release,
            f"Invalid or duplicate drive parameter: {token}",
        )
        seen.add(name)
        pin = controls[name]
        width, offset = pin["width"], pin["offset"]
        v = 0 if release else int(value, 0)
        require(0 <= v < 1 << width, f"{name} exceeds the {width}-bit range.")
        word &= ~(((1 << (width + 1)) - 1) << offset)
        if not release:
            word |= ((1 << width) | v) << offset
    return word


def sample(prj, m):
    raw = hw.read(prj, m)
    return decode(m["spec"], raw, m["tag"])


def board_package_matches(part: str, detect_text: str) -> bool:
    """Check whether cable detection output matches the target FPGA part.

    Prefer an explicit 'Package :' line. Some boards/cables report
    'Warning! no package info' and omit that line; fall back to matching the
    die size token (for example 200 in SA5T-200-D0-7H676CI and SA200K).
    An explicit Package mismatch is never accepted.
    """
    package = re.search(r"Package\s*:\s*(\S+)", detect_text)
    if package:
        return part.startswith(package[1])
    model = re.search(r"Device Model\s*:\s*(\S+)", detect_text)
    part_size = re.search(r"-(\d{2,4})-", part)
    if not model or not part_size:
        return False
    size_tokens = re.findall(r"\d{2,4}", model[1])
    return part_size.group(1) in size_tokens


def program(prj, m, version, allow, image=None):
    check = subprocess.run(
        [version["cable_path"], "--detect_model"],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=30,
    )
    part = device.get_device(prj)
    require(
        check.returncode == 0 and board_package_matches(part, check.stdout),
        f"Board package does not match target {part} or cannot be identified.",
    )
    model = re.search(r"Device Model\s*:\s*(\S+)", check.stdout)
    require(model, "Cannot identify board model.")
    out = m["outputs"]
    timing = out["timing"]
    require(
        allow or (timing["setup_met"] and timing["hold_met"]),
        "Timing is not met; experimental download requires --allow-violation.",
    )
    base = hw.bitstream(Path(prj).parent, m)
    actual = _external_bin(image, base) if image else out["bin_sha256"]
    jtag.combined_program_record(clear=True)
    proc = subprocess.run(
        [
            version["cable_path"],
            "--sealion",
            str(image or base),
            "--model",
            model[1],
            "--Burst",
        ],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=300,
    )
    log = proc.stdout + proc.stderr
    require(
        proc.returncode == 0 and "Task completed." in log and not _ERROR_RE.search(log),
        f"Download failed.{log[-600:]}",
    )
    if image:
        require(digest(image) == actual, "External BIN changed during download.")
        sample(prj, m)
    result = set_vector(prj, m, 0)
    jtag.combined_program_record(actual)
    result["bin_sha256"] = actual
    return result


def set_vector(prj, m, value):
    hw.write(prj, m, value)
    return _verify_vector(sample(prj, m), value)


def _verify_vector(result, value):
    require(
        result["vector"] == value,
        "VIO readback does not match write; check the sampling clock and run release.",
    )
    for alias, expected in result["active"].items():
        require(
            result["values"][alias] == expected,
            f"{alias} actual port does not match forced value; run release.",
        )
    return result


def trigger(session, spec, expr):
    require(
        not re.search(r"\b(?:AND|OR)\s*$", expr, re.I),
        "Trigger expression is missing its last term.",
    )
    parsed = insight.parse_trig_expr([expr])
    names = {p["alias"]: p["port"] for p in spec["probes"]}
    for condition in parsed["conds"]:
        alias = condition["signal"]
        require(alias in names, f"Unknown trigger source {alias}; available: {', '.join(names)}")
        condition["signal"] = names[alias]
    insight.write_trigger_files(session, parsed)


def describe_capture(path, spec):
    # Retain vendor VCD alongside a VCD with stable aliases for automation.
    # HQWave indexes samples by integer tick, so keep timestamps as sample
    # indices and record the real sample period in metadata.
    labels = {p["port"]: p for p in spec["probes"]}
    seen, codes, latest, counts, unknown = set(), {}, {}, {}, {}
    values = {}
    samples = 0
    raw_tick_fs = None
    trailing = None
    target = path.with_name("signals.vcd")
    with path.open(encoding="utf8") as src, target.open("w", encoding="utf8") as out:
        for line in src:
            period = re.fullmatch(
                r"\s*\$timescale\s+(\d+(?:\s*\.\d+)?)\s*([munpf]?s)\s+\$end\s*", line
            )
            if period:
                unit = {"s": 15, "ms": 12, "us": 9, "ns": 6, "ps": 3, "fs": 0}[period[2]]
                period_fs = Decimal("".join(period[1].split())) * 10**unit
                require(period_fs >= 1, "VCD period is below one femtosecond.")
                raw_tick_fs = float(period_fs)
                amount = "".join(period[1].split())
                supported = period[2] in ("s", "ms", "us", "ns", "ps")
                if amount not in ("1", "10", "100") or not supported:
                    out_unit = period[2] if supported else "ns"
                    line = f"$timescale 1 {out_unit} $end\n"
                out.write(line)
                out.write(f"$comment hqbuddy raw_tick_fs={raw_tick_fs!r} $end\n")
                continue
            cols = line.split()
            # The vendor may append a bare end time after the last hardware sample.
            if trailing is not None:
                if not cols:
                    continue
                out.write(trailing)
                trailing = None
            if samples == spec.get("depth") and re.fullmatch(r"#\d+\s*", line):
                trailing = line
                samples += 1
                continue
            if line.startswith("$var ") and len(cols) >= 6:
                pin = labels.get(cols[4].split("/")[-1].split("[")[0])
                if pin:
                    name = pin["alias"]
                    require(
                        name not in seen and int(cols[2]) == pin["width"],
                        f"Waveform port mismatch: {name}",
                    )
                    seen.add(name)
                    codes[cols[3]] = name
                    counts[name] = unknown[name] = 0
                    line = line.replace(cols[4], name, 1)
            out.write(line)
            if line.startswith("#"):
                samples += 1
            elif line.startswith(("b", "0", "1", "x", "z")):
                val, code = (
                    (cols[0][1:], cols[1]) if line.startswith("b") else (line[0], line[1:].strip())
                )
                if code in codes:
                    key = codes[code]
                    number = int(val, 2) if re.fullmatch("[01]+", val) else None
                    if key in latest and latest[key] != number:
                        counts[key] += 1
                    latest[key] = number
                    if number is None:
                        unknown[key] += 1
                    if samples == spec["position"] + 1:
                        values[key] = number
            if line.startswith("#") and samples == spec["position"] + 1:
                values = latest.copy()
    require(len(seen) == len(labels), "VCD is missing probes from the plan.")
    return dict(
        vcd=str(target),
        raw_tick_fs=raw_tick_fs,
        vcd_tick_fs=raw_tick_fs,
        last=latest,
        at_offset=values,
        changes=counts,
        unknown_transitions={k: v for k, v in unknown.items() if v},
    )


_RESTORE_MARKER = "[i] Restoring original VIO vector"


class _RestoreError(ValueError):
    """Capture outcome is secondary to an unconfirmed drive state."""


def capture(prj, m, folder, opts, before):
    spec = m["spec"]
    session = hw.session(prj, m)
    if opts.when:
        trigger(session, spec, opts.when)
    elif not opts.force:
        require(
            (Path(session["hqins_dir"]) / "hq_import/trigger_cond.json").is_file(),
            "Use capture --when 'alias EQ 1', trig, or capture --force.",
        )
    init = Path(session["hqins_dir"]) / "vio_init.svf"
    command = re.search(r"SIR\s+\d+\s+TDI\s*\(([0-9A-Fa-f]+)\)", init.read_text(encoding="ascii"))
    require(command, "Missing VIO command code for the current device; program again.")
    ir = int(command[1], 16)
    original = before["vector"]
    vector = update(spec, original, opts.assign) if opts.assign else original

    def patch(path):
        hw._pad_la_command_frames(path, spec["outputs"], command_ir=ir, drive=vector)

    dest = Path(tempfile.mkdtemp(prefix="capture_", dir=folder))
    outcome = "Capture interrupted"
    try:
        active = set_vector(prj, m, vector) if opts.assign else before
        verdict = insight.run_capture(
            session, opts.timeout, opts.force, str(dest / "raw"), prepare_svf=patch
        )
        outcome = f"Capture returned raw VCD: {verdict['vcd']}"
    except (Exception, SystemExit) as exc:
        outcome = f"Capture failed ({type(exc).__name__}): {exc}"
        raise
    finally:
        # Switch the shared instruction back to VIO, including on timeout.
        print(_RESTORE_MARKER)
        try:
            after = set_vector(prj, m, original)
        except (Exception, SystemExit) as exc:
            message = (
                f"VIO restoration failed ({type(exc).__name__}): {exc}. "
                f"Drive state unconfirmed. Inspect before retrying. {outcome}"
            )
            print(f"Error: {message}")
            raise _RestoreError(message) from exc
    require(verdict["samples"] == spec["depth"], "Sample count does not match the build plan.")
    summary = describe_capture(Path(verdict["vcd"]), spec)
    result = dict(
        **summary,
        samples=verdict["samples"],
        raw=verdict["vcd"],
        marker=verdict.get("marker_semantics", "force" if opts.force else "trigger"),
        active=active["active"],
        restored=after["active"],
        unknown_samples=verdict["unknown_probe_samples"],
        period_ns=spec["period_ns"],
        offset=spec["position"],
        build=folder.name,
    )
    save_json(dest / "summary.json", result)
    return result


def _read_checked(reader, m, stats):
    for attempt in range(3):
        try:
            return decode(m["spec"], reader(), m["tag"])
        except (jtag.CablePlaybackError, jtag.CableTimeout) as exc:
            if attempt >= (1 if isinstance(exc, jtag.CableTimeout) else 2):
                raise
            stats["retries"] += 1
            time.sleep(0.1 * (attempt + 1))


def _write_checked(prj, m, assignments):
    reader = hw.prepare_reader(prj, m["spec"]["inputs"], manifest=m)
    stats = dict(retries=0, write_retries=0)
    initial = _read_checked(reader, m, stats)["vector"]
    target = update(m["spec"], initial, assignments)
    writer = hw.prepare_writer(prj, m, target)
    for attempt in range(3):
        try:
            writer()
        except (jtag.CablePlaybackError, jtag.CableTimeout) as exc:
            time.sleep(0.1 * (attempt + 1))
            observed = _read_checked(reader, m, stats)
            if observed["vector"] == target:
                return dict(_verify_vector(observed, target), recovered=True, **stats)
            require(
                observed["vector"] == initial, "Unexpected drive state. Inspect before retrying."
            )
            if isinstance(exc, jtag.CableTimeout) or attempt == 2:
                raise
            stats["retries"] += 1
            stats["write_retries"] += 1
            continue
        return dict(
            _verify_vector(_read_checked(reader, m, stats), target), recovered=False, **stats
        )


def _poll(prj, m, opts):
    prepared = time.monotonic()
    reader = hw.prepare_reader(prj, m["spec"]["inputs"])
    samples = []
    stats = dict(retries=0)
    start = time.monotonic()
    stats["prepare_ms"] = round((start - prepared) * 1000)
    for i in range(opts.repeat):
        if i:
            time.sleep(opts.interval_ms / 1000)
        tick = time.monotonic()
        attempts = stats["retries"]
        decoded = _read_checked(reader, m, stats)
        end = time.monotonic()
        read_ms = round((end - tick) * 1000)
        if opts.repeat == 1:
            # Keep the single-read fields and add the per-sample list so that
            # scripts can always read result.samples.
            first = dict(decoded, elapsed_ms=round((end - start) * 1000), read_ms=read_ms, retries=stats["retries"] - attempts)
            return dict(decoded, read_ms=read_ms, samples=[first], **stats)
        samples.append(
            dict(
                decoded,
                elapsed_ms=round((end - start) * 1000),
                read_ms=read_ms,
                retries=stats["retries"] - attempts,
            )
        )
    return dict(samples=samples, **stats)


def runtime(project, folder, m, version, opts):
    hw.verify(folder, m)
    prj = str(folder / project.name)
    cmd = opts.command
    if cmd == "trig":
        session = hw.session(prj, m)
        trigger(session, m["spec"], opts.expr)
        return {"trigger": opts.expr}
    with jtag.jtag_lock(version, f"-insight_x {cmd}"):
        if cmd == "program":
            result = program(prj, m, version, opts.allow_violation, opts.bin)
            record = dict(
                id=folder.name,
                sha256=digest(folder / "hq_run/.build_manifest.json"),
                bin_sha256=result["bin_sha256"],
                contract_sha256=m["outputs"]["vla"]["contract_sha256"],
            )
            save_json(folder.parent / "programmed.json", record)
            return dict(result, build=folder.name)
        require(
            jtag.combined_program_record() == m.get("programmed_bin", m["outputs"]["bin_sha256"]),
            "Download record does not match; run program first.",
        )
        if cmd == "read":
            return _poll(prj, m, opts)
        if cmd == "write":
            return _write_checked(prj, m, opts.values)
        before = sample(prj, m)
        if cmd == "release":
            word = update(m["spec"], before["vector"], opts.values, True)
            return set_vector(prj, m, word)
        return capture(prj, m, folder, opts, before)


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("formatter_class", lambda prog: argparse.HelpFormatter(prog, width=100))
        super().__init__(*args, **kwargs)

    def error(self, message):
        raise ValueError(f"Invalid arguments; see -insight_x --help. {message}")


def build_parser() -> Parser:
    parser = Parser(
        prog="hqbuddy -insight_x",
        allow_abbrev=False,
        epilog=(
            "Batch reads hold project and JTAG locks for the entire poll including delays. "
            "External cable.exe bypasses both locks. Do not mix with active sessions. "
            "Use build --rebuild to regenerate setup and hold reports for older runs. "
            "Runtime uses the last programmed run. Use program --id RUN --allow-stale for source drift. "
            "For IO-only derivatives add --bin FILE --confirm-layout. Read polling: read --repeat 50 --interval-ms 200. "
            "Write checks readback before retrying nonzero cable exits. Timeouts never replay writes. "
            "Drive full submodule inputs only. Use a helper module for overrides. "
            "VIO inputs = watch + 2 x drive + enables + 16, limit 256 (1 padding bit without drives). "
            "Read shifts the VIO chain over JTAG; changing signals are not one coherent cycle "
            "and every read result carries result.samples. Use capture for changing signals. "
            "Trigger terms join with and or or (also && and ||)."
        ),
        description="Standalone joint debug; append project.hqprj and --json to any command.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="Show accepted build and freshness")
    sub.add_parser("ls", help="List signals by instance path").add_argument(
        "filter", nargs="?", default=""
    )
    for cmd in ("plan", "build"):
        p = sub.add_parser(
            cmd,
            help="Resolve and check endpoints"
            if cmd == "plan"
            else "Generate joint IP and implement",
        )
        p.add_argument("--config", help="JSON configuration file")
        p.add_argument("--clock", help="Full instance path of the sampling clock")
        p.add_argument("--period-ns", type=float)
        p.add_argument("--depth", type=int)
        p.add_argument("--position", type=int)
        for role in ("watch", "drive"):
            p.add_argument("--" + role, metavar="NAME=PATH", action="append", default=[])
        if cmd == "build":
            p.add_argument("--rebuild", action="store_true")
    p = sub.add_parser("program", help="Verify and download bitstream")
    p.add_argument("--allow-violation", action="store_true")
    p.add_argument("--id", help="Accepted run ID")
    p.add_argument("--allow-stale", action="store_true", help="Ignore source drift for --id")
    p.add_argument("--bin", type=Path, help="IO-only derivative of --id")
    p.add_argument(
        "--confirm-layout",
        action="store_true",
        help="Assert unchanged debug logic and probe layout",
    )
    p = sub.add_parser(
        "read",
        help=(
            "Read back all signals and drive state (JTAG shift, not a coherent "
            "cycle snapshot; use capture for changing signals)"
        ),
    )
    p.add_argument("--repeat", type=int, default=1, help="1..1000; every result carries result.samples")
    p.add_argument("--interval-ms", type=int, default=200)
    sub.add_parser("write", help="Take over specified inputs").add_argument(
        "values", nargs="+", metavar="NAME=VALUE"
    )
    sub.add_parser("release", help="Release specified inputs (all by default)").add_argument(
        "values", nargs="*"
    )
    sub.add_parser("trig", help="Set a condition, e.g. 'ready EQ 1 and valid EQ 1'").add_argument(
        "expr", help="Terms joined by and/or (also && and ||); aliases of watched signals"
    )
    p = sub.add_parser("capture", help="Capture and verify VCD, output aliases and summary")
    p.add_argument("--timeout", type=int, default=30)
    p.add_argument(
        "--set",
        dest="assign",
        metavar="NAME=VALUE",
        action="append",
        default=[],
        help="Temporarily take over before capture, repeatable; restored on success or timeout",
    )
    group = p.add_mutually_exclusive_group()
    group.add_argument("--force", action="store_true")
    group.add_argument(
        "--when", help="Set trigger condition by alias; join terms with and/or (also && and ||)"
    )
    return parser


def help_text() -> str:
    return build_parser().format_help()


def arguments(argv):
    parser = build_parser()
    projects = [a for a in argv if a.lower().endswith(".hqprj")]
    require(len(projects) <= 1, "Only one project may be specified.")
    args = [a for a in argv if a not in projects and a != "--json"]
    opts = parser.parse_args(args or ["status"])
    if opts.command == "program":
        require(not opts.allow_stale or opts.id, "--allow-stale requires --id.")
        require(
            (not opts.bin and not opts.confirm_layout)
            or (opts.bin and opts.id and opts.confirm_layout),
            "External BIN requires --id RUN --bin FILE --confirm-layout.",
        )
    if opts.command == "read":
        require(
            1 <= opts.repeat <= 1000 and 0 <= opts.interval_ms <= 60000,
            "Expected --repeat 1..1000 and --interval-ms 0..60000.",
        )
    if opts.command == "capture":
        require(opts.timeout > 0, "Timeout must be positive.")
    if not projects:
        projects = list(Path.cwd().glob("*.hqprj"))
    require(
        len(projects) == 1 and Path(projects[0]).is_file(), "Specify exactly one .hqprj project."
    )
    return Path(projects[0]).resolve(), opts


def configuration(opts, root):
    inline = (
        any(v is not None for v in (opts.clock, opts.period_ns, opts.depth, opts.position))
        or opts.watch
        or opts.drive
    )
    if opts.config:
        require(not inline, "Configuration file cannot be combined with inline options.")
        return load(Path(opts.config))
    if not inline:
        require(
            (root / "config.json").exists(),
            "First build requires --config or --clock, --period-ns and probes.",
        )
        return load(root / "config.json")
    result = dict(
        clock=opts.clock,
        period_ns=opts.period_ns,
        depth=1024 if opts.depth is None else opts.depth,
        position=128 if opts.position is None else opts.position,
    )
    for role in ("watch", "drive"):
        group = {}
        for tok in getattr(opts, role):
            alias, sep, path = tok.partition("=")
            require(sep and alias not in group, f"Unique name=path required: {tok}")
            group[alias] = path
        result[role] = group
    return result


def execute(project, root, opts):
    version = launcher.require_hqfpga_version()
    cmd = opts.command
    index = root / "current.json"
    if cmd == "ls":
        with tempfile.TemporaryDirectory(dir=root) as folder:
            return prepare(project, Path(folder), None, version, opts.filter)
    if cmd in ("plan", "build"):
        config = configuration(opts, root)
        if cmd == "build" and index.exists() and not opts.rebuild:
            folder, old = current(root)
            if fresh_build(project, version, config, old):
                hw.verify(folder, old)
                save_json(root / "config.json", config)
                return dict(build=folder.name, reused=True, spec=old["spec"])
        if cmd == "plan":
            with tempfile.TemporaryDirectory(dir=root) as folder:
                result = build(project, root, config, version, Path(folder), dry=True)
        else:
            folder = Path(tempfile.mkdtemp(prefix="run_", dir=root))
            print(f"[i] Build directory {folder}", flush=True)
            result = build(project, root, config, version, folder)
        save_json(root / "config.json", config)
        return result
    if (
        not index.exists()
        and not (root / "programmed.json").exists()
        and not getattr(opts, "id", None)
    ):
        require(cmd == "status", "No accepted build yet; run build first.")
        return dict(build=None, next="build")
    folder, m = _select_run(root, opts)
    require(m["project"] == str(project), "This build belongs to another project; rebuild.")
    if cmd == "status":
        hw.verify(folder, m)
        actual = m.get("programmed_bin", m["outputs"]["bin_sha256"])
        return dict(
            build=folder.name,
            current_build=load(index)["id"] if index.exists() else None,
            fresh=_fresh(project, root, version, m),
            spec=m["spec"],
            timing=m["outputs"]["timing"],
            bin_sha256=actual,
            contract_sha256=m["outputs"]["vla"]["contract_sha256"],
            programmed_record=jtag.combined_program_record() == actual,
        )
    if cmd == "program" and not opts.allow_stale:
        require(
            _fresh(project, root, version, m),
            f"Sources or configuration changed. Rebuild or explicitly program --id {folder.name} --allow-stale.",
        )
    return runtime(project, folder, m, version, opts)


def run(argv):
    machine = "--json" in argv
    log = None
    try:
        project, opts = arguments(argv)
        root = project.parent / "hqins_x"
        root.mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf8",
            dir=root,
            suffix=".log",
            prefix=opts.command + "_",
            delete=False,
        ) as stream:
            log = Path(stream.name)
            with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
                with jtag.Lock(
                    str(root / "session.lock"), "insight_x", f"-insight_x {opts.command}"
                ):
                    result = execute(project, root, opts)
                if opts.command == "read":
                    print(f"[OK] Samples={opts.repeat} retries={result['retries']}")
                if opts.command == "write":
                    print(
                        f"[OK] Write retries={result['write_retries']} recovered={result['recovered']}"
                    )
        response = dict(ok=True, command=opts.command, result=result, log=str(log))
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        subprocess.SubprocessError,
        SystemExit,
    ) as exc:
        if isinstance(exc, SystemExit) and exc.code == 0:
            return
        message = str(exc)
        if isinstance(exc, _RestoreError) and log:
            capture_log, _, restore_log = log.read_text(encoding="utf8").rpartition(_RESTORE_MARKER)
            for phase, text in (("Capture", capture_log), ("Restore", restore_log)):
                detail = next(
                    (
                        line
                        for line in reversed(text.splitlines())
                        if line.startswith("Error:") and line != f"Error: {exc}"
                    ),
                    None,
                )
                if detail:
                    message += f" {phase}: {detail}"
        if isinstance(exc, SystemExit) and log:
            lines = log.read_text(encoding="utf8").splitlines()
            message = next(
                (s for s in reversed(lines) if s.startswith("Error:")), None
            ) or "\n".join(lines[-4:])
        code = "operation_failed"
        if not isinstance(exc, _RestoreError) and (
            _TIMEOUT_TEXT in message or "trigger timed out" in message.lower()
        ):
            code = "trigger_timeout"
        if isinstance(exc, (subprocess.TimeoutExpired, jtag.CableTimeout)):
            code = "tool_timeout"
        message = message.removeprefix("Error:").strip().replace(_FORCE_HINT, _FORCE_HINT_FIXED)
        message = message.replace("add -force", "add --force")
        response = dict(ok=False, code=code, error=message, log=str(log) if log else None)
    if machine:
        print(json.dumps(response, ensure_ascii=False))
    elif response["ok"]:
        print(f"[OK] {opts.command} completed, log {log}")
        if opts.command == "ls":
            for s in result:
                print(f"  {s['path']} [{s['msb']}:{s['lsb']}]")
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("Error:", response["error"].removeprefix("Error:").strip())
        if log:
            print(f"Log: {log}")
    if not response["ok"]:
        sys.exit(1)
