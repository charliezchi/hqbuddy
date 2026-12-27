"""Main-flow report digest: parse implementation reports into a compact summary.

Understands BOTH report families:
- hqbuddy -build flow (hq_tcl or legacy project root): fmax.rpt, <top>_slack.rpt / final_ta.rpt,
  res_place.rpt / res_pack.rpt / res_rtl.rpt
- GUI / insight flows (hq_run/, hqins_impl/): ratio.rpt, <top>_slack.rpt,
  res_perspective.rpt, _place.rpt

Timing reports in both English and Chinese-localized (GBK) formats are supported:
  English: '* Path N' / 'Slack : X ps' / 'Type : Setup|Hold'
  Chinese-localized labels (path, slack, type, endpoints) are also parsed.
"""

import glob
import json
import os
import re
import sys
from pathlib import Path
from typing import Optional

from .artifacts import locations, project_context, provenance
from .diagnostics import _log_groups, constraint_scope, error_report, log_lines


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
    return [
        os.path.join(work, "hq_tcl"),
        os.path.join(work, "hq_run"),
        work,
        os.path.join(work, "hqins_run", "hq_import", "hqins_impl"),
    ]


def _find_report(work: str, names: list) -> Optional[str]:
    for root in _report_roots(work):
        if candidates := _latest_files(root, names):
            return candidates[0] if len(candidates) == 1 else None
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


FMAX_FILES = ["fmax.rpt", "hq_temp/_reportClk_after_route_detail.log", "pl_ta.rpt"]


def _parse_fmax(work: str, *, exact=False) -> list:
    path = _local(work, FMAX_FILES) if exact else _find_report(work, FMAX_FILES)
    return _fmax_entries(path) if path else []


def _frequency_mhz(text):
    return _scaled(text, {"ghz": 1000, "mhz": 1, "khz": 0.001})


def _fmax_entries(path):
    out = []
    txt = _read(path)
    m = re.search(r"# FMAX Summary\s*#+\s*\n(.*?)(?=\n#|\Z)", txt, re.S)
    if not m:
        return out
    block = m.group(1)
    clk = re.search(r"Slowest clock\s*:\s*(\S+)", block)
    per = re.search(r"Minimum period\s*:\s*([\d.]+)\s*([pn]s)", block)
    fmax = re.search(r"Maximum frequency\s*:\s*([\d.]+)\s*(MHz|GHz|kHz)", block, re.I)
    if clk and fmax:
        out.append(
            {
                "clock": clk.group(1),
                "period": per.group(1) + per.group(2) if per else None,
                "fmax": fmax.group(1) + " " + fmax.group(2),
                "src": os.path.basename(path),
            }
        )
    # Preserve the slowest clock at index zero for -opt and stageflow.
    periods = {
        name: value + unit.lower()
        for name, value, unit in re.findall(
            r"(?mi)^#\s*Clock\s*:\s*(\S+)\s*\n#\s*Minimum period\s*:\s*([\d.]+)\s*([pn]s)", txt
        )
    }
    for name, value, unit in re.findall(
        r"(?mi)^\s*(\S+?)\s*:\s*([\d.]+)\s*([mgk]hz)\s*$", txt[m.start() :]
    ):
        if not any(row["clock"] == name for row in out):
            out.append(
                dict(
                    clock=name,
                    fmax=value + " " + unit[0].upper() + "Hz",
                    period=periods.get(name),
                    src=os.path.basename(path),
                )
            )
    return out


def _parse_wns(work: str, top: Optional[str], *, exact=False) -> Optional[dict]:
    """Parse worst setup/hold slack; English and Chinese (GBK) formats both OK."""
    candidates = []
    if top:
        candidates.append(f"{top}_slack.rpt")
    candidates.append("final_ta.rpt")
    path = _local(work, candidates) if exact else _find_report(work, candidates)
    if not path:
        return None
    return _worst(_slack_records(_read(path)), path)


