import json
import os
import time
from pathlib import Path

import pytest

from hqbuddy.soc import artifacts, preflight, presets
from hqbuddy.soc import build as build_mod
from hqbuddy.soc import merge as merge_mod
from hqbuddy.soc import project as project_mod
from hqbuddy.soc import runner as runner_mod
from hqbuddy.soc import tools as tools_mod
from hqbuddy.soc.errors import SocError


class FakeRunner:
    def __init__(self, project=None, control=None):
        self.project = project
        self.control = control if control is not None else {}
        self.calls = []

    def _write_log(self, log_path, text):
        if not log_path:
            return
        try:
            os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
            with open(log_path, "wb") as fh:
                fh.write((text + "\n").encode("utf-8", "replace"))
        except OSError:
            pass

    def run(
        self,
        argv,
        *,
        cwd=None,
        env=None,
        timeout=None,
        log_path=None,
        input_text=None,
        encoding=None,
        console=False,
    ):
        argv = [str(a) for a in argv]
        self.calls.append({"argv": argv, "cwd": cwd, "env": env, "timeout": timeout})
        name = os.path.basename(argv[0]).lower()
        text = ""
        rc = 0
        timed_out = False
        ctl = self.control

        def result():
            self._write_log(log_path, text)
            return runner_mod.RunResult(
                argv=argv,
                returncode=rc,
                stdout=text,
                stderr="",
                timed_out=timed_out,
                log_path=log_path,
            )

        if "-build" in argv and any("hqbuddy" in a.lower() for a in argv[:4]):
            if ctl.get("fpga_timeout"):
                timed_out = True
                return result()
            if ctl.get("fail_fpga"):
                rc = 1
                text = "fpga failed"
                return result()
            if not ctl.get("fpga_no_output"):
                prj = argv[argv.index("-build") + 1]
                stem = os.path.splitext(os.path.basename(prj))[0]
                out = os.path.join(os.path.dirname(prj), "hq_tcl", stem + ".bin")
                os.makedirs(os.path.dirname(out), exist_ok=True)
                seq = ctl.get("fpga_seq", 0) + 1
                ctl["fpga_seq"] = seq
                with open(out, "wb") as fh:
                    fh.write(b"FPGABIN" + bytes([seq & 0xFF]) + os.urandom(8))
            return result()
        if "-ipgen" in argv and any("hqbuddy" in a.lower() for a in argv[:4]):
            if ctl.get("fail_ipgen"):
                rc = 1
                text = "ipgen failed"
                return result()
            hqip = argv[argv.index("-ipgen") + 1]
            out = os.path.splitext(hqip)[0] + ".v"
            os.makedirs(os.path.dirname(out), exist_ok=True)
            seq = ctl.get("ipgen_seq", 0) + 1
            ctl["ipgen_seq"] = seq
            with open(out, "w", encoding="utf-8") as fh:
                fh.write(f"module xsIP_Tiny_SoC; endmodule // gen {seq}\n")
            return result()
        if name.startswith("make"):
            if ctl.get("mcu_timeout"):
                timed_out = True
                return result()
            if ctl.get("fail_mcu"):
                rc = 1
                text = "make failed"
                return result()
            if not ctl.get("mcu_no_output"):
                d = cwd or "."
                bdir = os.path.join(d, "build")
                os.makedirs(bdir, exist_ok=True)
                seq = ctl.get("mcu_seq", 0) + 1
                ctl["mcu_seq"] = seq
                content = (
                    b""
                    if ctl.get("mcu_empty")
                    else b"FIRMWARE" + bytes([seq & 0xFF]) + os.urandom(8)
                )
                open(os.path.join(bdir, "fw.bin"), "wb").write(content)
                open(os.path.join(bdir, "fw.elf"), "wb").write(b"ELF" + content)
                open(os.path.join(bdir, "fw.map"), "w", encoding="utf-8").write("map\n")
            return result()
        if name.startswith("cable"):
            if "--merge" in argv:
                if ctl.get("cable_timeout"):
                    timed_out = True
                    return result()
                if ctl.get("fail_cable"):
                    rc = 1
                    text = "Error : merge failed"
                    return result()
                if ctl.get("cable_outside"):
                    outside = ctl["cable_outside"]
                    os.makedirs(os.path.dirname(outside), exist_ok=True)
                    open(outside, "wb").write(b"OUTSIDE")
                    text = f"output bin file: {outside}"
                    return result()
                reported = ctl.get("cable_reported", "merged.bin")
                p = reported if os.path.isabs(reported) else os.path.join(cwd or ".", reported)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                content = b"" if ctl.get("cable_empty") else b"MERGEDIMAGE" + os.urandom(16)
                open(p, "wb").write(content)
                text = f"output bin file: {reported}"
                return result()
            rc = 0
            return result()
        return result()


