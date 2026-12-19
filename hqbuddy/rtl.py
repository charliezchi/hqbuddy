"""Headless HqFpga RTL inspection. Keep source hierarchy distinct from optimized cells."""
import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from . import launcher
from .hqprj_parser import parse_hqprj, _resolve
from .rtl_graph import annotate

ACTIONS = "tree params deps resources macros inactive clocks domains view all".split()
BASES = "raw dec hex bin oct ascii".split()


def number(raw):
    """Return unsigned packed bits and declared width, or a plain decimal."""
    if re.fullmatch(r"-?[0-9]{1,4096}", raw):
        return int(raw), 0
    match = re.fullmatch(r"([0-9]{1,5})'([bodh])([0-9a-f][0-9a-f_]*)", raw, re.I)
    if not match:
        return None
    width, radix, digits = match.groups()
    width = int(width)
    if not 0 < width <= 65536:
        return None
    try:
        value = int(digits.replace("_", ""), {"b": 2, "o": 8, "d": 10, "h": 16}[radix.lower()])
    except ValueError:
        return None
    return value & ((1 << width) - 1), width


def display(raw, base):
    raw = str(raw)
    parsed = number(raw)
    if base == "raw" or parsed is None:
        return raw
    n, width = parsed
    if base == "ascii":
        if n < 0:
            return raw
        buf = n.to_bytes(max(1, (max(width, n.bit_length())+7)//8), "big")
        return "".join(chr(b) if 32 <= b < 127 else f"\\x{b:02x}" for b in buf)
    return {"dec": str, "hex": hex, "bin": bin, "oct": oct}[base](n)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(f"命令参数有误，请查看 -rtl -h（{message}）")


def options(args):
    p = Parser(prog="hqbuddy -rtl", allow_abbrev=False,
               usage="hqbuddy -rtl [操作] [实例路径] [工程.hqprj] [选项]",
               description="RTL 查询，位置参数依次为操作、实例路径（params）和可选工程。")
    p.add_argument("items", nargs="*", help=" / ".join(ACTIONS))
    p.add_argument("--from-report", type=Path, help="读取现有 synthesis_hier.rpt，跳过综合")
    p.add_argument("--resources", action="store_true", help="view 额外综合并显示实例资源")
    p.add_argument("--sort", help="resources 按资源列降序排列，例如 LUT")
    p.add_argument("-top")
    p.add_argument("-family")
    p.add_argument("-f", type=Path, help="每行一个源文件，相对文件清单解析")
    p.add_argument("-I", action="append", default=[], help="附加包含目录，可重复")
    p.add_argument("-D", action="append", default=[], help="预定义 NAME 或 NAME=值，可重复")
    p.add_argument("-o", type=Path, help="view 输出路径，默认 rtl.html")
    p.add_argument("--json", action="store_true")
    p.add_argument("--base", choices=BASES, default="raw")
    p.add_argument("--depth", type=int, default=6, help="文本树显示深度，默认 6")
    a = p.parse_intermixed_args(args)
    a.project = None
    if a.items and a.items[-1].lower().endswith(".hqprj"):
        a.project = Path(a.items.pop()).resolve()
    a.action = a.items.pop(0) if a.items else "tree"
    a.instance = a.items.pop(0) if a.action in ("params", "resources") and a.items else ""
    if a.items or a.action not in ACTIONS or a.depth < 0 or (a.project and a.f):
        raise ValueError("操作、深度或工程输入无效，请查看 -rtl -h")
    if a.from_report and (a.action not in ("resources", "view") or a.f or a.top or a.family or a.I or a.D):
        raise ValueError("--from-report 仅用于 resources 或 view，不能改写编译选项")
    if a.resources and (a.action != "view" or a.from_report or a.f):
        raise ValueError("--resources 仅用于工程 view，不能与 --from-report 同用")
    if a.sort and a.action != "resources":
        raise ValueError("--sort 仅用于 resources")
    if a.o and a.action != "view":
        raise ValueError("-o 仅用于 view，JSON 请重定向标准输出")
    return a


def quote(value):
    if any(c in value for c in "{}\\\r\n"):
        raise ValueError(f"Tcl 参数含不支持的字符：{value!r}")
    return "{" + value + "}"


def setup(a, *, synthesis=False):
    top, script, _ = _setup(a, synthesis=synthesis)
    return top, script


def _setup(a, *, synthesis=False):
    inc = []
    sv = ""
    if synthesis and a.f:
        raise ValueError("资源统计需要 .hqprj 中的完整器件型号")
    if a.f:
        root = a.f.resolve().parent
        sources = [(root / s.strip()).resolve().as_posix()
                   for s in a.f.read_text(encoding="utf-8-sig").splitlines()
                   if s.strip() and not s.strip().startswith(("#", "//"))]
        top, family = a.top, a.family
    else:
        files = [a.project] if a.project else list(Path.cwd().glob("*.hqprj"))
        if len(files) != 1:
            raise ValueError("请指定唯一的 .hqprj 或使用 -f 清单 -top 顶层 -family 系列")
        prj = parse_hqprj(str(files[0]))
        root = files[0].parent
        sources = prj["sources"]
        top, family = a.top or prj["top"], a.family or prj["family"]
        sv = prj["fields"].get("RTL_11", "").lower()
        for part in prj["fields"].get("RTL_9", "").split(";"):
            if part.strip() not in ("", "NONE", "undefined"):
                inc.append(_resolve(part.strip(), str(root)))
    if not sources or not top or top in ("NONE", "undefined") or not family:
        raise ValueError("需要有效的顶层、器件系列和源文件")
    cmds = ["dv.setup -synlib_only " + quote(family)]
    if sv in ("true", "false") or any(s.lower().endswith(".sv") for s in sources):
        cmds.append("rtl.set -system_verilog " + ("off" if sv == "false" else "on"))
    for path in inc + [Path(i).resolve().as_posix() for i in a.I] + [root.as_posix()]:
        if not Path(path).is_dir():
            raise ValueError(f"包含目录不存在：{path}")
        cmds.append("rtl.incpath.add " + quote(path))
    for macro in a.D:
        cmds.append("rtl.macro.define " + " ".join(map(quote, macro.split("=", 1))))
    cmds.append("set files {}")
    for s in sources:
        if not Path(s).is_file():
            raise ValueError(f"源文件不存在：{s}")
        cmds.append("lappend files " + quote(s))
    if synthesis:
        from .device import get_device
        cmds[0] = "dv.setup " + quote(family) + " " + quote(get_device(str(files[0])))
        fields = prj["fields"]
        switches = {1:"infer_ram", 2:"infer_rom", 3:"fsm_opt", 4:"expr_opt",
                    5:"mux_opt", 6:"dsp_map", 7:"share_opt", 8:"sweep", 10:"infer_srl",
                    12:"clk_conv", 14:"macro_rebuild", 15:"cut_merge", 16:"data_opt", 17:"merge", 18:"lut_combine_in_report"}
        for num, name in switches.items():
            flag = fields.get(f"RTL_{num}", "").lower()
            if flag in ("true", "false"):
                cmd = "lo.set" if num == 15 else "lo.slo.set" if num in (8,12,16,17) else "rtl.set"
                cmds.append(f"{cmd} -{name} " + ("on" if flag == "true" else "off"))
        keep = " -keep_hier" if fields.get("GLOBAL_5", "").lower() == "true" else ""
        io = " -no_ioins" if fields.get("RTL_13", "").lower() == "true" else ""
        cmds += ["design.analyze $files", "design.rtlsyn -top " + quote(top) + keep,
                 "design.tdomap" + io]
        return top, "\n".join(cmds), sources
    cmds.append("rtl.analyze $files")
    if a.action == "deps":
        cmds.append("rtl.srcfiles.list -print -o> files.rpt")
    else:
        cmds.append("rtl.elaborate -top " + quote(top))
    return top, "\n".join(cmds), sources


def read(path):
    raw = path.read_bytes()
    try:
        return json.loads(raw.decode("utf-8-sig"))
    except UnicodeDecodeError:
        return json.loads(raw.decode("gbk"))


def execute(exe, folder, script, expected):
    tcl = folder / "inspect.tcl"
    tcl.write_text(script + '\nputs "HQ_RTL_DONE"\n', encoding="gbk")
    proc = subprocess.run([exe, "-cmd", str(tcl)], cwd=folder, capture_output=True,
                          timeout=1800, encoding="gbk", errors="replace")
    log = proc.stdout + proc.stderr
    if (proc.returncode or "HQ_RTL_DONE" not in proc.stdout or
            re.search(r"^ERROR\(", log, re.M) or not (folder / expected).is_file()):
        raise ValueError("RTL 分析失败，请核对工具版本和源码\n" + log[-1800:])
    if expected.endswith(".rpt"):
        from .report import _read
        return _read(str(folder / expected))
    return read(folder / expected)


def dependencies(a):
    top, script, sources = _setup(a)
    version = launcher.resolve_hqfpga_version()
    if not version:
        raise ValueError("未找到 HqFpga")
    with tempfile.TemporaryDirectory(prefix="hq_deps_") as tmp:
        listing = execute(version["hqfpga_path"], Path(tmp), script, "files.rpt")
    inputs = dict.fromkeys(Path(s).resolve() for s in sources)
    files = dict.fromkeys(Path(s.strip()).resolve() for s in listing.splitlines() if s.strip())
    if not files:
        raise ValueError("编译器未返回依赖清单")
    return {"top": top, "sources": [p.as_posix() for p in inputs],
            "files": [p.as_posix() for p in files],
            "additional": [p.as_posix() for p in files if p not in inputs],
            "unlisted": [p.as_posix() for p in inputs if p not in files]}


def boundary(file):
    """Use companion metadata or explicit generator banners, never directory names."""
    if not file:
        return None
    path = Path(file)
    if path.suffix.lower() not in (".v", ".sv"):
        return None
    sidecar = path.with_suffix(".hqip")
    if sidecar.is_file():
        return {"kind": "IP", "reason": sidecar.name}
    try:
        with path.open("rb") as stream:
            header = stream.read(16384).decode("ascii", "ignore")
    except OSError:
        return None
    header = re.split(r"(?m)^\s*(?:module|macromodule)\s+", header, maxsplit=1)[0]
    for marker, kind in (("Verilog file generated by HqFpga", "NETLIST"),
                         ("File generated by IP Creator", "IP")):
        if re.search(r"(?im)^[ \t/*]*" + re.escape(marker) + r"\b", header):
            return {"kind": kind, "reason": marker}
    return None


def analyze(a):
    top, script = setup(a)
    version = launcher.resolve_hqfpga_version()
    if not version:
        raise ValueError("未找到 HqFpga")
    exe = version["hqfpga_path"]
    with tempfile.TemporaryDirectory(prefix="hq_rtl_") as tmp:
        folder = Path(tmp)
        src = execute(exe, folder, script + " -json rtl -hier", "rtl_hier.json")
        pre = read(folder / "rtl_macro.json")
        modules = {}
        for entry in src["modules"]:
            m = entry["module"]
            modules[m["name"]] = dict(file=m.get("file"), line=m.get("first_line"),
                children={i["inst_name"]: i["mod_name"] for i in m.get("inst_mod", [])},
                params={p["name"]: str(p["actual_value"]) for p in m.get("params", [])})
        if top not in modules:
            raise ValueError(f"未找到顶层 {top}")
        # The vendor also emits unused module definitions. Traverse from TOP only.
        reachable, boundaries = {}, {}
        pending = [top]
        while pending:
            name = pending.pop()
            if name in reachable or name not in modules:
                continue
            module = reachable[name] = modules[name]
            file = module["file"]
            if file not in boundaries:
                boundaries[file] = boundary(file)
            module["boundary"] = boundaries[file]
            if module["boundary"]:
                module["children"] = {}
            else:
                pending.extend(reversed(module["children"].values()))
        modules = reachable
        result = dict(schema=1, top=top, modules=modules, macros=pre["macros"], defines=a.D,
                      inactive=pre["ifdefs"], warnings=[])
        if a.action == "view":
            try:
                net = execute(exe, folder, script + "\nnlview.dump net.json", "net.json")
                annotate(result, net["modules"])
            except (ValueError, OSError, KeyError, subprocess.TimeoutExpired) as exc:
                result["warnings"].append(f"网表不可用，仅显示源码层次：{exc}")
        elif a.action in ("all", "clocks", "domains"):
            net = execute(exe, folder, script + "\nnlview.dump net.json", "net.json")
            annotate(result, net["modules"])
        return result


def resolve(report, path):
    name = report["top"]
    if path.startswith(name + "."):
        path = path[len(name)+1:]
    elif path == name:
        path = ""
    while path:
        children = report["modules"][name]["children"]
        key = max((k for k in children if path == k or path.startswith(k+".")),
                  key=len, default=None)
        if not key or children[key] not in report["modules"]:
            raise ValueError(f"无法解析实例路径或该实例没有模块记录：{path}")
        name = children[key]
        path = path[len(key):].lstrip(".")
    return name


def query(r, a):
    op = a.action
    if op == "all":
        return r
    if op == "view":
        from .rtl_html import render
        path = a.o or Path("rtl.html")
        if path.suffix.lower() != ".html":
            raise ValueError("视图输出需使用 .html 后缀")
        if a.resources or a.from_report:
            from .resources import resources
            if not a.project:
                a.project = next(Path.cwd().glob("*.hqprj"))
            result = resources(a)
            if result["top"] != r["top"]:
                raise ValueError("资源报告与当前顶层不一致")
            if result["freshness"] not in ("generated", "no_newer_inputs"):
                r["warnings"].append("资源报告可能已过期或无法核实时效")
            r["resource_report"] = result
        path.write_text(render(r), encoding="utf-8")
        return {"html": str(path.resolve()), "warnings": r["warnings"]}
    out = dict(schema=1, top=r["top"], warnings=r["warnings"], defines=r["defines"])
    if op == "params":
        name = resolve(r, a.instance)
        out.update(instance=a.instance or name, module=name, params=[
            dict(name=k, raw=v, value=display(v, a.base))
            for k, v in r["modules"][name]["params"].items()])
    elif op == "tree":
        out["modules"] = {k: {f: m[f] for f in ("file", "line", "children", "boundary")}
                          for k, m in r["modules"].items()}
    elif op in ("macros", "inactive"):
        out[op] = r[op]
    else:
        out[op] = {k: m[op] for k, m in r["modules"].items() if m.get(op)}
    return out


def print_tree(out, name, label, depth, limit):
    leaf = out["modules"].get(name, {}).get("boundary")
    print("  "*depth + label + " : " + name + (f" [{leaf['kind']}]" if leaf else ""))
    if depth < limit:
        for k, v in out["modules"].get(name, {}).get("children", {}).items():
            print_tree(out, v, k, depth+1, limit)


def run(args):
    try:
        a = options(args)
        if a.action == "deps":
            out = dependencies(a)
        elif a.action == "resources":
            from .resources import resources
            out = resources(a)
        else:
            out = query(analyze(a), a)
        if not a.json and a.action == "tree":
            print_tree(out, out["top"], "顶层", 0, a.depth)
        elif not a.json and a.action == "resources":
            if out["freshness"] not in ("generated", "no_newer_inputs"):
                print("Warning: 资源报告可能过期或无法核实时效。")
            print("实例（含子层）  " + "  ".join(out["rows"][0]["resources"]))
            for row in out["rows"]:
                print(row["path"], "  ".join(map(str, row["resources"].values())))
        elif not a.json and a.action == "params":
            print(out["instance"], out["module"])
            for p in out["params"]:
                print(p["name"], "=", p["value"])
        else:
            print(json.dumps(out, ensure_ascii=False, indent=None if a.json else 2))
    except (ValueError, OSError, KeyError, subprocess.TimeoutExpired) as exc:
        print("Error: RTL 查询失败，" + str(exc), file=sys.stderr)
        raise SystemExit(1)