def _worst(records, path):
    worst: dict = {}
    count: dict = {}
    for rec in records:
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
        "setup_met": None if setup is None else setup >= 0,
        "hold_met": None if hold is None else hold >= 0,
        "paths": sum(count.values()),
        "src": os.path.basename(path),
    }


def _parse_util(work: str, *, exact=False) -> Optional[dict]:
    for root in [work] if exact else _report_roots(work):
        names = ("res_place.rpt", "ratio.rpt", "res_pack.rpt", "res_rtl.rpt")
        selected = _local(root, names) if exact else None
        if exact and not selected:
            return None
        for name in [os.path.basename(selected)] if selected else names:
            path = os.path.join(root, name)
            if not os.path.isfile(path):
                continue
            txt = _read(path)
            if "Device Utilization Summary" not in txt:
                continue
            rows: dict = {}
            for m in re.finditer(
                r"^\|\s*([A-Za-z][A-Za-z0-9 ()\/+\-]*?)\s*\|\s*(\d+)\s*\|"
                r"\s*(\d+)\s*\|\s*(\d+)\s*%",
                txt,
                re.M,
            ):
                key = m.group(1).strip()
                if (
                    key in ("IO", "SLICE", "LUT", "FFLAT")
                    or "BLOCK-RAM" in key
                    or key.startswith("DSP")
                    or key.startswith("SERDES")
                ):
                    rows.setdefault(key, (int(m.group(2)), int(m.group(3)), int(m.group(4))))
            if rows:
                return {"src": os.path.basename(path), "rows": rows, "root": os.path.dirname(path)}
    return None


def _bit_files(work: str) -> list:
    out = []
    for pat in ("*.bin", "*.bit"):
        out.extend(glob.glob(os.path.join(work, "hq_tcl", pat)))
        out.extend(glob.glob(os.path.join(work, pat)))
        out.extend(glob.glob(os.path.join(work, "hq_run", pat)))
        out.extend(glob.glob(os.path.join(work, "hqins_run", "hq_import", "hqins_impl", pat)))
    return sorted(set(out))


# Vendor report labels (Chinese-localized GBK reports) are protocol tokens that
# must keep matching external tool output; build them from code points.
def _vendor(*codes: int) -> str:
    """Build a vendor report token from Unicode code points."""
    return "".join(chr(c) for c in codes)


_V_PATH = _vendor(0x8DEF, 0x5F84)
_V_SETUP = _vendor(0x5EFA, 0x7ACB)
_V_HOLD = _vendor(0x4FDD, 0x6301)
_V_REMOVE = _vendor(0x91CA, 0x653E)
_V_RECOVER = _vendor(0x6062, 0x590D)
_V_DATA_PATH = _vendor(0x6570, 0x636E, 0x8DEF, 0x5F84, 0x5EF6, 0x8FDF)
_V_DELAY = _vendor(0x5EF6, 0x8FDF)
_V_CELL_DELAY = _vendor(0x603B, 0x7684, 0x5355, 0x5143, 0x5EF6, 0x8FDF)
_V_WIRE_DELAY = _vendor(0x603B, 0x7684, 0x8FDE, 0x7EBF, 0x5EF6, 0x8FDF)
_V_CLOCK_SKEW = _vendor(0x65F6, 0x949F, 0x504F, 0x5DEE)
_V_LOGIC_LEVELS = _vendor(0x903B, 0x8F91, 0x7EA7, 0x6570)
_V_SLACK = _vendor(0x65F6, 0x95F4, 0x4F59, 0x91CF)
_V_TYPE = _vendor(0x7C7B, 0x578B)
_V_FROM = _vendor(0x8D77, 0x59CB)
_V_START = _vendor(0x8D77, 0x70B9)
_V_TO = _vendor(0x7EC8, 0x70B9)
_V_CLOCK = _vendor(0x65F6, 0x949F)
_V_COLON = chr(0xFF1A)
_V_LPAREN = chr(0xFF08)
_V_COMMA = chr(0xFF0C)

