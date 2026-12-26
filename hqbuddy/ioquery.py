"""Read clean IO capabilities from an isolated HqFpga session."""

import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from contextvars import ContextVar
from pathlib import Path
from threading import Event

from . import device, launcher, udev

DIRECTIONS = ("INPUT", "OUTPUT", "INOUT")
_RTL = """module io_probe(input a,output q,inout dq);
assign q=a;
assign dq=a?1'bz:1'b0;
endmodule
"""
_QUERY = r"""
set pins [dv.pinloc.list]
set volts {}
foreach b [dv.bank.list] {
    if {[catch {dv.vccio.list $b} vs]} {continue}
    puts $out "bank\t$b\t[join $vs]"
    foreach v $vs {lappend volts $v}
}
foreach pin $pins {
    if {[catch {dv.get_pin_bank $pin} b]} {set b ""}
    puts $out "pin\t$pin\t$b"
}
rtl.analyze io_probe.v
rtl.elaborate -top io_probe
set attrs [ioh.get_attrs]
foreach d {INPUT OUTPUT INOUT} p {a q dq} {
    foreach s [ioh.get_iotype $p] {
        foreach k $attrs {
            if {$k eq "IO_TYPE"} {continue}
            if {[catch {ioh.get_attr_val $p $s $k} vals]} {set vals ""}
            puts $out "attr\t$d\t$s\t$k\t[join $vals]"
        }
    }
    foreach pin $pins {
        foreach v [lsort -unique $volts] {
            if {[catch {ioh.get_iotype $p -loc $pin -bankvcc $v} types]} {continue}
            puts $out "types\t$d\t$pin\t$v\t[join $types]"
        }
    }
}
catch {'udev.pkg.report -file package.txt}
"""


cancel_event: ContextVar[Event | None] = ContextVar("io_cancel", default=None)


def check_cancelled() -> None:
    event = cancel_event.get()
    if event and event.is_set():
        raise InterruptedError("Device load canceled")


def _execute(command: list[str], work: str) -> subprocess.CompletedProcess:
    if cancel_event.get() is None:
        return subprocess.run(command, cwd=work, capture_output=True, timeout=600)
    check_cancelled()
    with subprocess.Popen(
        command, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    ) as proc:
        deadline = time.monotonic() + 600
        try:
            while True:
                check_cancelled()
                try:
                    stdout, stderr = proc.communicate(timeout=0.15)
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= deadline:
                        raise subprocess.TimeoutExpired(command, 600) from None
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
        check_cancelled()
        return subprocess.CompletedProcess(command, proc.returncode, stdout, stderr)


def _session(exe: str, family: str, part: str, script: str) -> tuple[list[str], str]:
    if not all(re.fullmatch(r"[\w.-]+", item) for item in (family, part)):
        raise ValueError("Invalid device or family")
    with tempfile.TemporaryDirectory(prefix="hqbuddy_io_") as work:
        root = Path(work)
        (root / "io_probe.v").write_text(_RTL, encoding="ascii")
        tcl = f"dv.setup {family} {part}\nset out [open result.tsv w]\nfconfigure $out -encoding utf-8\n"
        tcl += script + '\nputs $out "done"\nclose $out\nexit\n'
        (root / "query.tcl").write_text(tcl, encoding="ascii")
        proc = _execute([exe, "-outdir", ".", "-log", "io.log", "-cmd", "query.tcl"], work)
        result = root / "result.tsv"
        rows = result.read_text(encoding="utf-8").splitlines() if result.exists() else []
        if proc.returncode or not rows or rows[-1] != "done":
            tail = (proc.stdout + proc.stderr).decode("gbk", errors="replace").splitlines()[-12:]
            raise ValueError("Incomplete HqFpga IO query\n" + "\n".join(tail))
        package = root / "package.txt"
        return rows[:-1], package.read_text(
            encoding="utf-8", errors="replace"
        ) if package.exists() else ""


def _parse(rows: list[str], package: str) -> dict:
    banks, pins, attrs, types = {}, {}, {}, {}
    for row in rows:
        tag, key, *args = row.split("\t")
        if tag == "bank":
            banks[key] = args[0].split()
        elif tag == "pin":
            pins[key] = {"bank": args[0] or None}
        elif tag == "attr":
            std, k, values = args
            attrs.setdefault(key, {}).setdefault(std, {})[k] = values.split()
        elif tag == "types":
            pin, v, values = args
            types.setdefault(key, {}).setdefault(pin, {})[v] = values.split()
    for match in map(udev._PKG_RE.search, package.splitlines()):
        if not match:
            continue
        pin, _, tile, bank, desc = (g.strip() for g in match.groups())
        if pin in pins:
            info = pins[pin]
            info.update(tile=tile, description=desc)
            if bank in banks or bank.isdigit():
                info["bank"] = bank if info["bank"] in (None, bank) else None
    if not all(attrs.get(d) for d in DIRECTIONS):
        raise ValueError("No complete IO standard list from HqFpga")
    return dict(banks=banks, pins=pins, attributes=attrs, locations=types)


def cache_dir() -> Path:
    return Path(os.getenv("LOCALAPPDATA") or Path.home() / ".cache") / "hqbuddy" / "io"


def _cache_key(exe: str, part: str) -> str:
    identity = f"2|{exe}|{Path(exe).stat().st_mtime_ns}|{part}"
    return hashlib.sha256(identity.encode()).hexdigest()[:24]


def catalog() -> dict:
    """Group installed orderable parts and flag current build cache entries."""
    version = launcher.require_hqfpga_version()
    exe = version["hqfpga_path"]
    root = device._get_device_list_xml()
    parts = {}
    for family in root.findall(".//family"):
        for entry in family.findall("order_parts/part"):
            part = entry.get("name")
            if part:
                path = cache_dir() / f"{_cache_key(exe, part)}.json"
                parts[part] = dict(family=family.get("name", "").upper(), cached=path.is_file())
    if not parts:
        raise ValueError("No orderable devices in this installation")
    return dict(parts=parts, build=Path(version["path"]).name)


def capabilities(part: str, refresh: bool = False) -> dict:
    version = launcher.require_hqfpga_version()
    exe = version["hqfpga_path"]
    family = device.get_family_for_device(part)
    if not family:
        raise ValueError(f"Unknown device: {part}")
    build = Path(version["path"]).name
    key = _cache_key(exe, part)
    path = cache_dir() / f"{key}.json"
    if not refresh and path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if (
                isinstance(data, dict)
                and data.get("key") == key
                and all(data.get("attributes", {}).get(d) for d in DIRECTIONS)
                and {"pins", "banks", "locations"} <= data.keys()
            ):
                return data
        except (ValueError, AttributeError):
            pass
    data = _parse(*_session(exe, family, part, _QUERY))
    check_cancelled()
    data.update(device=part, family=family, build=build, key=key)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        json.dump(data, tmp, separators=(",", ":"))
    os.replace(tmp.name, path)
    return data


def candidates(
    data: dict, direction: str, pin: str | None, voltage: str | None
) -> list[str] | None:
    """Union across known voltages when unspecified. None means incomplete evidence."""
    if not pin and not voltage:
        return list(data["attributes"][direction])
    locations = data["locations"].get(direction, {})
    matches = set()
    incomplete = False
    for name in [pin] if pin else data["pins"]:
        options = locations.get(name, {})
        volts = [voltage] if voltage else {v for vs in data["banks"].values() for v in vs}
        if not volts or any(v not in options for v in volts):
            incomplete = True
        for v in volts:
            matches.update(options.get(v, []))
    if incomplete or not data["pins"]:
        return None
    return sorted(matches)
