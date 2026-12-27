"""Offline tests for the unified hq_opt workspace, seed_sweep and looptdo."""

import csv
import io
import json
import os
from pathlib import Path

import pytest

from hqbuddy import flow, opt, xpn, xpnwork

BIT_MAGIC = b"\xff\x00XIST ASCII Bitstream\n"
BIT_STREAM = (
    BIT_MAGIC + b"Design name: counter_top\nDevice: SA5Z-30-D0-8U324C\n"
    b"Date: now\nArchitecture: SEAL\nBitstream Status: Final Version 1.0\n"
    b"Version: 1.0\n\x0a\xff\xff\xff" + b"\x00" * 64
)

XPN_TEXT = """design counter_top
{
   device
   {
      architecture SEAL;
      device SA5Z-30-D0;
      package U324;
      performance "8";
   }
   comp u0
   {
      logical
      {
         cellmodel-name SLICEL;
         program "A5LUT:#OFF ";
      }
      site R1C2M;
   }
   signal clk
   {
      signal-pins
         // drivers
         ("u0", AQ),
         // loads
         ("u0", A);
      route
         R1.A;
   }
}
""".encode("utf-8")

SLACK_TEXT = """
********************
* Path 1
********************
Slack : 37885.9 ps
Type : Setup
From : a
To : b
********************
* Path 2
********************
Slack : 288.6 ps
Type : Hold
From : c
To : d
"""

FMAX_TEXT = """
# FMAX Summary ###########################
Slowest clock : clk
Minimum period : 2114.1 ps
Maximum frequency : 473 MHz
"""

TEMPLATE_TCL = """#[hqprj2tcl] Converted from fixture
set DEV_FAMILY SEAL
set DEV_NAME   SA5Z-30-D0-8U324C
set TOP_MODULE counter_top
set SDC_FILE   {sdc}
set UPC_FILE   {upc}
set RTL_FILES ""
lappend RTL_FILES {src}
dv.setup $DEV_FAMILY $DEV_NAME
ta.set -analysis_type setup
design.analyze $RTL_FILES
design.rtlsyn -top $TOP_MODULE
design.tdomap
nl.write ${{TOP_MODULE}}_rtl.v
nl.report -ratio -o> res_rtl.rpt
catch {{impl.guide.unset -keep_hier}}
design.flatten
tc.clear
foreach f $SDC_FILE {{
    sdc.read $f
}}
foreach f $UPC_FILE {{
    upc.read $f
}}
design.pack -effort std -area -ratio 100 -iob_dff 0
nl.report -ratio -o> res_pack.rpt
xpn.write aft_pack.xpn
design.place -effort std -seed 42
nl.report -ratio -location -o> res_place.rpt
xpn.write aft_place.xpn
ta.report -n 100 -o> pl_ta.rpt
design.route -effort std
xpn.write ${{TOP_MODULE}}.xpn
ta.fmax.report -o> fmax.rpt
ta.report -n 100 -o> final_ta.rpt
design.bitgen mini_counter.bin -compress -bin
""".replace("\n", "\r\n")


def write_project(root, name="design.hqprj", tc=True):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    (root / "top.v").write_text(
        "module counter_top(input clk, output led); endmodule\n", encoding="utf-8"
    )
    if tc:
        (root / "clk.sdc").write_text(
            "create_clock -name clk -period 40 [get_ports clk]\n", encoding="utf-8"
        )
        (root / "pin.upc").write_text("phycst.pin.set {clk} H4\n", encoding="utf-8")
    tc_line = "FILE_TC=$WORK_DIR$clk.sdc" if tc else "FILE_TC=NONE"
    pc_line = "FILE_PC=$WORK_DIR$pin.upc" if tc else "FILE_PC=NONE"
    fields = {
        "PROJ_NAME": "mini_counter",
        "OUT_DIR": "hq_run",
        "FAMILY": "SEAL",
        "DIE": "SA5Z-30-D0",
        "PACKAGES": "U324",
        "SPEEDS": "8",
        "CONDITION": "C",
        "TOP_MODULE": "counter_top",
        "FILE_SRC": "$WORK_DIR$top.v",
        "STEP_CURR": "stateRunSynthesisBeginNeed",
        "STEP_STATUS": "",
        "BGEN_1": "true",
        "BGEN_2": "true",
        "PLACE_1": "std",
    }
    lines = [f"{k}={v}" for k, v in fields.items()]
    lines.insert(4, tc_line)
    lines.insert(5, pc_line)
    lines.append("FILE_TIME=1")
    path = root / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def fake_generate_flow_tcl(version, exe, hqprj, out_dir, script_name="base.tcl"):
    os.makedirs(out_dir, exist_ok=True)
    meta = opt._project_meta(hqprj)
    out = os.path.join(out_dir, script_name)
    Path(out).write_text(
        TEMPLATE_TCL.format(
            sdc=meta["tc"][0].replace("\\", "/"),
            upc=meta["pc"][0].replace("\\", "/"),
            src=meta["sources"][0].replace("\\", "/"),
        ),
        encoding="gbk",
    )
    return out


class FakeProc:
    """Synchronous fake of subprocess.Popen used by run_seed_sweep/looptdo."""

    def __init__(self, cmd, cwd=None, stdout=None, stderr=None, **kwargs):
        self.cmd = list(cmd)
        self.cwd = str(cwd or os.getcwd())
        self.stdout = stdout
        self.returncode = 0
        self.pid = 4242
        self.terminated = False
        self.wait_called = False
        self.hung = False
        opt._fake_proc = self
        if opt._fake_handler:
            rc = opt._fake_handler(self)
            if rc == "HANG":
                self.returncode = None
                self.hung = True
            elif rc == "FAIL":
                self.returncode = 1
            elif isinstance(rc, int):
                self.returncode = rc

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = -15

    def kill(self):
        self.terminated = True
        self.returncode = -9

    def wait(self, timeout=None):
        self.wait_called = True
        return self.returncode