def make_fake_state(tmp_path):
    return {
        "arm_version": "arm gcc fake 15.2.1",
        "riscv_version": "riscv gcc fake 15.2.0",
        "make_version": "GNU Make 4.4.1",
        "hq_version": "3.1.1 (FT122026)",
        "cable_version": "cable 7.7",
    }


def fake_checks(tmp_path, state=None, *, purpose="all"):
    state = state or make_fake_state(tmp_path)
    bin_dir = tmp_path / "fakebin"
    bin_dir.mkdir(exist_ok=True)
    names = {
        "arm": "arm-none-eabi-gcc.exe",
        "riscv": "riscv-none-elf-gcc.exe",
        "objcopy_arm": "arm-none-eabi-objcopy.exe",
        "objcopy_riscv": "riscv-none-elf-objcopy.exe",
        "make": "make.exe",
        "hqfpga": "hqfpga.exe",
        "cable": "cable.exe",
    }
    for fn in names.values():
        p = bin_dir / fn
        if not p.exists():
            p.write_bytes(b"fake")

    def base(cid, name, exe, version, **extra):
        d = {
            "id": cid,
            "name": name,
            "required": True,
            "ok": True,
            "status": "ok",
            "source": "managed",
            "path": str(bin_dir),
            "exe": str(bin_dir / exe),
            "version": version,
            "prefix": "",
            "objcopy": "",
            "reason": "",
            "fix": "",
            "recheck": "",
            "code": "",
        }
        d.update(extra)
        return d

    checks = {
        "arm": base(
            "arm",
            "arm-none-eabi-gcc",
            "arm-none-eabi-gcc.exe",
            state["arm_version"],
            prefix="arm-none-eabi-",
            bin_dir=str(bin_dir),
            objcopy=str(bin_dir / "arm-none-eabi-objcopy.exe"),
        ),
        "riscv": base(
            "riscv",
            "riscv-none-elf-gcc",
            "riscv-none-elf-gcc.exe",
            state["riscv_version"],
            prefix="riscv-none-elf-",
            bin_dir=str(bin_dir),
            objcopy=str(bin_dir / "riscv-none-elf-objcopy.exe"),
        ),
        "make": base("make", "GNU Make", "make.exe", state["make_version"], bin_dir=str(bin_dir)),
        "hqfpga_fpga": base(
            "hqfpga_fpga",
            "HqFpga implementation tool",
            "hqfpga.exe",
            state["hq_version"],
            hqfpga_root=str(tmp_path / "fakehq"),
            version_dict={"path": str(tmp_path / "fakehq"), "build": "FT122026", "semver": "3.1.1"},
        ),
        "hqfpga_merge": base(
            "hqfpga_merge",
            "HqFpga cable.exe",
            "cable.exe",
            state["cable_version"],
            hqfpga_root=str(tmp_path / "fakehq"),
        ),
    }
    if purpose in ("mcu",):
        return [checks["arm"], checks["make"]]
    if purpose in ("fpga",):
        return [checks["hqfpga_fpga"]]
    if purpose in ("merge",):
        return [checks["hqfpga_merge"]]
    result = [
        checks["hqfpga_fpga"],
        checks["arm"],
        checks["riscv"],
        checks["make"],
        checks["hqfpga_merge"],
    ]
    if purpose == "all_tiny":
        return result
    return result