_PATH_KIND_MAP = {
    _V_SETUP: "Setup",
    "Setup": "Setup",
    _V_HOLD: "Hold",
    "Hold": "Hold",
    _V_REMOVE: "Removal",
    "Removal": "Removal",
    _V_RECOVER: "Recovery",
    "Recovery": "Recovery",
}


def _path_details(segment, scale):
    fields = {
        "data_ps": "Data Path Delay|" + _V_DATA_PATH,
        "clock_to_q_ps": r"clock-to-q (?:Delay|" + _V_DELAY + r")",
        "cell_ps": "total cell delay|" + _V_CELL_DELAY,
        "wire_ps": "total wire delay|" + _V_WIRE_DELAY,
        "clock_skew_ps": "Clock Skew|" + _V_CLOCK_SKEW,
        "logic_levels": "logic Level|" + _V_LOGIC_LEVELS,
    }
    details = {}
    for key, label in fields.items():
        match = re.search(
            rf"^[ \t]*(?:{label})\s*=\s*(-?[\d.]+)[ \t]*(ps|ns)?", segment, re.I | re.M
        )
        if match:
            unit = (match[2] or "").lower()
            factor = {"ps": 1, "ns": 1000}.get(unit, scale)
            details[key] = int(match[1]) if key == "logic_levels" else float(match[1]) * factor
    if details.get("data_ps", 0) > 0 and "wire_ps" in details:
        details["wire_pct"] = round(100 * details["wire_ps"] / details["data_ps"], 1)
    return details


def _slack_records(txt: str, *, detail=False, stats=None) -> list:
    """Parse path records from a slack report.  The tool echoes every path
    again under the [User Specified Path] section (R29), so identical records
    are deduplicated; from/to keep the full endpoint (leaf pin + bus index),
    only stripping the trailing '[launch/capture clock ...]' annotation."""
    records: list = []
    seen: set = set()
    blocks = re.split(r"\*{4,}\s*\*\s*(?:Path|" + _V_PATH + r")\s+(\d+)\s*\*{4,}", txt)
    for seg in blocks[2::2]:
        if stats is not None:
            stats["incomplete_paths"] += 1
        m_slack = re.search(r"Slack\s*:\s*(-?[\d.]+)\s*(ps|ns)", seg) or re.search(
            _V_SLACK + r"\s*[:" + _V_COLON + r"]\s*(-?[\d.]+)\s*(ps|ns)", seg
        )
        if not m_slack:
            continue
        val = float(m_slack.group(1)) * (1000 if m_slack.group(2) == "ns" else 1)
        m_type = re.search("Type" + r"\s*[:" + _V_COLON + r"]\s*(\S+)", seg) or re.search(
            _V_TYPE + r"\s*[:" + _V_COLON + r"]\s*(\S+)", seg
        )
        raw = (m_type.group(1) if m_type else "").split("(")[0].split(_V_LPAREN)[0].rstrip(":")
        ptype = _PATH_KIND_MAP.get(raw.title(), raw)
        m_from = re.search(
            "(?:From|" + _V_FROM + "|" + _V_START + r")[ \t]*[:" + _V_COLON + r"][ \t]*(.*)",
            seg,
            re.M,
        )
        m_to = re.search("(?:To|" + _V_TO + r")[ \t]*[:" + _V_COLON + r"][ \t]*(.*)", seg, re.M)
        frm = re.split(r"\s+\[", m_from.group(1))[0].strip() if m_from else "?"
        to = re.split(r"\s+\[", m_to.group(1))[0].strip() if m_to else "?"

        if not ptype or frm in ("", "?") or to in ("", "?"):
            continue
        if stats is not None:
            stats["incomplete_paths"] -= 1

        def clock(endpoint):
            m = (
                re.search(
                    "(?:clock|"
                    + _V_CLOCK
                    + r")\s*[:"
                    + _V_COLON
                    + r"]\s*([^,"
                    + _V_COMMA
                    + r"\]]+)",
                    endpoint[1],
                    re.I,
                )
                if endpoint
                else None
            )
            return m[1].strip() if m else None

        launch, capture = clock(m_from), clock(m_to)
        key = (round(val, 3), ptype, frm, to, launch, capture)
        if key in seen:
            continue
        seen.add(key)
        rec = {"slack_ps": val, "type": ptype, "from": frm, "to": to}
        if detail:
            rec.update(
                launch_clock=launch,
                capture_clock=capture,
                **_path_details(seg, 1000 if m_slack[2] == "ns" else 1),
            )
        records.append(rec)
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


