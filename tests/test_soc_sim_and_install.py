import hashlib
import os
from pathlib import Path

import pytest
from soc_test_utils import isolated_env, minimal_sk7z_zip, run_soc

from hqbuddy.soc import preflight, presets, sim_arm, simenv, targets, toolchain
from hqbuddy.soc import project as project_mod
from hqbuddy.soc import runner as runner_mod
from hqbuddy.soc import tools as tools_mod
from hqbuddy.soc.errors import SocError

TRACE_OK = "TRACE 0 1\nRESET_RELEASE 200\nCLOCK_EDGES 5020\nTX_FINAL 1\nTB_END 201000\n"
VSIM_OK = (
    "# ** Warning: fake warning preserved\n"
    "# SIM_DONE t=201000 clock_edges=5020 reset_released=1 tx=1\n"
    "# Errors: 0, Warnings: 1\n"
)


class FakeSimRunner:
    def __init__(self, *, trace=TRACE_OK, logs=None, rcs=None, timed_out=None):
        self.trace = trace
        self.logs = logs or {}
        self.rcs = rcs or {}
        self.timed_out = timed_out or set()
        self.calls = []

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
        if name.endswith(".exe"):
            name = name[:-4]
        if name.endswith(".cmd"):
            name = name[:-4]
        text = self.logs.get(name, "")
        if name == "vsim" and self.trace is not None and cwd:
            with open(
                os.path.join(cwd, "uart_trace.txt"), "w", encoding="utf-8", newline="\n"
            ) as fh:
                fh.write(self.trace)
        if log_path:
            try:
                os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
                with open(log_path, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(text + "\n")
            except OSError:
                pass
        return runner_mod.RunResult(
            argv=argv,
            returncode=int(self.rcs.get(name, 0)),
            stdout=text,
            stderr="",
            timed_out=name in self.timed_out,
            log_path=log_path,
        )


def make_sk7z_project(tmp_path):
    parent = tmp_path / bytes.fromhex("70726f6a20706172656e742028e6b58be8af9529").decode(
        "utf-8"
    )  # Chinese path suffix in parentheses
    parent.mkdir()
    zpath = minimal_sk7z_zip(tmp_path / "demo.zip")
    res = presets.create_project(
        "demo", "sk7z80", "ex4_uart", parent_dir=str(parent), demo=str(zpath), cfg={}
    )
    return project_mod.find_project(explicit=res["root"])


def fake_modelsim_env(tmp_path):
    ms_root = tmp_path / "fake_ms"
    (ms_root / "win64").mkdir(parents=True, exist_ok=True)
    (ms_root / "modelsim.ini").write_text(
        "[Library]\nXiST_SHARK = $MODEL_TECH/../XiST_SHARK\n", encoding="utf-8"
    )
    bin_dir = ms_root / "win64"
    tools_map = {}
    for t in ("vlib", "vmap", "vlog", "vopt", "vsim"):
        p = bin_dir / (t + ".exe")
        p.write_bytes(b"fake")
        tools_map[t] = str(p)
    ms = {
        "ok": True,
        "status": "ok",
        "source": "path",
        "path": str(ms_root),
        "exe": tools_map["vsim"],
        "bin_dir": str(bin_dir),
        "version": "2020.4",
        "tools": tools_map,
    }
    hq_root = tmp_path / "fake_hq"
    (hq_root / "build" / "common" / "sim" / "verilog" / "XIST" / "shark").mkdir(
        parents=True, exist_ok=True
    )
    (hq_root / "xsSTAR.vp").write_bytes(b"encrypted-model")
    model = {
        "ok": True,
        "path": str(hq_root / "xsSTAR.vp"),
        "sha256": "abc123",
        "family": "shark",
        "models": {"xsSTAR.vp": {"sha256": "abc123"}},
    }
    return ms, model, hq_root


def patch_sim_deps(monkeypatch, tmp_path, ms, model, hq_root):
    monkeypatch.setattr(sim_arm.preflight, "require_checks", lambda *a, **k: [])
    monkeypatch.setattr(sim_arm.simenv_mod, "resolve_modelsim", lambda *a, **k: dict(ms))
    monkeypatch.setattr(sim_arm.simenv_mod, "model_info", lambda *a, **k: dict(model))
    monkeypatch.setattr(
        sim_arm.tools_mod,
        "hqfpga_component",
        lambda *a, **k: {
            "ok": True,
            "exe": str(tmp_path / "fake_hq.exe"),
            "hqfpga_root": str(hq_root),
            "version_dict": {"path": str(hq_root)},
            "status": "ok",
        },
    )


def test_a15_simlib_classification_and_sim_errors(tmp_path, monkeypatch):
    # missing mapping / missing dir / missing record via real resolver
    root = tmp_path / "ms"
    (root / "win64").mkdir(parents=True)
    (root / "modelsim.ini").write_text("[Library]\n", encoding="utf-8")
    r = simenv.resolve_simlib(str(root), "shark")
    assert not r["ok"] and r["reason_code"] == "SIMLIB_MISSING" and "mapping" in r["message"]
    (root / "modelsim.ini").write_text(
        "[Library]\nXiST_SHARK = $MODEL_TECH/../XiST_SHARK\n", encoding="utf-8"
    )
    r = simenv.resolve_simlib(str(root), "shark")
    assert not r["ok"] and "directory does not" in r["message"]
    (root / "XiST_SHARK").mkdir()
    (root / "XiST_SHARK" / "dummy").write_text("x", encoding="utf-8")
    r = simenv.resolve_simlib(str(root), "shark")
    assert not r["ok"] and "compile record" in r["message"]
    (root / "XiST_SHARK" / simenv.SIMLIB_RECORD).write_text(
        '{"library":"XiST_SHARK","family":{"shark":{"models":{"xsSTAR.vp":{"sha256":"abc"}}}}}',
        encoding="utf-8",
    )
    r = simenv.resolve_simlib(str(root), "shark")
    assert r["ok"]

    # stale record mismatch is flagged by shared preflight
    project = make_sk7z_project(tmp_path)
    fake_ms, fake_model, fake_hq = fake_modelsim_env(tmp_path)
    monkeypatch.setattr(preflight.simenv_mod, "resolve_modelsim", lambda *a, **k: fake_ms)
    monkeypatch.setattr(preflight.simenv_mod, "model_info", lambda *a, **k: fake_model)
    monkeypatch.setattr(
        preflight.tools_mod,
        "hqfpga_component",
        lambda *a, **k: {
            "ok": True,
            "hqfpga_root": str(fake_hq),
            "exe": str(fake_hq / "hqfpga.exe"),
        },
    )
    stale_lib = {
        "ok": True,
        "path": str(root / "XiST_SHARK"),
        "message": "",
        "record": {
            "library": "XiST_SHARK",
            "compiled_at": "t",
            "modelsim_version": "2020.4",
            "family": {"shark": {"models": {"xsSTAR.vp": {"sha256": "DIFFERENT"}}}},
        },
    }
    monkeypatch.setattr(preflight.simenv_mod, "resolve_simlib", lambda *a, **k: stale_lib)
    checks = preflight.collect_checks(project, "smoke")
    simlib = next(c for c in checks if c["id"] == "simlib")
    assert not simlib["ok"] and simlib["code"] == "SIMLIB_MISSING"
    assert "differs" in simlib["reason"] or "stale" in simlib["reason"]

    # runner-side errors: license / compile / opt failures (classification)
    for logs, rc_expect, code_expect in (
        ({"vlog": "** Error: (vsim-...) Unable to checkout license"}, 3, "LICENSE_UNAVAILABLE"),
        ({"vlog": "** Error: syntax error"}, 4, "TOOL_FAILED"),
        ({"vopt": "** Error: vopt failed"}, 4, "TOOL_FAILED"),
    ):
        patch_sim_deps(monkeypatch, tmp_path, fake_ms, fake_model, fake_hq)
        fr = FakeSimRunner(logs=logs, trace=None)
        with pytest.raises(SocError) as ei:
            sim_arm.run_star_sim(
                project, mode="smoke", time_str="201us", timeout=30, cfg={}, runner=fr
            )
        assert ei.value.exit_code == rc_expect and ei.value.code == code_expect, (logs, ei.value)

    # model inside project rejected as untrusted
    patch_sim_deps(monkeypatch, tmp_path, fake_ms, fake_model, fake_hq)
    inside_model = Path(project.root) / "xsSTAR.vp"
    inside_model.write_bytes(b"fake")
    bad_model = dict(fake_model)
    bad_model["path"] = str(inside_model)
    monkeypatch.setattr(sim_arm.simenv_mod, "model_info", lambda *a, **k: bad_model)
    with pytest.raises(SocError) as ei:
        sim_arm.run_star_sim(
            project, mode="smoke", time_str="201us", timeout=30, cfg={}, runner=FakeSimRunner()
        )
    assert ei.value.code == "MODEL_UNTRUSTED"
    # --core-rtl unknown option via CLI
    env = isolated_env(tmp_path / "env" / "appdata", tmp_path / "env" / "home")
    rc, out, err, d = run_soc(
        ["sim", "--project", str(project.root), "--core-rtl", "xsSTAR.v", "--json"],
        tmp_path,
        env,
        json_mode=True,
    )
    assert rc == 2 and d["code"] == "BAD_ARGUMENT"


def test_a16_a17_smoke_evidence_warnings_and_failure_modes(tmp_path, monkeypatch):
    project = make_sk7z_project(tmp_path)
    fake_ms, fake_model, fake_hq = fake_modelsim_env(tmp_path)
    # trap same-name work unit inside project must not be used
    trap = Path(project.root) / "work"
    trap.mkdir()
    (trap / "xsSTAR").write_text("trap", encoding="utf-8")
    patch_sim_deps(monkeypatch, tmp_path, fake_ms, fake_model, fake_hq)
    fr = FakeSimRunner(logs={"vsim": VSIM_OK})
    res = sim_arm.run_star_sim(
        project, mode="smoke", time_str="201us", timeout=30, cfg={}, runner=fr
    )
    assert res["ok"] is True and res["smoke_pass"] is True
    assert res["firmware_verified"] is False and res["timing_checked"] is False
    assert res["clock_edges"] == 5020 and res["tx_final"] == "1"
    assert res["reset_release_ns"] == 200 and res["tb_end_ns"] == 201000
    assert res["model"]["sha256"] == "abc123" and res["model"]["library"] == "XiST_SHARK"
    assert any("fake warning preserved" in w for w in res["warnings"])
    assert res["adapted_wrapper"]["source_unchanged"] is True
    assert res["adapted_wrapper"]["changed"] is True
    # all ModelSim steps run in temp work dir, never project work
    for c in fr.calls:
        assert Path(c["cwd"]).resolve() != trap.resolve()
        assert "arm_sim_runs" in str(c["cwd"]).lower()
    vsim_call = next(c for c in fr.calls if "vsim" in os.path.basename(c["argv"][0]).lower())
    assert "+notimingchecks" in vsim_call["argv"]
    vopt_call = next(c for c in fr.calls if "vopt" in os.path.basename(c["argv"][0]).lower())
    assert "XiST_SHARK" in vopt_call["argv"]
    # adapted wrapper/TB/logs are kept and valid
    for k in ("vlog_wrapper", "vopt", "vsim", "trace", "manifest"):
        assert os.path.isfile(res["simlog"][k]), (k, res["simlog"][k])
    assert os.path.isfile(
        res["adapted_wrapper"]
        and os.path.join(os.path.dirname(res["log"]), "xsIP_STAR_Processor_adapted.v")
    )
    # A17 failure modes
    cases = [
        ({"logs": {"vsim": "# ** Fatal: assertion"}}, "TOOL_FAILED", 4),
        ({"logs": {"vsim": "# ** Error: early error"}}, "TOOL_FAILED", 4),
        ({"logs": {"vsim": "# no end marker here"}}, "ASSERTION_FAILED", 5),
        (
            {"logs": {"vsim": VSIM_OK}, "trace": TRACE_OK.replace("RESET_RELEASE 200\n", "")},
            "ASSERTION_FAILED",
            5,
        ),
        (
            {"logs": {"vsim": VSIM_OK}, "trace": TRACE_OK.replace("TX_FINAL 1", "TX_FINAL x")},
            "ASSERTION_FAILED",
            5,
        ),
        (
            {"logs": {"vsim": VSIM_OK}, "trace": TRACE_OK.replace("TB_END 201000", "TB_END 1000")},
            "ASSERTION_FAILED",
            5,
        ),
    ]
    for ctx, code, exitc in cases:
        patch_sim_deps(monkeypatch, tmp_path, fake_ms, fake_model, fake_hq)
        with pytest.raises(SocError) as ei:
            sim_arm.run_star_sim(
                project,
                mode="smoke",
                time_str="201us",
                timeout=30,
                cfg={},
                runner=FakeSimRunner(**ctx),
            )
        assert ei.value.code == code and ei.value.exit_code == exitc, (
            ctx,
            ei.value.code,
            ei.value.message,
        )
    # custom TB must follow protocol, cannot pass by arbitrary printed expected text
    fake_tb = tmp_path / "fake_tb.v"
    fake_tb.write_text(
        'module tb_star; initial begin $display("SIM_DONE tx=1"); '
        '$display("UART demo ready"); end endmodule\n',
        encoding="utf-8",
    )
    patch_sim_deps(monkeypatch, tmp_path, fake_ms, fake_model, fake_hq)
    fr2 = FakeSimRunner(logs={"vsim": VSIM_OK}, trace=None)
    with pytest.raises(SocError) as ei:
        sim_arm.run_star_sim(
            project,
            mode="smoke",
            tb_path=str(fake_tb),
            time_str="201us",
            timeout=30,
            cfg={},
            runner=fr2,
        )
    assert ei.value.code == "ASSERTION_FAILED"


def test_a18_firmware_validation_and_preload_unavailable(tmp_path, monkeypatch):
    spec = targets.get_target("sk7z80")

    def img(msp=0x20020000, reset=0x101, size=0x200, fill=b"\x00"):
        b = bytearray(fill * size)
        b[0:4] = msp.to_bytes(4, "little")
        b[4:8] = reset.to_bytes(4, "little")
        return bytes(b)

    # legal image incl. stack-top boundary
    info = sim_arm.validate_firmware(img(msp=0x20020000), spec, path="a.bin")
    assert info["msp"] == "0x20020000" and info["reset_vector"] == "0x00000101"
    assert sim_arm.validate_firmware(img(reset=0x11), spec)["size"] == 0x200
    bad_cases = [
        (b"", "ARTIFACT_INVALID"),
        (img(msp=0x20020001), "ARTIFACT_INVALID"),  # unaligned MSP
        (img(msp=0x30000000), "ARTIFACT_INVALID"),  # outside IRAM
        (img(reset=0x100), "ARTIFACT_INVALID"),  # even reset vector
        (img(reset=0x20020001), "ARTIFACT_INVALID"),  # reset outside IROM
        (img(size=spec.irom.size + 16), "ARTIFACT_INVALID"),  # oversize
        (b":10000000" + b"00" * 8 + b"\n:00000001FF\n", "BAD_FORMAT"),
        (b"deadbeef\n" * 8, "BAD_FORMAT"),
        (
            img(reset=0x101, size=8),
            "ARTIFACT_INVALID",
        ),  # reset beyond image? size 8 covers addr 0x101? yes beyond len
    ]
    for data, code in bad_cases:
        with pytest.raises(SocError) as ei:
            sim_arm.validate_firmware(data, spec)
        assert ei.value.code == code, (code, ei.value.code, ei.value.message)
    # firmware mode: bad input fails before preload; valid input -> PRELOAD_UNAVAILABLE exit 3, no smoke
    project = make_sk7z_project(tmp_path)
    fake_ms, fake_model, fake_hq = fake_modelsim_env(tmp_path)
    patch_sim_deps(monkeypatch, tmp_path, fake_ms, fake_model, fake_hq)
    monkeypatch.setattr(
        sim_arm,
        "preload_capability",
        lambda **kw: {
            "available": False,
            "code": "PRELOAD_UNAVAILABLE",
            "message": "current model does not provide a verifiable preload interface",
            "model": str(fake_hq / "xsSTAR.vp"),
        },
    )
    fw = tmp_path / "fw.bin"
    fw.write_bytes(img())
    fr = FakeSimRunner()
    with pytest.raises(SocError) as ei:
        sim_arm.run_star_sim(
            project,
            mode="firmware",
            fw_path=str(fw),
            expect="UART demo ready",
            time_str="20ms",
            timeout=30,
            cfg={},
            runner=fr,
        )
    assert ei.value.exit_code == 3 and ei.value.code == "PRELOAD_UNAVAILABLE"
    assert ei.value.next and "smoke" in ei.value.next
    assert fr.calls == []  # no simulation run / no downgrade to smoke success
    # bad fw rejected deterministically before preload check
    bad = tmp_path / "bad.bin"
    bad.write_bytes(b"")
    with pytest.raises(SocError) as ei:
        sim_arm.run_star_sim(
            project,
            mode="firmware",
            fw_path=str(bad),
            expect="UART demo ready",
            time_str="20ms",
            timeout=30,
            cfg={},
            runner=FakeSimRunner(),
        )
    assert ei.value.code == "ARTIFACT_INVALID"
    # smoke forbids --fw/--expect
    with pytest.raises(SocError) as ei:
        sim_arm.run_star_sim(
            project,
            mode="smoke",
            fw_path=str(fw),
            time_str="201us",
            timeout=30,
            cfg={},
            runner=FakeSimRunner(),
        )
    assert ei.value.code == "BAD_ARGUMENT"


def test_public_sram_bist_capability_is_hash_gated(tmp_path, monkeypatch):
    model = tmp_path / "xsSTAR.vp"
    model.write_bytes(b"fake-model")
    actual_hash = hashlib.sha256(b"fake-model").hexdigest()
    cap = sim_arm.sram_bist_capability(str(model))
    assert cap["available"] is False
    assert cap["verified_model_sha256"] == sim_arm.VERIFIED_BIST_MODEL_SHA256
    assert cap["model_sha256"] == actual_hash
    assert "16 KiB SRAM0" in cap["scope"]
    assert "dedicated harness" in cap["scope"]

    missing = sim_arm.sram_bist_capability(str(tmp_path / "missing.vp"))
    assert missing["available"] is False and missing["model_sha256"] == ""
    directory = tmp_path / "model_dir"
    directory.mkdir()
    assert sim_arm.sram_bist_capability(str(directory))["available"] is False

    real_open = open

    def deny_model(path, *args, **kwargs):
        if os.fspath(path) == str(model):
            raise PermissionError(13, "denied")
        return real_open(path, *args, **kwargs)

    with monkeypatch.context() as patch_ctx:
        patch_ctx.setattr("builtins.open", deny_model)
        assert sim_arm._file_sha256(str(model)) == ""
        unreadable = sim_arm.sram_bist_capability(str(model))
        assert unreadable["available"] is False and unreadable["model_sha256"] == ""

    monkeypatch.setattr(sim_arm, "_file_sha256", lambda path: sim_arm.VERIFIED_BIST_MODEL_SHA256)
    cap = sim_arm.sram_bist_capability(str(model))
    assert cap["available"] is True
    assert cap["model_sha256"] == sim_arm.VERIFIED_BIST_MODEL_SHA256
    assert "does not provide" in cap["scope"]
    # Generic firmware mode remains deliberately gated despite the scoped BIST experiment.
    assert sim_arm.PRELOAD_EXPERIMENT["status"] == "unavailable"
    assert "SRAM0" in sim_arm.PRELOAD_EXPERIMENT["summary"]


def test_preload_capability_reports_scoped_bist_without_generic_preload(tmp_path, monkeypatch):
    hq_root = tmp_path / "hq"
    model = hq_root / "build/common/sim/verilog/XIST/shark/xsSTAR.vp"
    model.parent.mkdir(parents=True)
    model.write_bytes(b"fake-model")
    monkeypatch.setattr(sim_arm.tools_mod, "resolve_hqfpga", lambda cfg: {"path": str(hq_root)})

    changed = sim_arm.preload_capability(cfg={})
    assert changed["available"] is False
    assert changed["code"] == "PRELOAD_UNAVAILABLE"
    assert changed["public_sram_bist"]["available"] is False
    assert "SRAM0" not in changed["message"]
    assert changed["experiment"]["status"] == "unavailable"

    model.unlink()
    missing = sim_arm.preload_capability(cfg={})
    assert missing["available"] is False
    assert missing["public_sram_bist"]["available"] is False
    assert missing["model"] == "" and missing["public_sram_bist"]["model_sha256"] == ""

    model.write_bytes(b"fake-model")
    monkeypatch.setattr(sim_arm, "_file_sha256", lambda path: sim_arm.VERIFIED_BIST_MODEL_SHA256)
    verified = sim_arm.preload_capability(cfg={})
    assert verified["available"] is False
    assert verified["code"] == "PRELOAD_UNAVAILABLE"
    assert verified["public_sram_bist"]["available"] is True
    assert verified["public_sram_bist"]["verified_model_sha256"] == (
        sim_arm.VERIFIED_BIST_MODEL_SHA256
    )
    assert "16 KiB SRAM0" in verified["public_sram_bist"]["scope"]
    assert "generic IROM" in verified["message"] and "SRAM0" in verified["message"]
    assert verified["experiment"]["status"] == "unavailable"


def test_verified_bist_does_not_enable_firmware_or_downgrade_smoke(tmp_path, monkeypatch):
    project = make_sk7z_project(tmp_path)
    fake_ms, fake_model, fake_hq = fake_modelsim_env(tmp_path)
    patch_sim_deps(monkeypatch, tmp_path, fake_ms, fake_model, fake_hq)
    model = fake_hq / "build/common/sim/verilog/XIST/shark/xsSTAR.vp"
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_bytes(b"fake-model")
    monkeypatch.setattr(sim_arm.tools_mod, "resolve_hqfpga", lambda cfg: {"path": str(fake_hq)})
    monkeypatch.setattr(sim_arm, "_file_sha256", lambda path: sim_arm.VERIFIED_BIST_MODEL_SHA256)
    image = bytearray(b"\x00" * 0x200)
    image[0:4] = (0x20020000).to_bytes(4, "little")
    image[4:8] = (0x101).to_bytes(4, "little")
    fw = tmp_path / "fw.bin"
    fw.write_bytes(bytes(image))

    fr = FakeSimRunner()
    with pytest.raises(SocError) as ei:
        sim_arm.run_star_sim(
            project,
            mode="firmware",
            fw_path=str(fw),
            expect="UART demo ready",
            time_str="20ms",
            timeout=30,
            cfg={},
            runner=fr,
        )
    assert ei.value.exit_code == 3 and ei.value.code == "PRELOAD_UNAVAILABLE"
    assert ei.value.details["preload"]["public_sram_bist"]["available"] is True
    assert "SRAM0" in ei.value.message
    assert fr.calls == []

    smoke_runner = FakeSimRunner(logs={"vsim": VSIM_OK})
    res = sim_arm.run_star_sim(
        project,
        mode="smoke",
        time_str="201us",
        timeout=30,
        cfg={},
        runner=smoke_runner,
    )
    assert res["ok"] is True and res["smoke_pass"] is True
    assert res["firmware_verified"] is False and res["timing_checked"] is False
    assert any("+notimingchecks" in call["argv"] for call in smoke_runner.calls)


def test_safe_extract_zip_handles_long_toolchain_paths(tmp_path):
    import zipfile

    dest = tmp_path / ("long_root_" + "a" * 90)
    deep = (
        "xpack-toolchain/arm-none-eabi/include/c++/15.2.1/"
        "ext/pb_ds/detail/gp_hash_table_map_/"
        "debug_no_store_hash_fn_imps.hpp"
    )
    zpath = tmp_path / "pkg.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("xpack-toolchain/bin/tool.exe", b"binary")
        zf.writestr(deep, b"content-long")
    try:
        toolchain.safe_extract_zip(str(zpath), str(dest))
        extracted = Path(toolchain._win_long_path(str(dest / deep)))
        assert extracted.read_bytes() == b"content-long"
    finally:
        toolchain._rmtree(str(dest))


def _make_zip(path, entries):
    import zipfile

    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return path


def _marker_map(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob(".hqbuddy-component.json")}


def test_vendor_trust_gate_blocks_unverified_archive(tmp_path):
    """R2-05: no trusted digest => refuse before extraction; wrong/wrong-explicit
    digests => CHECKSUM_FAILED; correct explicit/trust-file digest passes the
    gate (then fails later on the fake exe content, proving it went past trust)."""
    import hashlib

    offline = tmp_path / "offline"
    root = tmp_path / "root"
    zp = _make_zip(offline / "toolchain.zip", {"bin/riscv-none-embed-gcc.exe": b"fake"})
    sha = hashlib.sha256(zp.read_bytes()).hexdigest()

    def attempt(**kw):
        with pytest.raises(SocError) as ei:
            toolchain.install_vendor_component("riscv", offline=str(offline), root=str(root), **kw)
        return ei.value.code

    assert attempt() == "CHECKSUM_FAILED"  # builtin anchor mismatch
    assert attempt(expect_sha256="0" * 64) == "CHECKSUM_FAILED"
    assert attempt(expect_sha256=sha) == "TOOL_FAILED"  # past trust, bad exe
    (offline / "trusted_sha256.json").write_text('{"toolchain.zip": "%s"}' % sha, encoding="utf-8")
    assert attempt() == "CHECKSUM_FAILED"  # sidecar files are never implicitly trusted
    assert attempt(trust_file=str(offline / "trusted_sha256.json")) == "TOOL_FAILED"
    # No half-installed version may be visible
    assert list(root.rglob(".hqbuddy-component.json")) == []


def test_install_failure_injection_keeps_existing_version(tmp_path, monkeypatch):
    """R2-07: download interruption / timeout / checksum / ENOSPC / permission /
    corrupt zip / publish failure must keep the previous managed version usable
    and must not leave a recognisable half-install."""
    root = tmp_path / "root"
    pkg = tools_mod.PACKAGES["make"]
    stem = pkg["stem"]
    offline = tmp_path / "offline"
    # Build a WORKING existing version dir for make (marker + exe stub).
    # Use a distinct version name so the "existing version" is not the same
    # directory the new install would publish into (upgrade-failure scenario).
    ver_dir = root / "make" / "4.0.0-old"
    (ver_dir / "bin").mkdir(parents=True)
    (ver_dir / "bin" / "make.exe").write_bytes(b"existing make")
    marker = {
        "schema": 1,
        "component": "make",
        "package": pkg["name"],
        "version": pkg["version"],
        "stem": stem,
        "sha256": pkg["sha256"],
        "source": "offline:test",
        "exe": "bin/make.exe",
    }
    import json as _json

    (ver_dir / toolchain.tools_mod.MARKER_NAME).write_text(_json.dumps(marker), encoding="utf-8")
    before = _marker_map(root)

    class Boom(Exception):
        pass

    # 1) download interruption: _download raises mid-stream, partial file removed
    def fake_download_interrupt(url, dest, digest, timeout=60):
        Path(dest).write_bytes(b"partial")
        raise IOError("connection reset")

    monkeypatch.setattr(toolchain, "_download", fake_download_interrupt)
    with pytest.raises(SocError) as ei:
        toolchain.install_component("make", root=str(root))
    assert ei.value.code == "INSTALL_FAILED"
    assert _marker_map(root) == before
    assert list(root.rglob(".staging/**/*.zip")) == []

    # 2) checksum mismatch: correct filename, wrong bytes
    offline.mkdir(exist_ok=True)
    _make_zip(offline / (stem + ".zip"), {"bin/make.exe": b"not-the-real-zip"})
    monkeypatch.setattr(toolchain, "_download", None)  # ensure offline path used
    with pytest.raises(SocError) as ei:
        toolchain.install_component("make", root=str(root), offline=str(offline))
    assert ei.value.code == "CHECKSUM_FAILED"
    assert _marker_map(root) == before

    # 3) ENOSPC during extraction
    real_extract = toolchain.safe_extract_zip

    def enospc_extract(zip_path, dest_dir):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(toolchain, "safe_extract_zip", enospc_extract)
    _make_zip(offline / (stem + ".zip"), {"bin/make.exe": b"x"})
    monkeypatch.setattr(
        hashlib,
        "sha256",
        lambda *a, **k: type(
            "D", (), {"update": lambda self, c: None, "hexdigest": lambda self: pkg["sha256"]}
        )(),
    )
    with pytest.raises(SocError) as ei:
        toolchain.install_component("make", root=str(root), offline=str(offline))
    assert ei.value.code == "INSTALL_FAILED"
    assert "disk space" in ei.value.next or "permission" in ei.value.next
    assert _marker_map(root) == before
    monkeypatch.setattr(toolchain, "safe_extract_zip", real_extract)
    monkeypatch.setattr(hashlib, "sha256", hashlib.sha256)

    # 4) permission error while publishing the new version: old version kept.
    # Prevent the reuse fast-path from finding the pre-created old version, so
    # the code actually reaches staging -> probe -> publish.
    monkeypatch.setattr(toolchain, "_find_existing_managed", lambda *a, **k: None)

    # The stub make.exe must pass probe (report GNU Make), then _publish_dir
    # raises PermissionError, mapped to INSTALL_PERMISSION_DENIED.
    def publish_boom(stage_dir, final_dir, root_arg, key):
        raise PermissionError(13, "Access is denied")

    real_probe_make = tools_mod.probe_make

    def fake_probe_make(exe, *, runner=None, timeout=30):
        return {
            "ok": True,
            "key": "make",
            "exe": str(exe),
            "bin_dir": str(Path(exe).parent),
            "version": "GNU Make 4.4.1",
            "prefix": "",
            "reason_code": "",
            "message": "",
        }

    monkeypatch.setattr(toolchain, "_publish_dir", publish_boom)
    monkeypatch.setattr(toolchain.tools_mod, "probe_make", fake_probe_make)
    monkeypatch.setattr(
        hashlib,
        "sha256",
        lambda *a, **k: type(
            "D", (), {"update": lambda self, c: None, "hexdigest": lambda self: pkg["sha256"]}
        )(),
    )
    with pytest.raises(SocError) as ei:
        toolchain.install_component("make", root=str(root), offline=str(offline))
    assert ei.value.code == "INSTALL_PERMISSION_DENIED"
    assert _marker_map(root) == before
    monkeypatch.setattr(hashlib, "sha256", hashlib.sha256)
    monkeypatch.setattr(toolchain.tools_mod, "probe_make", real_probe_make)

    # 5) corrupt zip: verify failure, old version untouched
    (offline / (stem + ".zip")).write_bytes(b"corrupt" * 100)
    with pytest.raises(SocError) as ei:
        toolchain.install_component("make", root=str(root), offline=str(offline))
    assert ei.value.code == "VERIFY_FAILED"
    assert _marker_map(root) == before


def test_install_stale_lock_recovered(tmp_path):
    """R2-07: a killed installer leaves .locks behind; the next install must
    recover the stale lock and succeed entering instead of waiting 180s."""
    import hashlib

    root = tmp_path / "root"
    lock = root / ".locks" / "riscv.lock"
    lock.mkdir(parents=True)
    (lock / "owner").write_text("999999", encoding="utf-8")  # dead pid
    offline = tmp_path / "offline"
    offline.mkdir()
    # minimal zip whose digest we pass explicitly so the trust gate passes;
    # the fake exe then fails probing -> VERIFY_FAILED proves the install ran
    zp = offline / "toolchain.zip"
    import zipfile

    with zipfile.ZipFile(zp, "w") as zf:
        zf.writestr("bin/riscv-none-embed-gcc.exe", b"fake")
    sha = hashlib.sha256(zp.read_bytes()).hexdigest()
    with pytest.raises(SocError) as ei:
        toolchain.install_vendor_component(
            "riscv", offline=str(offline), root=str(root), expect_sha256=sha
        )
    assert ei.value.code == "TOOL_FAILED"  # past trust gate, bad exe content
    assert not lock.exists()  # stale lock recovered, then normal __exit__ cleaned


def test_setup_install_failure_reports_and_keeps_done_components(tmp_path, monkeypatch):
    """R2-07: setup_components reports install_failed with fix and exit 4 while
    keeping already-installed components; no silent 0."""
    root = tmp_path / "root"
    calls = []

    def fake_install(key, **kw):
        calls.append(key)
        if key == "arm":
            return {"key": key, "ok": True, "reused": False, "dir": str(root / key)}
        raise SocError("CHECKSUM_FAILED", "bad zip", stage="install", next="repair")

    monkeypatch.setattr(toolchain, "install_component", fake_install)
    with pytest.raises(SocError) as ei:
        toolchain.setup_components("all", install=True, root=str(root))
    assert ei.value.code == "CHECKSUM_FAILED"
    assert calls == ["arm", "riscv"]  # arm installed, riscv failed, make skipped
    events = ei.value.details.get("events") or []
    assert any(
        ev.get("type") == "install_failed" and ev.get("component") == "riscv" for ev in events
    )
