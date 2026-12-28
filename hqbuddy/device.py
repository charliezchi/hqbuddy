"""Device part management: get/set device from .hqprj and .hqip files."""

import os
import re
import sys
import xml.etree.ElementTree as ET

from . import config, launcher, projectfile
from .ipmgr import list_ip_files

# Regex to parse device part strings like SA5T-200-D0-7H676CI
_DEVICE_PART_RE = re.compile(
    r"^(?P<die>.+)-(?P<speed>\d)(?P<package>[A-Za-z]+\d+)(?P<condition>[A-Za-z]+)$"
)


def normalize_part(part: str) -> str:
    """Canonicalize a device part string: drop an optional hyphen before the
    final condition letters (SoC manifests/datasheets write SA5Z-50-D0-7F484-C;
    dv_list.xml uses ...7F484C). The final segment always starts with a digit,
    so a trailing '-<letters>' can only be that separator."""
    return re.sub(r"-([A-Za-z]+)$", r"\1", part.strip())


def _parse_key_value(line: str) -> tuple[str, str] | None:
    """
    Parse a key=value line from .hqprj.

    Returns:
        Tuple of (key, value) or None if not a valid key=value line.
    """
    if "=" not in line:
        return None
    key, value = line.split("=", 1)
    return key.strip(), value.strip()


def _get_device_list_xml() -> ET.Element:
    """Parse and return the dv_list.xml root element from the selected HqFPGA version."""
    cfg = config.load_config()
    version = launcher.resolve_hqfpga_version(cfg)
    if not version:
        launcher.die_no_versions()
    dv_list_path = os.path.join(version["path"], "build", "common", "device", "dv_list.xml")

    if not os.path.exists(dv_list_path):
        print(f"Error: Device list not found: {dv_list_path}")
        sys.exit(1)

    try:
        tree = ET.parse(dv_list_path)
        return tree.getroot()
    except Exception as e:
        print(f"Error parsing device list: {e}")
        sys.exit(1)


def _get_valid_devices() -> set[str]:
    """
    Query the selected HqFPGA version's dv_list.xml for valid device part numbers.

    Returns:
        A set of valid device part strings.
    """
    root = _get_device_list_xml()
    devices: set[str] = set()
    for family in root.findall(".//family"):
        order_parts = family.find("order_parts")
        if order_parts is None:
            continue
        for part in order_parts.findall("part"):
            name = part.get("name")
            if name:
                devices.add(name)
    return devices


def _library_part_fields(part: str) -> dict[str, str] | None:
    """Return project fields for an exact part name from the selected dv_list.xml."""
    try:
        root = _get_device_list_xml()
    except SystemExit:
        return None
    for family in root.findall(".//family"):
        order_parts = family.find("order_parts")
        if order_parts is None:
            continue
        for entry in order_parts.findall("part"):
            if entry.get("name") == part:
                return {
                    "FAMILY": family.get("name", "").upper(),
                    "DIE": entry.get("die", ""),
                    "PACKAGES": entry.get("pkg", ""),
                    "SPEEDS": entry.get("spd", ""),
                    "CONDITION": entry.get("cond", ""),
                }
    return None


def part_fields(part: str) -> dict[str, str] | None:
    """Resolve DIE/PACKAGES/SPEEDS/CONDITION fields for a device part.

    Common DIE-SPEEDPACKAGE-CONDITION names parse without the tool. Other
    valid names, including dv_list entries whose speed/condition are empty
    such as SL2E-2V-32SY, are read from the installed device library.
    """
    normalized = normalize_part(part)
    if not re.fullmatch(r"[A-Za-z0-9-]+", normalized):
        return None
    match = _DEVICE_PART_RE.fullmatch(normalized)
    if match:
        return {
            "DIE": match["die"],
            "PACKAGES": match["package"],
            "SPEEDS": match["speed"],
            "CONDITION": match["condition"],
        }
    return _library_part_fields(normalized)


def get_family_for_device(device: str) -> str | None:
    """
    Look up the family name for a given device part number.

    Args:
        device: Device part string (e.g. SA5T-100-D0-7H676CI).

    Returns:
        Family name (e.g. SEAL), or None if not found.
    """
    try:
        root = _get_device_list_xml()
    except SystemExit:
        return None
    for family in root.findall(".//family"):
        family_name = family.get("name", "").upper()
        order_parts = family.find("order_parts")
        if order_parts is None:
            continue
        for part in order_parts.findall("part"):
            if part.get("name") == device:
                return family_name
    return None


