import pytest

from hqbuddy import report, rtl


def test_compiler_files(tmp_path, monkeypatch):
    src = tmp_path / "top.v"
    src.touch()
    header = tmp_path / "extra.vh"
    manifest = tmp_path / "files.f"
    manifest.write_text("top.v")
    monkeypatch.setattr(rtl.launcher, "resolve_hqfpga_version", lambda: {"hqfpga_path": "tool"})

    def execute(exe, folder, script, expected):
        assert "rtl.analyze" in script and "rtl.elaborate" not in script
        assert script.endswith("rtl.srcfiles.list -print -o> " + expected)
        return f"{src}\n{header}\n{header}\n"

    monkeypatch.setattr(rtl, "execute", execute)
    result = rtl.dependencies(
        rtl.options(["deps", "-f", str(manifest), "-top", "top", "-family", "SEAL"])
    )
    assert result["additional"] == [header.as_posix()]
    assert result["unlisted"] == []


def test_latest_routing_attempt(tmp_path):
    log = tmp_path / "hqfpga.log"
    success = "Info: Round  0 : unrouted nets 0 , overused pins 0 .\nInfo: Done routing.\n"
    log.write_text(success)
    assert report.routing_report(tmp_path, None)["status"] == "converged"
    log.write_text(success + "Info: Start routing.\n")
    with pytest.raises(ValueError):
        report.routing_report(tmp_path, None)
    with log.open("a") as stream:
        stream.write("Info: Round  0 : unrouted nets 10 , overused pins 3 .\n")
        stream.write("Info: Round  1 : unrouted nets 0 , overused pins 0 .\n")
    result = report.routing_report(tmp_path, None)
    assert result["status"] == "unconfirmed"
    assert len(result["rounds"]) == 2
    assert result["rounds"][0]["overused_pins"] == 3