def install_fake_preflight(monkeypatch, tmp_path, state=None):
    state = state or make_fake_state(tmp_path)
    monkeypatch.setattr(
        preflight,
        "collect_checks",
        lambda project, purpose="all", **kw: fake_checks(tmp_path, state, purpose=purpose),
    )
    monkeypatch.setattr(
        preflight,
        "require_checks",
        lambda project, purpose="all", **kw: fake_checks(tmp_path, state, purpose=purpose),
    )
    monkeypatch.setattr(
        tools_mod,
        "hqfpga_component",
        lambda cfg=None, purpose="fpga": {
            "ok": True,
            "exe": str(tmp_path / "fakebin" / ("hqfpga.exe" if purpose == "fpga" else "cable.exe")),
            "hqfpga_root": str(tmp_path / "fakehq"),
            "version": (state["cable_version"] if purpose == "merge" else state["hq_version"]),
            "version_dict": {
                "path": str(tmp_path / "fakehq"),
                "build": "FT122026",
                "semver": "3.1.1",
            },
            "path": str(tmp_path / "fakehq"),
            "status": "ok",
        },
    )
    return state


def new_arm_project(tmp_path, target="sa5z30", name="demo"):
    res = presets.create_project(name, target, "ex4_uart", parent_dir=str(tmp_path), cfg={})
    return project_mod.find_project(explicit=res["root"])


def test_a10_stage_order_failure_isolation_and_no_download(tmp_path, monkeypatch):
    install_fake_preflight(monkeypatch, tmp_path)
    project = new_arm_project(tmp_path)
    env_before = dict(os.environ)
    # fpga single stage: no make / cable
    ctl = {}
    r = FakeRunner(project, ctl)
    res = build_mod.run_build(project, "fpga", cfg={}, runner=r)
    assert res["ok"] and res["artifact"] == project.fpga_bin_path()
    assert any("-build" in c["argv"] for c in r.calls)
    assert not any(os.path.basename(c["argv"][0]).lower().startswith("make") for c in r.calls)
    assert not any("cable" in os.path.basename(c["argv"][0]).lower() for c in r.calls)
    # mcu single stage: no fpga CLI build, no merge
    r2 = FakeRunner(project, {})
    res2 = build_mod.run_build(project, "mcu", cfg={}, runner=r2)
    assert res2["ok"] and res2["artifact"] == project.mcu_bin_path()
    assert any(os.path.basename(c["argv"][0]).lower().startswith("make") for c in r2.calls)
    assert not any("-build" in c["argv"] for c in r2.calls)
    assert not any("cable" in os.path.basename(c["argv"][0]).lower() for c in r2.calls)
    # all: fpga -> mcu -> merge once
    r3 = FakeRunner(project, {})
    res3 = build_mod.run_build(project, "all", cfg={}, runner=r3)
    assert res3["ok"]
    seq = []
    for c in r3.calls:
        b = os.path.basename(c["argv"][0]).lower()
        if "-build" in c["argv"]:
            seq.append("fpga")
        elif b.startswith("make"):
            seq.append("mcu")
        elif b.startswith("cable"):
            seq.append("merge")
    assert seq == ["fpga", "mcu", "merge"]
    assert project.merged_bin_path() and os.path.isfile(project.merged_bin_path())
    assert dict(os.environ) == env_before
    # failure injection: fpga fails -> no make/cable
    for flag, expect_seq in (
        ("fail_fpga", ["-build"]),
        ("fail_mcu", ["-build", "make"]),
        ("fail_cable", ["-build", "make", "cable"]),
    ):
        r4 = FakeRunner(project, {flag: True})
        with pytest.raises(SocError) as ei:
            build_mod.run_build(project, "all", cfg={}, runner=r4)
        assert ei.value.exit_code in (4, 6)
        kinds = []
        for c in r4.calls:
            b = os.path.basename(c["argv"][0]).lower()
            if "-build" in c["argv"]:
                kinds.append("-build")
            elif b.startswith("make"):
                kinds.append("make")
            elif b.startswith("cable"):
                kinds.append("cable")
        assert kinds == expect_seq, (flag, kinds)
    # timeout returns 6 and restores previous successful artifact
    old = open(project.fpga_bin_path(), "rb").read()
    r5 = FakeRunner(project, {"fpga_timeout": True})
    with pytest.raises(SocError) as ei:
        build_mod.run_build(project, "fpga", cfg={}, runner=r5)
    assert ei.value.exit_code == 6
    assert open(project.fpga_bin_path(), "rb").read() == old