@pytest.fixture
def opt_env(monkeypatch):
    opt._fake_handler = None
    version = {
        "name": "hqv3_xist_3.1.1_FT121726_win64",
        "semver": "3.1.1",
        "build": "FT121726",
        "hqfpga_path": "C:/fake/hqfpga.exe",
    }
    monkeypatch.setattr(opt, "_resolve_hqfpga", lambda: (version, "C:/fake/hqfpga.exe"))
    monkeypatch.setattr(opt, "_generate_flow_tcl", fake_generate_flow_tcl)
    monkeypatch.setattr(opt.subprocess, "Popen", FakeProc)
    monkeypatch.setattr(
        opt,
        "_terminate_tree",
        lambda proc, grace=3.0: (
            setattr(proc, "terminated", True),
            setattr(proc, "returncode", -9),
        )[0],
    )
    opt._fake_handler = None
    return opt


def write_log(stdout, text):
    if stdout is not None:
        try:
            stdout.write(text.encode("utf-8"))
            stdout.flush()
        except Exception:
            pass


def make_seed_success(env, *, mode="all"):
    """Fake vendor handler for seed synthesis + per-seed P&R."""

    def handler(proc):
        cwd = Path(proc.cwd)
        cmd = proc.cmd
        if "run_synth.tcl" in cmd:
            write_log(proc.stdout, "Info: Program terminating at now\n")
            if mode == "synth_fail":
                write_log(proc.stdout, "ERROR(SYN-1): bad\n")
                return "FAIL"
            (cwd / "_sweep_base.udb").write_bytes(b"UDB")
            return 0
        # per-seed P&R
        seed = int(cwd.name.replace("seed", ""))
        write_log(proc.stdout, "Info: Program terminating at now\n")
        if mode == "fail_seed1_rc" and seed == 1:
            (cwd / "counter_top.xpn").write_bytes(XPN_TEXT)
            (cwd / "mini_counter.bin").write_bytes(BIT_STREAM)
            (cwd / "counter_top_slack.rpt").write_text(SLACK_TEXT, encoding="utf-8")
            (cwd / "fmax.rpt").write_text(FMAX_TEXT, encoding="utf-8")
            return 3
        if mode == "missing_seed1" and seed == 1:
            return 0  # zero exit but no artifacts
        if mode == "log_error" and seed == 1:
            write_log(proc.stdout, "ERROR(RTE): boom\n")
        (cwd / "aft_pack.xpn").write_bytes(b"not-final")
        (cwd / "aft_place.xpn").write_bytes(b"not-final")
        (cwd / "counter_top.xpn").write_bytes(XPN_TEXT)
        (cwd / "mini_counter.bin").write_bytes(BIT_STREAM)
        if mode == "violation" and seed == 1:
            bad = SLACK_TEXT.replace("37885.9", "-12.5")
            (cwd / "counter_top_slack.rpt").write_text(bad, encoding="utf-8")
        else:
            (cwd / "counter_top_slack.rpt").write_text(SLACK_TEXT, encoding="utf-8")
        if seed != 2 or mode != "no_hold":
            (cwd / "fmax.rpt").write_text(FMAX_TEXT, encoding="utf-8")
        return 0

    env._fake_handler = handler


def fake_looptdo_handler(env, *, scenario="ok"):
    def make_task(
        rd,
        tid,
        *,
        setup=37885.9,
        hold=288.6,
        job_end=True,
        make_bin=True,
        make_xpn=True,
        log_text=None,
        fmax=True,
    ):
        td = rd / tid
        td.mkdir(parents=True, exist_ok=True)
        (td / "t.tcl").write_text("# generated task tcl\nxpn.write $froot.xpn\n", encoding="utf-8")
        (td / "job.info").write_text("1000\n", encoding="utf-8")
        if job_end:
            (td / "job.done").write_text("1013\n", encoding="utf-8")
            (td / "job.end").write_text("", encoding="utf-8")
        if make_bin:
            (td / f"{tid}.bin").write_bytes(BIT_STREAM)
        if make_xpn:
            (td / f"{tid}.xpn").write_bytes(XPN_TEXT)
        report = SLACK_TEXT.replace("37885.9", str(setup)).replace("288.6", str(hold))
        (td / "counter_top_slack.rpt").write_text(report, encoding="utf-8")
        if fmax:
            (td / "fmax.rpt").write_text(FMAX_TEXT, encoding="utf-8")
        text = log_text if log_text is not None else "Info: Program terminating at now\n"
        (td / "hqfpga.log").write_text(text, encoding="utf-8")

    def handler(proc):
        rd = Path(proc.cwd)
        write_log(proc.stdout, "Info: Program terminating at now\n")
        if scenario == "ok":
            make_task(rd, "t0")
            (rd / "_qor.csv").write_text("t0,37885.9,288.6\n", encoding="utf-8")
            (rd / "_ok.list").write_text(
                "#Job SetupSlack HoldSlack WireLength\nt0 37885.9 288.6 1.0\n", encoding="utf-8"
            )
            return 0
        if scenario == "header_and_mixed":
            make_task(rd, "t0", setup=37885.9, hold=288.6)
            make_task(rd, "t1", setup=-10.0, hold=288.6)
            make_task(rd, "t2", make_bin=False, job_end=True)
            make_task(rd, "t3", job_end=False)
            make_task(rd, "t4", log_text="ERROR(X): broken\n")
            (rd / "CRASH.t5").mkdir()
            (rd / "_qor.csv").write_text(
                "Job,SetupSlack,HoldSlack,WireLength\nt0,37885.9,288.6,1.0\nt1,-10.0,288.6,2.0\n",
                encoding="utf-8",
            )
            (rd / "_ok.list").write_text(
                "Job SetupSlack HoldSlack WireLength\nt0 37885.9 288.6 1.0\n", encoding="utf-8"
            )
            return 0
        if scenario == "empty_zero":
            (rd / "_qor.csv").write_text("", encoding="utf-8")
            (rd / "_ok.list").write_text("#Job SetupSlack HoldSlack WireLength\n", encoding="utf-8")
            return 0
        if scenario == "hang":
            make_task(rd, "t0", job_end=False)
            return "HANG"
        if scenario == "vendor_error":
            write_log(proc.stdout, "ERROR(XXX): fail\n")
            (rd / "_qor.csv").write_text("", encoding="utf-8")
            return 0
        return 0

    env._fake_handler = handler


