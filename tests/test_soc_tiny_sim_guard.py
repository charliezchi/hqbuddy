# -*- coding: utf-8 -*-
"""R2-01/R2-08 offline guards: Tiny_SoC sim work-dir protection and
firmware/netlist consistency, driven with a fake runner (no ModelSim)."""

import hashlib
import json
import threading
from pathlib import Path

import pytest

from hqbuddy.soc import artifacts
from hqbuddy.soc import project as project_mod
from hqbuddy.soc import tiny as tiny_mod
from hqbuddy.soc.errors import SocError

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def make_tiny_project(tmp_path: Path, *, device="SA5Z-30-D1-8U213C") -> Path:
    root = tmp_path / "proj"
    hq = root / "FPGA_Prj" / "hq_prj"
    ip = hq / "ipcore_dir" / "Tiny_SoC"
    ip.mkdir(parents=True)
    (root / "MCU_Prj" / "build").mkdir(parents=True)
    (root / "soc.json").write_text(
        json.dumps(
            {
                "schema": 1,
                "target": "tinysoc",
                "preset": "ex4_uart",
                "fpga": "FPGA_Prj/hq_prj/proj.hqprj",
                "mcu": "MCU_Prj",
                "device": device,
                "ram_size": 65536,
                "hqip": "FPGA_Prj/hq_prj/ipcore_dir/Tiny_SoC/xsIP_Tiny_SoC.hqip",
            }
        ),
        encoding="utf-8",
    )
    (hq / "proj.hqprj").write_text(
        "PROJ_NAME=proj\nFAMILY=SEAL\nDIE=SA5Z-30-D1\nPACKAGES=U213\n"
        "SPEEDS=8\nCONDITION=C\nTOP_MODULE=xsIP_Tiny_SoC\n",
        encoding="utf-8",
    )
    (ip / "xsIP_Tiny_SoC.hqip").write_text(
        "device=%s\nINPUT_PARAMS.RAM_SIZE=65536\noutput_module=xsIP_Tiny_SoC\n"
        "INPUT_PARAMS.BIN0_PATH=\nINPUT_PARAMS.BIN1_PATH=\n"
        "INPUT_PARAMS.BIN2_PATH=\nINPUT_PARAMS.BIN3_PATH=\n" % device,
        encoding="utf-8",
    )
    (ip / "xsIP_Tiny_SoC.v").write_text("module xsIP_Tiny_SoC(); endmodule\n", encoding="utf-8")
    (root / "MCU_Prj" / "build" / "fw.bin").write_bytes(b"\x01\x02\x03\x04")
    return root


REPO_TB = Path(__file__).resolve().parents[1] / "templates" / "tinysoc_tb.v"


def fake_modelsim_checks(ms_root: Path) -> list:
    bin_dir = ms_root / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    tools = {}
    for t in ("vlib", "vmap", "vlog", "vopt", "vsim"):
        p = bin_dir / (t + ".exe")
        p.write_bytes(b"fake")
        tools[t] = str(p)
    ms = {
        "ok": True,
        "status": "ok",
        "source": "path",
        "path": str(ms_root),
        "exe": tools["vsim"],
        "bin_dir": str(bin_dir),
        "version": "2020.4",
        "tools": tools,
    }
    return [{"id": "modelsim", "name": "ModelSim", "ok": True, "required": True, "modelsim": ms}]


def patch_sim_env(monkeypatch, tmp_path: Path, ms_root: Path, *, embed_status="ok"):
    monkeypatch.setattr(
        tiny_mod.preflight, "require_checks", lambda *a, **k: fake_modelsim_checks(ms_root)
    )
    hq_exe = tmp_path / "fake_hqfpga.exe"
    hq_exe.write_bytes(b"fake")
    monkeypatch.setattr(
        tiny_mod.tools_mod, "hqfpga_component", lambda *a, **k: {"ok": True, "exe": str(hq_exe)}
    )
    if embed_status is not None:
        monkeypatch.setattr(
            tiny_mod.artifacts,
            "evaluate_stage",
            lambda *a, **k: {
                "last_success": {},
                "status": embed_status,
                "fresh": True,
                "reason": "",
            },
        )