def _latest_files(root, names):
    paths = (Path(root) / name for name in names)
    stamps = {str(p): p.stat().st_mtime_ns for p in paths if p.is_file()}
    newest = max(stamps.values(), default=None)
    return [path for path, stamp in stamps.items() if stamp == newest]


def _local(root, names):
    candidates = _latest_files(root, names)
    return candidates[0] if len(candidates) == 1 else None


def _scaled(text, factors):
    match = re.fullmatch(r"(\d+(?:\.\d*)?|\.\d+)\s*([a-z]+)", (text or "").lower())
    if match and match[2] in factors:
        return float(match[1]) * factors[match[2]]
    return None


def report_digest(work: str, top: Optional[str], *, project=None, n_paths=0) -> dict:
    """Machine-readable digest of a project's implementation reports."""
    if project is None:
        _, project = project_context(work)
    if top is None and project:
        top = project["top"]
    slack_names = ([f"{top}_slack.rpt"] if top else []) + ["final_ta.rpt"]
    roots = locations(Path(work).resolve(), project)
    names = dict(
        flow_tcl=["run_hqprj.tcl"],
        fmax=FMAX_FILES,
        slack=slack_names,
        util=["res_place.rpt", "ratio.rpt", "res_pack.rpt", "res_rtl.rpt"],
        netlist_view=["aft_place.xpn"],
    )

    def newest(root):
        return max(
            (
                (root / name).stat().st_mtime_ns
                for key in ("fmax", "slack", "util")
                for name in names[key]
                if (root / name).is_file()
            ),
            default=-1,
        )

    stamps = {r: newest(r) for r in roots}
    latest = max(stamps.values())
    tied = [r for r in roots if stamps[r] == latest and latest >= 0]
    ambiguous = len(tied) > 1
    root = tied[0] if len(tied) == 1 else Path(work)
    candidates = {
        key: [] if ambiguous else _latest_files(root, options) for key, options in names.items()
    }
    conflicts = {key: paths for key, paths in candidates.items() if len(paths) > 1}
    files = {key: paths[0] if len(paths) == 1 else None for key, paths in candidates.items()}
    fmax = [
        dict(
            clock=f["clock"],
            fmax_mhz=f["fmax"],
            min_period_ps=f["period"],
            frequency_mhz=_frequency_mhz(f["fmax"]),
            period_ps=_scaled(f["period"], {"ns": 1000, "ps": 1}),
        )
        for f in (_fmax_entries(files["fmax"]) if files["fmax"] else [])
    ]
    wns = None
    timing_text = _read(files["slack"]) if files["slack"] else ""
    stats = {"incomplete_paths": 0}
    records = _slack_records(timing_text, detail=bool(n_paths), stats=stats)
    w = _worst(records, files["slack"])
    if w:
        wns = {
            "setup_ps": w["wns_setup_ps"],
            "hold_ps": w["wns_hold_ps"],
            "setup_met": w["setup_met"],
            "hold_met": w["hold_met"],
            "paths": w["paths"],
            "src": w["src"],
        }
    util = None
    u = _parse_util(str(root), exact=True) if files["util"] else None
    if u:
        util = {
            "src": u["src"],
            "rows": {k: {"used": v[0], "avail": v[1], "ratio": v[2]} for k, v in u["rows"].items()},
        }
    status = {
        k: "UNKNOWN"
        if wns is None or wns[k + "_met"] is None
        else "PASS"
        if wns[k + "_met"]
        else "FAIL"
        for k in ("setup", "hold")
    }
    if u:
        files["util"] = str(root / u["src"])
    import time

    meta = provenance(root, project, {k: files[k] for k in ("fmax", "slack", "util")})
    meta["ambiguous_files"] = conflicts
    if conflicts and meta["freshness"] != "stale":
        meta["freshness"] = "unknown"
    meta["ambiguous_sources"] = [str(r) for r in tied] if ambiguous else []
    meta["other_sources"] = [str(d) for d in roots if d != root and stamps[d] >= 0]
    bins = (
        []
        if ambiguous
        else [
            {
                "file": os.path.basename(b),
                "mtime": time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(b))),
            }
            for b in sorted(list(root.glob("*.bin")) + list(root.glob("*.bit")))
        ]
    )
    result = {
        "project": work,
        "top": top,
        "files": files,
        "fmax": fmax,
        "wns": wns,
        "util": util,
        "bits": bins,
        "status": status,
        **meta,
        **stats,
    }
    result["constraint_scope"] = constraint_scope(project, timing_text)
    if n_paths:
        result["paths"] = sorted(records, key=lambda p: p["slack_ps"])[:n_paths]
    return result