# ---------------------------------------------------------------------------
# pure parsing / TCL / ranking tests


def test_tcl_seed_validation_and_braced_paths(tmp_path):
    lines = TEMPLATE_TCL.splitlines(keepends=True)
    parts = flow._extract_sweep_parts(lines)
    assert parts["place_cmd"] == "design.place -effort std"
    udb = (
        tmp_path / bytes.fromhex("e8b7afe5be8420e7a9bae6a0bc205b315d").decode("utf-8") / "base.udb"
    )  # Chinese path with space and brackets
    synth = flow._build_synth_tcl(parts, str(udb))
    assert "design.save {" + str(udb).replace("\\", "/") + "}" in synth
    seed_tcl = flow._build_seed_tcl(parts, 7, str(udb))
    assert opt._count_seed_options(seed_tcl) == ["7"]
    assert opt._count_seed_options(seed_tcl + "\ndesign.place -seed 9\n") == ["7", "9"]
    opt._validate_seed_tcl(seed_tcl, 7)
    with pytest.raises(opt.OptError):
        opt._validate_seed_tcl(seed_tcl.replace("-seed 7", "-seed 7 -seed 8"), 7)
    with pytest.raises(opt.OptError):
        opt._validate_seed_tcl(seed_tcl + "\ndesign.save x.udb\n", 7)
    # outputs with braces / Chinese / brackets stay inside task dir
    base = tmp_path / bytes.fromhex("e4bbbbe58aa1205b415d20e7a9bae6a0bc").decode(
        "utf-8"
    )  # Chinese task dir name
    base.mkdir()
    top_name = bytes.fromhex("e9a1b6e983a820e5908d205b315d").decode("utf-8")  # Chinese top name
    out_name = bytes.fromhex("e8be93e587ba").decode("utf-8")  # Chinese output prefix
    tcl = (
        f"set TOP_MODULE counter_top\nxpn.write {{{top_name}.xpn}}\n"
        f"design.bitgen {{out {out_name}.bin}} -compress -bin\n"
    )
    out = opt._expected_outputs(tcl, "counter_top", str(base))
    assert out["xpn"].startswith(str(base))
    assert out["bin"].endswith(f"out {out_name}.bin")
    with pytest.raises(opt.OptError):
        opt._expected_outputs("xpn.write ../outside.xpn\ndesign.bitgen out.bin\n", "top", str(base))


def test_vendor_list_and_timing_units(tmp_path):
    p = tmp_path / "_qor.csv"
    p.write_text(
        "\ufeffJob,SetupSlack,HoldSlack,WireLength\nt0, 38114.2, 342.9, 1.0\nt1,-5.5,None,2\n\n",
        encoding="utf-8",
    )
    rows = opt._parse_vendor_list(str(p), "qor")
    assert rows["t0"]["setup_ps"] == 38114.2 and rows["t0"]["hold_ps"] == 342.9
    assert "t1" not in rows
    p.write_text("", encoding="utf-8")
    assert opt._parse_vendor_list(str(p), "qor") == {}
    p.write_text("#Job SetupSlack HoldSlack WireLength\n\nt1 12.0 3.0 5.0\n", encoding="utf-8")
    assert opt._parse_vendor_list(str(p), "ok")["t1"]["setup_ps"] == 12.0

    task = tmp_path / "t0"
    task.mkdir()
    (task / "counter_top_slack.rpt").write_text(
        SLACK_TEXT.replace("37885.9 ps", "40.5 ns").replace("288.6 ps", "342.9 ps"),
        encoding="utf-8",
    )
    timing = opt._parse_timing(str(task), "counter_top")
    assert timing["setup_ps"] == 40500.0 and timing["hold_ps"] == 342.9
    assert timing["src"] == "counter_top_slack.rpt"
    (task / "fmax.rpt").write_text(FMAX_TEXT.replace("473 MHz", "0.5 GHz"), encoding="utf-8")
    assert opt._parse_fmax(str(task)) == 500.0
    # empty / missing reports are unknown, never fall back to qor
    (task / "counter_top_slack.rpt").write_text("", encoding="utf-8")
    assert opt._parse_timing(str(task), "counter_top") is None


def test_candidate_ranking_and_status_counts():
    cands = [
        {"candidate_id": "seed10", "status": "qualified", "setup_ps": 100.0, "hold_ps": 10.0},
        {"candidate_id": "seed2", "status": "qualified", "setup_ps": 100.0, "hold_ps": 20.0},
        {"candidate_id": "seed1", "status": "timing_violation", "setup_ps": 999.0, "hold_ps": 99.0},
        {"candidate_id": "seed3", "status": "qualified", "setup_ps": 90.0, "hold_ps": 50.0},
        {"candidate_id": "seed2", "status": "qualified", "setup_ps": 100.0, "hold_ps": 20.0},
    ]
    ranked = opt._rank_candidates(cands)
    assert [c["candidate_id"] for c in ranked[:2]] == ["seed2", "seed2"]
    # tie on setup+hold -> id ascending natural order
    tie = [
        {"candidate_id": "seed10", "status": "qualified", "setup_ps": 1.0, "hold_ps": 1.0},
        {"candidate_id": "seed2", "status": "qualified", "setup_ps": 1.0, "hold_ps": 1.0},
    ]
    assert opt._rank_candidates(tie)[0]["candidate_id"] == "seed2"
    counts = opt._count_statuses(cands)
    assert counts["qualified"] == 4 and counts["timing_violation"] == 1
    assert counts["tool_failed"] == 0 and counts["total"] == 5


