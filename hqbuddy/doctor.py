# -*- coding: utf-8 -*-
"""Project health checker: hqbuddy -doctor [<.hqprj>]

Aggregates the failure classes observed across blind-eval rounds (R6 ANSI/dup
modules, R15 five-defect takeover, R25 mixed signals, R29 path carry-over,
R32/R43 depth mismatch) into one read-only diagnostic.  Exit 1 on any FAIL.
"""

import glob
import json
import os
import re
import sys
import tempfile

from . import device as device_mod
from .hqprj_parser import parse_hqprj
from .ipmgr import list_ip_files


def _clock_capable_balls(version_root, family, die, package):
    """ball -> pad site for a die/package, from the vendor's plain-JSON .pdev.

    Clock-capable (P-side) sites are the PT* pads; PB* are the B side.  This
    is the authoritative source — ball letters carry no side information
    (H4 -> PT79A is a legal clock ball), so a ball-letter heuristic produces
    false failures on every legal project (R13-D01).  None = data missing."""
    if not version_root:
        return None
    parts = die.split("-")
    if len(parts) < 3 or not package:
        return None
    pkg_key = f"{parts[2]}-{package}"
    path = os.path.join(
        version_root,
        "build",
        "common",
        "device",
        "xist",
        (family or "SEAL").lower(),
        f"{'-'.join(parts[:2])}.pdev",
    )
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            data = json.load(f)
        pkg = (data.get("package") or {}).get(pkg_key)
        if not pkg:
            return None
        return pkg.get("pad") or None
    except (OSError, ValueError, AttributeError):
        return None