def report_diff(dir_a: str, dir_b: str) -> None:
    """Side-by-side compare of two projects' implementation reports."""

    def load(target):
        root, project = project_context(target)
        return report_digest(str(root), project["top"] if project else None, project=project)

    da, db = load(dir_a), load(dir_b)
    _print_selection(da)
    _print_selection(db)

    def line(label, va, vb):
        mark = "  " if va == vb else "->"
        print(f"  {label:24s} {str(va):>16s}  {str(vb):>16s}  {mark}")

    print(
        f"{'':24s} {'A: ' + os.path.basename(da['project'].rstrip(os.sep) or da['project']):>18s}"
        f" {'B: ' + os.path.basename(db['project'].rstrip(os.sep) or db['project']):>18s}  delta"
    )
    line("top", da["top"], db["top"])
    fa = {f["clock"]: f["period_ps"] for f in da["fmax"]}
    fb = {f["clock"]: f["period_ps"] for f in db["fmax"]}
    for clk in sorted(set(fa) | set(fb)):
        line(f"min period ps ({clk})", fa.get(clk), fb.get(clk))
    wa, wb = da["wns"], db["wns"]
    if wa and wb:
        line("WNS setup ps", wa["setup_ps"], wb["setup_ps"])
        line("WNS hold ps", wa["hold_ps"], wb["hold_ps"])
    for kind in ("setup", "hold"):
        line("WNS " + kind, da["status"][kind], db["status"][kind])
    line("freshness", da["freshness"], db["freshness"])
    ua, ub = da["util"] or {"rows": {}}, db["util"] or {"rows": {}}
    for key in sorted(set(ua["rows"]) | set(ub["rows"])):
        ra, rb = ua["rows"].get(key), ub["rows"].get(key)
        if ra and rb and (ra["used"] != rb["used"] or ra["avail"] != rb["avail"]):
            line(f"util {key}", f"{ra['used']}/{ra['avail']}", f"{rb['used']}/{rb['avail']}")
    line("bitstreams", len(da["bits"]), len(db["bits"]))
    print()
    print("(The missing side of the report shows as None; util lists only rows with differences)")