# ---------------------------------------------------------------------------
# seed_sweep backend


def test_seed_sweep_success_layout_summary_best(tmp_path, opt_env):
    project = write_project(
        tmp_path / bytes.fromhex("e5b7a5e7a88b20e7a9bae6a0bc205b315d").decode("utf-8")
    )  # Chinese project dir name
    make_seed_success(opt_env)
    result = opt.run_seed_sweep(str(project), n=1, j=1, argv=["-seed_sweep"])
    assert result["ok"] is True and result["code"] == "ok"
    summary = result["summary"]
    assert summary["counts"]["qualified"] == 1 and summary["status"] == "ok"
    best = summary["best"]
    assert best["candidate_id"] == "seed1" and best["seed"] == 1
    assert best["setup_ps"] == 37885.9 and best["hold_ps"] == 288.6
    cand = summary["candidates"][0]
    assert cand["seed"] == 1 and cand["task_id"] == "seed1"
    assert cand["paths"]["xpn"].endswith("counter_top.xpn")
    assert cand["hashes"]["bin"] and cand["hashes"]["xpn"]
    run_dir = Path(result["run_dir"])
    opt_root = Path(result["opt_root"])
    assert (run_dir / cand["bin"]).is_file()
    assert (run_dir / cand["xpn"]).is_file()
    assert (opt_root / "best" / "mini_counter.bin").is_file()
    assert (opt_root / "best" / "counter_top.xpn").is_file()
    best_manifest = json.loads((opt_root / "best" / "manifest.json").read_text(encoding="utf-8"))
    assert best_manifest["run_id"] == summary["run_id"]
    assert best_manifest["fingerprint"] == summary["fingerprint"]
    assert best_manifest["bin"]["sha256"] == cand["hashes"]["bin"]
    assert (opt_root / "summary.json").is_file()
    csv_bytes = (opt_root / "summary.csv").read_bytes()
    assert csv_bytes.startswith(b"\xef\xbb\xbf")
    rows = list(csv.DictReader(io.StringIO(csv_bytes.decode("utf-8-sig"))))
    assert rows[0]["candidate_id"] == "seed1" and rows[0]["setup_ps"] == "37885.9"
    # shared UDB removed only after all children finished
    assert not (run_dir / "seed" / "_sweep_base.udb").exists()
    # project root only gained hq_opt (no legacy seed_sweep)
    assert not (project.parent / "seed_sweep").exists()
    assert not (run_dir / "seed" / "seed1" / "run_hqprj.tcl").read_text().count("-seed 42")


def test_seed_sweep_fake_success_no_fixed_seed_and_exit_status(tmp_path, opt_env):
    project = write_project(tmp_path / "p")
    make_seed_success(opt_env, mode="violation")
    result = opt.run_seed_sweep(str(project), n=2, j=2)
    # all tasks tool-succeeded: seed1 is normally rejected (violation), seed2 wins
    assert result["ok"] is True and result["code"] == "ok"
    s = result["summary"]
    assert s["counts"]["timing_violation"] == 1
    assert s["counts"]["qualified"] == 1
    assert s["best"]["candidate_id"] == "seed2"
    for seed in (1, 2):
        tcl = Path(result["run_dir"]) / f"seed/seed{seed}/run_hqprj.tcl"
        assert opt._count_seed_options(tcl.read_text(encoding="utf-8")) == [str(seed)]


def test_seed_sweep_nonzero_rc_with_bin_is_failure(tmp_path, opt_env):
    project = write_project(tmp_path / "p")
    make_seed_success(opt_env, mode="fail_seed1_rc")
    result = opt.run_seed_sweep(str(project), n=1, j=1)
    assert result["ok"] is False and result["code"] != "ok"
    cand = result["summary"]["candidates"][0]
    assert cand["status"] == "tool_failed" and "exit code 3" in cand["reason"]
    assert result["summary"]["best"] is None
    assert result["summary"]["counts"]["tool_failed"] == 1


def test_seed_sweep_zero_exit_missing_artifacts_never_uses_old_files(tmp_path, opt_env):
    project = write_project(tmp_path / "p")
    # stale artifacts that must never be picked up
    (project.parent / "hq_run").mkdir()
    (project.parent / "hq_run" / "mini_counter.bin").write_bytes(BIT_STREAM)
    (project.parent / "hq_run" / "counter_top.xpn").write_bytes(XPN_TEXT)
    (project.parent / "stale.bin").write_bytes(BIT_STREAM)
    make_seed_success(opt_env, mode="missing_seed1")
    result = opt.run_seed_sweep(str(project), n=1, j=1)
    assert result["ok"] is False
    cand = result["summary"]["candidates"][0]
    assert cand["status"] == "incomplete"
    assert result["summary"]["best"] is None
    assert not (project.parent / "hq_opt" / "best").exists()


def test_seed_sweep_synth_failure_counts_each_seed(tmp_path, opt_env):
    project = write_project(tmp_path / "p")
    make_seed_success(opt_env, mode="synth_fail")
    result = opt.run_seed_sweep(str(project), n=2, j=1)
    assert result["ok"] is False and result["code"] == "synthesis_failed"
    assert result["summary"]["counts"]["tool_failed"] == 2
    assert result["summary"]["best"] is None
    assert result["summary"]["status"] == "failed"


def test_seed_sweep_all_failures_and_log_error(tmp_path, opt_env):
    project = write_project(tmp_path / "p")
    make_seed_success(opt_env, mode="log_error")
    result = opt.run_seed_sweep(str(project), n=1, j=1)
    assert result["ok"] is False
    cand = result["summary"]["candidates"][0]
    assert cand["status"] == "tool_failed" and "vendor error" in cand["reason"]


