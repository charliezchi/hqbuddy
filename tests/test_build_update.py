import os
import sys
from unittest.mock import Mock

import pytest

import build
from hqbuddy import __main__ as cli


def test_pyinstaller_collects_dynamic_command_modules():
    cmd = build._pyinstaller_command("entry.py", ";")
    assert cmd[cmd.index("--collect-submodules") + 1] == "hqbuddy"
    assert cmd[cmd.index("--add-data") + 1] == "templates;templates"
    assert cmd[-1] == "entry.py"


def test_publish_latest(tmp_path, monkeypatch):
    source = tmp_path / "source"
    target = tmp_path / "hqbuddy.exe"
    target.write_bytes(b"old")
    pending = tmp_path / "hqbuddy.pending.exe"
    spawn = Mock()
    with monkeypatch.context() as m:
        m.setattr(build, "_replace_pending", lambda directory: False)
        m.setattr(build.subprocess, "Popen", spawn)
        m.setattr(build.subprocess, "DETACHED_PROCESS", 8, raising=False)
        m.setattr(build.subprocess, "CREATE_NEW_PROCESS_GROUP", 512, raising=False)
        for data in (b"first", b"latest"):
            source.write_bytes(data)
            build._publish(source, tmp_path)
            assert target.read_bytes() == b"old"
            assert pending.read_bytes() == data
    assert spawn.call_args.args[0][-2:] == ["--apply-pending", str(tmp_path)]
    assert build._wait_for_release(tmp_path) == 0
    assert build._wait_for_release(tmp_path) == 0
    assert target.read_bytes() == b"latest"
    assert not pending.exists()


def test_failed_staging_preserves_files(tmp_path):
    target = tmp_path / "hqbuddy.exe"
    pending = tmp_path / "hqbuddy.pending.exe"
    target.write_bytes(b"old")
    pending.write_bytes(b"ready")
    with pytest.raises(FileNotFoundError):
        build._publish(tmp_path / "missing", tmp_path)
    assert target.read_bytes() == b"old"
    assert pending.read_bytes() == b"ready"
    assert len(list(tmp_path.iterdir())) == 2


def test_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "_replace_pending", lambda directory: False)
    monkeypatch.setattr(build.time, "monotonic", Mock(side_effect=[0, 86400]))
    assert build._wait_for_release(tmp_path) == 1


@pytest.mark.skipif(os.name != "nt", reason="Windows sharing violation")
def test_windows_busy_executable(tmp_path):
    target = tmp_path / "hqbuddy.exe"
    target.write_bytes(b"old")
    (tmp_path / "hqbuddy.pending.exe").write_bytes(b"new")
    with target.open("rb"):
        assert not build._replace_pending(tmp_path)
    assert build._replace_pending(tmp_path)
    assert target.read_bytes() == b"new"


def test_notice_once(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "hqbuddy.exe"))
    monkeypatch.setattr(cli.config, "get_config_dir", lambda: str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["hqbuddy", "-h"])
    cli.main()
    capsys.readouterr()
    for args in (["-v"], ["-dl_gui"], ["-cfg", "show", "--json"]):
        cli._version_notice(args)
    assert not list(tmp_path.iterdir())
    for version in ("1.0", "1.1"):
        monkeypatch.setattr(cli, "__version__", version)
        cli._version_notice(["-root"])
        cli._version_notice(["-root"])
        out, err = capsys.readouterr()
        assert not out
        assert err.count(version) == 1


@pytest.mark.parametrize(
    "installed,argv,allowed",
    [
        (None, [], True),
        ("4.1.9", [], True),
        ("4.1.10", [], False),
        ("4.2.0", [], False),
        ("invalid", [], False),
        ("4.1.10", ["--force"], True),
        ("5.0.0", ["-force"], True),
        ("5.0.0", ["--fo"], False),
    ],
)
def test_build_version_gate(tmp_path, monkeypatch, installed, argv, allowed):
    monkeypatch.setattr("hqbuddy.__version__", "4.1.10")
    monkeypatch.setattr(build, "PROXY_DIR", str(tmp_path))
    exe = tmp_path / "hqbuddy.exe"
    if installed:
        exe.touch()
    run = Mock(return_value=Mock(stdout=f"{installed}\n"))
    monkeypatch.setattr(build.subprocess, "run", run)
    steps = [Mock() for _ in range(4)]
    for name, step in zip(("clean", "build", "install_skill", "first_run_reminder"), steps):
        monkeypatch.setattr(build, name, step)
    if allowed:
        build.main(argv)
    else:
        with pytest.raises(SystemExit) as exc:
            build.main(argv)
        assert exc.value.code == (2 if argv else 1)
    assert all(step.call_count == int(allowed) for step in steps)
    if installed and not argv:
        assert run.call_args.args[0] == [str(exe.resolve()), "-v"]
    else:
        run.assert_not_called()


def test_version_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "PROXY_DIR", str(tmp_path))
    (tmp_path / "hqbuddy.exe").touch()
    monkeypatch.setattr(
        build.subprocess, "run", Mock(side_effect=build.subprocess.TimeoutExpired("exe", 30))
    )
    with pytest.raises(SystemExit) as exc:
        build._check_installed_version("4.1.10")
    assert exc.value.code == 1
