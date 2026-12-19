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
import json
from pathlib import Path
from .diagnostics import constraint_scope, error_report, log_candidates, log_lines
from .artifacts import project_context, locations, provenance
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


FMAX_FILES = ["fmax.rpt", "hq_temp/_reportClk_after_route_detail.log", "pl_ta.rpt"]


def _parse_fmax(work: str, *, exact=False) -> list:
    out = []
    path = _local(work, FMAX_FILES) if exact else _find_report(work, FMAX_FILES)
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
    if clk and fmax:
        out.append({
            "clock": clk.group(1),
            "period": per.group(1) + per.group(2) if per else None,
            "fmax": fmax.group(1) + " " + fmax.group(2),
            "src": os.path.basename(path),
        })
    # Preserve the slowest clock at index zero for -opt and stageflow.
    periods = {name: value + unit.lower() for name, value, unit in re.findall(
        r"(?mi)^#\s*Clock\s*:\s*(\S+)\s*\n#\s*Minimum period\s*:\s*([\d.]+)\s*([pn]s)", txt)}
    for name, value, unit in re.findall(r"(?mi)^\s*(\S+?)\s*:\s*([\d.]+)\s*([mgk]hz)\s*$", txt[m.start():]):
        if not any(row["clock"] == name for row in out):
            out.append(dict(clock=name, fmax=value + " " + unit[0].upper() + "Hz",
                            period=periods.get(name),
                            src=os.path.basename(path)))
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
        "setup_met": None if setup is None else setup >= 0,
        "hold_met": None if hold is None else hold >= 0,
        "paths": sum(count.values()),
        "src": os.path.basename(path),
    }


def _parse_util(work: str, *, exact=False) -> Optional[dict]:
    for root in ([work] if exact else _report_roots(work)):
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


def _path_details(segment, scale):
    fields = {
        "data_ps": r"Data Path Delay|数据路径延迟",
        "clock_to_q_ps": r"clock-to-q (?:Delay|延迟)",
        "cell_ps": r"total cell delay|总的单元延迟",
        "wire_ps": r"total wire delay|总的连线延迟",
        "clock_skew_ps": r"Clock Skew|时钟偏差",
        "logic_levels": r"logic Level|逻辑级数",
    }
    details = {}
    for key, label in fields.items():
        match = re.search(rf"^[ \t]*(?:{label})\s*=\s*(-?[\d.]+)[ \t]*(ps|ns)?", segment, re.I | re.M)
        if match:
            unit = (match[2] or "").lower()
            factor = {"ps": 1, "ns": 1000}.get(unit, scale)
            details[key] = int(match[1]) if key == "logic_levels" else float(match[1])*factor
    if details.get("data_ps", 0) > 0 and "wire_ps" in details:
        details["wire_pct"] = round(100*details["wire_ps"]/details["data_ps"], 1)
    return details


def _slack_records(txt: str, *, detail=False) -> list:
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
        raw = (m_type.group(1) if m_type else "").split("(")[0].split("（")[0].rstrip(":")
        ptype = _PATH_KIND_MAP.get(raw.title(), raw)
        m_from = re.search(r"(?:From|起始|起点)\s*[:：]\s*(.+)", seg, re.M)
        m_to = re.search(r"(?:To|终点)\s*[:：]\s*(.+)", seg, re.M)
        frm = re.split(r"\s+\[", m_from.group(1))[0].strip() if m_from else "?"
        to = re.split(r"\s+\[", m_to.group(1))[0].strip() if m_to else "?"
        def clock(endpoint):
            m = re.search(r"(?:clock|时钟)\s*[:：]\s*([^,，\]]+)", endpoint[1], re.I) if endpoint else None
            return m[1].strip() if m else None

        launch, capture = clock(m_from), clock(m_to)
        key = (round(val, 3), ptype, frm, to, launch, capture)
        if key in seen:
            continue
        seen.add(key)
        rec = {"slack_ps": val, "type": ptype, "from": frm, "to": to}
        if detail:
            rec.update(launch_clock=launch, capture_clock=capture,
                       **_path_details(seg, 1000 if m_slack[2] == "ns" else 1))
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


