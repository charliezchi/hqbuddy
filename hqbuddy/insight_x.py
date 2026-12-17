"""Standalone, project-local LA + VIO workflow."""
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from . import buildman, device, insight, jtag, launcher, projectfile, stageflow, xhardware as hw
from .hqprj_parser import parse_hqprj
from .native import require, digest, save_json
from .xinstrument import hierarchy, signals, instrument, plan


def load(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, f"JSON 字段重复：{key}")
            result[key] = value
        return result
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)


def fingerprint(project, version, config):
    inputs = buildman.compute_inputs({"hqprj": str(project), "work_dir": str(project.parent)}, version, [], config)
    require(not inputs["missing_sources"], f"源文件缺失：{inputs['missing_sources']}")
    project_data = parse_hqprj(str(project))
    for path in project_data["tc"] + project_data["pc"]:
        require(Path(path).is_file(), f"约束文件缺失：{path}")
    inputs["includes"] = [entry for entry in inputs["includes"]
                          if not Path(entry["path"]).is_relative_to(project.parent / "hqins_x")]
    inputs["schema"] = 2
    return hashlib.sha256(json.dumps(inputs, ensure_ascii=False).encode()).hexdigest()


def dependencies(folder):
    # rtl.srcfiles.list includes files nested via Verilog include directives.
    names = (folder / "hqins_run/hq_srcfile.f").read_text(encoding="utf-8-sig").splitlines()
    files = [Path(n.strip()) for n in names if n.strip()]
    require(files and all(f.is_absolute() and f.is_file() for f in files), "展开文件清单不完整。")
    return {str(f): digest(f) for f in files}


def fresh_build(project, version, config, manifest):
    deps = manifest.get("dependencies")
    return (manifest["project"] == str(project) and bool(deps)
            and manifest["fingerprint"] == fingerprint(project, version, config)
            and all(Path(p).is_file() and digest(Path(p)) == h for p, h in deps.items()))


def shadow(project, folder):
    """Resolve product inputs against their original root, isolate every output."""
    lines = []
    for line in projectfile.read_lines(str(project)):
        key, _, value = line.strip().partition("=")
        if key == "OUT_DIR":
            continue
        if key in {"FILE_SRC", "FILE_TC", "FILE_PC", "FILE_SRC_DISABLED", "RTL_9"} and value not in ("NONE", ""):
            path = project.parent / value.replace("$WORK_DIR$", "")
            line = key + "=" + path.resolve().as_posix()
        lines.append(line.rstrip())
    target = folder / project.name
    target.write_text("\n".join([*lines, "OUT_DIR=hq_run", ""]), encoding="utf8")
    return insight.resolve_insight_project(str(target), require_hqins=False)


