"""Main-flow report digest: parse implementation reports into a compact summary.

Understands BOTH report families:
- hqbuddy -build flow (hq_tcl or legacy project root): fmax.rpt, <top>_slack.rpt / final_ta.rpt,
  res_place.rpt / res_pack.rpt / res_rtl.rpt
- GUI / insight flows (hq_run/, hqins_impl/): ratio.rpt, <top>_slack.rpt,
  res_perspective.rpt, _place.rpt

Timing reports in both English and Chinese (GBK) formats are supported:
  English: '* Path N' / 'Slack : X ps' / 'Type : Setup|Hold'
  Chinese: '* 路径 N' / '时间余量 : X ps' / '类型 : 建立(setup)|保持(hold)'
"""

import glob
import os
import re
import sys
from typing import Optional


def _read(path: str) -> str:
    """Read a report; try UTF-8 then GBK (Chinese-locale reports are GBK)."""
    for enc in ("utf-8", "gbk"):
        try:
            with open(path, "r", encoding=enc, errors="strict") as f:
                return f.read()
        except UnicodeDecodeError:
            continue
        except OSError:
            return ""
    return ""


def _report_roots(work: str) -> list:
    """Report locations: -build puts reports in hq_tcl; GUI/insight
    flows put them in hq_run/ (main flow) or hqins_impl/ (insight flow)."""
    return [os.path.join(work, "hq_tcl"),
            os.path.join(work, "hq_run"), work,
            os.path.join(work, "hqins_run", "hq_import", "hqins_impl")]


def _find_report(work: str, names: list) -> Optional[str]:
    for root in _report_roots(work):
        for name in names:
            p = os.path.join(root, name)
            if os.path.isfile(p):
                return p
    return None