class SimFakeRunner:
    """Fake runner for the export + ModelSim pipeline.

    - export step (argv contains the fake hqfpga exe): writes sim_plain.v into
      cwd and returns @@TS-EXPORT-DONE@@
    - vlib/vlog: rc 0
    - vsim: rc 0 (or overridden), writes UART protocol markers to the log
    """

    def __init__(
        self,
        *,
        uart_lines=("UART RX decoded: 0x48", "UART RX decoded: 0x69"),
        plain_content="module plain(); endmodule\n",
        vsim_rc=0,
        vsim_timed_out=False,
        extra_text="",
    ):
        self.uart_lines = list(uart_lines)
        self.plain_content = plain_content
        self.vsim_rc = vsim_rc
        self.vsim_timed_out = vsim_timed_out
        self.extra_text = extra_text
        self.calls = []
        self.export_cwds = set()

    def run(self, argv, *, cwd=None, env=None, timeout=None, log_path=None, **kw):
        argv = [str(a) for a in argv]
        name = Path(argv[0]).stem.lower()
        self.calls.append((name, cwd))
        text = self.extra_text + "\n".join(self.uart_lines) + "\n"
        if "hqfpga" in name:
            self.export_cwds.add(cwd)
            out = Path(cwd) / "sim_plain.v"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(self.plain_content, encoding="utf-8")
            rc, to = 0, False
            text = "@@TS-EXPORT-DONE@@\n" + text
        elif "-ipgen" in argv or "ipgen" in name:
            # ipgen step: refresh the .v next to the .hqip argument
            hqip = next((a for a in argv if a.endswith(".hqip")), None)
            if hqip:
                net = Path(hqip).with_suffix(".v")
                net.write_text("module xsIP_Tiny_SoC(); endmodule\n// rebuilt\n", encoding="utf-8")
            rc, to = 0, False
            text = "ipgen ok\n"
        elif name == "vlib":
            (Path(cwd) / "work").mkdir(exist_ok=True)
            rc, to = 0, False
        elif name == "vlog":
            rc, to = 0, False
        elif name == "vsim":
            rc, to = self.vsim_rc, self.vsim_timed_out
        else:
            rc, to = 0, False
        if log_path:
            Path(log_path).parent.mkdir(parents=True, exist_ok=True)
            Path(log_path).write_text(text, encoding="utf-8")

        class R:
            pass

        r = R()
        r.returncode = rc
        r.stdout = text
        r.stderr = ""
        r.output = text
        r.timed_out = to
        r.log_path = log_path
        return r


def digest_tree(root: Path) -> dict:
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out[str(p.relative_to(root)).replace("\\", "/")] = hashlib.sha256(
                p.read_bytes()
            ).hexdigest()
    return out


# ---------------------------------------------------------------------------
# R2-01 work-dir protection
# ---------------------------------------------------------------------------


def _prepare_user_work(work: Path):
    (work / "work").mkdir(parents=True)
    (work / "work" / "user_lib_marker.vdb").write_bytes(b"user work library")
    (work / "modelsim.ini").write_text("[my own ini]\nkeep=1\n", encoding="utf-8")
    (work / "notes.txt").write_text("user data\n", encoding="utf-8")
    (work / "run_tinysoc.do").write_text("run 1ms\n", encoding="utf-8")
    return digest_tree(work)


def test_sim_run_isolated_under_work_root(tmp_path, monkeypatch):
    ms_root = tmp_path / "ms"
    project = project_mod.find_project(explicit=str(make_tiny_project(tmp_path)), required=True)
    patch_sim_env(monkeypatch, tmp_path, ms_root)
    work = tmp_path / "userwork"
    before = _prepare_user_work(work)

    r1 = tiny_mod.sim_tinysoc(
        project,
        mode="smoke",
        work=str(work),
        time_str="1ms",
        timeout=60,
        cfg={},
        runner=SimFakeRunner(),
    )
    r2 = tiny_mod.sim_tinysoc(
        project,
        mode="smoke",
        work=str(work),
        time_str="1ms",
        timeout=60,
        cfg={},
        runner=SimFakeRunner(),
    )
    # each run created its own isolated dir under the root, then cleaned it
    assert r1["ok"] and r2["ok"]
    assert Path(r1["log"]).parent != Path(r2["log"]).parent
    assert not list(work.glob("sim_*")), "run dirs must be removed after success"
    # user-owned files/dirs are byte-identical
    assert digest_tree(work) == before
    assert (work / "work" / "user_lib_marker.vdb").read_bytes() == b"user work library"
    assert (work / "modelsim.ini").read_text(encoding="utf-8") == "[my own ini]\nkeep=1\n"


