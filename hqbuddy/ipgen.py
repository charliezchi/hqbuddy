"""IP generation: resolve ipgen executable and run it for a .hqip file."""

import glob
import os
import subprocess
import sys

from . import launcher


def _find_hqip(arg: str | None) -> str:
    """Resolve .hqip path from argument or auto-detect in current directory."""
    if arg:
        if not os.path.isfile(arg):
            print(f"Error: file not found: {arg}")
            sys.exit(1)
        return os.path.abspath(arg)

    matches = glob.glob("*.hqip")
    if not matches:
        print("Error: no .hqip file specified and none found in current directory.")
        sys.exit(1)
    if len(matches) > 1:
        print("Error: multiple .hqip files in cwd, pass one explicitly:")
        for m in matches:
            print(f"  {m}")
        sys.exit(1)
    return os.path.abspath(matches[0])


def _parse_meta_file(hqip_path: str) -> str:
    """Extract meta_file path from .hqip file."""
    with open(hqip_path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            stripped = line.strip()
            if stripped.startswith("meta_file="):
                return stripped[len("meta_file=") :]
    print(f"Error: no meta_file= found in {hqip_path}")
    sys.exit(1)


def _parse_ip_device(hqip_path: str) -> str | None:
    """Extract device= from the [IP] section of a .hqip file, if present."""
    section = ""
    with open(hqip_path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            stripped = line.strip()
            if stripped.startswith("[") and stripped.endswith("]"):
                section = stripped
            elif section == "[IP]" and stripped.startswith("device="):
                device = stripped[len("device=") :].strip()
                if device:
                    return device
    return None


def _extract_xml_relative(meta_file: str) -> str:
    """Extract the path portion after the first '/build/' segment."""
    normalized = meta_file.replace("\\", "/")
    marker = "/build/"
    idx = normalized.find(marker)
    if idx < 0:
        print(f"Error: meta_file does not contain '/build/': {meta_file}")
        sys.exit(1)
    return normalized[idx + len(marker) :]


def _resolve_local_xml(hqfpga_root: str, rel: str) -> str:
    """Join HqFPGA root with the relative XML path and verify it exists."""
    xml_path = os.path.join(hqfpga_root, "build", rel.replace("/", os.sep))
    if not os.path.isfile(xml_path):
        print(f"Error: local meta_xml not found: {xml_path}")
        sys.exit(1)
    return xml_path.replace("\\", "/")


def _parse_ipgen_desc(xml_dir: str) -> tuple[str, bool]:
    """
    Parse _ipgen_.desc in the XML directory.

    Returns:
        Tuple of (raw EXE line, hqfpga_required). The exe line comes from
        EXE=, or from INDEPENDENT_EXE= when the desc has no EXE= (e.g. CM33).
        hqfpga_required is True when the desc contains HQFPGA=YES.
    """
    desc_path = os.path.join(xml_dir, "_ipgen_.desc")
    if not os.path.isfile(desc_path):
        print(f"Error: _ipgen_.desc not found in {xml_dir}")
        sys.exit(1)

    exe_line = None
    hqfpga_required = False

    with open(desc_path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            stripped = line.strip()
            if stripped.startswith("EXE="):
                exe_line = stripped[len("EXE=") :]
            elif stripped.startswith("INDEPENDENT_EXE="):
                if exe_line is None:
                    exe_line = stripped[len("INDEPENDENT_EXE=") :]
            elif stripped == "HQFPGA=YES":
                hqfpga_required = True

    if exe_line is None:
        print(f"Error: no EXE= found in {desc_path}")
        sys.exit(1)

    return exe_line, hqfpga_required


def _resolve_ipgen_exe(exe_line: str, xml_dir: str, hqfpga_root: str) -> str:
    """
    Resolve the ipgen executable path from the raw EXE line.

    Handles two forms:
    - <ROOT>/ipgen_xxx.exe   -> <hqfpga_root>/build/ipcreator/ipgen_xxx.exe
    - ../_ipgen_*/xxx.exe    -> resolved relative to the XML directory
    """
    if exe_line.startswith("<ROOT>"):
        ipcreator_root = os.path.join(hqfpga_root, "build", "ipcreator").replace("\\", "/")
        resolved = exe_line.replace("<ROOT>", ipcreator_root)
    else:
        # Relative path: resolve against the XML directory
        resolved = os.path.normpath(os.path.join(xml_dir, exe_line)).replace("\\", "/")

    if not os.path.isfile(resolved):
        print(f"Error: ipgen executable not found: {resolved}")
        sys.exit(1)
    return resolved


def _resolve_hqfpga_exe(hqfpga_root: str) -> str:
    """Resolve hqfpga.exe under the selected build."""
    exe = os.path.join(hqfpga_root, "build", "win_x64", "bin", "hqfpga.exe")
    if not os.path.isfile(exe):
        print(f"Error: hqfpga.exe not found: {exe}")
        sys.exit(1)
    return exe.replace("\\", "/")


def _run_ipgen_cmd(
    ipgen_exe: str, xml: str, hqip: str, hq_exe: str | None, lang: str, cwd: str
) -> None:
    """Run the IP generator."""
    cmd = [ipgen_exe, "-meta_xml", xml, "-ini_file", hqip]
    if hq_exe is not None:
        cmd += ["-hq_exe", hq_exe]
    cmd += ["-lang", lang]

    print(f"Launching: {' '.join(cmd)}")
    print("")
    sys.stdout.flush()

    proc = subprocess.Popen(cmd, cwd=cwd)
    try:
        proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        raise

    if proc.returncode != 0:
        print("")
        print(f"Error: ipgen exited with code {proc.returncode}")
    return proc.returncode


def _run_ipcr_precheck(hqfpga_root: str, xml_path: str, hqip: str) -> int:
    """Validate .hqip against meta XML with ipcr_chkmeta before running the generator.

    IP Creator GUI runs MetaInfo.check_ini when loading an IP and reports
    Load-IP-E05 on mismatch. Some ipgen backends (notably ipgen_ddrc) do not run
    this check themselves and succeed on invalid .hqip files. Run the official
    checker here so invalid configurations fail fast before generation.
    """
    ipcreator_dir = os.path.join(hqfpga_root, "build", "ipcreator")
    names = (
        ["ipcr_chkmeta.exe", "ipcr_chkmeta"]
        if os.name == "nt"
        else ["ipcr_chkmeta", "ipcr_chkmeta.exe"]
    )
    chk_exe = next(
        (
            os.path.join(ipcreator_dir, n)
            for n in names
            if os.path.isfile(os.path.join(ipcreator_dir, n))
        ),
        None,
    )
    if chk_exe is None:
        print(
            f"Warning: ipcr_chkmeta not found in {ipcreator_dir}; "
            "skipping pre-generation meta check."
        )
        return 0

    env = os.environ.copy()
    device = _parse_ip_device(hqip)
    if device:
        env["IP_DEVICE"] = device
        env.setdefault("PROJ_DEVICE", device)

    proc = subprocess.run(
        [chk_exe, xml_path, "-ini", hqip, "-lang", "eng"],
        cwd=os.path.dirname(hqip),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    output = proc.stdout or ""
    errors = [ln.strip() for ln in output.splitlines() if ln.strip().startswith("ERROR(")]
    if proc.returncode != 0 or errors:
        print(
            f"Error: .hqip configuration does not match meta XML "
            f"(GUI loading would fail with an error such as Load-IP-E05): {hqip}"
        )
        detail = "\n".join(errors) if errors else output.strip()
        if detail:
            print(detail)
        return proc.returncode if proc.returncode != 0 else 1

    print(f"Pre-generation meta check passed (ipcr_chkmeta): {hqip}")
    sys.stdout.flush()
    return 0


def run_ipgen(hqip_path: str | None = None, lang: str = "chs") -> int:
    """
    Run the IP generator for a .hqip file.

    Args:
        hqip_path: Optional path to .hqip file. If None, auto-detect in cwd.
        lang: Language passed to ipgen -lang (default: chs).
    """
    hqip_abs = _find_hqip(hqip_path)
    hqip_dir = os.path.dirname(hqip_abs)

    # Parse meta_file from .hqip
    meta_file = _parse_meta_file(hqip_abs)
    xml_rel = _extract_xml_relative(meta_file)

    # Resolve local HqFPGA root
    hqfpga_root = launcher.resolve_hqfpga_root()
    if not hqfpga_root:
        launcher.die_no_versions()

    # Resolve local XML
    xml_path = _resolve_local_xml(hqfpga_root, xml_rel)

    # Validate .hqip against meta XML before spending time on backend synthesis
    precheck_rc = _run_ipcr_precheck(hqfpga_root, xml_path, hqip_abs)
    if precheck_rc != 0:
        return precheck_rc

    xml_dir = os.path.dirname(xml_path)

    # Resolve ipgen executable from _ipgen_.desc
    exe_line, hqfpga_required = _parse_ipgen_desc(xml_dir)
    ipgen_exe = _resolve_ipgen_exe(exe_line, xml_dir, hqfpga_root)

    # Resolve hqfpga.exe only when the IP generator requires it
    hq_exe = _resolve_hqfpga_exe(hqfpga_root) if hqfpga_required else None

    # Execute
    return _run_ipgen_cmd(ipgen_exe, xml_path, hqip_abs, hq_exe, lang, hqip_dir)