def run_doctor(args: list) -> None:
    """Entry for 'hqbuddy -doctor [<.hqprj>] [--json]'."""
    as_json = "--json" in args
    args = [a for a in args if a != "--json"]
    hqprj_path = os.path.abspath(args[0] if args else _detect_hqprj())
    if not os.path.isfile(hqprj_path):
        print(f"Error: file not found: {hqprj_path}")
        sys.exit(1)
    work_dir = os.path.dirname(hqprj_path)
    info = parse_hqprj(hqprj_path)
    fields = info["fields"]
    file_src = info["sources"]
    file_tc = info["tc"]
    file_pc = info["pc"]

    fails: list = []
    warns: list = []
    oks: list = []

    # -- 1. project identity -------------------------------------------------
    name = fields.get("PROJ_NAME", "")
    top = fields.get("TOP_MODULE", "")
    die = fields.get("DIE", "")
    if not name:
        fails.append("PROJ_NAME is empty")
    if not top:
        fails.append("TOP_MODULE is empty--set it with hqbuddy -set_top <module>")
    else:
        oks.append(f"TOP_MODULE = {top}")

    # -- 2. source files -----------------------------------------------------
    resolved_src = []
    seen = {}
    missing_src = 0
    for p in file_src:
        resolved_src.append(p)
        seen.setdefault(os.path.normcase(p), []).append(p)
        if not os.path.isfile(p):
            fails.append(f"FILE_SRC file does not exist: {p}")
            missing_src += 1
    dups = {k: v for k, v in seen.items() if len(v) > 1}
    for k, v in dups.items():
        fails.append(f"FILE_SRC registered {len(v)} times (duplicate): {v[0]}")
    if file_src and not dups and not missing_src:
        oks.append(f"FILE_SRC x{len(file_src)} all exist, no duplicates")
    for f in file_src + file_tc + file_pc:
        base = os.path.basename(f)
        if "_sim.v" in base or "tb_" in base:
            warns.append(
                f"source file looks like a testbench: {base} (duplicate declarations during synthesis)"
            )

    # -- 3. module declarations (R6: duplicate/ANSI class) -------------------
    modules: dict = {}
    for p in resolved_src:
        if not p.endswith((".v", ".sv")) or not os.path.isfile(p):
            continue
        try:
            txt = open(p, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        for m in re.finditer(r"^\s*module\s+([A-Za-z_][A-Za-z0-9_$]*)", txt, re.M):
            modules.setdefault(m.group(1), []).append(os.path.basename(p))
    for mod, files in sorted(modules.items()):
        if len(files) > 1:
            fails.append(f"module {mod} declared in multiple files: {', '.join(files)}")
    if top and top not in modules:
        fails.append(f"TOP_MODULE {top} has no module declaration in any source file")
    elif top:
        oks.append(f"top {top} declaration found ({len(modules)} modules total)")

    # -- 4. constraints & time entries (R15 defect class) --------------------
    for kind, lst in (("FILE_TC", file_tc), ("FILE_PC", file_pc)):
        for p in lst:
            if not os.path.isfile(p):
                fails.append(f"{kind} file does not exist: {p}")
    if not file_pc:
        warns.append("no pin constraints (FILE_PC=NONE)--bitgen will report BIT-11")
    # disabled entries ALSO carry a FILE_TIME / FILE_TIME_CST line (GUI's
    # alternating scheme) — count them, or a legitimately disabled project
    # reads as corrupt (R11-D03)
    n_dis_src = sum(
        1
        for f in (info.get("disabled") or [])
        if f.lower().endswith((".v", ".vh", ".edf", ".edif", ".edn", ".edi"))
    )
    n_dis_cst = sum(1 for f in (info.get("disabled") or []) if f.lower().endswith((".sdc", ".upc")))
    n_src = len(file_src) + n_dis_src
    n_cst = len(file_tc) + len(file_pc) + n_dis_cst
    n_time = len(info["times"])
    n_timecst = len(info["times_cst"])
    if n_time != n_src:
        fails.append(
            f"FILE_TIME entries ({n_time}) != FILE_SRC count ({n_src})"
            f"--fix with hqbuddy -refresh_time"
        )
    if n_timecst != n_cst:
        fails.append(
            f"FILE_TIME_CST entries ({n_timecst}) != FILE_TC+PC count ({n_cst})"
            f"--fix with hqbuddy -refresh_time"
        )
    if n_time == n_src and n_timecst == n_cst and n_src:
        # report enabled/total explicitly when disabled entries exist — the
        # raw counts otherwise read as inconsistent with the header (R12-D03)
        det = []
        if n_dis_src:
            det.append(f"source files enabled {len(file_src)}/total {n_src} (disabled {n_dis_src})")
        if n_dis_cst:
            det.append(
                f"constraints enabled {len(file_tc) + len(file_pc)}/total {n_cst}"
                f" (disabled {n_dis_cst})"
            )
        suffix = ("; " + ", ".join(det)) if det else ""
        oks.append(
            f"timestamp entries consistent (FILE_TIME x{n_time}, "
            f"FILE_TIME_CST x{n_timecst}{suffix})"
        )

    # -- 5. device legality --------------------------------------------------
    part = fields.get("DEVICE", "")
    try:
        valid = device_mod._get_valid_devices()
        if not die and not part:
            warns.append("DIE/DEVICE are both empty")
        else:
            full = f"{die}-{part}" if (die and part) else (die or part)
            if full in valid or any(v.startswith(full) for v in valid):
                oks.append(f"device {full} is valid")
            elif die and any(v.split("-")[0] == die.split("-")[0] for v in valid):
                oks.append(f"device family matched (DIE={die}; verify the full part number)")
            else:
                warns.append(f"device {full} not in dv_list valid table")
    except SystemExit:
        warns.append(
            "HqFPGA version not configured; skipping device legality check (run hqbuddy -cfg scan or hqbuddy -cfg add <dir>)"
        )

    # -- 5b. UPC pin pre-check (ball legality + clock-on-P-side) --------------
    # PHY-CHK-030 / CDEV003 otherwise only surface mid-build; phycst.loc.check
    # needs only dv.setup (no design), so we can validate before any build.
    if file_pc:
        pkg = fields.get("PACKAGES", "")
        spd = fields.get("SPEEDS", "")
        cond = fields.get("CONDITION", "")
        family = fields.get("FAMILY", "SEAL")
        part_full = f"{die}-{spd}{pkg}{cond}" if (die and pkg and spd and cond) else None
        pins = {}
        for p in file_pc:
            if not os.path.isfile(p):
                continue
            for ln in open(p, encoding="utf-8", errors="replace"):
                m = re.match(r"\s*phycst\.pin\.set\s+\{([^}]+)\}\s+(\S+)", ln)
                if m:
                    pins[m.group(1).strip()] = m.group(2)
        if not pins:
            oks.append("UPC has no phycst.pin.set entries--skipping pin pre-check")
        elif not part_full:
            warns.append(
                "UPC pin pre-check skipped: .hqprj lacks PACKAGES/SPEEDS/CONDITION; "
                "cannot determine the full part number"
            )

        else:
            try:
                from . import launcher

                version = launcher.require_hqfpga_version()
                import subprocess as _sp

                balls = sorted(set(pins.values()))
                tcl = (
                    f"dv.setup {family} {part_full}\n"
                    f"foreach b {{{' '.join(balls)}}} {{ "
                    f'puts "LOCCHK $b [phycst.loc.check $b]" }}\nexit\n'
                )
                fd, tmp = tempfile.mkstemp(suffix=".tcl", prefix="hqbuddy_upcchk_")
                try:
                    with os.fdopen(fd, "w", encoding="gbk") as f:
                        f.write(tcl)
                    try:
                        r = _sp.run(
                            launcher.side_session_cmd(version["hqfpga_path"], tmp),
                            capture_output=True,
                            timeout=120,
                        )
                    except _sp.TimeoutExpired:
                        warns.append("UPC pin pre-check timed out (120s)--skipping as no result")

                        class _R:  # empty result: falls into the no-result path
                            stdout = b""
                            stderr = b""

                        r = _R()
                finally:
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
                out = ((r.stdout or b"") + (r.stderr or b"")).decode("utf-8", errors="replace")
                legal = {m2.group(1) for m2 in re.finditer(r"^LOCCHK (\S+) 1\b", out, re.M)}
                bad = [b for b in balls if b not in legal]
                if not legal and not bad:
                    warns.append(
                        f"pin pre-check returned no result (dv.setup {part_full} failed?), skipping"
                    )
                elif bad:
                    bad_pins = sorted(p for p, b in pins.items() if b in bad)
                    fails.append(
                        f"UPC illegal pin ball(s) for {part_full}: {', '.join(bad)}"
                        f" (pins: {', '.join(bad_pins)})"
                        f"--verify package balls with phycst.loc.check"
                    )
                else:
                    oks.append(f"all UPC pin balls are legal ({len(balls)} pins, {part_full})")
                # clock-on-P-side: clock ports (SDC create_clock get_ports) must
                # sit on P-side balls, else PHY-CHK-030 at build time
                clk_nets = set()
                for s in file_tc:
                    if not os.path.isfile(s):
                        continue
                    for ln in open(s, encoding="utf-8", errors="replace"):
                        m3 = re.search(r"get_ports\s+\{?([^\s}\]]+)", ln)
                        if m3 and re.match(r"\s*create_clock\b", ln):
                            # [get_ports clk] / [get_ports {clk}] / [get_ports
                            # clk[0]] — the captured token must not keep the
                            # SDC bracket, or the set never matches pin names
                            # and the whole check silently no-ops (R13-D01)
                            clk_nets.add(m3.group(1).strip("{}"))
                pad = _clock_capable_balls(version.get("path"), family, die, pkg)
                if not pad:
                    warns.append(
                        "clock pin P-side check skipped: cannot read device pad table"
                        f" ({die}/{pkg} .pdev)"
                    )
                else:
                    misplaced, unknown = [], []
                    for n in sorted(clk_nets & set(pins)):
                        site = pad.get(pins[n])
                        if site is None:
                            unknown.append(f"{n}({pins[n]})")
                        elif not site.upper().startswith("PT"):
                            misplaced.append(f"{n}({pins[n]}->{site})")
                    if misplaced:
                        fails.append(
                            "clock pins not on P-side clock balls"
                            " (build will report PHY-CHK-030): " + ", ".join(misplaced)
                        )
                    elif unknown:
                        warns.append(
                            "clock pin ball not in device pad table; cannot determine P-side: "
                            + ", ".join(unknown)
                        )
                    else:
                        oks.append("all clock pins are on P-side balls")
            except SystemExit:
                warns.append(
                    "HqFPGA version not configured; skipping pin pre-check (run hqbuddy -cfg scan or hqbuddy -cfg add <dir>)"
                )

    # -- 5c. license (license.query) ------------------------------------------
    # Explains a failure class -set_device/-build can only hint at: device is
    # legal in dv_list but not covered by any license key.  license.query must
    # run bare (no dv.setup) — after device setup it prints nothing (FT110126).
    try:
        from . import launcher

        version = launcher.require_hqfpga_version()
        import subprocess as _sp

        fd, tmp = tempfile.mkstemp(suffix=".tcl", prefix="hqbuddy_lic_")
        try:
            with os.fdopen(fd, "w", encoding="gbk") as f:
                f.write("license.query\n")
            try:
                r = _sp.run(
                    launcher.side_session_cmd(version["hqfpga_path"], tmp),
                    capture_output=True,
                    timeout=120,
                )
            except _sp.TimeoutExpired:
                warns.append("license.query timed out (120s)--license check skipped")

                class _R:  # empty result: no keys -> unknown-license warn
                    stdout = b""
                    stderr = b""

                r = _R()
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        lic_out = ((r.stdout or b"") + (r.stderr or b"")).decode("gbk", errors="replace")
        m_type = re.search(r"#\s*Type\s*:\s*(\S+)", lic_out)
        keys = re.findall(r"#\s*\[KEY\s*\]\s*(\S+)", lic_out)
        expiries = re.findall(r"#\s*\[Expire\s*\]\s*([0-9.]+)", lic_out)
        devices = []
        in_devices = False
        for ln in lic_out.splitlines():
            s = ln.strip()
            if s.startswith("# [KEY"):
                in_devices = False
            elif s.startswith("# [Devices"):
                in_devices = True
            elif in_devices and s.startswith("#"):
                tok = s.lstrip("#").strip()
                if tok and not tok.startswith(("-", "[")):
                    devices.append(tok)
        if not keys:
            warns.append("license.query produced no keys--license status unknown")
        else:
            oks.append(
                f"License: {m_type.group(1) if m_type else '?'} type, "
                f"{len(keys)} keys (earliest expiry {min(expiries) if expiries else '?'}), "
                f"{len(devices)} licensed devices"
            )
            import datetime as _dt

            today = _dt.date.today()
            for e in expiries:
                try:
                    d = _dt.date(*map(int, e.split(".")))
                except ValueError:
                    continue
                if d < today:
                    warns.append(f"license key expired ({e})--implementation/download may fail")
                elif (d - today).days <= 30:
                    warns.append(f"license key expires in {(d - today).days} days ({e})")
            # authorized entries are DIE-PACKAGE (no speed/condition suffix);
            # match the same composition
            pkg = fields.get("PACKAGES", "")
            if die and pkg and devices:
                short = f"{die}-{pkg}"
                if short not in devices:
                    warns.append(
                        f"device {short} not in license list (valid in dv_list != licensed)"
                        f"--implementation may fail; check the Devices section of license.query"
                    )
                else:
                    oks.append(f"device {short} is licensed")
    except SystemExit:
        warns.append(
            "HqFPGA version not configured; skipping license check (run hqbuddy -cfg scan or hqbuddy -cfg add <dir>)"
        )

    # -- 6. IP consistency ---------------------------------------------------
    try:
        for h in list_ip_files(hqprj_path):
            warns.append(f".hqip present: {h} (remove if the IP is obsolete)")
    except Exception:
        pass

    # -- 7. insight project state (R25/R32/R43 guards) ------------------------
    hqins = os.path.join(work_dir, "hqins_run", "hq_import.hqins")
    if os.path.isfile(hqins):
        oks.append("HqInsight project exists")
        ddf = os.path.join(work_dir, "hqins_run", "hq_import", f"{top}_insight.ddf")
        depth_txt = None
        in_sec = False
        for ln in open(hqins, encoding="utf-8", errors="replace"):
            st = ln.strip()
            if st.startswith("["):
                in_sec = st == "[MEMORY DEPTH INFO]"
                continue
            if in_sec and ":" in st:
                depth_txt = st.split(":", 1)[1].strip()
                break
        hqins_depth = int(depth_txt) if depth_txt else None
        if os.path.isfile(ddf):
            oks.append("ddf exists (authoritative flow configuration)")
            m = re.search(
                r"<depth>(\d+)</depth>", open(ddf, encoding="utf-8", errors="replace").read()
            )
            if m and hqins_depth and int(m.group(1)) != hqins_depth:
                warns.append(
                    f".hqins depth ({hqins_depth}) != ddf depth ({m.group(1)})"
                    f"--capture will refuse to capture; align with -insight -depth {m.group(1)}"
                )
        else:
            warns.append(f"ddf missing: {ddf} (the flow requires it; crashes if missing)")
        # signal-set stamp (R25)
        stamp = os.path.join(os.path.dirname(ddf), ".bit_signals")
        if os.path.isfile(stamp) and hqins_depth:
            pass  # deep comparison lives in -capture; keep doctor light
    elif any(f.endswith(".v") for f in resolved_src):
        warns.append(
            "No HqInsight project yet (hqins_run does not exist)--for on-chip debug run "
            "-insight -init first"
        )

    # -- 5c. Tiny_SoC pre-checks (3.46.0) -------------------------------------
    ts_src = [p for p in file_src if "tinysoc" in os.path.basename(p).lower().replace("_", "")]
    if ts_src:
        oks.append(f"Tiny_SoC netlist: {os.path.basename(ts_src[0])}")
        sdc_text = ""
        for p in file_tc:
            if os.path.isfile(p):
                sdc_text += open(p, encoding="utf-8", errors="replace").read()
        upc_text = ""
        for p in file_pc:
            if os.path.isfile(p):
                upc_text += open(p, encoding="utf-8", errors="replace").read()
        if not file_tc:
            warns.append(
                "Tiny_SoC: project has no SDC--io_sys_clk needs create_clock,"
                " io_jtag_tck needs <=10MHz constraint (template: -soc new --target tinysoc generates "
                "FPGA_Prj/hq_prj/constrain/tinysoc.sdc)"
            )
        else:
            if not re.search(r"sys_?clk", sdc_text, re.I):
                warns.append(
                    "Tiny_SoC: SDC does not constrain sys_clk (wrapper top clock port)"
                    "--CPU timing is not guaranteed"
                )
            mtck = re.search(r"jtag_?tck.*?period\s+(\d+\.?\d*)", sdc_text, re.I | re.S)
            if mtck:
                period = float(mtck.group(1))
                if period < 100.0:
                    warns.append(
                        f"Tiny_SoC: jtag_tck period {period}ns >10MHz--"
                        f"exceeds IP limit; relax to >=100ns"
                    )
                else:
                    oks.append(f"jtag_tck constraint {period}ns (<=10MHz)")
            if re.search(r"jtag_?tck", upc_text, re.I):
                if "chk_clkio" not in sdc_text and "chk_clkio" not in upc_text:
                    warns.append(
                        "Tiny_SoC: jtag_tck is routed to a pin--unless it is a dedicated clock"
                        " pin, compilation will report PHY-CHK-030; prevention: -flow --hook "
                        '"BeforePlace=phyrule.set -chk_clkio off"'
                    )
        if file_pc and not re.search(r"uart0_txd|uart_?txd", upc_text, re.I):
            warns.append(
                "Tiny_SoC: UPC does not constrain uart0_txd--serial output pin floats randomly"
                " (the board's official reference UPC is authoritative for pins; board docs have drifted before)"
            )

    # -- report ---------------------------------------------------------------
    if as_json:
        import json

        print(
            json.dumps(
                {
                    "project": hqprj_path,
                    "pass": not fails,
                    "fail": fails,
                    "warn": warns,
                    "ok": oks,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(f"Doctor: {hqprj_path}")
        print(f"  PROJ_NAME={name or '?'}  TOP={top or '?'}  DIE={die or '?'}  FILE_SRC x{n_src}")
        print()
        for lvl, msgs in (("FAIL", fails), ("WARN", warns)):
            for msg in msgs:
                print(f"[{lvl}] {msg}")
        for msg in oks:
            print(f"[ ok ] {msg}")
        print()
        print(f"Result: {len(fails)} FAIL, {len(warns)} WARN, {len(oks)} ok")
    if fails:
        sys.exit(1)
    sys.exit(0)


def _detect_hqprj() -> str:
    hits = sorted(glob.glob("*.hqprj"))
    if not hits:
        print("Error: no .hqprj in current directory; pass a project path.")
        sys.exit(1)
    if len(hits) > 1:
        print(
            f"Note: multiple .hqprj files in cwd; using {hits[0]} (others: {', '.join(hits[1:])})"
        )
    return hits[0]
