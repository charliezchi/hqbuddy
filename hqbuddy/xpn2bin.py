"""Isolated vendor sessions. Never run a tool in the user's source directory."""

import contextlib
import json
import re
import subprocess
import tempfile
from pathlib import Path

from . import jtag, launcher
from .native import digest, require, write
from .physical import sha


def vendor(work, body, inputs, output=None, timeout=900):
    version = launcher.require_hqfpga_version()
    with tempfile.TemporaryDirectory(prefix="job_", dir=work) as job:
        folder = Path(job)
        for name, data in inputs.items():
            (folder / name).write_bytes(data)
        script = folder / "job.tcl"
        # No project paths interpolated into Tcl. Detect silent zero exits.
        script.write_text(body + '\nputs "@@XPN-OK@@"\n', encoding="gbk")
        # eco.init builds a full device routing graph even for one detail.
        guard = (
            jtag.Lock(str(Path(tempfile.gettempdir()) / "hqbuddy/eco.lock"), "eco")
            if "eco.init" in body
            else contextlib.nullcontext()
        )
        with guard:
            proc = subprocess.run(
                [version["hqfpga_path"], "-cmd", "job.tcl"],
                cwd=job,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=timeout,
            )
        log = proc.stdout.decode("gbk", "replace")
        if (
            proc.returncode
            or "@@XPN-OK@@" not in log
            or re.search(r"(?im)^\s*(?:error|fatal|fail(?:ed)?)\s*[:(]", log)
        ):
            failure = work / "last_failure.log"
            write(failure, log.encode())
            raise ValueError(
                f"Vendor tool failed (exit code {proc.returncode}); log {failure}.\n" + log[-500:]
            )
        if not output:
            return log
        path = folder / output
        require(path.is_file() and path.stat().st_size > 0, f"Tool did not generate {output}.")
        return path.read_bytes()


def routed(index):
    require(
        index.nets and any(n["routed"] for n in index.nets.values()),
        "No routing information; use an XPN that completed route.",
    )
    for name, net in index.nets.items():
        require(
            net["drivers"] and net["loads"], f"Net is missing parseable drivers or loads: {name}"
        )
        for cell, pin in net["drivers"] + net["loads"]:
            require(cell in index.cells, f"Net {name} references unknown component {cell}.")


def bitgen(work, index):
    from .downloader import read_bitstream_header

    routed(index)
    data = vendor(
        work,
        "xpn.read input.xpn\ndesign.bitgen -bin result.bin -compress",
        {"input.xpn": index.data},
        "result.bin",
    )
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        path = Path(tmp) / "result.bin"
        path.write_bytes(data)
        header = read_bitstream_header(str(path)) or {}
    info = index.info
    require(
        len(data) > 512 and header.get("design") == info["design"],
        "BIN design name mismatch or incomplete file.",
    )
    device = header.get("device") or ""
    expected = f"{info['device']}-{info['speed']}{info['package']}"
    require(
        info["package"]
        and device.startswith(expected)
        and re.fullmatch("[A-Za-z]*", device[len(expected) :]),
        f"BIN device or package mismatch: {device}.",
    )
    require(
        header["architecture"] == info["architecture"] and header["status"].startswith("Final"),
        "BIN architecture mismatch or bitstream status is not Final.",
    )
    return data, dict(
        device=device,
        design=info["design"],
        bytes=len(data),
        sha256=sha(data),
        source_sha256=index.key,
    )


def program(path, receipt):
    version = launcher.require_hqfpga_version()
    cable = version["cable_path"]
    with jtag.jtag_lock(version):
        check = subprocess.run(
            [cable, "--detect_model"], capture_output=True, text=True, errors="replace", timeout=60
        )
        model = re.search(r"Device Model\s*:\s*(\S+)", check.stdout)
        package = re.search(r"Package\s*:\s*(\S+)", check.stdout)
        require(
            check.returncode == 0
            and model
            and package
            and receipt["device"].startswith(package[1]),
            "Board model or package mismatch; download cancelled.",
        )
        require(digest(path) == receipt["sha256"], "BIN was modified before download.")
        jtag.combined_program_record(clear=True)
        proc = subprocess.run(
            [cable, "--sealion", str(path), "--model", model[1], "--Burst"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=300,
        )
        log = proc.stdout + proc.stderr
        require(
            proc.returncode == 0
            and "Task completed." in log
            and not re.search(r"(?im)^\s*(error|fail)", log),
            "Download failed.\n" + log[-500:],
        )
        return model[1]


def detail(work, index, names):
    """One batch even for several cells. Avoid parsing the vendor banner."""
    commands = ["xpn.read input.xpn", "eco.init"]
    for n, name in enumerate(names):
        require(
            not re.search(r"[{}\\\r\n]", name), "Component name cannot be passed safely to Tcl."
        )
        commands += [
            f'puts "@@BEGIN{n}@@"',
            f"puts [eco.query.program_detail {{{name}}}]",
            f'puts "@@END{n}@@"',
        ]
    log = vendor(work, "\n".join(commands + ["eco.end"]), {"input.xpn": index.data})
    result = {}
    for n, name in enumerate(names):
        value = re.search(rf"@@BEGIN{n}@@\s*(.*?)\s*@@END{n}@@", log, re.S)
        require(value, f"Vendor returned no component details for {name}.")
        result[name] = json.loads(value[1])
    return result