def routing_report(work, project):
    newer = []
    for group in _log_groups(work, project, routing=True):
        attempts = []
        for path, root in group:
            attempt = _routing_attempt(path, root, project)
            if attempt is not None:
                attempts.append(attempt)
        if not attempts:
            newer.extend(str(p) for p, _ in group)
            continue
        result = min(attempts, key=lambda a: a["status"] == "converged")
        tied = [str(p) for p, _ in group] if len(group) > 1 else []
        if not result["rounds"] and not tied:
            raise ValueError(
                "No recognizable iteration records in the last routing run of the latest log, "
                + result["log"]
            )
        if tied:
            result["status"] = "unconfirmed"
        if (tied or newer) and result["freshness"] != "stale":
            result["freshness"] = "unknown"
        return dict(**result, ambiguous_logs=tied, newer_logs=newer)
    raise ValueError("No HqFpga or Native log containing routing records found")


def _routing_attempt(path, root, project):
    started = path.parent.name == ".hqbuddy"
    rounds = []
    done = False
    pattern = re.compile(
        r"Round\s+(\d+)\s*:\s*unrouted nets\s+(\d+)\s*,\s*overused pins\s+(\d+)", re.I
    )
    for line in log_lines(path):
        if "Start routing." in line or line == "# Routing":
            rounds, done, started = [], False, True
        elif match := pattern.search(line):
            index, nets, pins = map(int, match.groups())
            if done or (rounds and index < rounds[-1]["round"]):
                rounds, done = [], False
            rounds.append(dict(round=index, unrouted_nets=nets, overused_pins=pins))
        elif "Done routing." in line:
            done = True
    if not rounds and not started and not done:
        return None
    converged = (
        bool(rounds)
        and done
        and not rounds[-1]["unrouted_nets"]
        and not rounds[-1]["overused_pins"]
    )
    return dict(
        log=str(path),
        rounds=rounds,
        done=done,
        status="converged" if converged else "unconfirmed",
        **provenance(root, project, {"routing": path}),
    )


def print_scope(scope):
    if scope["timing_files"] == []:
        print(
            "Warning: Project lists no enabled timing constraint files; check other constraint sources"
        )
    if scope["unconstrained_io"] is False:
        print("Warning: Timing report does not cover paths between unconstrained I/O and registers")
    if scope["cross_clock"] is False:
        print("Warning: Timing report does not cover cross-clock-domain paths")


def _log_warnings(data):
    if data["ambiguous_logs"]:
        print("Warning: Tied latest logs:", *data["ambiguous_logs"])
    if data.get("newer_logs"):
        print("Warning: Historical routing. Newer logs without routing:", *data["newer_logs"])
    if older := data.get("older_error"):
        print(
            "Warning: Historical error in",
            older["log"],
            "line",
            older["error"]["log_line"],
            older["error"]["message"],
        )
    if data.get("history_limited"):
        print("Warning: Older log search was limited.")


def _print_selection(data):
    if data["ambiguous_sources"]:
        print("Warning: Tied latest report directories: " + ", ".join(data["ambiguous_sources"]))
    for family, paths in data["ambiguous_files"].items():
        print(f"Warning: Tied latest {family} reports: " + ", ".join(paths))
    if data["incomplete_paths"]:
        print("Warning: Incomplete timing paths skipped:", data["incomplete_paths"])


