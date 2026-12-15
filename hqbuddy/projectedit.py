"""Offline project edits, verified against the selected HqFPGA Tcl reader."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from . import device, launcher, projectfile as pf
from .native import exclusive, require, write, save_json, UI_KEYS

EXT = {".sdc": "tc", ".upc": "pc"}
EXT.update({ext: "src" for ext in ".v .sv .svp .svh .vh .h .vp .vo .vqm .edf .edi .edn .edif".split()})
KINDS = ("src", "tc", "pc")
TEMPLATE = Path(__file__).resolve().parent.parent / "templates" / "project.hqprj"
RESET = {"STEP_CURR": "stateRunSynthesisBeginNeed", "STEP_STATUS": ""}


def select(args):
    given = [Path(a) for a in args if a.lower().endswith(".hqprj")]
    choices = given or list(Path.cwd().glob("*.hqprj"))
    require(len(choices) == 1, "请指定唯一的 .hqprj 工程")
    return choices[0].resolve(strict=True), [a for a in args if not a.lower().endswith(".hqprj")]


def load(path):
    raw = path.read_bytes()
    lines = raw.decode(pf.encoding(raw)).replace("\r\n", "\n").splitlines(keepends=True)
    return raw, lines


def scalars(lines):
    result = {}
    for line in lines:
        key, sep, value = line.rstrip("\r\n").partition("=")
        if sep and not key.startswith("FILE_"):
            require(key not in result, f"重复工程字段：{key}")
            result[key] = value
    return result


def update(lines, values):
    pending = dict(values)
    out = []
    for line in lines:
        k = line.partition("=")[0]
        out.append(f"{k}={pending.pop(k)}\n" if k in pending else line)
    out.extend(f"{k}={v}\n" for k, v in pending.items())
    return out


def device_fields(part):
    part = device.normalize_part(part)
    match = device._DEVICE_PART_RE.fullmatch(part)
    require(match, f"无效器件型号：{part}")
    family = device.get_family_for_device(part)
    require(family, f"当前安装的器件库不包含：{part}")
    return dict(FAMILY=family, DIE=match["die"], PACKAGES=match["package"],
                SPEEDS=match["speed"], CONDITION=match["condition"])


def valid_name(name):
    require(isinstance(name, str) and name.strip() == name and name not in (".", "..")
            and re.fullmatch(r'[^\\/:*?"<>|=\x00-\x1f]+', name), "无效工程名")
    return name


def key(path):
    return os.path.normcase(os.path.abspath(path))


def kind(path):
    result = EXT.get(path.suffix.lower())
    require(result, f"不支持的文件类型：{path}")
    return result


def check_files(groups):
    seen = set()
    for group in KINDS:
        for e in groups[group]:
            require(key(e.path) not in seen, f"重复的文件引用：{e.path}")
            seen.add(key(e.path))
            require(Path(e.path).is_file(), f"文件不存在：{e.path}")


# The native parser resolves $WORK_DIR$ relative to its input. Stage a
# sibling candidate, keeping the script and engine logs outside the project.
READER = """source [file join $::env(HQB_TCL) common.tcl]
readOptV3 [file normalize $::env(HQB_PROJECT)] 0
set f [open readback.txt w]
fconfigure $f -encoding utf-8
foreach k {PROJ_NAME TOP_MODULE FAMILY DIE PACKAGES SPEEDS CONDITION} {
    puts $f "$k=[set hquiV3::$k]"
}
foreach k {FILE_SRC FILE_TC FILE_PC} {
    foreach item [set hquiV3::$k] {puts $f "$k=$item"}
}
close $f
puts HQB_READBACK_OK
"""


def verify(path, lines, groups, required=False):
    version = launcher.resolve_hqfpga_version()
    tcl = Path(version["path"]) / "build/win_x64/hqui/resources/app/public/tcl" if version else None
    if not version or not version.get("has_hqfpga") or not (tcl / "common.tcl").is_file():
        require(not required, "缺少官方引擎或 common.tcl")
        print("Warning: 未找到配套 Tcl，仅执行本地结构校验")
        return
    with tempfile.TemporaryDirectory(prefix="hqbuddy-read-") as tmp:
        folder = Path(tmp)
        (folder / "verify.tcl").write_text(READER, encoding="ascii")
        env = dict(os.environ, HQB_PROJECT=str(path), HQB_TCL=str(tcl))
        try:
            proc = subprocess.run([version["hqfpga_path"], "-cmd", "verify.tcl"], cwd=folder,
                                  env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
        except subprocess.TimeoutExpired:
            raise ValueError("官方引擎读回超时") from None
        require(not proc.returncode and b"HQB_READBACK_OK" in proc.stdout and b"ERROR(" not in proc.stdout,
                "官方 readOptV3 读回失败：" + proc.stdout.decode("gb18030", "replace")[-600:])
        actual = (folder / "readback.txt").read_text(encoding="utf8").splitlines()
    fields = scalars(lines)
    readback = scalars(actual)
    require(set(readback) == {"PROJ_NAME", "TOP_MODULE", "FAMILY", "DIE", "PACKAGES", "SPEEDS", "CONDITION"},
            "官方读回的工程字段不完整")
    for k, value in readback.items():
        expected = fields.get(k, "")
        require(value == ("" if expected in ("NONE", "null") else expected),
                f"官方读回 {k} 不一致，请检查工程编码或字段")
    parsed = pf.parse(actual, str(path.parent))
    for group in KINDS:
        require([key(e.path) for e in parsed[group]] ==
                [key(e.path) for e in groups[group] if not e.disabled],
                f"官方读回 {group} 清单不一致，请检查路径、编码和顺序")


def publish(path, previous, lines, invalidate=True):
    if invalidate:
        lines = update(lines, RESET)
    cfg = scalars(lines)
    require(cfg.get("OUT_DIR") == "hq_run", "当前仅支持 OUT_DIR=hq_run")
    groups = pf.parse(lines, str(path.parent))
    check_files(groups)
    ok, problems, _ = pf.validate(lines, str(path.parent))
    require(ok, "工程校验失败：" + "，".join(problems))
    codec = pf.encoding(previous or b"")
    data = "".join(lines).replace("\r\n", "\n").replace("\n", "\r\n").encode(codec)
    run = path.parent / "hq_run"
    require(run.resolve() == run, "不支持重定向的 hq_run 目录")
    run.mkdir(exist_ok=True)
    with exclusive(run):
        require((path.read_bytes() if path.exists() else None) == previous,
                "工程已被其他程序修改，请重新读取")
        if previous == data:
            print("[skip] 工程没有变化")
            return
        ui = path.parent / "hqprjUI.json"
        require(not ui.is_symlink(), "界面配置不能为符号链接")
        old_ui = ui.read_bytes() if invalidate and ui.exists() else None
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as f:
            temp = Path(f.name)
        try:
            temp.write_bytes(data)
            verify(temp, lines, groups)
            require((path.read_bytes() if path.exists() else None) == previous,
                    "校验期间工程已变化，取消写入")
            require(pf.validate(lines, str(path.parent))[0], "校验期间源文件发生变化")
            if previous is not None:
                write(Path(str(path) + ".hqibak"), previous)
            if old_ui is not None:
                obj = json.loads(old_ui)
                require(isinstance(obj, dict) and isinstance(obj.get("runtimeStatus", {}), dict),
                        "界面配置格式异常")
                for stage in UI_KEYS:
                    for suffix in ("Class", "Warn"):
                        obj.get("runtimeStatus", {}).pop(stage + suffix, None)
                require(ui.read_bytes() == old_ui, "界面配置已发生变化")
                save_json(ui, obj)
            try:
                temp.replace(path)
            except OSError:
                if old_ui is not None:
                    write(ui, old_ui)
                raise
        finally:
            temp.unlink(missing_ok=True)
    print(f"[OK] 已保存工程：{path}")


def create(name, part):
    path = Path(name).absolute()
    if path.suffix.lower() != ".hqprj":
        path = Path(str(path) + ".hqprj")
    valid_name(path.stem)
    require(not path.exists() and not path.is_symlink(), f"工程已存在，未覆盖：{path}")
    lines = update(pf.read_lines(TEMPLATE), dict(PROJ_NAME=path.stem, **device_fields(part)))
    path.parent.mkdir(parents=True, exist_ok=True)
    publish(path.resolve(), None, lines)


def additions(arg, folder):
    path = Path(arg)
    if path.suffix.lower() != ".f":
        yield path.absolute()
        return
    if not path.is_absolute() and not path.exists():
        path = folder / path
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        item = line.strip()
        if item and not item.startswith(("#", "//")):
            yield (path.parent / item).absolute()


def edit(args, op):
    path, values = select(args)
    raw, lines = load(path)
    base = str(path.parent)
    groups = pf.parse(lines, base)
    changed = False
    if op == "top":
        require(len(values) == 1 and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]*", values[0]),
                "请指定一个有效的顶层模块名")
        changed = scalars(lines).get("TOP_MODULE") != values[0]
        lines = update(lines, {"TOP_MODULE": values[0]})
    elif op == "refresh":
        require(not values, "刷新时间戳只接受一个工程路径")
    else:
        require(values, "请指定工程文件")
        for value in values:
            if op == "add":
                for f in additions(value, path.parent):
                    group = kind(f)
                    require(f.is_file(), f"文件不存在：{f}")
                    found = next((e for e in groups[group] if key(e.path) == key(f)), None)
                    if not found:
                        groups[group].append(pf.Entry(str(f)))
                        changed = True
                    elif found.disabled:
                        found.disabled = False
                        changed = True
                continue
            candidates = {key(value), key(path.parent / value)}
            matches = [(bucket, e) for bucket in groups.values() for e in bucket
                       if key(e.path) in candidates]
            require(matches, f"文件不在工程中：{value}")
            require(len(matches) == 1, f"路径匹配多个引用，请指定绝对路径：{value}")
            bucket, entry = matches[0]
            if op == "remove":
                bucket.remove(entry)
                changed = True
            elif entry.disabled != (op == "disable"):
                entry.disabled = not entry.disabled
                changed = True
    if not changed and op != "refresh":
        print("[skip] 工程没有变化")
        return
    out = pf.relayout(lines, base, groups) if op != "top" else lines
    publish(path, raw, out, invalidate=changed)
    print(pf.summary(out, base))
