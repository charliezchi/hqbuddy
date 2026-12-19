"""Read HqFpga state recoding tables without guessing register bit order."""
import argparse
import json
import re
import sys

from .artifacts import locations, project_context, provenance
from .report import _read


def parse_fsm(text):
    machines = []
    lines = iter(line.strip() for line in text.splitlines() if line.strip())
    for line in lines:
        src = line.split()
        dst = next(lines, "").split()
        if (len(src) < 2 or src[0] != ".fromstates" or len(dst) < 2
                or dst[0] != ".tostates" or next(lines, "") != ".begin"):
            raise ValueError(f"状态机表头无效：{line}")
        mapping = []
        for line in lines:
            if line == ".end":
                break
            pair = line.split()
            if len(pair) != 2 or any(len(code) != width or not re.fullmatch("[01]+", code)
                                     for code, width in zip(pair, (len(src)-1, len(dst)-1))):
                raise ValueError(f"状态编码或位宽无效：{line}")
            mapping.append(dict(rtl=pair[0], hardware=pair[1]))
        else:
            raise ValueError("状态映射缺少 .end")
        if not mapping:
            raise ValueError("状态映射为空")
        name = re.sub(r"\[\d+\]$", "", src[1])
        machines.append(dict(name=name, instance=name.rpartition("/")[0],
                             rtl_bits=src[1:], hardware_bits=dst[1:], mapping=mapping))
    return machines


def run(args):
    parser = argparse.ArgumentParser(prog="hqbuddy -fsm", description="查询综合状态编码，位序按映射文件从左至右")
    parser.add_argument("action", choices=["list", "show", "decode"], nargs="?", default="list")
    parser.add_argument("name", nargs="?")
    parser.add_argument("bits", nargs="?")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--project", default=".", help="工程文件或目录")
    a = parser.parse_args(args)
    try:
        if (bool(a.name), bool(a.bits)) != (a.action != "list", a.action == "decode"):
            raise ValueError("用法：-fsm list | show 实例 | decode 实例 综合后二进制编码")
        root, project = project_context(a.project)
        paths = [p / "org_vs_imp.fsmap" for p in locations(root, project)]
        path = max((p for p in paths if p.is_file()), key=lambda p: p.stat().st_mtime_ns, default=None)
        if not path:
            raise ValueError("找不到 org_vs_imp.fsmap，请指定已有综合结果的工程或目录")
        report = dict(file=str(path), **provenance(path.parent, project, {"fsm": path}))
        text = _read(str(path))
        if not text and path.stat().st_size:
            raise ValueError("无法读取状态机映射文件")
        machines = parse_fsm(text)
        if a.action == "list":
            report["machines"] = [dict(name=m["name"], instance=m["instance"],
                                      states=len(m["mapping"])) for m in machines]
        else:
            hits = [m for m in machines if a.name == m["name"] or a.name == m["instance"]]
            if len(hits) != 1:
                raise ValueError("状态机不存在或不唯一，请用 list 查看完整名称")
            machine = hits[0]
            report.update(machine)
            if a.bits:
                matches = [r["rtl"] for r in machine["mapping"] if r["hardware"] == a.bits]
                if not matches:
                    raise ValueError("未找到该综合后编码，请核对位宽及 .tostates 位序")
                report.update(hardware=a.bits, rtl=matches)
        if not a.json and report["freshness"] != "no_newer_inputs":
            print("Warning: 映射可能过期或无法核实，请核对构建来源。")
        print(json.dumps(report, ensure_ascii=False, indent=None if a.json else 2))
    except (ValueError, OSError) as exc:
        print(f"Error: 状态机查询失败，{exc}", file=sys.stderr)
        raise SystemExit(1)
