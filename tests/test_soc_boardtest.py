import os
import sys

import pytest

from hqbuddy.soc import runner as runner_mod
from hqbuddy.soc import tiny, tools
from hqbuddy.soc.errors import SocError


class FakeBoardRunner:
    def __init__(self, *, download=True, fail_download=False):
        self.calls = []
        self.download = download
        self.fail_download = fail_download

    def run(self, argv, *, cwd=None, env=None, timeout=None, log_path=None, **kw):
        argv = [str(a) for a in argv]
        self.calls.append(argv)
        text = ""
        rc = 0
        if "--detect_model" in argv:
            text = "Device Model : SA100K_A2\nPackage : UPG576\n"
        elif "-new_prj" in argv:
            open(os.path.join(cwd, "loopback.hqprj"), "w", encoding="utf-8").write(
                "PROJ_NAME=loopback\n"
            )
        elif "-build" in argv:
            os.makedirs(os.path.join(cwd, "hq_tcl"), exist_ok=True)
            open(os.path.join(cwd, "hq_tcl", "loopback.bin"), "wb").write(b"BITSTREAM")
        elif "--sealion" in argv:
            if self.fail_download:
                text = "Error : download failed\n"
            else:
                text = "Task completed\n"
        if log_path:
            os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
            with open(log_path, "w", encoding="utf-8") as fh:
                fh.write("$_ " + " ".join(argv) + "\n" + text)
        return runner_mod.RunResult(
            argv=argv, returncode=rc, stdout=text, stderr="", timed_out=False, log_path=log_path
        )


def _fake_cable(monkeypatch, tmp_path):
    cable = tmp_path / "cable.exe"
    cable.write_bytes(b"fake")
    monkeypatch.setattr(
        tools,
        "hqfpga_component",
        lambda cfg=None, purpose="merge": {
            "ok": True,
            "exe": str(cable),
            "version": "cable 7.7",
            "hqfpga_root": str(tmp_path),
            "status": "ok",
        },
    )


def test_boardtest_detect_loopback_and_download_boundary(tmp_path, monkeypatch):
    _fake_cable(monkeypatch, tmp_path)
    r = FakeBoardRunner()
    res = tiny.cmd_boardtest(None, mode="detect", cfg={}, runner=r)
    assert res["ok"] and res["model"] == "SA100K_A2" and res["package"] == "UPG576"
    assert any("--detect_model" in c for c in r.calls)
    # loopback without explicit --download: builds loopback, never downloads
    r = FakeBoardRunner()
    res = tiny.cmd_boardtest(
        None, mode="loopback", device="SA5T-100-D0A2", model="SA100K_A2", cfg={}, runner=r
    )
    assert res["ok"] and res["downloaded"] is False
    assert any("-hqprj" in " ".join(c) or "loopback.hqprj" in " ".join(c) for c in r.calls)
    assert not any("--sealion" in c for c in r.calls)
    # explicit --download (substitute cable + no pyserial) performs download call
    monkeypatch.setitem(sys.modules, "serial", None)
    r = FakeBoardRunner()
    res = tiny.cmd_boardtest(
        None,
        mode="loopback",
        device="SA5T-100-D0A2",
        model="SA100K_A2",
        download=True,
        cfg={},
        runner=r,
    )
    assert res["ok"] and res["downloaded"] is True and res["serial_checked"] is False
    assert any("--sealion" in c for c in r.calls)
    # missing cable -> TOOL_MISSING
    monkeypatch.setattr(
        tools,
        "hqfpga_component",
        lambda cfg=None, purpose="merge": {
            "ok": False,
            "code": "TOOL_MISSING",
            "message": "missing cable",
        },
    )
    with pytest.raises(SocError) as ei:
        tiny.cmd_boardtest(None, mode="detect", cfg={}, runner=FakeBoardRunner())
    assert ei.value.code == "TOOL_MISSING"


def test_ocd_guidance_and_missing_tool(tmp_path, monkeypatch):
    # missing OpenOCD -> actionable error
    monkeypatch.setattr(
        tools, "resolve_component", lambda *a, **k: {"ok": False, "exe": "", "status": "missing"}
    )
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(tmp_path))
    with pytest.raises(SocError) as ei:
        tiny.cmd_ocd(None, cfg={}, root=str(tmp_path / "root"), runner=FakeBoardRunner())
    assert ei.value.code == "TOOL_MISSING" and "OpenOCD" in ei.value.message
    # explicit OpenOCD config yields guide
    ocd = tmp_path / "openocd" / "bin" / "openocd.cmd"
    ocd.parent.mkdir(parents=True)
    ocd.write_text("@echo off\r\necho Open On-Chip Debugger 0.11.0\r\n", encoding="ascii")
    monkeypatch.setattr(
        tools, "resolve_component", lambda *a, **k: {"ok": True, "exe": str(ocd), "status": "ok"}
    )
    cfg = {"openocd": str(ocd)}
    res = tiny.cmd_ocd(None, cfg=cfg, root=str(tmp_path / "root"), runner=FakeBoardRunner())
    assert res["ok"] and res["openocd"] == str(ocd)
    assert any("debug_softTap.cfg" in g or "OpenOCD" in g for g in res["guide"])