def test_legacy_dirs_notes_preserved_and_no_deletion(tmp_path, opt_env):
    project = write_project(tmp_path / "p")
    for rel, text in (
        ("seed_sweep/seed1/old.bin", "old"),
        ("seed_sweep_ins/seed2/old.bin", "old2"),
        ("hq_tcl/looptdo_run/t0/old.bin", "old3"),
    ):
        p = project.parent / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    notes = project.parent / ".hqbuddy_dl_notes.json"
    notes.write_text('{"seed/seed1/mini_counter.bin": "user note"}', encoding="utf-8")
    make_seed_success(opt_env)
    opt.run_seed_sweep(str(project), n=1, j=1)
    assert (project.parent / "seed_sweep/seed1/old.bin").read_text() == "old"
    assert (project.parent / "seed_sweep_ins/seed2/old.bin").read_text() == "old2"
    assert (project.parent / "hq_tcl/looptdo_run/t0/old.bin").read_text() == "old3"
    assert notes.read_text(encoding="utf-8") == '{"seed/seed1/mini_counter.bin": "user note"}'


def test_missing_constraints_rejected_before_start(tmp_path, opt_env):
    project = write_project(tmp_path / "no_tc", tc=False)
    with pytest.raises(opt.OptError) as e:
        opt.run_seed_sweep(str(project), n=1, j=1)
    assert e.value.code == "invalid_input"
    assert not (project.parent / "hq_opt").exists()


# ---------------------------------------------------------------------------
# looptdo backend


def test_looptdo_parse_versions_headers_and_failures(tmp_path, opt_env):
    project = write_project(tmp_path / "p")
    fake_looptdo_handler(opt_env, scenario="header_and_mixed")
    result = opt.run_looptdo(str(project), n=1, j=1, timeout=30, max_time=60)
    assert result["ok"] is False
    s = result["summary"]
    by_id = {c["candidate_id"]: c for c in s["candidates"]}
    assert by_id["t0"]["status"] == "qualified" and by_id["t0"]["seed"] is None
    assert by_id["t1"]["status"] == "timing_violation"
    assert by_id["t2"]["status"] == "incomplete" and "bitstream" in by_id["t2"]["reason"]
    assert by_id["t3"]["status"] == "incomplete"
    assert by_id["t4"]["status"] == "tool_failed"
    assert by_id["t5"]["status"] == "tool_failed" and "CRASH" in by_id["t5"]["reason"]
    assert s["best"]["candidate_id"] == "t0"
    # task t0 uses t0.bin/t0.xpn, never aft_pack/aft_place
    assert by_id["t0"]["paths"]["xpn"].endswith("t0/t0.xpn")


def test_looptdo_zero_exit_incomplete(tmp_path, opt_env):
    project = write_project(tmp_path / "p")
    fake_looptdo_handler(opt_env, scenario="empty_zero")
    result = opt.run_looptdo(str(project), n=1, j=1, timeout=30, max_time=60)
    assert result["ok"] is False
    assert result["summary"]["best"] is None
    assert result["summary"]["status"] in ("partial_failure", "failed")


def test_looptdo_vendor_error_and_limit(tmp_path, opt_env):
    project = write_project(tmp_path / "p1")
    fake_looptdo_handler(opt_env, scenario="vendor_error")
    result = opt.run_looptdo(str(project), n=1, j=1, timeout=30, max_time=60)
    assert result["ok"] is False and result["code"] == "tool_failed"
    assert result["summary"]["best"] is None

    project2 = write_project(tmp_path / "p2")
    fake_looptdo_handler(opt_env, scenario="hang")
    res2 = opt.run_looptdo(str(project2), n=1, j=1, timeout=30, max_time=60, max_attempts=1)
    assert res2["ok"] is False
    assert res2["limit_reason"] and "attempt limit" in res2["limit_reason"]
    assert res2["summary"]["best"] is None


# ---------------------------------------------------------------------------
# publish rollback / lock / cancel / cleanup / CLI JSON


def test_no_qualified_preserves_previous_best_and_records_run_id(tmp_path, opt_env):
    project = write_project(tmp_path / "p")
    make_seed_success(opt_env)
    first = opt.run_seed_sweep(str(project), n=1, j=1)
    old_best = (project.parent / "hq_opt" / "best" / "manifest.json").read_bytes()
    make_seed_success(opt_env, mode="violation")
    second = opt.run_seed_sweep(str(project), n=1, j=1)
    assert second["ok"] is True and second["code"] == "no_qualified"
    s = second["summary"]
    assert s["best"] is None
    assert s["previous_best_run_id"] == first["run_id"]
    assert s["retained_best_run_id"] == first["run_id"]
    assert s["counts"]["timing_violation"] == 1 and s["counts"]["tool_failed"] == 0
    assert (project.parent / "hq_opt" / "best" / "manifest.json").read_bytes() == old_best
    assert (project.parent / "hq_opt" / "summary.json").is_file()


def test_publish_failure_rolls_back_previous_best_and_summary(tmp_path, opt_env, monkeypatch):
    project = write_project(tmp_path / "p")
    make_seed_success(opt_env)
    opt.run_seed_sweep(str(project), n=1, j=1)
    old_best = (project.parent / "hq_opt" / "best" / "manifest.json").read_bytes()
    old_summary = (project.parent / "hq_opt" / "summary.json").read_bytes()
    old_csv = (project.parent / "hq_opt" / "summary.csv").read_bytes()

    def boom(opt_root, changes):
        raise OSError("simulated disk failure")

    monkeypatch.setattr(opt, "_commit_summary", boom)
    with pytest.raises(opt.OptError) as e:
        opt.run_seed_sweep(str(project), n=1, j=1)
    assert e.value.code == "publish_failed"
    assert (project.parent / "hq_opt" / "best" / "manifest.json").read_bytes() == old_best
    assert (project.parent / "hq_opt" / "summary.json").read_bytes() == old_summary
    assert (project.parent / "hq_opt" / "summary.csv").read_bytes() == old_csv
    # lock released after publish failure
    assert not (project.parent / "hq_opt" / ".work" / "opt.lock").exists()


