import os
import shutil
from pathlib import Path

import pytest

from soc_test_utils import isolated_env, minimal_sk7z_zip, run_soc, REPO_ROOT
from hqbuddy.soc import artifacts, preflight, presets, project as project_mod
from hqbuddy.soc import runner as runner_mod, sim_arm, simenv, targets, tools
from hqbuddy.soc.errors import SocError


TRACE_OK = (
    "TRACE 0 1\n"
    "RESET_RELEASE 200\n"
    "CLOCK_EDGES 5020\n"
    "TX_FINAL 1\n"
    "TB_END 201000\n"
)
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

    def run(self, argv, *, cwd=None, env=None, timeout=None, log_path=None,
            input_text=None, encoding=None, console=False):
        argv = [str(a) for a in argv]
        self.calls.append({"argv": argv, "cwd": cwd, "env": env, "timeout": timeout})
        name = os.path.basename(argv[0]).lower()
        if name.endswith(".exe"):
            name = name[:-4]
        if name.endswith(".cmd"):
            name = name[:-4]
        text = self.logs.get(name, "")
        if name == "vsim" and self.trace is not None and cwd:
            with open(os.path.join(cwd, "uart_trace.txt"), "w", encoding="utf-8", newline="\n") as fh:
                fh.write(self.trace)
        if log_path:
            try:
                os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
                with open(log_path, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(text + "\n")
            except OSError:
                pass
        return runner_mod.RunResult(
            argv=argv, returncode=int(self.rcs.get(name, 0)), stdout=text,
            stderr="", timed_out=name in self.timed_out, log_path=log_path)


def make_sk7z_project(tmp_path):
    parent = tmp_path / "proj parent (测试)"
    parent.mkdir()
    zpath = minimal_sk7z_zip(tmp_path / "demo.zip")
    res = presets.create_project("demo", "sk7z80", "ex4_uart",
                                 parent_dir=str(parent), demo=str(zpath), cfg={})
    return project_mod.find_project(explicit=res["root"])


def fake_modelsim_env(tmp_path):
    ms_root = tmp_path / "fake_ms"
    (ms_root / "win64").mkdir(parents=True, exist_ok=True)
    (ms_root / "modelsim.ini").write_text(
        "[Library]\nXiST_SHARK = $MODEL_TECH/../XiST_SHARK\n", encoding="utf-8")
    bin_dir = ms_root / "win64"
    tools_map = {}
    for t in ("vlib", "vmap", "vlog", "vopt", "vsim"):
        p = bin_dir / (t + ".exe")
        p.write_bytes(b"fake")
        tools_map[t] = str(p)
    ms = {"ok": True, "status": "ok", "source": "path", "path": str(ms_root),
          "exe": tools_map["vsim"], "bin_dir": str(bin_dir),
          "version": "2020.4", "tools": tools_map}
    hq_root = tmp_path / "fake_hq"
    (hq_root / "build" / "common" / "sim" / "verilog" / "XIST" / "shark").mkdir(parents=True, exist_ok=True)
    (hq_root / "xsSTAR.vp").write_bytes(b"encrypted-model")
    model = {"ok": True, "path": str(hq_root / "xsSTAR.vp"), "sha256": "abc123",
             "family": "shark", "models": {"xsSTAR.vp": {"sha256": "abc123"}}}
    return ms, model, hq_root


def patch_sim_deps(monkeypatch, tmp_path, ms, model, hq_root):
    monkeypatch.setattr(sim_arm.preflight, "require_checks",
                        lambda *a, **k: [])
    monkeypatch.setattr(sim_arm.simenv_mod, "resolve_modelsim",
                        lambda *a, **k: dict(ms))
    monkeypatch.setattr(sim_arm.simenv_mod, "model_info",
                        lambda *a, **k: dict(model))
    monkeypatch.setattr(sim_arm.tools_mod, "hqfpga_component",
                        lambda *a, **k: {"ok": True, "exe": str(tmp_path / "fake_hq.exe"),
                                         "hqfpga_root": str(hq_root),
                                         "version_dict": {"path": str(hq_root)},
                                         "status": "ok"})


def test_a15_simlib_classification_and_sim_errors(tmp_path, monkeypatch):
    # missing mapping / missing dir / missing record via real resolver
    root = tmp_path / "ms"
    (root / "win64").mkdir(parents=True)
    (root / "modelsim.ini").write_text("[Library]\n", encoding="utf-8")
    r = simenv.resolve_simlib(str(root), "shark")
    assert not r["ok"] and r["reason_code"] == "SIMLIB_MISSING" and "映射" in r["message"]
    (root / "modelsim.ini").write_text(
        "[Library]\nXiST_SHARK = $MODEL_TECH/../XiST_SHARK\n", encoding="utf-8")
    r = simenv.resolve_simlib(str(root), "shark")
    assert not r["ok"] and "目录不存在" in r["message"]
    (root / "XiST_SHARK").mkdir()
    (root / "XiST_SHARK" / "dummy").write_text("x", encoding="utf-8")
    r = simenv.resolve_simlib(str(root), "shark")
    assert not r["ok"] and "编库记录" in r["message"]
    (root / "XiST_SHARK" / simenv.SIMLIB_RECORD).write_text(
        '{"library":"XiST_SHARK","family":{"shark":{"models":{"xsSTAR.vp":{"sha256":"abc"}}}}}',
        encoding="utf-8")
    r = simenv.resolve_simlib(str(root), "shark")
    assert r["ok"]

    # stale record mismatch is flagged by shared preflight
    project = make_sk7z_project(tmp_path)
    fake_ms, fake_model, fake_hq = fake_modelsim_env(tmp_path)
    monkeypatch.setattr(preflight.simenv_mod, "resolve_modelsim", lambda *a, **k: fake_ms)
    monkeypatch.setattr(preflight.simenv_mod, "model_info", lambda *a, **k: fake_model)
    monkeypatch.setattr(preflight.tools_mod, "hqfpga_component",
                        lambda *a, **k: {"ok": True, "hqfpga_root": str(fake_hq),
                                         "exe": str(fake_hq / "hqfpga.exe")})
    stale_lib = {"ok": True, "path": str(root / "XiST_SHARK"),
                 "message": "", "record": {
                     "library": "XiST_SHARK", "compiled_at": "t",
                     "modelsim_version": "2020.4",
                     "family": {"shark": {"models": {"xsSTAR.vp": {"sha256": "DIFFERENT"}}}}}}
    monkeypatch.setattr(preflight.simenv_mod, "resolve_simlib", lambda *a, **k: stale_lib)
    checks = preflight.collect_checks(project, "smoke")
    simlib = next(c for c in checks if c["id"] == "simlib")
    assert not simlib["ok"] and simlib["code"] == "SIMLIB_MISSING"
    assert "不一致" in simlib["reason"] or "过期" in simlib["reason"]

    # runner-side errors: license / compile / opt failures (classification)
    for logs, rc_expect, code_expect in (
        ({"vlog": "** Error: (vsim-...) Unable to checkout license"}, 3, "LICENSE_UNAVAILABLE"),
        ({"vlog": "** Error: syntax error"}, 4, "TOOL_FAILED"),
        ({"vopt": "** Error: vopt failed"}, 4, "TOOL_FAILED"),
    ):
        patch_sim_deps(monkeypatch, tmp_path, fake_ms, fake_model, fake_hq)
        fr = FakeSimRunner(logs=logs, trace=None)
        with pytest.raises(SocError) as ei:
            sim_arm.run_star_sim(project, mode="smoke", time_str="201us",
                                 timeout=30, cfg={}, runner=fr)
        assert ei.value.exit_code == rc_expect and ei.value.code == code_expect, (logs, ei.value)

    # model inside project rejected as untrusted
    patch_sim_deps(monkeypatch, tmp_path, fake_ms, fake_model, fake_hq)
    inside_model = Path(project.root) / "xsSTAR.vp"
    inside_model.write_bytes(b"fake")
    bad_model = dict(fake_model)
    bad_model["path"] = str(inside_model)
    monkeypatch.setattr(sim_arm.simenv_mod, "model_info", lambda *a, **k: bad_model)
    with pytest.raises(SocError) as ei:
        sim_arm.run_star_sim(project, mode="smoke", time_str="201us", timeout=30, cfg={},
                             runner=FakeSimRunner())
    assert ei.value.code == "MODEL_UNTRUSTED"
    # --core-rtl unknown option via CLI
    env = isolated_env(tmp_path / "env" / "appdata", tmp_path / "env" / "home")
    rc, out, err, d = run_soc(["sim", "--project", str(project.root),
                                "--core-rtl", "xsSTAR.v", "--json"], tmp_path, env,
                               json_mode=True)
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
    res = sim_arm.run_star_sim(project, mode="smoke", time_str="201us", timeout=30,
                               cfg={}, runner=fr)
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
    assert os.path.isfile(res["adapted_wrapper"] and os.path.join(os.path.dirname(res["log"]), "xsIP_STAR_Processor_adapted.v"))
    # A17 failure modes
    cases = [
        ({"logs": {"vsim": "# ** Fatal: assertion"}}, "TOOL_FAILED", 4),
        ({"logs": {"vsim": "# ** Error: early error"}}, "TOOL_FAILED", 4),
        ({"logs": {"vsim": "# no end marker here"}}, "ASSERTION_FAILED", 5),
        ({"logs": {"vsim": VSIM_OK}, "trace": TRACE_OK.replace("RESET_RELEASE 200\n", "")}, "ASSERTION_FAILED", 5),
        ({"logs": {"vsim": VSIM_OK}, "trace": TRACE_OK.replace("TX_FINAL 1", "TX_FINAL x")}, "ASSERTION_FAILED", 5),
        ({"logs": {"vsim": VSIM_OK}, "trace": TRACE_OK.replace("TB_END 201000", "TB_END 1000")}, "ASSERTION_FAILED", 5),
    ]
    for ctx, code, exitc in cases:
        patch_sim_deps(monkeypatch, tmp_path, fake_ms, fake_model, fake_hq)
        with pytest.raises(SocError) as ei:
            sim_arm.run_star_sim(project, mode="smoke", time_str="201us", timeout=30,
                                 cfg={}, runner=FakeSimRunner(**ctx))
        assert ei.value.code == code and ei.value.exit_code == exitc, (ctx, ei.value.code, ei.value.message)
    # custom TB must follow protocol, cannot pass by arbitrary printed expected text
    fake_tb = tmp_path / "fake_tb.v"
    fake_tb.write_text('module tb_star; initial begin $display("SIM_DONE tx=1"); '
                       '$display("UART demo ready"); end endmodule\n', encoding="utf-8")
    patch_sim_deps(monkeypatch, tmp_path, fake_ms, fake_model, fake_hq)
    fr2 = FakeSimRunner(logs={"vsim": VSIM_OK}, trace=None)
    with pytest.raises(SocError) as ei:
        sim_arm.run_star_sim(project, mode="smoke", tb_path=str(fake_tb),
                             time_str="201us", timeout=30, cfg={}, runner=fr2)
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
        (img(reset=0x100), "ARTIFACT_INVALID"),     # even reset vector
        (img(reset=0x20020001), "ARTIFACT_INVALID"),  # reset outside IROM
        (img(size=spec.irom.size + 16), "ARTIFACT_INVALID"),  # oversize
        (b":10000000" + b"00" * 8 + b"\n:00000001FF\n", "BAD_FORMAT"),
        (b"deadbeef\n" * 8, "BAD_FORMAT"),
        (img(reset=0x101, size=8), "ARTIFACT_INVALID"),  # reset beyond image? size 8 covers addr 0x101? yes beyond len
    ]
    for data, code in bad_cases:
        with pytest.raises(SocError) as ei:
            sim_arm.validate_firmware(data, spec)
        assert ei.value.code == code, (code, ei.value.code, ei.value.message)
    # firmware mode: bad input fails before preload; valid input -> PRELOAD_UNAVAILABLE exit 3, no smoke
    project = make_sk7z_project(tmp_path)
    fake_ms, fake_model, fake_hq = fake_modelsim_env(tmp_path)
    patch_sim_deps(monkeypatch, tmp_path, fake_ms, fake_model, fake_hq)
    monkeypatch.setattr(sim_arm, "preload_capability",
                        lambda **kw: {"available": False, "code": "PRELOAD_UNAVAILABLE",
                                      "message": "当前模型未提供可验证的预载接口",
                                      "model": str(fake_hq / "xsSTAR.vp")})
    fw = tmp_path / "fw.bin"
    fw.write_bytes(img())
    fr = FakeSimRunner()
    with pytest.raises(SocError) as ei:
        sim_arm.run_star_sim(project, mode="firmware", fw_path=str(fw),
                             expect="UART demo ready", time_str="20ms",
                             timeout=30, cfg={}, runner=fr)
    assert ei.value.exit_code == 3 and ei.value.code == "PRELOAD_UNAVAILABLE"
    assert ei.value.next and "smoke" in ei.value.next
    assert fr.calls == []  # no simulation run / no downgrade to smoke success
    # bad fw rejected deterministically before preload check
    bad = tmp_path / "bad.bin"; bad.write_bytes(b"")
    with pytest.raises(SocError) as ei:
        sim_arm.run_star_sim(project, mode="firmware", fw_path=str(bad),
                             expect="UART demo ready", time_str="20ms",
                             timeout=30, cfg={}, runner=FakeSimRunner())
    assert ei.value.code == "ARTIFACT_INVALID"
    # smoke forbids --fw/--expect
    with pytest.raises(SocError) as ei:
        sim_arm.run_star_sim(project, mode="smoke", fw_path=str(fw),
                             time_str="201us", timeout=30, cfg={}, runner=FakeSimRunner())
    assert ei.value.code == "BAD_ARGUMENT"


def test_safe_extract_zip_handles_long_toolchain_paths(tmp_path):
    import zipfile
    from hqbuddy.soc import toolchain
    dest = tmp_path / ("long_root_" + "a" * 90)
    deep = ("xpack-toolchain/arm-none-eabi/include/c++/15.2.1/"
            "ext/pb_ds/detail/gp_hash_table_map_/"
            "debug_no_store_hash_fn_imps.hpp")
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