def _local(root, names):
    return next((str(Path(root)/name) for name in names if (Path(root)/name).is_file()), None)


def report_digest(work: str, top: Optional[str], *, project=None, n_paths=0) -> dict:
    """Machine-readable digest of a project's implementation reports."""
    if project is None:
        _, project = project_context(work)
    if top is None and project:
        top = project["top"]
    slack_names = ([f"{top}_slack.rpt"] if top else []) + ["final_ta.rpt"]
    roots = locations(Path(work).resolve(), project)
    names = dict(flow_tcl=["run_hqprj.tcl"], fmax=FMAX_FILES, slack=slack_names,
                 util=["res_place.rpt", "ratio.rpt", "res_pack.rpt", "res_rtl.rpt"],
                 netlist_view=["aft_place.xpn"])

    def newest(root):
        return max(((root/name).stat().st_mtime_ns for key in ("fmax", "slack", "util")
                    for name in names[key] if (root/name).is_file()), default=-1)

    root = max(roots, key=newest)
    if newest(root) < 0:
        root = Path(work)
    files = {key: _local(root, options) for key, options in names.items()}
    fmax = [{"clock": f["clock"], "fmax_mhz": f["fmax"], "min_period_ps": f["period"]}
            for f in _parse_fmax(str(root), exact=True)]
    wns = None
    w = _parse_wns(str(root), top, exact=True)
    if w:
        wns = {"setup_ps": w["wns_setup_ps"], "hold_ps": w["wns_hold_ps"],
               "setup_met": w["setup_met"], "hold_met": w["hold_met"],
               "paths": w["paths"], "src": w["src"]}
    util = None
    u = _parse_util(str(root), exact=True)
    if u:
        util = {"src": u["src"],
                "rows": {k: {"used": v[0], "avail": v[1], "ratio": v[2]}
                         for k, v in u["rows"].items()}}
    status = {k: "UNKNOWN" if wns is None or wns[k+"_met"] is None
              else "PASS" if wns[k+"_met"] else "FAIL" for k in ("setup", "hold")}
    if u:
        files["util"] = str(root / u["src"])
    import time
    meta = provenance(root, project, {k: files[k] for k in ("fmax", "slack", "util")})
    meta["other_sources"] = [str(d) for d in roots if d != root and newest(d) >= 0]
    bins = [{"file": os.path.basename(b),
             "mtime": time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(b)))}
            for b in sorted(list(root.glob("*.bin")) + list(root.glob("*.bit")))]
    result = {"project": work, "top": top, "files": files, "fmax": fmax,
            "wns": wns, "util": util, "bits": bins, "status": status, **meta}
    timing_text = _read(files["slack"]) if files["slack"] else ""
    result["constraint_scope"] = constraint_scope(project, timing_text)
    if n_paths:
        records = _slack_records(timing_text, detail=True)
        result["paths"] = sorted(records, key=lambda p: p["slack_ps"])[:n_paths]
    return result


def report_diff(dir_a: str, dir_b: str) -> None:
    """Side-by-side compare of two projects' implementation reports."""
    def load(target):
        root, project = project_context(target)
        return report_digest(str(root), project["top"] if project else None, project=project)

    da, db = load(dir_a), load(dir_b)

    def line(label, va, vb):
        mark = "  " if va == vb else "->"
        print(f"  {label:24s} {str(va):>16s}  {str(vb):>16s}  {mark}")

    print(f"{'':24s} {'A: ' + os.path.basename(da['project'].rstrip(os.sep) or da['project']):>18s}"
          f" {'B: ' + os.path.basename(db['project'].rstrip(os.sep) or db['project']):>18s}  delta")
    line("top", da["top"], db["top"])
    fa = {f["clock"]: f["min_period_ps"] for f in da["fmax"]}
    fb = {f["clock"]: f["min_period_ps"] for f in db["fmax"]}
    for clk in sorted(set(fa) | set(fb)):
        line(f"min period ({clk})", fa.get(clk), fb.get(clk))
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
            line(f"util {key}", f"{ra['used']}/{ra['avail']}",
                 f"{rb['used']}/{rb['avail']}")
    line("bitstreams", len(da["bits"]), len(db["bits"]))
    print()
    print("(报告缺失的一侧显示为 None；util 仅列有差异的行)")