def _top_name(work: str) -> Optional[str]:
    for f in glob.glob(os.path.join(work, "*.hqprj")):
        try:
            with open(f, "r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if line.startswith("TOP_MODULE="):
                        t = line.split("=", 1)[1].strip()
                        if t and t != "NONE":
                            return t
        except OSError:
            continue
    return None


FMAX_FILES = ["fmax.rpt", "pl_ta.rpt", "hq_temp/_reportClk_after_route_detail.log"]


def _parse_fmax(work: str) -> list:
    out = []
    path = _find_report(work, FMAX_FILES)
    if not path:
        return out
    txt = _read(path)
    m = re.search(r"# FMAX Summary\s*#+\s*\n(.*?)(?=\n#|\Z)", txt, re.S)
    if not m:
        return out
    block = m.group(1)
    clk = re.search(r"Slowest clock\s*:\s*(\S+)", block)
    per = re.search(r"Minimum period\s*:\s*([\d.]+)\s*([pn]s)", block)
    fmax = re.search(r"Maximum frequency\s*:\s*([\d.]+)\s*(MHz|GHz|kHz)", block)
    out.append({
        "clock": clk.group(1) if clk else "?",
        "period": per.group(1) + per.group(2) if per else "?",
        "fmax": (fmax.group(1) + " " + fmax.group(2)) if fmax else "?",
        "src": os.path.basename(path),
    })
    return out


def _parse_wns(work: str, top: Optional[str]) -> Optional[dict]:
    """Parse worst setup/hold slack; English and Chinese (GBK) formats both OK."""
    candidates = []
    if top:
        candidates.append(f"{top}_slack.rpt")
    candidates.append("final_ta.rpt")
    path = _find_report(work, candidates)
    if not path:
        return None
    worst: dict = {}
    count: dict = {}
    for rec in _slack_records(_read(path)):
        val, kind = rec["slack_ps"], rec["type"]
        cur = worst.get(kind)
        if cur is None or val < cur:
            worst[kind] = val
        count[kind] = count.get(kind, 0) + 1
    setup = worst.get("Setup")
    hold = worst.get("Hold")
    if setup is None and hold is None:
        return None
    return {
        "wns_setup_ps": setup,
        "wns_hold_ps": hold,
        "setup_met": setup is None or setup >= 0,
        "hold_met": hold is None or hold >= 0,
        "paths": sum(count.values()),
        "src": os.path.basename(path),
    }


def _parse_util(work: str) -> Optional[dict]:
    for root in _report_roots(work):
        for name in ("res_place.rpt", "ratio.rpt", "res_pack.rpt", "res_rtl.rpt"):
            path = os.path.join(root, name)
            if not os.path.isfile(path):
                continue
            txt = _read(path)
            if "Device Utilization Summary" not in txt:
                continue
            rows: dict = {}
            for m in re.finditer(
                    r"^\|\s*([A-Za-z][A-Za-z0-9 ()\/+\-]*?)\s*\|\s*(\d+)\s*\|"
                    r"\s*(\d+)\s*\|\s*(\d+)\s*%", txt, re.M):
                key = m.group(1).strip()
                if key in ("IO", "SLICE", "LUT", "FFLAT") or "BLOCK-RAM" in key \
                        or key.startswith("DSP") or key.startswith("SERDES"):
                    rows.setdefault(key, (int(m.group(2)), int(m.group(3)),
                                          int(m.group(4))))
            if rows:
                return {"src": os.path.basename(path), "rows": rows,
                        "root": os.path.dirname(path)}
    return None


def _bit_files(work: str) -> list:
    out = []
    for pat in ("*.bin", "*.bit"):
        out.extend(glob.glob(os.path.join(work, "hq_tcl", pat)))
        out.extend(glob.glob(os.path.join(work, pat)))
        out.extend(glob.glob(os.path.join(work, "hq_run", pat)))
        out.extend(glob.glob(os.path.join(work, "hqins_run", "hq_import",
                                          "hqins_impl", pat)))
    return sorted(set(out))


_PATH_KIND_MAP = {"建立": "Setup", "Setup": "Setup", "保持": "Hold", "Hold": "Hold",
                  "释放": "Removal", "Removal": "Removal",
                  "恢复": "Recovery", "Recovery": "Recovery"}


def _slack_records(txt: str) -> list:
    """Parse path records from a slack report.  The tool echoes every path
    again under the [User Specified Path] section (R29), so identical records
    are deduplicated; from/to keep the full endpoint (leaf pin + bus index),
    only stripping the trailing '[launch/capture clock ...]' annotation."""
    records: list = []
    seen: set = set()
    blocks = re.split(r"\*{4,}\s*\*\s*(?:Path|路径)\s+(\d+)\s*\*{4,}", txt)
    for seg in blocks[1:]:
        m_slack = (re.search(r"Slack\s*:\s*(-?[\d.]+)\s*(ps|ns)", seg)
                   or re.search(r"时间余量\s*[:：]\s*(-?[\d.]+)\s*(ps|ns)", seg))
        if not m_slack:
            continue
        val = float(m_slack.group(1)) * (1000 if m_slack.group(2) == "ns" else 1)
        m_type = (re.search(r"Type\s*[:：]\s*(\S+)", seg)
                  or re.search(r"类型\s*[:：]\s*(\S+)", seg))
        raw = (m_type.group(1) if m_type else "").rstrip(":()")
        ptype = _PATH_KIND_MAP.get(raw, raw)
        m_from = re.search(r"(?:From|起始)\s*[:：]\s*(.+)", seg, re.M)
        m_to = re.search(r"(?:To|终点)\s*[:：]\s*(.+)", seg, re.M)
        frm = re.split(r"\s+\[", m_from.group(1))[0].strip() if m_from else "?"
        to = re.split(r"\s+\[", m_to.group(1))[0].strip() if m_to else "?"
        key = (round(val, 3), ptype, frm, to)
        if key in seen:
            continue
        seen.add(key)
        records.append({"slack_ps": val, "type": ptype, "from": frm, "to": to})
    return records


def _extract_paths(work: str, top: Optional[str], n: int) -> list:
    """Extract top-N violating paths from slack report.
    Each path: dict(slack_ps, type, from, to, src)."""
    candidates = []
    if top:
        candidates.append(f"{top}_slack.rpt")
    candidates.append("final_ta.rpt")
    path = _find_report(work, candidates)
    if not path:
        return []
    results = _slack_records(_read(path))
    # Worst slack first globally (hold +205 ps is more critical than setup +34 ns)
    results.sort(key=lambda p: p["slack_ps"])
    return results[:n]


def report_digest(work: str, top: Optional[str]) -> dict:
    """Machine-readable digest of a project's implementation reports."""
    slack_names = ([f"{top}_slack.rpt"] if top else []) + ["final_ta.rpt"]
    files = {
        "flow_tcl": _find_report(work, ["run_hqprj.tcl"]),
        "fmax": _find_report(work, FMAX_FILES),
        "slack": _find_report(work, slack_names),
        "util": _find_report(work, ["res_place.rpt", "ratio.rpt", "res_pack.rpt", "res_rtl.rpt"]),
        "netlist_view": _find_report(work, ["aft_place.xpn"]),
    }
    fmax = [{"clock": f["clock"], "fmax_mhz": f["fmax"], "min_period_ps": f["period"]}
            for f in _parse_fmax(work)]
    wns = None
    w = _parse_wns(work, top)
    if w:
        wns = {"setup_ps": w["wns_setup_ps"], "hold_ps": w["wns_hold_ps"],
               "setup_met": w["setup_met"], "hold_met": w["hold_met"],
               "paths": w["paths"], "src": w["src"]}
    util = None
    u = _parse_util(work)
    if u:
        util = {"src": u["src"],
                "rows": {k: {"used": v[0], "avail": v[1], "ratio": v[2]}
                         for k, v in u["rows"].items()}}
    import time
    bins = [{"file": os.path.basename(b),
             "mtime": time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(b)))}
            for b in _bit_files(work)]
    return {"project": work, "top": top, "files": files, "fmax": fmax,
            "wns": wns, "util": util, "bits": bins}


