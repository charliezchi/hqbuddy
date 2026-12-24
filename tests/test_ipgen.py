"""Tests for -ipgen pre-generation meta check and execution flow."""

import subprocess
from pathlib import Path

from hqbuddy import ipgen, launcher


def _make_env(tmp_path: Path, with_checker: bool = True) -> dict:
    hq_root = tmp_path / "hq"
    ipcreator = hq_root / "build" / "ipcreator"
    xml_dir = ipcreator / "sup_files" / "ipdepot" / "demo"
    xml_dir.mkdir(parents=True)
    xml_file = xml_dir / "demo.xml"
    xml_file.write_text("<meta/>", encoding="utf-8")
    (xml_dir / "_ipgen_.desc").write_text(
        "[IPGEN]\nEXE=<ROOT>/ipgen_demo.exe\nHQFPGA=YES\n", encoding="utf-8"
    )
    (ipcreator / "ipgen_demo.exe").write_bytes(b"")
    hq_bin = hq_root / "build" / "win_x64" / "bin"
    hq_bin.mkdir(parents=True)
    (hq_bin / "hqfpga.exe").write_bytes(b"")
    if with_checker:
        (ipcreator / "ipcr_chkmeta.exe").write_bytes(b"")

    work = tmp_path / "work"
    work.mkdir()
    hqip = work / "xsIP_demo.hqip"
    hqip.write_text(
        "[General]\nMODE=A\n\n[File]\noutput_module=demo\n\n[IP]\n"
        "device=SA5T-200-D0-7H676CI\n"
        f"meta_file={(xml_file.as_posix()).replace('/build/', '/build/', 1)}\n",
        encoding="utf-8",
    )
    return {"hq_root": hq_root, "xml": xml_file, "hqip": hqip}


def test_ipgen_precheck_blocks_mismatched_hqip(tmp_path, monkeypatch):
    env = _make_env(tmp_path)
    monkeypatch.setattr(launcher, "resolve_hqfpga_root", lambda: str(env["hq_root"]))

    calls = []

    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        assert Path(cmd[1]) == env["xml"]
        assert cmd[2:] == ["-ini", str(env["hqip"]), "-lang", "eng"]
        assert kwargs["env"]["IP_DEVICE"] == "SA5T-200-D0-7H676CI"
        return subprocess.CompletedProcess(
            cmd, 5, stdout='ERROR(METAX-E100): cfg "ADV.RL" invalid\n', stderr=""
        )

    class NoPopen:
        def __init__(self, *args, **kwargs):
            raise AssertionError("ipgen backend must not start when precheck fails")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(subprocess, "Popen", NoPopen)

    rc = ipgen.run_ipgen(str(env["hqip"]), lang="eng")
    assert rc == 5
    assert len(calls) == 1


def test_ipgen_precheck_pass_runs_generator(tmp_path, monkeypatch):
    env = _make_env(tmp_path)
    monkeypatch.setattr(launcher, "resolve_hqfpga_root", lambda: str(env["hq_root"]))

    run_calls = []
    popen_calls = []

    def fake_run(cmd, **kwargs):
        run_calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="Info: done\n", stderr="")

    class FakePopen:
        returncode = 0

        def __init__(self, cmd, cwd=None):
            popen_calls.append((cmd, cwd))

        def wait(self):
            return 0

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(subprocess, "Popen", FakePopen)

    rc = ipgen.run_ipgen(str(env["hqip"]), lang="eng")
    assert rc == 0
    assert len(run_calls) == 1 and Path(run_calls[0][0]).name.startswith("ipcr_chkmeta")
    assert len(popen_calls) == 1
    assert popen_calls[0][1] == str(env["hqip"].parent)


def test_ipgen_missing_checker_warns_and_runs(tmp_path, monkeypatch, capsys):
    env = _make_env(tmp_path, with_checker=False)
    monkeypatch.setattr(launcher, "resolve_hqfpga_root", lambda: str(env["hq_root"]))

    class FakePopen:
        returncode = 0

        def __init__(self, cmd, cwd=None):
            pass

        def wait(self):
            return 0

    monkeypatch.setattr(subprocess, "Popen", FakePopen)
    rc = ipgen.run_ipgen(str(env["hqip"]), lang="eng")
    assert rc == 0
    assert "ipcr_chkmeta not found" in capsys.readouterr().out


def test_parse_ip_device_reads_ip_section_only(tmp_path):
    hqip = tmp_path / "a.hqip"
    hqip.write_text("[General]\ndevice=wrong\n[IP]\ndevice=PART-1\n", encoding="utf-8")
    assert ipgen._parse_ip_device(str(hqip)) == "PART-1"
    hqip.write_text("[General]\ndevice=wrong\n", encoding="utf-8")
    assert ipgen._parse_ip_device(str(hqip)) is None