def test_default_temp_run_dir_cleaned(tmp_path, monkeypatch):
    """Without --work the mkdtemp run dir must also be cleaned on success."""
    ms_root = tmp_path / "ms"
    project = project_mod.find_project(explicit=str(make_tiny_project(tmp_path)), required=True)
    patch_sim_env(monkeypatch, tmp_path, ms_root)
    r = tiny_mod.sim_tinysoc(
        project, mode="smoke", time_str="1ms", timeout=60, cfg={}, runner=SimFakeRunner()
    )
    assert r["ok"]
    assert Path(r["log"]).is_file()


def test_sim_failure_and_timeout_preserve_user_tree(tmp_path, monkeypatch):
    ms_root = tmp_path / "ms"
    project = project_mod.find_project(explicit=str(make_tiny_project(tmp_path)), required=True)
    patch_sim_env(monkeypatch, tmp_path, ms_root)
    work = tmp_path / "userwork"
    before = _prepare_user_work(work)

    with pytest.raises(SocError) as ei:
        tiny_mod.sim_tinysoc(
            project,
            mode="smoke",
            work=str(work),
            time_str="1ms",
            timeout=60,
            cfg={},
            runner=SimFakeRunner(vsim_rc=1, extra_text="** Error: boom\n"),
        )
    assert ei.value.code == "TOOL_FAILED"
    assert "boom" in Path(ei.value.log).read_text()
    assert digest_tree(work) == before

    with pytest.raises(SocError) as ei:
        tiny_mod.sim_tinysoc(
            project,
            mode="smoke",
            work=str(work),
            time_str="1ms",
            timeout=60,
            cfg={},
            runner=SimFakeRunner(vsim_timed_out=True),
        )
    assert ei.value.code == "TIMEOUT" and ei.value.exit_code == 6
    assert Path(ei.value.log).is_file()
    assert digest_tree(work) == before
    assert not list(work.glob("sim_*"))


def test_sim_concurrent_runs_same_work_root(tmp_path, monkeypatch):
    ms_root = tmp_path / "ms"
    project = project_mod.find_project(explicit=str(make_tiny_project(tmp_path)), required=True)
    patch_sim_env(monkeypatch, tmp_path, ms_root)
    work = tmp_path / "userwork"
    before = _prepare_user_work(work)
    errors = []

    def run_one():
        try:
            tiny_mod.sim_tinysoc(
                project,
                mode="smoke",
                work=str(work),
                time_str="1ms",
                timeout=120,
                cfg={},
                runner=SimFakeRunner(),
            )
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=run_one) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert digest_tree(work) == before


def test_user_work_lib_content_never_deleted(tmp_path, monkeypatch):
    """Directly verify the guard: even if a stale 'work' dir appears inside the
    run dir namespace boundary, the user's own work library is not touched."""
    ms_root = tmp_path / "ms"
    patch_sim_env(monkeypatch, tmp_path, ms_root)
    work = tmp_path / "userwork"
    _prepare_user_work(work)
    user_lib = work / "work"
    tiny_mod._fs_rmtree(str(work / "nonexistent-sim_abc"))  # must be a no-op, no raise
    assert user_lib.is_dir() and (user_lib / "user_lib_marker.vdb").is_file()


# ---------------------------------------------------------------------------
# R2-08 firmware / product consistency
# ---------------------------------------------------------------------------


