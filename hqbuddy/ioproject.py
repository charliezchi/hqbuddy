"""Read explicit UPC assignments separately from clean device data."""

from pathlib import Path

from . import launcher, projectfile
from .ioquery import _session, candidates

_RECORD = r"""
foreach d {INPUT OUTPUT INOUT} code {I O B} {
    foreach p [ioh.get_ports $code] {
        puts $out "port\t$d\t$p"
    }
}
proc record_io {cmd args} {
    global out
    set row $cmd
    foreach word $args {
        binary scan [encoding convertto utf-8 $word] H* hex
        append row "\t$hex"
    }
    puts $out $row
}
set child [interp create -safe]
foreach cmd {phycst.pin.set phycst.vccio.set phycst.start phycst.end} {
    interp alias $child $cmd {} record_io $cmd
}
interp alias $child unknown {} record_io
"""


def _word(value: str) -> str:
    return "[encoding convertfrom utf-8 [binary format H* {" + value.encode().hex() + "}]]"


def _read(project: dict, data: dict) -> tuple[dict, list]:
    if not project["sources"] or not project["top"]:
        raise ValueError("Project needs enabled RTL sources and TOP_MODULE")
    script = "set sources {}\n"
    if project.get("include_dir"):
        script += f"rtl.incpath.add {_word(project['include_dir'])}\n"
    for path in project["sources"]:
        script += f"lappend sources {_word(path)}\n"
    script += f"rtl.analyze $sources\nrtl.elaborate -top {_word(project['top'])}\n" + _RECORD
    script += f"interp eval $child [list set WORK_DIR {_word(project['work_dir'])}]\n"
    for path in project["pc"]:
        raw = Path(path).read_bytes()
        script += f"interp eval $child {_word(raw.decode(projectfile.encoding(raw)))}\n"
    rows, _ = _session(
        launcher.require_hqfpga_version()["hqfpga_path"], data["family"], data["device"], script
    )
    ports, calls = {}, []
    for row in rows:
        cmd, *args = row.split("\t")
        if cmd == "port":
            ports[args[1]] = args[0]
        else:
            calls.append((cmd, [bytes.fromhex(x).decode() for x in args]))
    if not ports:
        raise ValueError("No RTL ports were enumerated")
    return ports, calls


def _assignments(calls: list) -> tuple[dict, dict, list]:
    entries, volts, warnings = {}, {}, []
    for cmd, args in calls:
        if cmd in ("phycst.start", "phycst.end"):
            continue
        if cmd == "phycst.vccio.set" and len(args) == 2:
            voltage = args[1].upper().removesuffix("V")
            volts[args[0]] = voltage.rstrip("0").rstrip(".") if "." in voltage else voltage
            continue
        if cmd != "phycst.pin.set" or not args:
            warnings.append(f"Unchecked command: {cmd}")
            continue
        port = args[0]
        entry = entries.setdefault(port, {})
        words = iter(args[1:])
        for word in words:
            if word == "-attr":
                for pair in next(words, "").split():
                    k, _, v = pair.partition("=")
                    entry[k.upper()] = v
            elif word.startswith("-"):
                warnings.append(f"{port}: unchecked option {word}")
            else:
                entry["pin"] = word.upper()
    return entries, volts, sorted(set(warnings))


def inspect_project(project: dict, data: dict, selected: str | None = None) -> dict:
    ports, calls = _read(project, data)
    entries, volts, warnings = _assignments(calls)
    if selected and selected not in ports and selected not in entries:
        raise ValueError(f"Unknown project port: {selected}")
    results = []
    for name in sorted(set(ports) | set(entries)):
        if selected and selected != name:
            continue
        direction = ports.get(name)
        current = entries.get(name, {}).copy()
        pin = current.pop("pin", None)
        bank = data["pins"].get(pin, {}).get("bank")
        voltage = volts.get(bank)
        std = current.get("IO_TYPE")
        issues, unknown = [], []
        if not direction:
            unknown.append("Port not enumerated in RTL")
        if pin and pin not in data["pins"]:
            unknown.append("Pin not enumerated")
        if pin and not bank and volts:
            unknown.append("Bank mapping unavailable")
        if voltage and bank in data["banks"] and voltage not in data["banks"][bank]:
            issues.append(f"Bank {bank} does not enumerate {voltage} V")
        if not std:
            unknown.append("No explicit IO_TYPE")
        standards = data["attributes"].get(direction, {})
        allowed = standards.get(std, {})
        options = None
        if direction and (not pin or pin in data["pins"]):
            options = candidates(data, direction, pin, voltage)
            if options is None:
                unknown.append("Location or voltage filtering unavailable")
            elif std and std not in options:
                issues.append("IO_TYPE outside enumerated options")
        if std and std not in standards:
            unknown.append("No attribute data for this standard")
        for k, v in current.items():
            if k == "IO_TYPE":
                continue
            values = allowed.get(k)
            if not values or values == ["NA"]:
                unknown.append(f"{k} not verifiable")
            elif v not in values:
                issues.append(f"{k}={v} outside enumerated options")
        status = "mismatch" if issues else "unknown" if unknown or warnings else "matched"
        results.append(
            dict(
                port=name,
                direction=direction,
                pin=pin,
                bank=bank,
                vccio=voltage,
                current=current,
                standards=options,
                allowed=allowed,
                status=status,
                issues=issues,
                unknown=unknown,
            )
        )
    return dict(
        scope="Explicit UPC assignments only. Shared resources, pairing and implementation rules are unchecked.",
        warnings=warnings,
        ports=results,
    )