def get_device(hqprj_path: str) -> str:
    """
    Get the current device part from an .hqprj file.

    The device part is composed as DIE-SPEEDPACKAGE-CONDITION. SPEEDS and
    CONDITION may be empty for device parts that omit them in dv_list.xml.

    Args:
        hqprj_path: Path to the .hqprj file.

    Returns:
        The device part string.
    """
    if not os.path.isfile(hqprj_path):
        print(f"Error: file not found: {hqprj_path}")
        sys.exit(1)

    die = None
    speed = None
    package = None
    condition = None

    with open(hqprj_path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            parsed = _parse_key_value(line)
            if not parsed:
                continue
            key, value = parsed
            if key == "DIE":
                die = value
            elif key == "SPEEDS":
                speed = value
            elif key == "PACKAGES":
                package = value
            elif key == "CONDITION":
                condition = value

    missing = [
        k
        for k, v in {
            "DIE": die,
            "PACKAGES": package,
        }.items()
        if not v
    ]
    if missing:
        print(f"Error: missing device field(s) in .hqprj: {', '.join(missing)}")
        sys.exit(1)

    return f"{die}-{speed or ''}{package}{condition or ''}"


def _update_hqprj_device(
    hqprj_path: str,
    part: str,
    die: str,
    speed: str,
    package: str,
    condition: str,
    family: str | None = None,
) -> None:
    """Update device fields in the .hqprj file."""
    from pathlib import Path

    from . import projectedit

    try:
        path = Path(hqprj_path).resolve(strict=True)
        previous, lines = projectedit.load(path)
        values = dict(DIE=die, SPEEDS=speed, PACKAGES=package, CONDITION=condition)
        if family:
            values["FAMILY"] = family
        updated = projectedit.update(lines, values)
        if updated != lines:
            projectedit.publish(path, previous, projectfile.relayout(updated, str(path.parent)))
    except (OSError, ValueError) as exc:
        sys.exit(f"Error: failed to update device: {exc}")

    print(f"Device updated to: {part}")
    print(f"File: {os.path.abspath(hqprj_path)}")


def _update_hqip_device(hqip_path: str, part: str) -> bool:
    """
    Update the device field in a single .hqip file.

    Args:
        hqip_path: Path to the .hqip file.
        part: New device part string.

    Returns:
        True if updated, False otherwise.
    """
    if not os.path.isfile(hqip_path):
        return False

    with open(hqip_path, "r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()

    # Find [IP] section and update device= under it
    in_ip_section = False
    updated = False
    new_lines = []

    for line in lines:
        stripped = line.strip()

        # Section header
        if stripped.startswith("[") and stripped.endswith("]"):
            in_ip_section = stripped == "[IP]"
            new_lines.append(line)
            continue

        # Update device= only in [IP] section
        if in_ip_section and stripped.startswith("device="):
            new_lines.append(f"device={part}\n")
            updated = True
            continue

        new_lines.append(line)

    if updated:
        with open(hqip_path, "w", encoding="utf-8") as f:
            f.writelines(new_lines)

    return updated


def set_device(hqprj_path: str, part: str, update_ip: bool = True) -> None:
    """
    Set the device part in an .hqprj file after validating it.

    Optionally also updates the device field in all related .hqip files.

    Args:
        hqprj_path: Path to the .hqprj file.
        part: The new device part string (e.g. SA5T-200-D0-7H676CI).
        update_ip: If True, also update related .hqip files.
    """
    if not os.path.isfile(hqprj_path):
        print(f"Error: file not found: {hqprj_path}")
        sys.exit(1)

    # Validate part format against the selected build's device list
    part = normalize_part(part)
    fields = part_fields(part)
    if not fields:
        print("Error: device part must be in format DIE-SPEEDPACKAGE-CONDITION")
        print("  Example: SA5T-200-D0-7H676CI")
        sys.exit(1)

    valid_devices = _get_valid_devices()
    if part not in valid_devices:
        print(f"Error: invalid device part: {part}")
        sys.exit(1)

    die = fields["DIE"]
    speed = fields["SPEEDS"]
    package = fields["PACKAGES"]
    condition = fields["CONDITION"]
    family = fields.get("FAMILY") or get_family_for_device(part)
    _update_hqprj_device(hqprj_path, part, die, speed, package, condition, family)

    # Update related .hqip files
    if update_ip:
        print("")
        print("Updating related .hqip files...")
        ip_files = list_ip_files(hqprj_path)
        updated_count = 0
        for hqip_path in ip_files:
            if _update_hqip_device(hqip_path, part):
                print(f"  [OK] {os.path.abspath(hqip_path)}")
                updated_count += 1
            else:
                print(f"  [SKIP] No device field in [IP] section: {os.path.abspath(hqip_path)}")
        print("")
        print(f"Updated {updated_count} .hqip file(s).")


def pick_device_interactive(current_device: str | None = None) -> str | None:
    """
    Interactive device selector with keyboard navigation and search.

    Returns:
        Selected device part string, or None if cancelled.
    """
    from .term import interactive_pick

    all_devices = sorted(_get_valid_devices())
    if not all_devices:
        print("Error: no devices found in dv_list.xml.")
        return None

    def row(d):
        marker = ">" if d == current_device else " "
        return f"{marker} {d}"

    def match(d, needle):
        return needle in d.upper()

    idx = interactive_pick(all_devices, row, match)
    return all_devices[idx] if idx is not None else None


def run_device(hqprj_path: str, part: str | None = None) -> None:
    """
    Get or set the device part for an .hqprj file.

    Args:
        hqprj_path: Path to the .hqprj file.
        part: Optional new device part to set. If None, print current part.
    """
    if part:
        set_device(hqprj_path, part)
    else:
        current = get_device(hqprj_path)
        print(f"Device: {current}")


def get_pin_bank(device_part: str, pin: str) -> None:
    """
    Print the IO bank a pin belongs to for a device part.

    Args:
        device_part: Device part, e.g. SA5Z-30-D1-8U213C.
        pin: FPGA pin name, e.g. A4.
    """
    import subprocess
    import tempfile

    from . import launcher

    part = normalize_part(device_part)
    fields = part_fields(part)
    if not fields:
        print(f"Error: invalid device part: {device_part}")
        sys.exit(1)
    family = fields.get("FAMILY") or get_family_for_device(part)
    if not family:
        print(f"Error: cannot determine family for device: {device_part}")
        sys.exit(1)

    version = launcher.require_hqfpga_version()
    hqfpga_exe = version["hqfpga_path"]

    tcl = f'dv.setup {family} {part}\nputs "BANK_RESULT: [dv.get_pin_bank {pin}]"\nexit\n'
    with tempfile.NamedTemporaryFile("w", suffix=".tcl", delete=False, encoding="gbk") as f:
        f.write(tcl)
        tcl_path = f.name
    try:
        proc = subprocess.run(
            launcher.side_session_cmd(hqfpga_exe, tcl_path),
            cwd=os.getcwd(),
            capture_output=True,
            text=True,
            errors="replace",
            timeout=300,
        )
    except subprocess.TimeoutExpired:
        print("Error: hqfpga.exe timed out (300s)--the tool may have hung.")
        sys.exit(1)
    finally:
        os.unlink(tcl_path)
    if proc.returncode != 0:
        print(f"Error: hqfpga.exe failed (code {proc.returncode}).")
        sys.exit(1)
    bank = None
    for line in proc.stdout.splitlines():
        if line.strip().startswith("BANK_RESULT:"):
            bank = line.split(":", 1)[1].strip()
            break
    if bank is None:
        print(
            f"Error: no bank reported for pin {pin} "
            f"(check the pin name against the device package)."
        )
        sys.exit(1)
    print(f"Bank: {bank}")


def get_pin_banks(device_part: str, pins: list[str]) -> dict[str, str | None]:
    """Query IO banks for multiple package pins in one hqfpga session.

    Returns {pin: bank_or_None} in the order of first appearance of each pin.
    Raises ValueError for invalid device or pin tokens and RuntimeError when
    hqfpga fails or times out. Read-only.
    """
    import subprocess
    import tempfile

    from . import launcher

    uniq_pins = list(dict.fromkeys(pins))
    if not uniq_pins:
        raise ValueError("at least one pin is required")
    part = normalize_part(device_part)
    fields = part_fields(part)
    if not fields:
        raise ValueError(f"invalid device part: {device_part}")
    family = fields.get("FAMILY") or get_family_for_device(part)
    if not family or not re.fullmatch(r"[A-Za-z0-9]+", family):
        raise ValueError(f"cannot determine family for device: {device_part}")
    for p in uniq_pins:
        if not re.fullmatch(r"[A-Za-z0-9]+", p):
            raise ValueError(f"invalid package pin token: {p}")

    version = launcher.require_hqfpga_version()
    hqfpga_exe = version["hqfpga_path"]
    tcl_pins = " ".join(uniq_pins)
    tcl = (
        f"dv.setup {family} {part}\n"
        f'foreach p {{{tcl_pins}}} {{ puts "BANK_ITEM $p [dv.get_pin_bank $p]" }}\n'
        "exit\n"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".tcl", delete=False, encoding="gbk") as f:
        f.write(tcl)
        tcl_path = f.name
    try:
        proc = subprocess.run(
            launcher.side_session_cmd(hqfpga_exe, tcl_path),
            cwd=os.getcwd(),
            capture_output=True,
            text=True,
            errors="replace",
            timeout=300,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("hqfpga.exe timed out (300s)--the tool may have hung") from exc
    finally:
        try:
            os.unlink(tcl_path)
        except OSError:
            pass
    if proc.returncode != 0:
        raise RuntimeError(f"hqfpga.exe failed (code {proc.returncode})")
    found: dict[str, str | None] = {}
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if line.startswith("BANK_ITEM "):
            name, _, bank = line[len("BANK_ITEM ") :].partition(" ")
            found[name] = bank.strip() or None
    return {p: found.get(p) for p in uniq_pins}
