"""Headless HqFPGA project stages and checked GUI handoff."""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from . import launcher, projectfile
from .artifacts import dependency_paths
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
        raise ValueError(
            f"Project is locked; close the GUI or wait for the running task to finish: {lock}"
        ) from None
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
    require(
        "HQBUDDY_RETURNED" in text
        and not re.search(
            r"(?im)^\s*(?:ERROR|FATAL|ABORT|invalid command name|can't read|couldn't)", text
        ),
        "Engine reported errors or did not return normally",
    )
    require(
        re.findall(r"^FLAG:(\w+Done)$", text, re.M) == FLAGS[index],
        "Stage end markers are incomplete or an implicit rerun occurred",
    )
    parts = re.findall(r"^logSeg:(\w+):Begin\n(.*?)^logSeg:\1:End$", text, re.M | re.S)
    require([key for key, _ in parts] == list(SEGMENTS[index]), "Stage log is incomplete")
    for f in files:
        require(f.is_file() and f.stat().st_size, f"Missing output from this run: {f}")
        if f.suffix == ".dumpValidation":
            require(
                f.read_text().strip() == f"hq_temp/{f.name} validated",
                f"Checkpoint validation failed: {f}",
            )
    return parts


def handoff(lines, index, warning, ui, folder, codec="utf8"):
    cfg = {"STEP_CURR": "stateRun" + STEPS[index], "STEP_STATUS": "WARN" if warning else "DONE"}
    lines = [
        key + "=" + cfg[key] + "\n" if (key := line.partition("=")[0]) in cfg else line
        for line in lines
    ]
    if not any(line.startswith("DIMPORT_") for line in lines):
        pos = next((i for i, line in enumerate(lines) if line.startswith("PLACE_1=")), None)
        if pos is not None:
            lines[pos:pos] = [f"DIMPORT_{n}=false\n" for n in (1, 2, 3)]
    lines = projectfile.relayout(lines, str(folder))
    runtime = ui.setdefault("runtimeStatus", {})
    for key in UI_KEYS[index + 1 :]:
        runtime.pop(key + "Class", None)
        runtime.pop(key + "Warn", None)
    runtime[UI_KEYS[index] + "Class"] = "glyphicon glyphicon-ok"
    runtime[UI_KEYS[index] + "Warn"] = warning
    ui.setdefault("projectInfo", {})["projectPath"] = folder.as_posix()
    ui.setdefault(
        "fileListInfo",
        [dict(type="reportPageTab", show=True, fileURL="reportPageTab", active=True)],
    )
    return "".join(lines).replace("\n", "\r\n").encode(codec)