def report_diff(dir_a: str, dir_b: str) -> None:
    """Side-by-side compare of two projects' implementation reports."""
    da = report_digest(os.path.abspath(dir_a), _top_name(os.path.abspath(dir_a)))
    db = report_digest(os.path.abspath(dir_b), _top_name(os.path.abspath(dir_b)))

    def line(label, va, vb):
        mark = "  " if va == vb else "->"
        print(f"  {label:24s} {str(va):>16s}  {str(vb):>16s}  {mark}")

    print(f"{'':24s} {'A: ' + os.path.basename(da['project'].rstrip(os.sep) or da['project']):>18s}"
          f" {'B: ' + os.path.basename(db['project'].rstrip(os.sep) or db['project']):>18s}  delta")
    line("top", da["top"], db["top"])
    fa = {f["clock"]: f["min_period_ps"] for f in da["fmax"]}
    fb = {f["clock"]: f["min_period_ps"] for f in db["fmax"]}
    for clk in sorted(set(fa) | set(fb)):
        if clk in fa and clk in fb and fa[clk] != fb[clk]:
            line(f"min period ({clk}) ps", fa[clk], fb[clk])
        elif clk in fa and clk in fb:
            line(f"min period ({clk}) ps", fa[clk], fb[clk])
    wa, wb = da["wns"], db["wns"]
    if wa and wb:
        line("WNS setup ps", wa["setup_ps"], wb["setup_ps"])
        line("WNS hold ps", wa["hold_ps"], wb["hold_ps"])
        line("WNS setup", "MET" if wa["setup_met"] else "VIOLATED",
             "MET" if wb["setup_met"] else "VIOLATED")
    elif wa or wb:
        line("WNS", "present" if wa else "absent", "present" if wb else "absent")
    ua, ub = da["util"] or {"rows": {}}, db["util"] or {"rows": {}}
    for key in sorted(set(ua["rows"]) | set(ub["rows"])):
        ra, rb = ua["rows"].get(key), ub["rows"].get(key)
        if ra and rb and (ra["used"] != rb["used"] or ra["avail"] != rb["avail"]):
            line(f"util {key}", f"{ra['used']}/{ra['avail']}",
                 f"{rb['used']}/{rb['avail']}")
    line("bitstreams", len(da["bits"]), len(db["bits"]))
    print()
    print("(报告缺失的一侧显示为 None；util 仅列有差异的行)")