def routing_report(work, project):
    for path, root in log_candidates(work, project, routing=True):
        result = _routing_attempt(path, root, project)
        if result is not None:
            return result
    raise ValueError("未找到含布线记录的 HqFpga 或 Native 日志")


def _routing_attempt(path, root, project):
    started = path.parent.name == ".hqbuddy"
    rounds = []
    done = False
    pattern = re.compile(r"Round\s+(\d+)\s*:\s*unrouted nets\s+(\d+)\s*,\s*overused pins\s+(\d+)", re.I)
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
    if not rounds:
        raise ValueError(f"最新日志的最后一次布线没有可识别的迭代记录，{path}")
    last = rounds[-1]
    converged = done and not last["unrouted_nets"] and not last["overused_pins"]
    return dict(log=str(path), rounds=rounds, done=done,
                status="converged" if converged else "unconfirmed",
                **provenance(root, project, {"routing": path}))


def print_scope(scope):
    if scope["timing_files"] == []:
        print("Warning: 工程未列出启用的时序约束文件，请核对其他约束来源")
    if scope["unconstrained_io"] is False:
        print("Warning: 时序报告未覆盖未约束 I/O 与寄存器之间的路径")
    if scope["cross_clock"] is False:
        print("Warning: 时序报告未覆盖跨时钟域路径")