def print_status(work, project, digest, as_json):
    fields = project["fields"] if project else {}
    device = None
    if all(
        fields.get(k) not in (None, "", "NONE", "undefined")
        for k in ("DIE", "SPEEDS", "PACKAGES", "CONDITION")
    ):
        device = "{DIE}-{SPEEDS}{PACKAGES}{CONDITION}".format(**fields)
    data = {
        k: digest[k]
        for k in (
            "top",
            "source",
            "freshness",
            "changed_files",
            "missing_inputs",
            "valid_for_current_design",
            "ambiguous_sources",
            "ambiguous_files",
            "incomplete_paths",
            "constraint_scope",
            "bits",
        )
    }
    data.update(device=device, timing=digest["status"], routing=None, latest_log=None)
    try:
        route = routing_report(work, project)
        data["routing"] = {
            k: route[k] for k in ("status", "log", "freshness", "ambiguous_logs", "newer_logs")
        }
    except ValueError as exc:
        data["routing_note"] = str(exc)
    log = error_report(work, project, optional=True)
    if log:
        data["latest_log"] = dict(
            path=log["log"],
            freshness=log["freshness"],
            error_count=len(log["errors"]),
            ambiguous_logs=log["ambiguous_logs"],
            older_error=log["older_error"],
            history_limited=log["history_limited"],
        )
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return
    print("Top", data["top"] or "-", "Device", device or "-")
    _print_selection(data)
    print("Report", data["source"], data["freshness"])
    print(
        "Setup",
        data["timing"]["setup"],
        "Hold",
        data["timing"]["hold"],
        "Bitstream files",
        len(data["bits"]),
    )
    if data["routing"]:
        _log_warnings(route)
        print("Routing", route["status"], route["freshness"], route["log"])
    else:
        print("Routing unknown", data["routing_note"])
    if data["latest_log"]:
        _log_warnings(log)
        print("Latest log", log["log"], log["freshness"], "Error records", len(log["errors"]))
    if data["changed_files"]:
        print("Warning: Report is older than the following inputs", *data["changed_files"])
    if data["missing_inputs"]:
        print("Warning: Missing inputs", *data["missing_inputs"])
    print_scope(data["constraint_scope"])