def run_report(args: list) -> None:
    """Entry point for 'hqbuddy -report [<dir-or-hqprj>] [-paths N]'."""
    n_paths = 0
    as_json = False
    diff_mode = False
    targets: list = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--json":
            as_json = True
            i += 1
            continue
        if a == "--diff":
            diff_mode = True
            i += 1
            continue
        if a == "-paths":
            if i + 1 >= len(args):
                print("Error: -paths requires a number: -report [<dir>|<.hqprj>] -paths N")
                sys.exit(1)
            try:
                n_paths = int(args[i + 1])
            except ValueError:
                print(f"Error: -paths expects an integer, got: {args[i + 1]}")
                sys.exit(1)
            if n_paths < 0:
                print(f"Error: -paths expects a non-negative integer, got: {n_paths}")
                sys.exit(1)
            i += 2
        elif a.startswith("-"):
            print(f"Error: unknown -report option: {a} (supported: -paths N)")
            sys.exit(1)
        elif len(targets) == 0 or (diff_mode and len(targets) == 1):
            targets.append(a)
            i += 1
        else:
            print(f"Error: unexpected extra argument: {a}"
                  + (" (--diff takes two dirs)" if diff_mode else ""))
            sys.exit(1)
    target = targets[0] if targets else None
    if diff_mode and len(targets) != 2:
        print("Error: --diff requires two project dirs: -report --diff <dirA> <dirB>")
        sys.exit(1)
    if diff_mode:
        report_diff(targets[0], targets[1])
        return
    if target is None:
        matches = sorted(glob.glob("*.hqprj"))
        if not matches:
            print("Error: no .hqprj in current directory; pass a project or directory.")
            sys.exit(1)
        work = os.getcwd()
    elif target.endswith(".hqprj") or os.path.isdir(target):
        work = (os.path.dirname(os.path.abspath(target))
                if target.endswith(".hqprj") else os.path.abspath(target))
    else:
        print(f"Error: not a project file or directory: {target}")
        sys.exit(1)

    print(f"Project dir : {work}")
    top = _top_name(work)

    if as_json:
        import json as _json
        print(_json.dumps(report_digest(work, top), ensure_ascii=False, indent=2))
        return

    slack_names = ([f"{top}_slack.rpt"] if top else []) + ["final_ta.rpt"]
    fmax_path = _find_report(work, FMAX_FILES)
    slack_path = _find_report(work, slack_names)
    util_path = None
    for root in _report_roots(work):
        for name in ("res_place.rpt", "ratio.rpt", "res_pack.rpt", "res_rtl.rpt"):
            p = os.path.join(root, name)
            if os.path.isfile(p):
                util_path = p
                break
        if util_path:
            break

    rows = [
        ("flow tcl", ["run_hqprj.tcl"]),
        ("fmax", FMAX_FILES),
        ("slack", slack_names),
        ("util", ["res_place.rpt", "ratio.rpt", "res_pack.rpt", "res_rtl.rpt"]),
        ("netlist view", ["aft_place.xpn"]),
    ]
    for label, names in rows:
        found = _find_report(work, names)
        print(f"  {label:13s}: {'YES' if found else '-  '}  {found or names[0]}")

    bins = _bit_files(work)
    if bins:
        import time
        print("  bitstream    : " + ", ".join(
            os.path.relpath(b, work)
            + f" ({time.strftime('%H:%M', time.localtime(os.path.getmtime(b)))})"
            for b in bins))

    print()
    for f in _parse_fmax(work):
        print(f"Fmax      : {f['clock']} = {f['fmax']}  (min period {f['period']})")
    w = _parse_wns(work, top)
    if w:
        s, h = w["wns_setup_ps"], w["wns_hold_ps"]
        if s is not None:
            print(f"WNS setup : {'+' if s >= 0 else ''}{s} ps  "
                  f"({'MET' if w['setup_met'] else 'VIOLATED'})")
        if h is not None:
            print(f"WNS hold  : {'+' if h >= 0 else ''}{h} ps  "
                  f"({'MET' if w['hold_met'] else 'VIOLATED'})")
        print(f"            (worst of {w['paths']} reported paths, {w['src']})")
    u = _parse_util(work)
    if u:
        print(f"Utilization ({u['src']}):")
        for key, (used, avail, ratio) in u["rows"].items():
            print(f"  {key:16s}: {used:6d} / {avail:6d}  ({ratio}%)")
    if n_paths > 0:
        paths = _extract_paths(work, top, n_paths)
        if paths:
            n_viol = sum(1 for p in paths if p["slack_ps"] < 0)
            if n_viol == 0:
                label = f"Top {len(paths)} tightest paths (all paths MET):"
            elif n_viol == len(paths):
                label = f"Top {len(paths)} violating paths (worst first):"
            else:
                label = f"Top {len(paths)} paths worst-first ({n_viol} violating):"
            print(f"\n{label}")
            for i, p in enumerate(paths, 1):
                print(f"  #{i}: {p['type']:6s} slack={p['slack_ps']:.1f} ps  "
                      f"{p['from'][:44]}  →  {p['to'][:44]}")
    if not (_parse_fmax(work) or w or u):
        print("No reports found. Run the implementation flow first (hqbuddy -build).")