def generate(folder, version, spec, part):
    base = Path(version["path"]) / "build"
    depot = base / "ipcreator/sup_files/ipdepot/vla"
    exe = depot / "_ipgen_/hq_vla_ins.exe"
    util = base / "common/util"
    ip = folder / "hbix_debug.hqip"
    rtl = ip.with_suffix(".v")
    ports = "\n".join(f"probe_port_{n}:{p['width']}:Sample and Trigger"
                      for n, p in enumerate(spec["probes"]))
    ow = spec["outputs"]
    settings = f"""[General]
LA_NUM:1
VLA_0={{
probe_num:{len(spec['probes'])}
sample_depth:{spec['depth']}
window_num:1
add_reg:True
trig_pos:{spec['position']}
ram_full:True
generate_net:False
trigger_level:1
{ports}
 }}

VIO={{
input_count=1
output_count=1
probe_in={{
probe_in0:{spec['inputs']}
 }}
probe_out={{
probe_out0:{ow}:{ow}'h0
 }}
 }}

[File]
output_module=hbix_debug

[IP]
device={part}
meta_file={depot.as_posix()}/vla/VLA.xml
"""
    ip.write_text(settings, encoding="utf8")
    # The vendor GUI generator may stay resident after finishing its output.
    # Use the documented two-stage workflow in this new build directory only.
    marker = folder / ".debug.txt"
    marker.touch(exist_ok=False)
    try:
        with subprocess.Popen([exe, "-lang", "eng", "-gen", ip, "-hq_exe", version["hqfpga_path"]],
                              cwd=folder, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
            try:
                deadline = time.monotonic() + 35
                while not rtl.exists() or not rtl.read_bytes().rstrip().endswith(b"`pragma protect end"):
                    require(time.monotonic() < deadline, f"联合 IP 生成超时：{ip}")
                    time.sleep(.2)
            finally:
                if proc.poll() is None:
                    proc.terminate()
        subprocess.run([util / "hq_ipencrypt.exe", "-f", rtl, "-po", "-r", "-pk", util / "keys.txt"],
                       cwd=folder, capture_output=True, timeout=45, check=True)
        require(b"end_protected" in rtl.read_bytes(), "联合 IP 保护段不完整。")
    finally:
        marker.unlink(missing_ok=True)
        if rtl.exists() and b"end_protected" not in rtl.read_bytes():
            rtl.unlink()
    def fields(text):
        return [line.strip().lower() for line in text.splitlines() if line.strip()]
    require(fields(ip.read_text(encoding="utf8")) == fields(settings), "生成器修改了联合 IP 配置。")
    expected = {p["port"]: ("input", p["width"]) for p in spec["probes"]}
    expected.update(ref_clk=("input", 1), probe_in0=("input", spec["inputs"]), probe_out0=("output", ow))
    hw.validate_rtl(rtl, expected, spec)
    return rtl, ip


def prepare(project, folder, config, version, listing=None):
    proj = shadow(project, folder)
    with (folder / "elaborate.log").open("wb") as log:
        insight.run_init(proj, log=log)
    tree = hierarchy(insight._load_dump_json(proj), proj["top"])
    if listing is not None:
        return [s for s in signals(tree) if listing.lower() in s["path"].lower()]
    spec = plan(tree, config)
    tag = int.from_bytes(os.urandom(2), "big") or 1
    source = folder / "hqins_run/hq_import/hq_import_parser_staticelab_dump.v"
    derived = folder / "hbix_design.v"
    derived.write_text(instrument(source.read_text(encoding="utf8"), tree, spec, tag), encoding="utf8")
    save_json(folder / "plan.json", spec)
    return proj, spec, tag, derived


def build(project, root, config, version, folder, dry=False):
    key = fingerprint(project, version, config)
    proj, spec, tag, rtl = prepare(project, folder, config, version)
    if dry:
        return spec
    deps = dependencies(folder)
    ip, contract = generate(folder, version, spec, device.get_device(str(project)))
    build_id = folder.name
    out = stageflow.run_stage_build(proj, version["hqfpga_path"], build_id, main_mode=True,
                                    post_route_check=True, file_src_override=[str(rtl), str(ip)])
    require(out["vla_check"].get("vla") in ("1", "true", "True"), f"布局布线后未检出 VLA：{out['vla_check']}")
    require(key == fingerprint(project, version, config) and deps == dependencies(folder),
            "构建期间输入发生变化，请重新构建。")
    out["vla"] = dict(module="hbix_debug", contract_sha256=digest(contract))
    manifest = dict(kind="insight_x", build_id=build_id, outputs=out,
                    config=config, spec=spec, fingerprint=key, tag=tag, project=str(project), dependencies=deps)
    path = folder / "hq_run/.build_manifest.json"
    save_json(path, manifest)
    save_json(root / "current.json", dict(id=build_id, sha256=digest(path)))
    return dict(build=build_id, bin=out["bin"], timing=out.get("timing"), spec=spec)


def current(root, index="current.json"):
    record = load(root / index)
    require(re.fullmatch(r"run_\w+", record["id"]), "构建索引无效。")
    folder = root / record["id"]
    path = folder / "hq_run/.build_manifest.json"
    require(digest(path) == record["sha256"], "构建清单已变化，拒绝使用。")
    manifest = load(path)
    require(manifest["build_id"] == folder.name, "构建编号不一致。")
    return folder, manifest


def decode(spec, raw, tag):
    outputs = spec["outputs"]
    drive = raw & ((1 << outputs)-1)
    raw >>= outputs
    values = {}
    for pin in reversed(spec["probes"]):
        values[pin["alias"]] = raw & ((1 << pin["width"])-1)
        raw >>= pin["width"]
    require(raw == tag, f"硬件标识不符（期望 {tag:04x}，读到 {raw:04x}），请确认板卡并重新 program。")
    active = {}
    for pin in spec["probes"]:
        if pin["role"] == "drive":
            val = drive >> pin["offset"]
            if val & (1 << pin["width"]):
                active[pin["alias"]] = val & ((1 << pin["width"])-1)
    return dict(values=values, active=active, vector=drive)


def update(spec, word, assignments, release=False):
    controls = {p["alias"]: p for p in spec["probes"] if p["role"] == "drive"}
    require(controls, "未配置 drive 端口。")
    require(assignments or release, "需要提供 名称=值。")
    seen = set()
    for token in assignments or controls:
        name, sep, value = token.partition("=")
        require(name in controls and name not in seen and bool(sep) != release, f"驱动参数无效或重复：{token}")
        seen.add(name)
        pin = controls[name]
        width, offset = pin["width"], pin["offset"]
        v = 0 if release else int(value, 0)
        require(0 <= v < 1 << width, f"{name} 超出 {width} 位范围。")
        word &= ~(((1 << (width+1))-1) << offset)
        if not release:
            word |= ((1 << width) | v) << offset
    return word


def sample(prj, m):
    raw = hw.read(prj, m)
    return decode(m["spec"], raw, m["tag"])


def program(prj, m, version, allow):
    check = subprocess.run([version["cable_path"], "--detect_model"], capture_output=True, text=True,
                           errors="replace", timeout=30)
    package = re.search(r"Package\s*:\s*(\S+)", check.stdout)
    part = device.get_device(prj)
    require(check.returncode == 0 and package and part.startswith(package[1]), f"板卡封装与目标 {part} 不符或无法识别。")
    model = re.search(r"Device Model\s*:\s*(\S+)", check.stdout)
    require(model, "无法识别板卡型号。")
    out = m["outputs"]
    timing = out["timing"]
    require(allow or (timing["setup_met"] and timing["hold_met"]), "时序未收敛，实验下载需 --allow-violation。")
    jtag.combined_program_record(clear=True)
    proc = subprocess.run([version["cable_path"], "--sealion", str(hw.bitstream(Path(prj).parent, m)),
                           "--model", model[1], "--Burst"], capture_output=True, text=True,
                          errors="replace", timeout=300)
    log = proc.stdout + proc.stderr
    require(proc.returncode == 0 and "Task completed." in log
            and not re.search(r"\b(error|fail(?:ed)?)\b\s*[:：]", log, re.I), f"下载失败。{log[-600:]}")
    result = set_vector(prj, m, 0)
    jtag.combined_program_record(out["bin_sha256"])
    return result


def set_vector(prj, m, value):
    hw.write(prj, m, value)
    result = sample(prj, m)
    require(result["vector"] == value, "VIO 回读与写入不符，请检查采样时钟并执行 release。")
    for alias, expected in result["active"].items():
        require(result["values"][alias] == expected, f"{alias} 实际端口与接管值不符，请执行 release。")
    return result


def trigger(session, spec, expr):
    require(not re.search(r"\b(?:AND|OR)\s*$", expr, re.I), "触发表达式缺少末项。")
    parsed = insight.parse_trig_expr([expr])
    names = {p["alias"]: p["port"] for p in spec["probes"]}
    for condition in parsed["conds"]:
        alias = condition["signal"]
        require(alias in names, f"未知触发源 {alias}，可用：{', '.join(names)}")
        condition["signal"] = names[alias]
    insight.write_trigger_files(session, parsed)


def describe_capture(path, spec):
    # Retain vendor VCD alongside a VCD with stable aliases for automation.
    labels = {p["port"]: p for p in spec["probes"]}
    seen, codes, latest, counts, unknown = set(), {}, {}, {}, {}
    values = {}
    samples = 0
    target = path.with_name("signals.vcd")
    with path.open(encoding="utf8") as src, target.open("w", encoding="utf8") as out:
        for line in src:
            cols = line.split()
            if line.startswith("$var ") and len(cols) >= 6:
                pin = labels.get(cols[4].split("/")[-1].split("[")[0])
                if pin:
                    name = pin["alias"]
                    require(name not in seen and int(cols[2]) == pin["width"], f"波形端口不匹配：{name}")
                    seen.add(name)
                    codes[cols[3]] = name
                    counts[name] = unknown[name] = 0
                    line = line.replace(cols[4], name, 1)
            out.write(line)
            if line.startswith("#"):
                samples += 1
            elif line.startswith(("b", "0", "1", "x", "z")):
                val, code = (cols[0][1:], cols[1]) if line.startswith("b") else (line[0], line[1:].strip())
                if code in codes:
                    key = codes[code]
                    number = int(val, 2) if re.fullmatch("[01]+", val) else None
                    if key in latest and latest[key] != number:
                        counts[key] += 1
                    latest[key] = number
                    if number is None:
                        unknown[key] += 1
                    if samples == spec["position"] + 1:
                        values[key] = number
            if line.startswith("#") and samples == spec["position"]+1:
                values = latest.copy()
    require(len(seen) == len(labels), "VCD 缺少计划中的探针。")
    return dict(vcd=str(target), last=latest, at_offset=values, changes=counts,
                unknown_transitions={k: v for k, v in unknown.items() if v})


def capture(prj, m, folder, opts, before):
    spec = m["spec"]
    session = hw.session(prj, m)
    if opts.when:
        trigger(session, spec, opts.when)
    elif not opts.force:
        require((Path(session["hqins_dir"]) / "hq_import/trigger_cond.json").is_file(),
                "请使用 capture --when '别名 EQ 1'、trig 或 capture --force。")
    init = Path(session["hqins_dir"]) / "vio_init.svf"
    command = re.search(r"SIR\s+\d+\s+TDI\s*\(([0-9A-Fa-f]+)\)", init.read_text(encoding="ascii"))
    require(command, "缺少当前器件的 VIO 命令码，请重新 program。")
    ir = int(command[1], 16)
    original = before["vector"]
    vector = update(spec, original, opts.assign) if opts.assign else original

    def patch(path):
        hw._pad_la_command_frames(path, spec["outputs"], command_ir=ir, drive=vector)

    dest = Path(tempfile.mkdtemp(prefix="capture_", dir=folder))
    try:
        active = set_vector(prj, m, vector) if opts.assign else before
        verdict = insight.run_capture(session, opts.timeout, opts.force, str(dest / "raw"), prepare_svf=patch)
    finally:
        # Switch the shared instruction back to VIO, including on timeout.
        after = set_vector(prj, m, original)
    require(verdict["samples"] == spec["depth"], "采样点数与构建计划不符。")
    summary = describe_capture(Path(verdict["vcd"]), spec)
    result = dict(**summary, samples=verdict["samples"], raw=verdict["vcd"],
                  marker=verdict.get("marker_semantics", "force" if opts.force else "trigger"),
                  active=active["active"], restored=after["active"], unknown_samples=verdict["unknown_probe_samples"],
                  period_ns=spec["period_ns"], offset=spec["position"], build=folder.name)
    save_json(dest / "summary.json", result)
    return result


def runtime(project, folder, m, version, opts):
    hw.verify(folder, m)
    prj = str(folder / project.name)
    cmd = opts.command
    if cmd == "trig":
        session = hw.session(prj, m)
        trigger(session, m["spec"], opts.expr)
        return {"trigger": opts.expr}
    with jtag.jtag_lock(version):
        if cmd == "program":
            return program(prj, m, version, opts.allow_violation)
        require(jtag.combined_program_record() == m["outputs"]["bin_sha256"], "下载记录不匹配，请先 program。")
        before = sample(prj, m)
        if cmd == "read":
            return before
        if cmd in ("write", "release"):
            word = update(m["spec"], before["vector"], opts.values, cmd == "release")
            return set_vector(prj, m, word)
        return capture(prj, m, folder, opts, before)



class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(f"参数无效，请查看 -insight_x --help。{message}")


def arguments(argv):
    parser = Parser(prog="hqbuddy -insight_x", allow_abbrev=False,
                    description="独立联合调试；任意命令可附加工程.hqprj 和 --json。")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="查看已验收构建及新鲜度")
    sub.add_parser("ls", help="按实例路径列出信号").add_argument("filter", nargs="?", default="")
    for cmd in ("plan", "build"):
        p = sub.add_parser(cmd, help="解析并检查端点" if cmd == "plan" else "生成联合 IP 并实现")
        p.add_argument("--config", help="JSON 配置文件")
        p.add_argument("--clock", help="采样时钟完整实例路径")
        p.add_argument("--period-ns", type=float)
        p.add_argument("--depth", type=int)
        p.add_argument("--position", type=int)
        for role in ("watch", "drive"):
            p.add_argument("--" + role, metavar="NAME=PATH", action="append", default=[])
        if cmd == "build":
            p.add_argument("--rebuild", action="store_true")
    sub.add_parser("program", help="校验并下载位流").add_argument("--allow-violation", action="store_true")
    sub.add_parser("read", help="读回所有信号和驱动状态")
    sub.add_parser("write", help="接管指定输入").add_argument("values", nargs="+", metavar="NAME=VALUE")
    sub.add_parser("release", help="释放指定输入，默认全部").add_argument("values", nargs="*")
    sub.add_parser("trig", help="设置条件，例如 'ready EQ 1'").add_argument("expr")
    p = sub.add_parser("capture", help="采集并校验 VCD，输出别名和摘要")
    p.add_argument("--timeout", type=int, default=30)
    p.add_argument("--set", dest="assign", metavar="NAME=VALUE", action="append", default=[],
                   help="采集前临时接管，可重复；成功或超时后恢复")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--force", action="store_true")
    group.add_argument("--when", help="按别名设置触发条件")
    projects = [a for a in argv if a.lower().endswith(".hqprj")]
    require(len(projects) <= 1, "只能指定一个工程。")
    args = [a for a in argv if a not in projects and a != "--json"]
    opts = parser.parse_args(args or ["status"])
    if opts.command == "capture":
        require(opts.timeout > 0, "超时必须为正数。")
    if not projects:
        projects = list(Path.cwd().glob("*.hqprj"))
    require(len(projects) == 1 and Path(projects[0]).is_file(), "请指定唯一的 .hqprj 工程。")
    return Path(projects[0]).resolve(), opts


