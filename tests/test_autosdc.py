"""Capture mock vendor output without launching the FPGA tool."""

from pathlib import Path
from subprocess import CompletedProcess

import pytest

from hqbuddy import autosdc


@pytest.mark.parametrize(
    "status,body,valid",
    [
        (0, "# clock\nta.set -uncst_clk_period 8000\ncreate_clock -period 8 -name clk", True),
        (0, "WARN(SFE-W-126): ignored\ncreate_clock -period 8 -name clk", True),
        (0, "WARN(SFE-W-126): ignored", False),
        (0, "ta.set -uncst_clk_period 8000", False),
        (0, "create_clock -period NaN", False),
        (0, "create_clock -period 8\nERROR: incomplete", False),
        (0, "", False),
        (3, "create_clock -period 8 -name clk", False),
    ],
)
def test_period_and_output_protection(tmp_path, monkeypatch, status, body, valid):
    project = tmp_path / "demo.hqprj"
    project.write_bytes(b"\xef\xbb\xbfTOP_MODULE=top\n")
    out = tmp_path / "out.sdc"
    out.write_bytes(b"original")
    monkeypatch.setattr(autosdc.launcher, "require_hqfpga_version", lambda: {"hqfpga_path": "mock"})
    monkeypatch.setattr(autosdc.launcher, "side_session_cmd", lambda exe, script: [exe, script])
    scripts = []

    def run(cmd, **kwargs):
        scripts.append(Path(cmd[-1]))
        assert "tc.autogen -period 8 -print" in scripts[0].read_text(encoding="gbk")
        return CompletedProcess(cmd, status, f"===SDC-BEgin===\n{body}\n===SDC-End===\n", "")

    monkeypatch.setattr(autosdc.subprocess, "run", run)
    args = [str(project), "-period", "8", "-o", str(out)]
    if valid:
        autosdc.run_autosdc(args)
        assert "create_clock -period 8" in out.read_text()
        assert "WARN" not in out.read_text()
    else:
        with pytest.raises(SystemExit):
            autosdc.run_autosdc(args)
        assert out.read_bytes() == b"original"
    assert scripts and not scripts[0].exists()