def test_lock_blocks_concurrent_run(tmp_path, opt_env):
    project = write_project(tmp_path / "p")
    opt_root = project.parent / "hq_opt"
    opt_root.mkdir()
    opt._ensure_owner(str(opt_root), str(project))
    make_seed_success(opt_env)
    with opt._ProjectLock(opt_root, "other"):
        with pytest.raises(opt.OptError) as e:
            opt.run_seed_sweep(str(project), n=1, j=1)
        assert e.value.code == "busy"
    assert not (opt_root / ".work" / "opt.lock").exists()


def test_cancel_terminates_child_and_preserves_diagnostics(tmp_path, opt_env, monkeypatch):
    project = write_project(tmp_path / "p")
    make_seed_success(opt_env)
    real_sleep = opt.time.sleep
    calls = {"n": 0}

    def interrupting_sleep(sec):
        calls["n"] += 1
        if calls["n"] == 1:
            raise KeyboardInterrupt
        real_sleep(0)

    monkeypatch.setattr(opt.time, "sleep", interrupting_sleep)
    with pytest.raises(opt.OptError) as e:
        opt.run_seed_sweep(str(project), n=2, j=1)
    assert e.value.code == "cancelled"
    opt_root = project.parent / "hq_opt"
    assert not (opt_root / ".work" / "opt.lock").exists()
    manifests = list((opt_root / ".work" / "runs").glob("*/manifest.json"))
    assert manifests
    m = json.loads(manifests[-1].read_text(encoding="utf-8"))
    assert m["status"] == "cancelled" and m["error"]
    assert getattr(opt, "_fake_proc", None) is None or opt._fake_proc.terminated


def test_history_clean_dry_run_and_protect_selected(tmp_path, opt_env):
    project = write_project(tmp_path / "p")
    make_seed_success(opt_env)
    runs = []
    for _ in range(3):
        # unique run dirs even within same second
        runs.append(opt.run_seed_sweep(str(project), n=1, j=1)["run_id"])
    opt_root = project.parent / "hq_opt"
    selected = opt.select_candidate(str(project), "seed1", run_id=runs[0])
    assert selected["best_dir"] == str(opt_root / "best")
    dry = opt.clean_history(str(project), keep=1, dry_run=True)
    assert dry["dry_run"] is True
    actions = {r["run_id"]: r["action"] for r in dry["runs"]}
    assert actions[runs[-1]] == "keep" and actions[runs[0]] == "keep"
    assert actions[runs[1]] == "delete"
    # dry run actually deletes nothing
    assert all((opt_root / ".work" / "runs" / r).is_dir() for r in runs)
    real = opt.clean_history(str(project), keep=1, dry_run=False)
    assert runs[1] in real["deleted"]
    assert (opt_root / ".work" / "runs" / runs[-1]).is_dir()
    assert (opt_root / ".work" / "runs" / runs[0]).is_dir()  # selected best protected
    assert (opt_root / "best" / "manifest.json").is_file()


def test_opt_cli_json_single_object_and_select_reverification(tmp_path, opt_env, capsys):
    project = write_project(tmp_path / "p")
    make_seed_success(opt_env)
    opt.run_seed_sweep(str(project), n=1, j=1)
    capsys.readouterr()

    rc = opt.command_opt(["status", str(project), "--json"])
    out = capsys.readouterr().out.strip()
    assert rc == 0
    obj = json.loads(out)
    assert set(("ok", "code", "result", "log")) <= set(obj)
    assert obj["ok"] is True and obj["result"]["summary"]["best"]["candidate_id"] == "seed1"

    rc = opt.command_opt(["list", str(project), "--json"])
    obj = json.loads(capsys.readouterr().out)
    assert rc == 0 and obj["result"]["candidates"][0]["candidate_id"] == "seed1"

    rc = opt.command_opt(["select", "seed1", str(project), "--json"])
    obj = json.loads(capsys.readouterr().out)
    assert rc == 0 and obj["ok"] is True

    # tamper with candidate bitstream -> select/list select must reject hash
    opt_root = project.parent / "hq_opt"
    summary = json.loads((opt_root / "summary.json").read_text(encoding="utf-8"))
    run_dir = opt_root / ".work" / "runs" / summary["run_id"]
    cand = summary["candidates"][0]
    (run_dir / cand["bin"]).write_bytes(b"tampered")
    rc = opt.command_opt(["select", "seed1", str(project), "--run", summary["run_id"], "--json"])
    err = json.loads(capsys.readouterr().out)
    assert rc == 1 and err["ok"] is False and "hash mismatch" in err["error"]

    # source change invalidates old candidates
    make_seed_success(opt_env)
    opt.run_seed_sweep(str(project), n=1, j=1)
    capsys.readouterr()
    (project.parent / "top.v").write_text(
        "module counter_top; endmodule // changed\n", encoding="utf-8"
    )
    rc = opt.command_opt(["status", str(project), "--json"])
    st = json.loads(capsys.readouterr().out)
    assert st["result"]["stale"] is True
    rc = opt.command_opt(["select", "seed1", str(project), "--json"])
    err = json.loads(capsys.readouterr().out)
    assert rc == 1 and err["code"] in ("input_mismatch", "invalid_input")