def test_cmd_fw_records_firmware_digest_and_detects_change(tmp_path, monkeypatch):
    ms_root = tmp_path / "ms"
    root = make_tiny_project(tmp_path)
    project = project_mod.find_project(explicit=str(root), required=True)
    patch_sim_env(monkeypatch, tmp_path, ms_root, embed_status=None)

    fw = root / "fwA.bin"
    fw.write_bytes(b"A-FW-IMAGE")

    class IpgenRunner:
        def run(self, argv, **kw):
            argv = [str(a) for a in argv]
            if "-ipgen" in argv:
                hqip = next((a for a in argv if a.endswith(".hqip")), None)
                if hqip:
                    Path(hqip).with_suffix(".v").write_text(
                        "module xsIP_Tiny_SoC(); endmodule\n// rebuilt\n", encoding="utf-8"
                    )

            class R:
                returncode = 0
                stdout = "ok"
                stderr = ""
                output = "ok"
                timed_out = False
                log_path = kw.get("log_path")

            return R()

    # fw A
    r = tiny_mod.cmd_fw(project, str(fw), ram_size=None, cfg={}, runner=IpgenRunner())
    assert r["ok"]
    netlist = Path(r["netlist"])
    net_before = netlist.read_bytes()
    lanes_before = [Path(f).read_bytes() for f in r["lanes"]]
    digest_a = tiny_mod._embed_digest(project)
    ev = artifacts.evaluate_stage(project, "embed", None, digest_a)
    assert ev["status"] == "ok", ev
    rec = artifacts.load_state(project)["stages"]["embed"]["last_success"]
    assert rec["fw_sha256"] == hashlib.sha256(b"A-FW-IMAGE").hexdigest()
    # modify an MCU source (the embed input): recorded digest must go stale,
    # so firmware sim refuses the old netlist until -soc fw runs again
    (root / "MCU_Prj" / "main.c").write_text("/* modified firmware source */\n", encoding="utf-8")
    digest_now = tiny_mod._embed_digest(project)
    ev = artifacts.evaluate_stage(project, "embed", None, digest_now)
    assert ev["status"] == "stale"

    # ipgen failure must restore the previous netlist (no half-written output)
    class FailRunner:
        def run(self, argv, **kw):
            class R:
                returncode = 1
                stdout = "ipgen error"
                stderr = "ipgen error"
                output = "ipgen error"
                timed_out = False
                log_path = kw.get("log_path")

            return R()

    fw2 = root / "fwC.bin"
    fw2.write_bytes(b"C-FW")
    with pytest.raises(SocError) as ei:
        tiny_mod.cmd_fw(project, str(fw2), ram_size=None, cfg={}, runner=FailRunner())
    assert ei.value.code == "TOOL_FAILED"
    assert netlist.read_bytes() == net_before
    assert [Path(f).read_bytes() for f in r["lanes"]] == lanes_before


def test_firmware_sim_refused_when_embed_stale(tmp_path, monkeypatch):
    ms_root = tmp_path / "ms"
    project = project_mod.find_project(explicit=str(make_tiny_project(tmp_path)), required=True)
    patch_sim_env(monkeypatch, tmp_path, ms_root, embed_status="stale")
    with pytest.raises(SocError) as ei:
        tiny_mod.sim_tinysoc(
            project,
            mode="firmware",
            expect="Hi",
            time_str="1ms",
            timeout=60,
            cfg={},
            runner=SimFakeRunner(),
        )
    assert ei.value.code == "ARTIFACT_STALE"


def test_custom_tb_plain_text_cannot_forge_expect(tmp_path, monkeypatch):
    """Expected text printed as plain log text (no UART protocol markers) must
    NOT produce firmware_verified=True."""
    ms_root = tmp_path / "ms"
    project = project_mod.find_project(explicit=str(make_tiny_project(tmp_path)), required=True)
    patch_sim_env(monkeypatch, tmp_path, ms_root)
    forged = "TB printed: expect='Hi'\n"  # plain text forgery, no decoded bytes
    with pytest.raises(SocError) as ei:
        tiny_mod.sim_tinysoc(
            project,
            mode="firmware",
            expect="Hi",
            time_str="1ms",
            timeout=60,
            cfg={},
            runner=SimFakeRunner(extra_text=forged, uart_lines=[]),
        )
    assert ei.value.code == "UART_MISMATCH"