def configuration(opts, root):
    inline = any(v is not None for v in (opts.clock, opts.period_ns, opts.depth, opts.position)) or opts.watch or opts.drive
    if opts.config:
        require(not inline, "配置文件不能与内联参数混用。")
        return load(Path(opts.config))
    if not inline:
        require((root / "config.json").exists(), "首次构建请指定 --config 或 --clock、--period-ns 和探针。")
        return load(root / "config.json")
    result = dict(clock=opts.clock, period_ns=opts.period_ns,
                  depth=1024 if opts.depth is None else opts.depth,
                  position=128 if opts.position is None else opts.position)
    for role in ("watch", "drive"):
        group = {}
        for tok in getattr(opts, role):
            alias, sep, path = tok.partition("=")
            require(sep and alias not in group, f"需要唯一的 名称=路径：{tok}")
            group[alias] = path
        result[role] = group
    return result


def execute(project, root, opts):
    version = launcher.require_hqfpga_version()
    cmd = opts.command
    index = root / "current.json"
    if cmd == "ls":
        with tempfile.TemporaryDirectory(dir=root) as folder:
            return prepare(project, Path(folder), None, version, opts.filter)
    if cmd in ("plan", "build"):
        config = configuration(opts, root)
        if cmd == "build" and index.exists() and not opts.rebuild:
            folder, old = current(root)
            if fresh_build(project, version, config, old):
                hw.verify(folder, old)
                save_json(root / "config.json", config)
                return dict(build=folder.name, reused=True, spec=old["spec"])
        if cmd == "plan":
            with tempfile.TemporaryDirectory(dir=root) as folder:
                result = build(project, root, config, version, Path(folder), dry=True)
        else:
            folder = Path(tempfile.mkdtemp(prefix="run_", dir=root))
            print(f"[i] 构建目录 {folder}", flush=True)
            result = build(project, root, config, version, folder)
        save_json(root / "config.json", config)
        return result
    if not index.exists():
        require(cmd == "status", "尚无验收通过的构建，请先 build。")
        return dict(build=None, next="build")
    if cmd == "release" and (root / "programmed.json").exists():
        folder, m = current(root, "programmed.json")
    else:
        folder, m = current(root)
    require(m["project"] == str(project), "该构建属于其他工程，请重新 build。")
    if cmd == "release":
        return runtime(project, folder, m, version, opts)
    fresh = fresh_build(project, version, load(root / "config.json"), m)
    if cmd == "status":
        hw.verify(folder, m)
        return dict(build=folder.name, fresh=fresh, spec=m["spec"], timing=m["outputs"]["timing"],
                    programmed_record=jtag.combined_program_record() == m["outputs"]["bin_sha256"])
    require(fresh, "设计、工具或调试配置已变化，请重新 build 和 program。")
    result = runtime(project, folder, m, version, opts)
    if cmd == "program":
        save_json(root / "programmed.json", load(index))
    return result