def test_a11_no_latest_bin_guessing_and_failure_preserves_success(tmp_path, monkeypatch):
    state = install_fake_preflight(monkeypatch, tmp_path)
    project = new_arm_project(tmp_path)
    r = FakeRunner(project, {})
    build_mod.run_build(project, "all", cfg={}, runner=r)
    fpga_bin = project.fpga_bin_path()
    mcu_bin = project.mcu_bin_path()
    merged = project.merged_bin_path()
    fpga_sha = artifacts.sha256_file(fpga_bin)
    mcu_sha = artifacts.sha256_file(mcu_bin)
    merged_sha = artifacts.sha256_file(merged)
    # place a newer wrong BIN elsewhere
    hq_tcl = os.path.dirname(fpga_bin)
    wrong = os.path.join(hq_tcl, "newest_wrong.bin")
    open(wrong, "wb").write(b"WRONG-NEWER-BIN")
    now = time.time() + 1000
    os.utime(wrong, (now, now))
    # fake tool returns 0 but leaves pre-existing artifact untouched -> must fail
    with pytest.raises(SocError) as ei:
        build_mod.run_build(
            project, "fpga", cfg={}, runner=FakeRunner(project, {"fpga_no_output": True})
        )
    assert ei.value.code == "ARTIFACT_INVALID" and ei.value.exit_code == 4
    assert artifacts.sha256_file(fpga_bin) == fpga_sha
    assert not open(fpga_bin, "rb").read().startswith(b"WRONG")
    # status distinguishes failure from preserved last success
    st = build_mod.collect_stage_status(project, cfg={}, runner=FakeRunner(project, {}))
    assert st["fpga"]["status"] == "failed"
    assert st["fpga"]["last_success"]["artifacts"][0]["sha256"] == fpga_sha
    # empty mcu artifact -> fail, previous success preserved
    with pytest.raises(SocError) as ei:
        build_mod.run_build(project, "mcu", cfg={}, runner=FakeRunner(project, {"mcu_empty": True}))
    assert ei.value.code == "ARTIFACT_INVALID"
    assert artifacts.sha256_file(mcu_bin) == mcu_sha
    # automatic merge refuses to run while latest stages are failed, old merged preserved
    with pytest.raises(SocError) as ei:
        merge_mod.perform_merge(
            project,
            cfg={},
            runner=FakeRunner(project, {"fail_cable": True}),
            checks_override=fake_checks(tmp_path, state, purpose="all"),
        )
    assert ei.value.code in ("ARTIFACT_STALE", "MERGE_FAILED")
    assert artifacts.sha256_file(merged) == merged_sha
    # rebuild success, then failed cable merge also preserves old merged file
    build_mod.run_build(project, "all", cfg={}, runner=FakeRunner(project, {}))
    merged2 = artifacts.sha256_file(merged)
    with pytest.raises(SocError) as ei:
        merge_mod.perform_merge(
            project,
            cfg={},
            runner=FakeRunner(project, {"fail_cable": True}),
            checks_override=fake_checks(tmp_path, state, purpose="all"),
        )
    assert ei.value.code == "MERGE_FAILED", (ei.value.code, ei.value.message)
    assert artifacts.sha256_file(merged) == merged2