def _fake_insight_project(project, opt_env):
    from hqbuddy import buildman, insight
    from hqbuddy.native import save_json

    root = project.parent
    hqins = root / "hqins_run"
    imp = hqins / "hq_import"
    imp.mkdir(parents=True, exist_ok=True)
    sig = {
        "module_sample_list": [
            {
                "clk_signal_name": "clk",
                "clk_module_name": "counter_top",
                "modules_sample_data": [
                    {
                        "module_name": "counter_top",
                        "normal_signals": [
                            {
                                "signal_name": "count",
                                "sample_type": 4,
                                "raw_lsb": 0,
                                "raw_msb": 7,
                                "slice_lsb": 0,
                                "slice_msb": 7,
                            }
                        ],
                    }
                ],
            }
        ]
    }
    (hqins / "hq_import.hqins").write_text(
        "[SIGNAL JSON INFO]\n" + json.dumps(sig) + "\n\n[MEMORY DEPTH INFO]\n0_LA:1024\n",
        encoding="utf-8",
    )
    (imp / "hq_import_with_bscan.v").write_text("// netlist\n", encoding="utf-8")
    (imp / "insight_ip.v").write_text("// ip\n", encoding="utf-8")
    (imp / "counter_top_insight.ddf").write_text("<depth>1024</depth>\n", encoding="utf-8")
    (imp / "probe_map.json").write_text(
        json.dumps(
            {
                "build_id": "b1",
                "top": "counter_top",
                "probes": [{"net": "count__INS_counter_top__INS0", "role": "sample+trigger"}],
            }
        ),
        encoding="utf-8",
    )
    version = {
        "name": "hqv3_xist_3.1.1_FT121726_win64",
        "semver": "3.1.1",
        "build": "FT121726",
        "hqfpga_path": "C:/fake/hqfpga.exe",
    }
    ctx = insight.resolve_insight_project(str(project), require_hqins=True)
    inputs = buildman.compute_inputs(
        ctx, version, insight._probe_fp_list(ctx), insight._storage_params(ctx)
    )
    save_json(
        imp / ".build_manifest.json",
        {"version": 1, "build_id": "b1", "inputs": inputs, "outputs": {}},
    )
    return ctx, version


def test_insight_sweep_reuses_validated_inputs_export_only(tmp_path, opt_env, monkeypatch, capsys):
    project = write_project(tmp_path / "p")
    from hqbuddy import insight

    ctx, _ = _fake_insight_project(project, opt_env)
    hqins_root = Path(ctx["hqins_dir"])
    hqins_before = {
        str(p.relative_to(hqins_root)): p.read_bytes() for p in hqins_root.rglob("*") if p.is_file()
    }
    calls = []
    monkeypatch.setattr(insight, "run_refresh", lambda *a, **k: calls.append("refresh"))
    monkeypatch.setattr(insight, "run_flow", lambda *a, **k: calls.append("flow"))
    make_seed_success(opt_env)
    result = opt.run_seed_sweep(str(project), n=1, j=1, flow="insight")
    assert result["ok"] is True
    assert calls == []
    s = result["summary"]
    assert s["flow"] == "insight"
    assert (
        result["handoff"] == "export_only" and "only export is allowed" in result["handoff_reason"]
    )
    assert not (project.parent / "hq_opt" / "best").exists()
    assert (project.parent / "hq_opt" / "best_insight" / "manifest.json").is_file()
    bm = json.loads(
        (project.parent / "hq_opt" / "best_insight" / "manifest.json").read_text(encoding="utf-8")
    )
    assert bm["flow"] == "insight" and bm["handoff"] == "export_only"
    after = {
        str(p.relative_to(hqins_root)): p.read_bytes() for p in hqins_root.rglob("*") if p.is_file()
    }
    assert after == hqins_before
    # rejected as stale when the source changes (does not refresh automatically)
    (project.parent / "top.v").write_text("module counter_top; endmodule // v2\n", encoding="utf-8")
    with pytest.raises(opt.OptError) as exc:
        opt.run_seed_sweep(str(project), n=1, j=1, flow="insight")
    assert exc.value.code == "input_mismatch"
    assert calls == []