def print_status(work, project, digest, as_json):
    fields = project["fields"] if project else {}
    device = None
    if all(fields.get(k) not in (None, "", "NONE", "undefined")
           for k in ("DIE", "SPEEDS", "PACKAGES", "CONDITION")):
        device = "{DIE}-{SPEEDS}{PACKAGES}{CONDITION}".format(**fields)
    data = {k: digest[k] for k in ("top", "source", "freshness", "changed_files",
            "missing_inputs", "valid_for_current_design", "constraint_scope", "bits")}
    data.update(device=device, timing=digest["status"], routing=None, latest_log=None)
    try:
        route = routing_report(work, project)
        data["routing"] = {k: route[k] for k in ("status", "log", "freshness")}
    except ValueError as exc:
        data["routing_note"] = str(exc)
    log = error_report(work, project, optional=True)
    if log:
        data["latest_log"] = dict(path=log["log"], freshness=log["freshness"],
                                  error_count=len(log["errors"]))
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return
    print("顶层", data["top"] or "-", "器件", device or "-")
    print("报告", data["source"], data["freshness"])
    print("建立", data["timing"]["setup"], "保持", data["timing"]["hold"],
          "位流文件数", len(data["bits"]))
    if data["routing"]:
        print("布线", route["status"], route["freshness"], route["log"])
    else:
        print("布线未知", data["routing_note"])
    if data["latest_log"]:
        print("最新日志", log["log"], log["freshness"], "错误记录", len(log["errors"]))
    if data["changed_files"]:
        print("Warning: 报告早于以下输入", *data["changed_files"])
    if data["missing_inputs"]:
        print("Warning: 缺少输入", *data["missing_inputs"])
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
            print(f"Error: unexpected extra argument: {a}"
                  + (" (--diff takes two dirs)" if diff_mode else ""))
            sys.exit(1)
    target = targets[0] if targets else None
    if (io_only or routing_only or errors_only or summary) and (diff_mode or "-paths" in args):
        print("Error: 该查询不支持 --diff 或 -paths", file=sys.stderr)
        sys.exit(1)
    if diff_mode and (as_json or clocks_only or n_paths):
        print("Error: --diff 不支持 --json、clocks 或 -paths", file=sys.stderr)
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
                print("日志", result["log"], result["freshness"])
                for e in result["errors"]:
                    where = f'{e["file"]}({e["line"]})' if e["file"] else ""
                    print(f'Error: 日志第{e["log_line"]}行', e["stage"] or "-", e["code"] or "-", where, e["message"])
                if not result["errors"]:
                    print("未识别到错误记录，无法据此确认构建成功")
            return
        if routing_only:
            result = routing_report(work, project)
            if as_json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                print("日志", result["log"], result["freshness"])
                if result["freshness"] == "stale":
                    print("Warning: 工程输入比日志新，以下结果仅适用于历史布线")
                print("轮次  未布线网络  超用引脚")
                for row in result["rounds"]:
                    print(f'{row["round"]:4} {row["unrouted_nets"]:11} {row["overused_pins"]:9}')
                print("已收敛" if result["status"] == "converged" else "未确认收敛")
            return
        if io_only:
            from .ioreg import io_report
            data = io_report(work, project)
            if as_json:
                print(json.dumps(data, ensure_ascii=False))
            else:
                print(data["file"])
                if data["freshness"] != "no_newer_inputs":
                    print("Warning: 布局数据可能过期或无法核实时效。")
                print("端口  方向  管脚  标准  Bank  VCCIO  In / Out / Tri（- 表示未标注）")
                for row in data["ports"]:
                    print(*(row[k] for k in ("port", "direction", "pin", "standard", "bank", "vccio")),
                          " / ".join(v or "-" for v in row["ioreg"].values()))
            return
        top = project["top"] if project else None
        if not top:
            slack = list(work.glob("*_slack.rpt"))
            if len(slack) == 1:
                top = slack[0].name[:-len("_slack.rpt")]
        d = report_digest(str(work), top, project=project, n_paths=n_paths)
        if summary:
            print_status(work, project, d, as_json)
            return
    except (OSError, ValueError) as exc:
        print(f"Error: 读取报告失败，{exc}", file=sys.stderr)
        raise SystemExit(1)
    if as_json:
        if clocks_only:
            d = {k: d[k] for k in ("project", "top", "source", "freshness", "valid_for_current_design", "changed_files", "missing_inputs", "artifacts", "other_sources", "fmax", "files")}
        print(json.dumps(d, ensure_ascii=False, indent=2))
        return

    print(f"报告目录：{d['source']}")
    if d["freshness"] == "stale":
        print("Warning: 报告可能已过期，较新的工程输入：" + "、".join(d["changed_files"]))
    elif d["freshness"] == "unknown":
        print("Warning: 无法核实报告时效，请核对工程输入及构建来源。")
    if d["other_sources"]:
        print("Warning: 检测到其他报告目录，本次未合并：" + "、".join(d["other_sources"]))
    for f in d["fmax"]:
        print(f"Fmax {f['clock']} = {f['fmax_mhz']}（最小周期 {f['min_period_ps'] or '未知'}）")
    if clocks_only:
        if not d["fmax"]:
            print("Warning: 未找到可解析的时钟频率报告。")
        return
    print_scope(d["constraint_scope"])
    for label, name in d["files"].items():
        print(f"  {label:13s} {name or '缺失'}")
    for b in d["bits"]:
        print(f"位流 {b['file']}  {b['mtime']}")
    for kind, status in d["status"].items():
        val = (d["wns"] or {}).get(kind+"_ps")
        print(f"WNS {kind}  {status}" + (f"  {val:+g} ps" if val is not None else ""))
    if d["util"]:
        for name, row in d["util"]["rows"].items():
            print(f"  {name:16s} {row['used']}/{row['avail']} ({row['ratio']}%)")
    for i, rec in enumerate(d.get("paths", []), 1):
        print(f"#{i} {rec['type']} {rec['slack_ps']} ps  {rec['from']} → {rec['to']}")
        if rec.get("launch_clock") or rec.get("capture_clock"):
            print(f"   时钟 {rec.get('launch_clock') or '?'} → {rec.get('capture_clock') or '?'}")
        labels = {"data_ps": "数据路径", "clock_to_q_ps": "时钟到 Q", "cell_ps": "单元",
                  "wire_ps": "布线", "clock_skew_ps": "时钟偏差"}
        parts = [f"{label} {rec[k]:g} ps" for k, label in labels.items() if k in rec]
        if "wire_pct" in rec:
            parts.append(f"布线占比 {rec['wire_pct']}%")
        if "logic_levels" in rec:
            parts.append(f"逻辑级数 {rec['logic_levels']}")
        if parts:
            print("   " + "，".join(parts))