def test_a12_freshness_invalidation_and_merge_refusal(tmp_path, monkeypatch):
    state = install_fake_preflight(monkeypatch, tmp_path)
    project = new_arm_project(tmp_path)
    r = FakeRunner(project, {})
    build_mod.run_build(project, "all", cfg={}, runner=r)
    st = build_mod.collect_stage_status(project, cfg={}, runner=r)
    assert (
        st["fpga"]["status"] == "ok"
        and st["mcu"]["status"] == "ok"
        and st["merge"]["status"] == "ok"
    ), (
        st["fpga"].get("reason"),
        st["mcu"].get("reason"),
        st["merge"].get("reason"),
        st["merge"].get("latest"),
    )

    def expect_stale(modify, restore, stages, reason_word=None):
        modify()
        s = build_mod.collect_stage_status(project, cfg={}, runner=FakeRunner(project, {}))
        for stage in stages:
            assert s[stage]["status"] == "stale", (stage, s[stage])
            if reason_word:
                assert reason_word in (s[stage].get("reason") or "")
        with pytest.raises(SocError) as ei:
            merge_mod.perform_merge(project, cfg={}, runner=FakeRunner(project, {}))
        assert ei.value.code == "ARTIFACT_STALE"
        restore()

    hdr = Path(project.mcu_dir) / "User" / "uart.h"
    orig = hdr.read_bytes()
    expect_stale(
        lambda: hdr.write_bytes(orig + b"\n/* changed */\n"),
        lambda: hdr.write_bytes(orig),
        ["mcu", "merge"],
    )
    ldr = Path(project.mcu_dir) / "linker.ld"
    orig = ldr.read_bytes()
    expect_stale(
        lambda: ldr.write_bytes(orig + b"\n/* c */\n"),
        lambda: ldr.write_bytes(orig),
        ["mcu", "merge"],
    )
    rtl = Path(project.fpga_dir) / "rtl" / "top" / "demo_top.v"
    orig = rtl.read_bytes()
    expect_stale(
        lambda: rtl.write_bytes(orig + b"\n// c\n"),
        lambda: rtl.write_bytes(orig),
        ["fpga", "merge"],
    )
    upc = Path(project.fpga_dir) / "constrain" / "30k_uart.upc"
    orig = upc.read_bytes()
    expect_stale(
        lambda: upc.write_bytes(orig + b"\n# c\n"), lambda: upc.write_bytes(orig), ["fpga", "merge"]
    )
    # modifying produced BIN contents invalidates
    fb = project.fpga_bin_path()
    orig = open(fb, "rb").read()
    expect_stale(
        lambda: open(fb, "wb").write(orig + b"X"),
        lambda: open(fb, "wb").write(orig),
        ["fpga", "merge"],
    )
    # tool version change invalidates
    state["arm_version"] = "arm gcc fake 99.0"
    s = build_mod.collect_stage_status(project, cfg={}, runner=FakeRunner(project, {}))
    assert s["mcu"]["status"] == "stale"
    state["arm_version"] = "arm gcc fake 15.2.1"
    state["cable_version"] = "cable 99"
    s = build_mod.collect_stage_status(project, cfg={}, runner=FakeRunner(project, {}))
    assert s["merge"]["status"] == "stale"
    state["cable_version"] = "cable 7.7"