def run_report(args: list) -> None:
    """Entry point for 'hqbuddy -report [<dir-or-hqprj>] [-paths N]'."""
    clocks_only = args[:1] == ["clocks"]
    io_only = args[:1] == ["io"]
    routing_only = args[:1] == ["routing"]
    errors_only = args[:1] == ["errors"]
    summary = args[:1] == ["status"]
    if clocks_only or io_only or routing_only or errors_only or summary:
        args = args[1:]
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
            print(
                f"Error: unexpected extra argument: {a}"
                + (" (--diff takes two dirs)" if diff_mode else "")
            )
            sys.exit(1)
    target = targets[0] if targets else None
    if (io_only or routing_only or errors_only or summary) and (diff_mode or "-paths" in args):
        print("Error: This query does not support --diff or -paths", file=sys.stderr)
        sys.exit(1)
    if diff_mode and (as_json or clocks_only or n_paths):
        print("Error: --diff does not support --json, clocks, or -paths", file=sys.stderr)
        sys.exit(1)
    if diff_mode and len(targets) != 2:
        print("Error: --diff requires two project dirs: -report --diff <dirA> <dirB>")
        sys.exit(1)
    try:
        if diff_mode:
            report_diff(*targets)
            return
        work, project = project_context(target or ".")
        if errors_only:
            result = error_report(work, project)
            if as_json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                _log_warnings(result)
                print("Log", result["log"], result["freshness"])
                for e in result["errors"]:
                    if "log" in e:
                        print("Source log", e["log"])
                    where = f"{e['file']}({e['line']})" if e["file"] else ""
                    print(
                        f"Error: Log line {e['log_line']}",
                        e["stage"] or "-",
                        e["code"] or "-",
                        where,
                        e["message"],
                    )
                if not result["errors"]:
                    print("No error records recognized; cannot confirm build success from this")
            return
        if routing_only:
            result = routing_report(work, project)
            if as_json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                _log_warnings(result)
                print("Log", result["log"], result["freshness"])
                if result["freshness"] == "stale":
                    print(
                        "Warning: Project inputs are newer than the log; the following results apply only to historical routing"
                    )
                print("Round  Unrouted nets  Overused pins")
                for row in result["rounds"]:
                    print(f"{row['round']:4} {row['unrouted_nets']:11} {row['overused_pins']:9}")
                print("Converged" if result["status"] == "converged" else "Not confirmed converged")
            return
        if io_only:
            from .ioreg import io_report

            data = io_report(work, project)
            if as_json:
                print(json.dumps(data, ensure_ascii=False))
            else:
                print(data["file"])
                if data["freshness"] != "no_newer_inputs":
                    print(
                        "Warning: Placement data may be stale or its freshness cannot be verified."
                    )
                print(
                    "Port  Direction  Pin  Standard  Bank  VCCIO  In / Out / Tri (- means unannotated)"
                )
                for row in data["ports"]:
                    print(
                        *(
                            row[k]
                            for k in ("port", "direction", "pin", "standard", "bank", "vccio")
                        ),
                        " / ".join(v or "-" for v in row["ioreg"].values()),
                    )
            return
        top = project["top"] if project else None
        if not top:
            slack = list(work.glob("*_slack.rpt"))
            if len(slack) == 1:
                top = slack[0].name[: -len("_slack.rpt")]
        d = report_digest(str(work), top, project=project, n_paths=n_paths)
        if summary:
            print_status(work, project, d, as_json)
            return
    except (OSError, ValueError) as exc:
        print(f"Error: Failed to read report: {exc}", file=sys.stderr)
        raise SystemExit(1)
    if as_json:
        if clocks_only:
            d = {
                k: d[k]
                for k in (
                    "project",
                    "top",
                    "source",
                    "freshness",
                    "valid_for_current_design",
                    "changed_files",
                    "missing_inputs",
                    "artifacts",
                    "ambiguous_sources",
                    "ambiguous_files",
                    "other_sources",
                    "fmax",
                    "files",
                )
            }
        print(json.dumps(d, ensure_ascii=False, indent=2))
        return

    _print_selection(d)
    print(f"Report directory: {d['source']}")
    if d["freshness"] == "stale":
        print(
            "Warning: Report may be stale; newer project inputs: " + ", ".join(d["changed_files"])
        )
    elif d["freshness"] == "unknown":
        print("Warning: Cannot verify report freshness; check project inputs and build source.")
    if d["other_sources"]:
        print(
            "Warning: Other report directories detected, not merged this time: "
            + ", ".join(d["other_sources"])
        )
    for f in d["fmax"]:
        print(f"Fmax {f['clock']} = {f['fmax_mhz']} (min period {f['min_period_ps'] or 'unknown'})")
    if clocks_only:
        if not d["fmax"]:
            print("Warning: No parseable clock frequency report found.")
        return
    print_scope(d["constraint_scope"])
    for label, name in d["files"].items():
        print(f"  {label:13s} {name or 'missing'}")
    for b in d["bits"]:
        print(f"Bitstream {b['file']}  {b['mtime']}")
    for kind, status in d["status"].items():
        val = (d["wns"] or {}).get(kind + "_ps")
        print(f"WNS {kind}  {status}" + (f"  {val:+g} ps" if val is not None else ""))
    if d["util"]:
        for name, row in d["util"]["rows"].items():
            print(f"  {name:16s} {row['used']}/{row['avail']} ({row['ratio']}%)")
    for i, rec in enumerate(d.get("paths", []), 1):
        print(f"#{i} {rec['type']} {rec['slack_ps']} ps  {rec['from']} → {rec['to']}")
        if rec.get("launch_clock") or rec.get("capture_clock"):
            print(f"   Clock {rec.get('launch_clock') or '?'} → {rec.get('capture_clock') or '?'}")
        labels = {
            "data_ps": "Data path",
            "clock_to_q_ps": "Clock to Q",
            "cell_ps": "Cell",
            "wire_ps": "Wire",
            "clock_skew_ps": "Clock skew",
        }
        parts = [f"{label} {rec[k]:g} ps" for k, label in labels.items() if k in rec]
        if "wire_pct" in rec:
            parts.append(f"Wire share {rec['wire_pct']}%")
        if "logic_levels" in rec:
            parts.append(f"Logic levels {rec['logic_levels']}")
        if parts:
            print("   " + ", ".join(parts))