def run(argv):
    machine = "--json" in argv
    log = None
    try:
        project, opts = arguments(argv)
        root = project.parent / "hqins_x"
        root.mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", dir=root, suffix=".log",
                                         prefix=opts.command + "_", delete=False) as stream:
            log = Path(stream.name)
            with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
                with jtag.Lock(str(root / "session.lock"), "insight_x"):
                    result = execute(project, root, opts)
        response = dict(ok=True, command=opts.command, result=result, log=str(log))
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError, SystemExit) as exc:
        if isinstance(exc, SystemExit) and exc.code == 0:
            return
        message = str(exc)
        if isinstance(exc, SystemExit) and log:
            lines = log.read_text(encoding="utf8").splitlines()
            message = next((s for s in reversed(lines) if s.startswith("Error:")), None) or "\n".join(lines[-4:])
        code = "trigger_timeout" if "触发超时" in message else "operation_failed"
        if isinstance(exc, subprocess.TimeoutExpired):
            code = "tool_timeout"
        message = message.removeprefix("Error:").strip().replace("加 -force", "加 --force")
        response = dict(ok=False, code=code, error=message, log=str(log) if log else None)
    if machine:
        print(json.dumps(response, ensure_ascii=False))
    elif response["ok"]:
        print(f"[OK] {opts.command} 完成，日志 {log}")
        if opts.command == "ls":
            for s in result:
                print(f"  {s['path']} [{s['msb']}:{s['lsb']}]")
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("Error:", response["error"].removeprefix("Error:").strip())
        if log:
            print(f"日志：{log}")
    if not response["ok"]:
        sys.exit(1)