class Native:
    def __init__(self, project, version):
        self.project = Path(project).resolve(strict=True)
        self.folder = self.project.parent
        self.run = self.folder / "hq_run"
        self.store = self.run / ".hqbuddy"
        self.meta = self.store / "native.json"
        self.ui = self.folder / "hqprjUI.json"
        require(self.ui.resolve() == self.ui, "UI configuration must not use links or redirection")
        self.exe = Path(version["hqfpga_path"])
        self.tcl = Path(version["path"]) / "build/win_x64/hqui/resources/app/public/tcl"
        self.scripts = [self.tcl / (n + ".tcl") for n in SOURCES]
        require(self.project.suffix.lower() == ".hqprj", "A .hqprj project is required")
        require(
            self.run.resolve() == self.run and self.store.resolve() == self.store,
            "Output directory must not use links or redirection",
        )
        if (version["semver"], version["build"]) != ("3.1.1", "FT121326"):
            print(
                "Warning: Native handoff compatibility is not verified for this version; verified version is 3.1.1 FT121326"
            )
        require(
            all(f.is_file() for f in [self.exe, *self.scripts]),
            "Missing engine or bundled Tcl scripts",
        )
        source = self.scripts[1].read_bytes()
        require(
            all(("proc run" + proc + "CmdPublic ").encode() in source for proc in PROCS),
            "Installed Tcl scripts are missing the native staged entry points",
        )

    def read_project(self):
        self.codec = projectfile.encoding(self.project.read_bytes())
        lines = projectfile.read_lines(self.project)
        self.cfg = dict(line.strip().split("=", 1) for line in lines if "=" in line)
        require(self.cfg.get("OUT_DIR") == "hq_run", "Only OUT_DIR=hq_run is currently supported")
        require(
            re.fullmatch(r'[^\\/:*?"<>|\r\n]+', self.cfg.get("PROJ_NAME", "")),
            "Project name is empty or contains path characters",
        )
        for key in ("STEP_CURR", "STEP_STATUS"):
            require(
                sum(line.startswith(key + "=") for line in lines) == 1,
                f"Missing or duplicate project field {key}",
            )
        groups = projectfile.parse(lines, str(self.folder))
        self.inputs = [Path(e.path) for group in groups.values() for e in group if not e.disabled]
        require(
            not any(
                self.run in Path(e.path).resolve().parents
                for group in groups.values()
                for e in group
            ),
            "Project references files inside the output directory; cannot rebuild safely",
        )
        require(any(not e.disabled for e in groups["src"]), "No enabled source files")
        for f in self.inputs:
            require(f.is_file(), f"Source or constraint file not found: {f}")
        return lines

    def snapshot(self):
        files = [self.project, self.exe, *self.scripts, *self.inputs]
        if self.ui.exists():
            files.append(self.ui)
        dep = self.run / ".dep_inc_V3.flist"
        if dep.exists():
            files.append(dep)
            files.extend(dependency_paths(dep, self.folder))
        return {str(f): digest(f) for f in files}

    def invoke(self, index):
        stage = STAGES[index]
        script = self.store / (stage + ".tcl")
        log = self.store / f"{stage}-{time.time_ns()}.log"
        write(
            script,
            (
                "lang.set chs\n"
                "foreach f {common runSynthesis downloadBit project} {\n"
                "  source [file join $::env(HQB_TCL) $f.tcl]\n"
                "}\nset p [file normalize $::env(HQB_PROJECT)]\n"
                f"run{PROCS[index]}CmdPublic [file dirname $p] $p\n"
                "puts HQBUDDY_RETURNED\n"
            ).encode("ascii"),
        )
        env = dict(os.environ, HQB_TCL=str(self.tcl), HQB_PROJECT=str(self.project))
        print(f"[FPGA] Running {stage}, log: {log}", flush=True)
        with log.open("xb") as out:
            proc = subprocess.Popen(
                [str(self.exe), "-cmd", str(script.relative_to(self.run))],
                cwd=self.run,
                env=env,
                stdout=out,
                stderr=subprocess.STDOUT,
            )
            wait_process(proc)
        text = log.read_bytes().decode("gb18030", "replace").replace("\r", "")
        errors = [ln for ln in text.splitlines() if ln.startswith(("ERROR", "FATAL"))]
        for line in text.splitlines():
            if line.startswith(("ERROR", "FATAL", "WARN(")):
                print(line, flush=True)
        if proc.returncode != 0:
            hint = f", first error: {errors[0]}" if errors else ""
            require(
                False,
                f"Engine exited abnormally (return code {proc.returncode}); full log: {log}{hint}",
            )
        if errors:
            require(
                False,
                f"Engine log contains errors but return code is 0; inspect the log manually: {log}",
            )
        return text

    def build(self, target, rebuild):
        if target == "status" and not self.run.exists():
            self.read_project()
            print("[OK] Native flow has not been run yet")
            return
        self.run.mkdir(exist_ok=True)
        with exclusive(self.run):
            lines = self.read_project()
            ui = json.loads(self.ui.read_bytes()) if self.ui.exists() else {}
            require(
                isinstance(ui, dict)
                and all(isinstance(ui.get(k, {}), dict) for k in ("runtimeStatus", "projectInfo")),
                "Malformed UI configuration",
            )
            existing = [f for f in self.run.iterdir() if f.name != "single.lock"]
            if rebuild and existing:
                require(
                    (self.folder / ".hqbuddy-backups").resolve()
                    == self.folder / ".hqbuddy-backups",
                    "Backup directory must not use links or redirection",
                )
                archive = self.folder / ".hqbuddy-backups" / str(time.time_ns())
                archive.mkdir(parents=True)
                print(f"[FPGA] Archiving old results to {archive}")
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
                require(
                    self.meta.exists(),
                    "Found results from another flow or an incomplete run; check and archive with -rebuild",
                )
                state = json.loads(self.meta.read_bytes())
                require(
                    state["inputs"] == self.snapshot(),
                    "Project, inputs, or tools changed; use -rebuild",
                )
                count = state["completed"]
                require(
                    type(count) is int and 1 <= count <= len(STAGES), "Stage record is corrupted"
                )
                required = {n for i in range(count) for n in outputs(i, self.cfg)}
                required.update(s + ".log" for group in SEGMENTS[:count] for s in group)
                require(
                    set(state["outputs"]) == required, "Output manifest is incomplete; use -rebuild"
                )
                for name, expected in state["outputs"].items():
                    f = self.run / name
                    require(
                        f.is_file() and digest(f) == expected,
                        f"Checkpoint or output changed: {f}; use -rebuild",
                    )
            done = state["completed"]
            if target == "status" or done > STAGES.index(target):
                current = STAGES[done - 1] if done else "not run yet"
                print(f"[OK] Validated stage: {current}, directory: {self.run}")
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
                require(
                    not any(f.exists() for f in files),
                    "Outputs for this stage already exist; use -rebuild to archive and rebuild",
                )
                before = self.snapshot()
                if state["completed"]:
                    require(
                        before == state["inputs"], "Project changed between stages; resume stopped"
                    )
                parts = validate(i, self.invoke(i), files)
                after = self.snapshot()
                require(
                    all(after.get(k) == v for k, v in before.items()),
                    "Inputs changed during execution; write-back stopped",
                )
                for name, expected in state["outputs"].items():
                    require(
                        digest(self.run / name) == expected,
                        f"Previous stage output changed during execution: {name}; write-back stopped",
                    )
                for key, body in parts:
                    path = self.run / (key + ".log")
                    write(path, body.replace("\n", "\r\n").encode("utf8"))
                    files.append(path)
                warning = any(re.search("^WARN", body, re.M) for _, body in parts)
                data = handoff(lines, i, warning, ui, self.folder, self.codec)
                save_json(self.ui, ui)
                write(self.project, data)
                lines = self.read_project()
                state["outputs"].update(
                    {f.relative_to(self.run).as_posix(): digest(f) for f in files}
                )
                state.update(completed=i + 1, inputs=self.snapshot())
                save_json(self.meta, state)
                print(f"[OK] Stage {STAGES[i]} complete; saved: {self.project}")


def command(args):
    projects = [a for a in args if a.lower().endswith(".hqprj")]
    stages = [a for a in args if a in (*STAGES, "status")]
    rebuild = args.count("-rebuild")
    if (
        len(projects) > 1
        or len(stages) > 1
        or rebuild > 1
        or len(projects) + len(stages) + rebuild != len(args)
        or (rebuild and "status" in stages)
    ):
        sys.exit("Usage: hqbuddy -native [syn|route|bit|status] [<.hqprj>] [-rebuild]")
    candidates = projects or list(Path.cwd().glob("*.hqprj"))
    if len(candidates) != 1:
        sys.exit("Error: No unique project in the current directory; specify a .hqprj explicitly")
    project = candidates[0]
    try:
        Native(project, launcher.require_hqfpga_version()).build(
            stages[0] if stages else "bit", bool(rebuild)
        )
    except (OSError, ValueError, KeyError, TypeError) as exc:
        sys.exit(f"Error: Native flow failed: {exc}")