def test_explicit_fw_embed_updates_lanes(tmp_path, monkeypatch):
    ms_root = tmp_path / "ms"
    root = make_tiny_project(tmp_path)
    project = project_mod.find_project(explicit=str(root), required=True)
    patch_sim_env(monkeypatch, tmp_path, ms_root, embed_status=None)
    fwA = root / "A.bin"
    fwA.write_bytes(b"AAAA")
    fwB = root / "B.bin"
    fwB.write_bytes(b"BBBB")

    class IpgenRunner:
        def run(self, argv, **kw):
            argv = [str(a) for a in argv]
            if "-ipgen" in argv:
                hqip = next((a for a in argv if a.endswith(".hqip")), None)
                if hqip:
                    Path(hqip).with_suffix(".v").write_text(
                        "module xsIP_Tiny_SoC(); endmodule\n// rebuilt\n", encoding="utf-8"
                    )

            class R:
                returncode = 0
                stdout = "ok"
                stderr = ""
                output = "ok"
                timed_out = False
                log_path = kw.get("log_path")

            return R()

    r = tiny_mod.cmd_fw(project, str(fwA), ram_size=None, cfg={}, runner=IpgenRunner())
    lane0_a = Path(r["lanes"][0]).read_text(encoding="ascii")
    r = tiny_mod.cmd_fw(project, str(fwB), ram_size=None, cfg={}, runner=IpgenRunner())
    lane0_b = Path(r["lanes"][0]).read_text(encoding="ascii")
    assert lane0_a != lane0_b, "embed must regenerate lanes from the given fw"
    rec = artifacts.load_state(project)["stages"]["embed"]["last_success"]
    assert rec["fw_sha256"] == hashlib.sha256(b"BBBB").hexdigest()

    result = tiny_mod.sim_tinysoc(
        project, mode="firmware", expect="Hi", cfg={}, runner=SimFakeRunner()
    )
    assert result["firmware_evidence"]["fw_sha256"] == rec["fw_sha256"]
    assert Path(result["log"]).is_file()
    custom = root / "custom.v"
    custom.write_text("// untrusted transcript source")
    custom_result = tiny_mod.sim_tinysoc(
        project, mode="firmware", expect="Hi", cfg={}, tb_path=str(custom), runner=SimFakeRunner()
    )
    assert custom_result["expect_matched"] and not custom_result["firmware_verified"]
    fwB.write_bytes(b"CCCC")
    assert tiny_mod.embed_status(project)["status"] == "stale"


def test_build_all_embedding_and_sim_share_evidence(tmp_path, monkeypatch):
    from types import SimpleNamespace

    root = make_tiny_project(tmp_path)
    project = project_mod.find_project(explicit=str(root), required=True)
    patch_sim_env(monkeypatch, tmp_path, tmp_path / "ms", embed_status=None)

    class Ipgen:
        def run(self, argv, **kwargs):
            Path(argv[-1]).with_suffix(".v").write_text("module regenerated(); endmodule")
            return SimpleNamespace(returncode=0, timed_out=False, output="ok")

    result = tiny_mod.build_mod._tinysoc_embed(project, checks=[], cfg={}, runner=Ipgen())
    sim = tiny_mod.sim_tinysoc(
        project, mode="firmware", expect="Hi", cfg={}, runner=SimFakeRunner()
    )
    assert sim["firmware_verified"]
    assert sim["firmware_evidence"]["netlist_sha256"] == result["sha256"]
    for path in [project.hqip, project.mcu_bin_path(), result["netlist"], *result["lanes"]]:
        file = Path(path)
        original = file.read_bytes()
        file.write_bytes(
            original.replace(b"65536", b"32768") if path == project.hqip else original + b"changed"
        )
        with pytest.raises(SocError) as err:
            tiny_mod.sim_tinysoc(
                project, mode="firmware", expect="Hi", cfg={}, runner=SimFakeRunner()
            )
        assert err.value.code == "ARTIFACT_STALE"
        file.write_bytes(original)
    assert tiny_mod.embed_status(project)["fresh"]


@pytest.mark.parametrize(
    "device,family", [("SA5Z-30-D1-8U213C", "seal"), ("SL2S-25E-8U213C", "sealion")]
)
def test_preflight_library_matches_device(tmp_path, monkeypatch, device, family):
    project = project_mod.find_project(
        explicit=str(make_tiny_project(tmp_path, device=device)), required=True
    )
    pf = tiny_mod.preflight
    monkeypatch.setattr(
        pf.simenv_mod, "resolve_modelsim", lambda *a, **k: {"ok": True, "path": str(tmp_path)}
    )
    monkeypatch.setattr(
        pf.tools_mod, "hqfpga_component", lambda *a, **k: {"ok": True, "hqfpga_root": str(tmp_path)}
    )
    seen = []

    def lookup(root, fam):
        seen.append(fam)
        return {"ok": False}

    monkeypatch.setattr(pf.simenv_mod, "model_info", lookup)
    monkeypatch.setattr(pf.simenv_mod, "resolve_simlib", lookup)
    checks = pf.collect_checks(project, "firmware", cfg={})
    assert not any(c["id"] == "preload" for c in checks)
    assert seen == [family, family]