def test_a13_merge_error_cases_and_output(tmp_path, monkeypatch):
    state = install_fake_preflight(monkeypatch, tmp_path)
    project = new_arm_project(tmp_path)
    fpga = tmp_path / "fpga.bin"
    fpga.write_bytes(b"FPGA" * 10)
    fw = tmp_path / "fw.bin"
    fw.write_bytes(b"FW" * 10)
    checks = fake_checks(tmp_path, state, purpose="all")
    # single input rejected
    r = FakeRunner(project, {})
    with pytest.raises(SocError) as ei:
        merge_mod.perform_merge(
            project, fpga_file=str(fpga), cfg={}, runner=r, checks_override=checks
        )
    assert ei.value.code == "BAD_ARGUMENT" and not r.calls
    # invalid remap rejected
    with pytest.raises(SocError) as ei:
        merge_mod.perform_merge(
            project,
            fpga_file=str(fpga),
            fw_file=str(fw),
            remap="999",
            cfg={},
            runner=FakeRunner(project, {}),
            checks_override=checks,
        )
    assert ei.value.code == "BAD_REMAP"
    for flag, code, exitc in (
        ("fail_cable", "MERGE_FAILED", 4),
        ("cable_timeout", "TIMEOUT", 6),
        ("cable_empty", "MERGE_FAILED", 4),
    ):
        out = tmp_path / f"out_{flag}.bin"
        out.write_bytes(b"OLD")
        with pytest.raises(SocError) as ei:
            merge_mod.perform_merge(
                project,
                fpga_file=str(fpga),
                fw_file=str(fw),
                output=str(out),
                cfg={},
                runner=FakeRunner(project, {flag: True}),
                checks_override=checks,
            )
        assert ei.value.exit_code == exitc and ei.value.code == code
        assert out.read_bytes() == b"OLD"
    # outside reported path rejected and external file not moved
    outside = tmp_path / "outside" / "evil.bin"
    out = tmp_path / "out_outside.bin"
    out.write_bytes(b"OLD")
    with pytest.raises(SocError) as ei:
        merge_mod.perform_merge(
            project,
            fpga_file=str(fpga),
            fw_file=str(fw),
            output=str(out),
            cfg={},
            runner=FakeRunner(project, {"cable_outside": str(outside)}),
            checks_override=checks,
        )
    assert ei.value.code == "MERGE_FAILED"
    assert outside.read_bytes() == b"OUTSIDE"  # not moved
    assert out.read_bytes() == b"OLD"
    # success with -o and log digest lines, external marker warning
    out = tmp_path / "custom" / "merged.bin"
    res = merge_mod.perform_merge(
        project,
        fpga_file=str(fpga),
        fw_file=str(fw),
        output=str(out),
        remap="001",
        cfg={},
        runner=FakeRunner(project, {}),
        checks_override=checks,
    )
    assert res["ok"] and res["external"] is True and res["verified"] is False
    assert res["warnings"] and out.is_file() and out.stat().st_size > 0
    log_text = open(res["log"], encoding="utf-8", errors="replace").read()
    assert "fpga_sha256=" in log_text and "fw_sha256=" in log_text
    assert "output_sha256=" in log_text
    assert res["sha256"] == artifacts.sha256_file(out)


def test_a14_locking_timeout_stale_recovery_and_special_paths(tmp_path, monkeypatch):
    install_fake_preflight(monkeypatch, tmp_path)
    parent = tmp_path / bytes.fromhex("e590abe7a9bae6a0bc2028e68bace58fb72920e4b8ade69687").decode(
        "utf-8"
    )  # Chinese dir name with spaces and parentheses
    parent.mkdir()
    project = new_arm_project(parent, name="demo")
    # lock held -> second acquire times out with 6
    lock = artifacts.ProjectLock(project, timeout=0.3)
    lock.acquire()
    try:
        t0 = time.time()
        with pytest.raises(SocError) as ei:
            artifacts.ProjectLock(project, timeout=0.3).acquire()
        assert ei.value.exit_code == 6 and ei.value.code == "TIMEOUT"
        assert time.time() - t0 < 5
    finally:
        lock.__exit__(None, None, None)
    # recoverable after release
    build_mod.run_build(project, "mcu", cfg={}, runner=FakeRunner(project, {}))
    # stale lock from a dead pid is reclaimed
    lock_dir = Path(project.state_dir) / ".lock"
    lock_dir.mkdir(parents=True, exist_ok=True)
    (lock_dir / "owner.json").write_text(
        json.dumps({"pid": 999999, "time": time.time()}), encoding="utf-8"
    )
    build_mod.run_build(project, "mcu", cfg={}, runner=FakeRunner(project, {}))
    assert not lock_dir.exists()
    # separate projects do not block each other
    project2 = new_arm_project(parent, name="demo2")
    l1 = artifacts.ProjectLock(project, timeout=0.2).acquire()
    try:
        l2 = artifacts.ProjectLock(project2, timeout=0.2).acquire()
        l2.__exit__(None, None, None)
    finally:
        l1.__exit__(None, None, None)
