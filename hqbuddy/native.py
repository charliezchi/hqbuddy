"""Headless HqFPGA project stages and checked GUI handoff."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager

from . import launcher, projectfile
from .utils import wait_process

STAGES = ("syn", "route", "bit")
PROCS = ("Synthesis", "Routing", "Bitgen")
STEPS = ("SynthesisBegin", "PlaceRouteBegin", "BitgenBegin")
SEGMENTS = (("import",), ("place", "route"), ("bitGen",))
FLAGS = (["synthesisDone"], ["placeDone", "routingDone"], ["bitGenDone"])
DUMPS = (("design_import", "run_mapping"), ("run_place", "run_route"), ())
UI_KEYS = ("translate", "palceroute", "bitgen")  # vendor spelling
SOURCES = ("common", "runSynthesis", "downloadBit", "project")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def write(path, data):
    f = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    tmp = Path(f.name)
    try:
        with f:
            f.write(data)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def save_json(path, obj):
    write(path, json.dumps(obj, ensure_ascii=False, indent=2).encode("utf8"))


@contextmanager
def exclusive(run):
    lock = run / "single.lock"
    try:
        handle = lock.open("xb")
    except FileExistsError:
        raise ValueError(f"工程已锁定，请先关闭 GUI 或等待任务结束：{lock}") from None
    with handle:
        identity = lock.stat().st_ino
        try:
            yield
        finally:
            handle.close()
            if lock.exists() and lock.stat().st_ino == identity:
                lock.unlink()


def outputs(index, cfg):
    if index == 2:
        name = cfg["PROJ_NAME"]
        result = [name + ".bit"]
        for key, ext in (("BGEN_1", ".bin"), ("BGEN_4", ".rbin")):
            if cfg.get(key, "").lower() == "true":
                result.append(name + ext)
        return result
    result = [["_import.rpt", "synthesis_hier.rpt"], ["_place.rpt", "_route.rpt"]][index]
    for step in DUMPS[index]:
        result.extend(f"hq_temp/_step_{step}.{ext}" for ext in ("dump", "dumpValidation"))
    return result


def validate(index, text, files):
    require("HQBUDDY_RETURNED" in text and not re.search(
        r"(?im)^\s*(?:ERROR|FATAL|ABORT|invalid command name|can't read|couldn't)", text),
        "引擎报告错误或未正常返回")
    require(re.findall(r"^FLAG:(\w+Done)$", text, re.M) == FLAGS[index],
            "阶段结束标记不完整或发生隐式重跑")
    parts = re.findall(r"^logSeg:(\w+):Begin\n(.*?)^logSeg:\1:End$", text, re.M | re.S)
    require([key for key, _ in parts] == list(SEGMENTS[index]), "阶段日志不完整")
    for f in files:
        require(f.is_file() and f.stat().st_size, f"缺少本次产物：{f}")
        if f.suffix == ".dumpValidation":
            require(f.read_text().strip() == f"hq_temp/{f.name} validated",
                    f"断点校验失败：{f}")
    return parts


def handoff(lines, index, warning, ui, folder, codec="utf8"):
    cfg = {"STEP_CURR": "stateRun" + STEPS[index],
           "STEP_STATUS": "WARN" if warning else "DONE"}
    lines = [key + "=" + cfg[key] + "\n" if (key := line.partition("=")[0]) in cfg
             else line for line in lines]
    if not any(line.startswith("DIMPORT_") for line in lines):
        pos = next((i for i, line in enumerate(lines) if line.startswith("PLACE_1=")), None)
        if pos is not None:
            lines[pos:pos] = [f"DIMPORT_{n}=false\n" for n in (1, 2, 3)]
    lines = projectfile.relayout(lines, str(folder))
    runtime = ui.setdefault("runtimeStatus", {})
    for key in UI_KEYS[index + 1:]:
        runtime.pop(key + "Class", None)
        runtime.pop(key + "Warn", None)
    runtime[UI_KEYS[index] + "Class"] = "glyphicon glyphicon-ok"
    runtime[UI_KEYS[index] + "Warn"] = warning
    ui.setdefault("projectInfo", {})["projectPath"] = folder.as_posix()
    ui.setdefault("fileListInfo", [dict(type="reportPageTab", show=True,
                                        fileURL="reportPageTab", active=True)])
    return "".join(lines).replace("\n", "\r\n").encode(codec)


class Native:
    def __init__(self, project, version):
        self.project = Path(project).resolve(strict=True)
        self.folder = self.project.parent
        self.run = self.folder / "hq_run"
        self.store = self.run / ".hqbuddy"
        self.meta = self.store / "native.json"
        self.ui = self.folder / "hqprjUI.json"
        require(self.ui.resolve() == self.ui, "界面配置不支持链接或重定向")
        self.exe = Path(version["hqfpga_path"])
        self.tcl = Path(version["path"]) / "build/win_x64/hqui/resources/app/public/tcl"
        self.scripts = [self.tcl / (n + ".tcl") for n in SOURCES]
        require(self.project.suffix.lower() == ".hqprj", "需要 .hqprj 工程")
        require(self.run.resolve() == self.run and self.store.resolve() == self.store,
                "输出目录不支持链接或重定向")
        if (version["semver"], version["build"]) != ("3.1.1", "FT121326"):
            print("Warning: 当前版本尚未验证原生交接兼容性，已验证版本为 3.1.1 FT121326")
        require(all(f.is_file() for f in [self.exe, *self.scripts]), "缺少引擎或配套 Tcl 脚本")
        source = self.scripts[1].read_bytes()
        require(all(("proc run" + proc + "CmdPublic ").encode() in source for proc in PROCS),
                "安装中的 Tcl 脚本缺少原生分阶段入口")

    def read_project(self):
        self.codec = projectfile.encoding(self.project.read_bytes())
        lines = projectfile.read_lines(self.project)
        self.cfg = dict(line.strip().split("=", 1) for line in lines if "=" in line)
        require(self.cfg.get("OUT_DIR") == "hq_run", "当前仅支持 OUT_DIR=hq_run")
        require(re.fullmatch(r'[^\\/:*?"<>|\r\n]+', self.cfg.get("PROJ_NAME", "")),
                "工程名为空或包含路径字符")
        for key in ("STEP_CURR", "STEP_STATUS"):
            require(sum(line.startswith(key + "=") for line in lines) == 1,
                    f"缺少或重复的工程字段 {key}")
        groups = projectfile.parse(lines, str(self.folder))
        self.inputs = [Path(e.path) for group in groups.values() for e in group if not e.disabled]
        require(not any(self.run in Path(e.path).resolve().parents
                        for group in groups.values() for e in group),
                "工程引用了输出目录内的文件，无法安全重建")
        require(any(not e.disabled for e in groups["src"]), "没有启用的源文件")
        for f in self.inputs:
            require(f.is_file(), f"源文件或约束不存在：{f}")
        return lines

    def snapshot(self):
        files = [self.project, self.exe, *self.scripts, *self.inputs]
        if self.ui.exists():
            files.append(self.ui)
        dep = self.run / ".dep_inc_V3.flist"
        if dep.exists():
            files.append(dep)
            for line in dep.read_bytes().decode("gb18030", "replace").splitlines():
                # The GUI flist alternates $WORK_DIR$ paths and epoch seconds.
                item = line.strip()
                if item and not item.isdecimal():
                    files.append(self.folder / item.removeprefix("$WORK_DIR$"))
        return {str(f): digest(f) for f in files}

    def invoke(self, index):
        stage = STAGES[index]
        script = self.store / (stage + ".tcl")
        log = self.store / f"{stage}-{time.time_ns()}.log"
        write(script, ("lang.set chs\n"
                       "foreach f {common runSynthesis downloadBit project} {\n"
                       "  source [file join $::env(HQB_TCL) $f.tcl]\n"
                       "}\nset p [file normalize $::env(HQB_PROJECT)]\n"
                       f"run{PROCS[index]}CmdPublic [file dirname $p] $p\n"
                       "puts HQBUDDY_RETURNED\n").encode("ascii"))
        env = dict(os.environ, HQB_TCL=str(self.tcl), HQB_PROJECT=str(self.project))
        print(f"[FPGA] 执行 {stage}，日志：{log}", flush=True)
        with log.open("xb") as out:
            proc = subprocess.Popen([str(self.exe), "-cmd", str(script.relative_to(self.run))], cwd=self.run,
                                    env=env, stdout=out, stderr=subprocess.STDOUT)
            wait_process(proc)
        text = log.read_bytes().decode("gb18030", "replace").replace("\r", "")
        errors = [l for l in text.splitlines() if l.startswith(("ERROR", "FATAL"))]
        for line in text.splitlines():
            if line.startswith(("ERROR", "FATAL", "WARN(")):
                print(line, flush=True)
        if proc.returncode != 0:
            hint = f"，首个错误：{errors[0]}" if errors else ""
            require(False, f"引擎异常退出（返回码 {proc.returncode}），完整日志：{log}{hint}")
        if errors:
            require(False, f"引擎日志含错误但返回码为 0，请人工核对日志：{log}")
        return text

    def build(self, target, rebuild):
        if target == "status" and not self.run.exists():
            self.read_project()
            print("[OK] 尚未执行原生流程")
            return
        self.run.mkdir(exist_ok=True)
        with exclusive(self.run):
            lines = self.read_project()
            ui = json.loads(self.ui.read_bytes()) if self.ui.exists() else {}
            require(isinstance(ui, dict) and all(isinstance(ui.get(k, {}), dict)
                    for k in ("runtimeStatus", "projectInfo")), "界面配置格式异常")
            existing = [f for f in self.run.iterdir() if f.name != "single.lock"]
            if rebuild and existing:
                require((self.folder / ".hqbuddy-backups").resolve() == self.folder / ".hqbuddy-backups",
                        "备份目录不支持链接或重定向")
                archive = self.folder / ".hqbuddy-backups" / str(time.time_ns())
                archive.mkdir(parents=True)
                print(f"[FPGA] 归档旧结果至 {archive}")
                for f in (self.project, self.ui):
                    if f.exists():
                        write(archive / (f.name + ".bak"), f.read_bytes())
                old_run = archive / "hq_run"
                old_run.mkdir()
                for f in existing:
                    f.rename(old_run / f.name)
                existing = []
            state = {"completed": 0, "outputs": {}}
            if existing:
                require(self.meta.exists(), "发现其他流程或未完成的结果，请核对后用 -rebuild 归档重建")
                state = json.loads(self.meta.read_bytes())
                require(state["inputs"] == self.snapshot(), "工程、输入或工具变化，请用 -rebuild")
                count = state["completed"]
                require(type(count) is int and 1 <= count <= len(STAGES), "阶段记录损坏")
                required = {n for i in range(count) for n in outputs(i, self.cfg)}
                required.update(s + ".log" for group in SEGMENTS[:count] for s in group)
                require(set(state["outputs"]) == required, "产物清单不完整，请用 -rebuild")
                for name, expected in state["outputs"].items():
                    f = self.run / name
                    require(f.is_file() and digest(f) == expected, f"断点或产物已变化：{f}，请用 -rebuild")
            done = state["completed"]
            if target == "status" or done > STAGES.index(target):
                current = STAGES[done - 1] if done else "尚未执行"
                print(f"[OK] 已校验阶段：{current}，目录：{self.run}")
                return
            if not done:
                # Never leave a previously successful GUI state pointing at a
                # superseded output tree if the very first stage fails.
                for j, line in enumerate(lines):
                    if line.startswith("STEP_CURR="):
                        lines[j] = "STEP_CURR=stateRunSynthesisBeginNeed\n"
                    elif line.startswith("STEP_STATUS="):
                        lines[j] = "STEP_STATUS=\n"
                for key in UI_KEYS:
                    for suffix in ("Class", "Warn"):
                        ui.get("runtimeStatus", {}).pop(key + suffix, None)
                if self.ui.exists() and ui != json.loads(self.ui.read_bytes()):
                    save_json(self.ui, ui)
                reset = "".join(lines).replace("\n", "\r\n").encode(self.codec)
                if reset != self.project.read_bytes():
                    write(self.project, reset)
            self.store.mkdir(exist_ok=True)
            for i in range(done, STAGES.index(target) + 1):
                files = [self.run / n for n in outputs(i, self.cfg)]
                require(not any(f.exists() for f in files), "已有同阶段产物，请用 -rebuild 归档重建")
                before = self.snapshot()
                if state["completed"]:
                    require(before == state["inputs"], "阶段之间工程发生变化，已停止续跑")
                parts = validate(i, self.invoke(i), files)
                after = self.snapshot()
                require(all(after.get(k) == v for k, v in before.items()), "执行中输入变化，停止写回")
                for name, expected in state["outputs"].items():
                    require(digest(self.run / name) == expected,
                            f"执行时上一阶段产物变化：{name}，停止写回")
                for key, body in parts:
                    path = self.run / (key + ".log")
                    write(path, body.replace("\n", "\r\n").encode("utf8"))
                    files.append(path)
                warning = any(re.search("^WARN", body, re.M) for _, body in parts)
                data = handoff(lines, i, warning, ui, self.folder, self.codec)
                save_json(self.ui, ui)
                write(self.project, data)
                lines = self.read_project()
                state["outputs"].update({f.relative_to(self.run).as_posix(): digest(f) for f in files})
                state.update(completed=i + 1, inputs=self.snapshot())
                save_json(self.meta, state)
                print(f"[OK] {STAGES[i]} 阶段完成，已保存：{self.project}")


def command(args):
    projects = [a for a in args if a.lower().endswith(".hqprj")]
    stages = [a for a in args if a in (*STAGES, "status")]
    rebuild = args.count("-rebuild")
    if (len(projects) > 1 or len(stages) > 1 or rebuild > 1
            or len(projects) + len(stages) + rebuild != len(args)
            or (rebuild and "status" in stages)):
        sys.exit("Usage: hqbuddy -native [syn|route|bit|status] [<.hqprj>] [-rebuild]")
    candidates = projects or list(Path.cwd().glob("*.hqprj"))
    if len(candidates) != 1:
        sys.exit("Error: 当前目录没有唯一工程，请明确指定 .hqprj")
    project = candidates[0]
    try:
        Native(project, launcher.require_hqfpga_version()).build(
            stages[0] if stages else "bit", bool(rebuild))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        sys.exit(f"Error: 原生流程失败：{exc}")