def _fake_insight_x_build(project, version):
    from hqbuddy import insight_x
    from hqbuddy.native import digest, save_json

    root = project.parent / "hqins_x"
    folder = root / "run_test"
    (folder / "hq_run").mkdir(parents=True, exist_ok=True)
    (folder / "hqins_run").mkdir(parents=True, exist_ok=True)
    (folder / "hbix_design.v").write_text("module counter_top; endmodule\n", encoding="utf-8")
    (folder / "hbix_debug.v").write_text("module hbix_debug; endmodule\n", encoding="utf-8")
    (folder / "hbix_debug.hqip").write_text("[General]\n", encoding="utf-8")
    (folder / "hqins_run" / "hq_srcfile.f").write_text(
        "\n".join(
            [
                str(project.parent / "top.v"),
                str(folder / "hbix_design.v"),
                str(folder / "hbix_debug.v"),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    bin_path = folder / "hq_run" / "design.bin"
    bin_path.write_bytes(BIT_STREAM)
    build_prj = folder / "hq_run" / "build.hqprj"
    build_prj.write_text(
        "PROJ_NAME=mini_counter\nOUT_DIR=hq_run\nFAMILY=SEAL\nDIE=SA5Z-30-D0\n"
        "PACKAGES=U324\nSPEEDS=8\nCONDITION=C\nTOP_MODULE=counter_top\n"
        f"FILE_TC={project.parent / 'clk.sdc'}\nFILE_PC={project.parent / 'pin.upc'}\n"
        f"FILE_SRC={folder / 'hbix_design.v'}\nFILE_SRC={folder / 'hbix_debug.v'}\n"
        "STEP_CURR=stateRunSynthesisBeginNeed\nSTEP_STATUS=\n",
        encoding="utf-8",
    )
    config = {
        "clock": "counter_top/clk",
        "period_ns": 40.0,
        "depth": 1024,
        "position": 128,
        "watch": {"count": "counter_top/count"},
        "drive": {},
    }
    key = insight_x.fingerprint(project, version, config)
    deps = insight_x.dependencies(folder)
    spec = {
        "clock": "counter_top/clk",
        "period_ns": 40.0,
        "depth": 1024,
        "position": 128,
        "probes": [
            {"alias": "count", "port": "probe_port_0", "width": 8, "role": "watch", "offset": 0}
        ],
        "inputs": 8,
        "outputs": 1,
    }
    manifest = {
        "kind": "insight_x",
        "build_id": "run_test",
        "project": str(project),
        "config": config,
        "spec": spec,
        "fingerprint": key,
        "tag": 1234,
        "dependencies": deps,
        "outputs": {
            "bin": str(bin_path),
            "bin_sha256": digest(bin_path),
            "timing": {"setup_met": True, "hold_met": True},
            "vla": {"module": "hbix_debug", "contract_sha256": digest(folder / "hbix_debug.hqip")},
        },
    }
    mpath = folder / "hq_run" / ".build_manifest.json"
    save_json(mpath, manifest)
    save_json(root / "config.json", config)
    save_json(root / "current.json", {"id": "run_test", "sha256": digest(mpath)})
    # vla.verify checks hbix_debug.hqip exists at folder root
    return root, folder, manifest


def test_insight_x_sweep_separate_best_and_export_only(tmp_path, opt_env):
    project = write_project(tmp_path / "p")
    version = {
        "name": "hqv3_xist_3.1.1_FT121726_win64",
        "semver": "3.1.1",
        "build": "FT121726",
        "hqfpga_path": "C:/fake/hqfpga.exe",
    }
    root, folder, manifest = _fake_insight_x_build(project, version)
    make_seed_success(opt_env)
    result = opt.run_seed_sweep(str(project), n=1, j=1, flow="insight_x")
    assert result["ok"] is True, result.get("error")
    assert result["summary"]["flow"] == "insight_x"
    assert result["handoff"] == "export_only"
    assert not (project.parent / "hq_opt" / "best").exists()
    assert (project.parent / "hq_opt" / "best_insight_x" / "manifest.json").is_file()
    # stale build is rejected before any task runs
    save_json = __import__("hqbuddy.native", fromlist=["save_json"]).save_json
    cfg = json.loads((root / "config.json").read_text(encoding="utf-8"))
    cfg["depth"] = 2048
    save_json(root / "config.json", cfg)
    with pytest.raises(opt.OptError) as exc:
        opt.run_seed_sweep(str(project), n=1, j=1, flow="insight_x")
    assert exc.value.code == "input_mismatch"


def test_seed_sweep_rejects_ins_and_ins_x_combination(tmp_path, opt_env, capsys):
    project = write_project(tmp_path / "p")
    rc = opt.command_seed_sweep(["-ins", "-ins_x", "--json", str(project)])
    obj = json.loads(capsys.readouterr().out)
    assert rc == 1 and obj["ok"] is False and obj["code"] == "invalid_args"
    assert not (project.parent / "hq_opt").exists()


def test_xpn_workspace_for_opt_best_has_no_nested_hq_xpn(tmp_path, opt_env, monkeypatch, capsys):
    project = write_project(tmp_path / "p")
    make_seed_success(opt_env)
    result = opt.run_seed_sweep(str(project), n=1, j=1)
    opt_root = Path(result["opt_root"])
    best_xpn = opt_root / "best" / "counter_top.xpn"
    assert best_xpn.is_file()
    assert xpnwork.root_for(best_xpn) == project.parent / "hq_xpn"
    assert (
        xpnwork.root_for(Path(result["run_dir"]) / "seed/seed1/counter_top.xpn")
        == project.parent / "hq_xpn"
    )
    # export --opt writes project-level hq_xpn and records provenance
    monkeypatch.setattr(
        xpn.launcher, "require_hqfpga_version", lambda: {"name": "hqv3_xist_3.1.1_FT121726_win64"}
    )
    xpn.run("-xpn", ["export", "--opt", "--no-open", "--json", str(project)])
    obj = json.loads(capsys.readouterr().out)
    assert obj["ok"] is True
    dest = Path(obj["result"]["xpn"])
    assert dest == project.parent / "hq_xpn" / "design_opt.xpn"
    assert not (opt_root / "best" / "hq_xpn").exists()
    origin = json.loads(
        (project.parent / "hq_xpn" / ".work" / "manifest.json").read_text(encoding="utf-8")
    )[str(dest)]["origin"]
    assert origin["run_id"] == result["run_id"]
    assert origin["task_id"] == "seed1"
    assert origin["xpn_sha256"] and origin["bin_sha256"]


def test_task_report_latest_ties_and_frequency_scope(tmp_path):
    old = tmp_path / "counter_top_slack.rpt"
    new = tmp_path / "final_ta.rpt"
    old.write_text(SLACK_TEXT)
    new.write_text(SLACK_TEXT.replace("37885.9 ps", "-12 ps"))
    os.utime(old, (100, 100))
    os.utime(new, (101, 101))
    task = str(tmp_path)
    assert opt._parse_timing(task, "counter_top", 102)["setup_ps"] == -12
    assert opt._parse_timing(task, "counter_top", 102.01) is None
    os.utime(old, (101, 101))
    assert opt._parse_timing(task, "counter_top") is None
    new.write_text("")
    assert opt._parse_timing(task, "counter_top") is None
    (tmp_path / "hq_tcl").mkdir()
    (tmp_path / "hq_tcl/fmax.rpt").write_text(FMAX_TEXT)
    freq = tmp_path / "fmax.rpt"
    freq.write_text(FMAX_TEXT.replace("473 MHz", "0.5 GHZ"))
    os.utime(freq, (100, 100))
    assert opt._parse_fmax(task, 101) == 500
    assert opt._parse_fmax(task, 101.01) is None
    alt = tmp_path / "pl_ta.rpt"
    alt.write_text(FMAX_TEXT)
    os.utime(alt, (100, 100))
    assert opt._parse_fmax(task) is None
