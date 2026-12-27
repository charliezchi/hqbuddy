"""Tests for the layered English help system and side-effect-free help routing."""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from hqbuddy import __version__  # noqa: E402
from hqbuddy.cli import commands  # noqa: E402
from hqbuddy.cli import help as help_mod  # noqa: E402


def _base_env(appdata: Path) -> dict:
    env = {
        k: os.environ[k]
        for k in (
            "SYSTEMROOT",
            "COMSPEC",
            "TEMP",
            "TMP",
            "PATHEXT",
            "USERPROFILE",
            "HOMEDRIVE",
            "HOMEPATH",
            "WINDIR",
            "LOCALAPPDATA",
        )
        if k in os.environ
    }
    env["APPDATA"] = str(appdata)
    env["PYTHONPATH"] = str(REPO_ROOT)
    return env


def run_cli(args, *, cwd=None, appdata=None, timeout=60):
    env = _base_env(appdata or Path(cwd or REPO_ROOT) / "appdata_isolated")
    return subprocess.run(
        [sys.executable, "-m", "hqbuddy", *args],
        cwd=str(cwd or REPO_ROOT),
        env=env,
        capture_output=True,
        timeout=timeout,
    )


def _text(proc) -> str:
    return proc.stdout.decode("utf-8", "replace") + proc.stderr.decode("utf-8", "replace")


def _run_cli_many(argv_list, *, cwd, appdata, workers=8):
    """Run independent read-only help probes concurrently, preserving order."""
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(argv_list)))) as pool:
        futures = [pool.submit(run_cli, argv, cwd=cwd, appdata=appdata) for argv in argv_list]
        return [future.result() for future in futures]


_CJK_CLASS = "".join(
    chr(lo) + "-" + chr(hi) for lo, hi in ((0x3000, 0x303F), (0x3400, 0x4DBF), (0x4E00, 0x9FFF))
)
_CJK_PATTERN = __import__("re").compile("[" + _CJK_CLASS + "]")


def _has_cjk(text: str) -> bool:
    return bool(_CJK_PATTERN.search(text))


def test_h01_main_help_identical_short_english():
    tmp = Path(__file__).resolve().parent / ".help_tmp"
    tmp.mkdir(exist_ok=True)
    outs = []
    for args in ([], ["-h"], ["--help"]):
        proc = run_cli(args, cwd=tmp, appdata=tmp / "appdata")
        assert proc.returncode == 0, _text(proc)
        outs.append(proc.stdout.decode("utf-8"))
    assert outs[0] == outs[1] == outs[2]
    lines = outs[0].splitlines()
    assert len(lines) <= 45
    assert 20 <= len(lines) <= 45
    assert not _has_cjk(outs[0])
    for needle in (
        "Usage:",
        "HqBuddy",
        "setup",
        "project",
        "implement",
        "analysis",
        "simulation",
        "debug",
        "soc",
        "utility",
        "-h all",
        "-h <command>",
        __version__,
    ):
        assert needle in outs[0]


def test_h02_index_covers_every_public_command_and_group():
    all_text = run_cli(["-h", "all"]).stdout.decode("utf-8")
    assert not _has_cjk(all_text)
    public = commands.public_commands()
    assert len(public) >= 60
    for entry in public:
        assert entry["name"] in all_text, entry["name"]
        for alias in entry["aliases"]:
            assert alias in all_text, alias
    assert "-dl_gui" not in all_text  # internal entry is not advertised
    assert "-soc" in all_text and "-new_soc" not in all_text
    for group in commands.GROUPS:
        text = run_cli(["-h", group]).stdout.decode("utf-8")
        assert not _has_cjk(text)
        group_entries = commands.group_commands(group)
        assert group_entries
        for entry in group_entries:
            assert entry["name"] in text
            assert entry["examples"], entry["name"]
            assert entry["examples"][0] in text
        for entry in public:
            if entry["group"] != group:
                pattern = __import__("re").compile(
                    r"^\s+" + __import__("re").escape(entry["name"]) + r" - ", __import__("re").M
                )
                assert not pattern.search(text), (entry["name"], group)


def test_h03_command_help_for_every_command(tmp_path):
    main_text = help_mod.main_help()
    entries = commands.public_commands()
    probes = _run_cli_many(
        [["-h", entry["name"]] for entry in entries],
        cwd=tmp_path,
        appdata=tmp_path / "appdata",
    )
    for entry, proc in zip(entries, probes):
        name = entry["name"]
        assert proc.returncode == 0, (name, _text(proc))
        text_a = proc.stdout.decode("utf-8").replace("\r\n", "\n")
        b = help_mod.route_help([name, "-h"])
        assert b == (0, text_a), name
        if name != "-h":
            c = help_mod.route_help([name, "--help"])
            assert c == (0, text_a), name
        assert not _has_cjk(text_a), name
        assert text_a != main_text, name
        assert "Usage:" in text_a or "usage:" in text_a, name
        assert "Dependencies:" in text_a and "Side effects:" in text_a, name
        assert entry["summary"] in text_a or entry.get("help_provider"), name
        for example in entry["examples"]:
            assert example in text_a, (name, example)


def test_h04_nested_command_help(tmp_path):
    soc_subs = (
        "list",
        "doctor",
        "new",
        "status",
        "build",
        "merge",
        "sim",
        "setup",
        "bin",
        "fw",
        "ocd",
        "boardtest",
    )
    probes = _run_cli_many(
        [["-soc", sub, "--help"] for sub in soc_subs],
        cwd=tmp_path,
        appdata=tmp_path / "appdata",
    )
    for sub, proc in zip(soc_subs, probes):
        text = proc.stdout.decode("utf-8")
        assert proc.returncode == 0, (sub, _text(proc))
        assert not _has_cjk(text)
        assert "usage: hqbuddy -soc" in text.lower(), sub
        assert "--json" in text, sub
        assert "Traceback" not in text
    cases = (
        (["-rtl", "-h"], "hqbuddy -rtl"),
        (["-fsm", "-h"], "hqbuddy -fsm"),
        (["-insight_x", "--help"], "status"),
        (["-xpn", "--help"], "export"),
        (["-eco", "--help"], "rollback"),
        (["-wave", "--help"], "hqbuddy -wave"),
        (["-native", "--help"], "hqbuddy -native"),
        (["-report", "--help"], "hqbuddy -report"),
    )
    probes = _run_cli_many([args for args, _ in cases], cwd=tmp_path, appdata=tmp_path / "appdata")
    for (args, needle), proc in zip(cases, probes):
        text = proc.stdout.decode("utf-8") + proc.stderr.decode("utf-8")
        assert proc.returncode == 0, (args, _text(proc))
        assert not _has_cjk(text)
        assert needle in text, (args, text[:200])
        assert "Traceback" not in text


def test_h05_help_has_no_side_effects(tmp_path):
    appdata = tmp_path / "appdata_missing"
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    for args in (
        ["-h"],
        ["-h", "-cfg"],
        ["-h", "-clean"],
        ["-cfg", "--help"],
        ["-cfg", "-h"],
        ["-build", "-h"],
        ["-clean", "-h"],
        ["-dl", "-h"],
        ["-hqui", "-h"],
        ["-soc", "setup", "--help"],
        ["-xpn", "--help"],
        ["-rtl", "-h"],
        ["-insight_x", "--help"],
        ["-wave", "--help"],
        ["-native", "--help"],
    ):
        proc = run_cli(args, cwd=cwd, appdata=appdata)
        assert proc.returncode == 0, (args, _text(proc))
        assert not _has_cjk(_text(proc))
        assert not (appdata / "hqbuddy").exists(), args
        assert list(cwd.iterdir()) == [], args
    # Damaged config does not break help and is not modified.
    cfg_dir = appdata / "hqbuddy"
    cfg_dir.mkdir(parents=True)
    cfg = cfg_dir / "config.json"
    bad = "{not json"
    cfg.write_text(bad, encoding="utf-8")
    proc = run_cli(["-h", "-cfg"], cwd=cwd, appdata=appdata)
    assert proc.returncode == 0
    assert cfg.read_text(encoding="utf-8") == bad


def test_h06_unknown_topics_and_argument_errors(tmp_path):
    for topic in ("nonsense", "bogus_command"):
        proc = run_cli(["-h", topic], cwd=tmp_path, appdata=tmp_path / "appdata")
        assert proc.returncode != 0
        text = _text(proc)
        assert not _has_cjk(text)
        assert "unknown help topic" in text.lower()
        assert "-h all" in text
    proc = run_cli(["-zzz_unknown"], cwd=tmp_path, appdata=tmp_path / "appdata")
    assert proc.returncode != 0
    assert list(tmp_path.iterdir()) == [tmp_path / "appdata"] or list(tmp_path.iterdir()) == []
    # Unknown nested command must fail, not run a default build.
    proc = run_cli(["-soc", "bogus"], cwd=tmp_path, appdata=tmp_path / "appdata")
    assert proc.returncode != 0
    assert not any(p.name.endswith(".hqprj") for p in tmp_path.iterdir())
    # Unknown -cfg subcommand
    proc = run_cli(["-cfg", "bogus"], cwd=tmp_path, appdata=tmp_path / "appdata")
    assert proc.returncode == 2
    assert not _has_cjk(_text(proc))


def test_h06_passthrough_help_not_intercepted(monkeypatch):
    import hqbuddy.__main__ as entry

    calls = {}
    monkeypatch.setattr(entry, "cmd_gui", lambda args: calls.setdefault("gui", args))
    monkeypatch.setattr(entry, "cmd_launch_cmd", lambda args: calls.setdefault("cmd", args))
    monkeypatch.setattr(entry, "cmd_cable", lambda args: calls.setdefault("cable", args))
    cases = [
        (["-hqui", "--", "-h"], "gui", ["--", "-h"]),
        (["-cmd", "-e", "puts -h"], "cmd", ["-e", "puts -h"]),
        (["-cmd", "-e", "-h"], "cmd", ["-e", "-h"]),
        (["-cable", "--", "--help"], "cable", ["--", "--help"]),
    ]
    for argv, key, expected in cases:
        calls.clear()
        monkeypatch.setattr(sys, "argv", ["hqbuddy", *argv])
        entry.main()
        assert calls.get(key) == expected, argv


def test_dispatch_tables_cover_public_commands():
    import importlib

    import hqbuddy.__main__ as entry

    module_handlers = set(entry._MODULE_HANDLERS)
    local_handlers = set(entry._LOCAL_HANDLERS)
    special = set(entry._SPECIAL_COMMANDS)
    assert not (module_handlers & local_handlers)
    assert not (module_handlers & special)
    assert not (local_handlers & special)
    for item in commands.public_commands():
        name = item["name"]
        if name == "-h":
            continue
        assert name in module_handlers or name in local_handlers or name in special, name
    for module_name, function_name in entry._MODULE_HANDLERS.values():
        module = importlib.import_module(f".{module_name}", "hqbuddy")
        assert callable(getattr(module, function_name))
    for function_name in entry._LOCAL_HANDLERS.values():
        assert callable(getattr(entry, function_name))


def test_h07_examples_are_parseable_and_consistent():
    for entry in commands.public_commands():
        name = entry["name"]
        text = help_mod.command_help(entry)
        for example in entry["examples"]:
            tokens = shlex.split(example)
            assert tokens and tokens[0] == "hqbuddy", (name, example)
            if name not in ("-h",):
                assert tokens[1] == name, (name, example)
            for token in tokens[2:]:
                if token.startswith("-"):
                    assert token.lstrip("-") in text.replace("-", ""), (name, token)
            assert example in text


def test_l03_main_wraps_unexpected_errors_and_interrupts(monkeypatch, capsys):
    import hqbuddy.__main__ as entry

    def boom(args):
        raise RuntimeError("boom")

    monkeypatch.setattr(sys, "argv", ["hqbuddy", "-v"])
    monkeypatch.setattr(entry, "_dispatch", boom)
    with pytest.raises(SystemExit) as ei:
        entry.main()
    captured = capsys.readouterr()
    assert ei.value.code == 1
    assert "Error: unexpected failure (RuntimeError: boom)" in captured.err
    assert "Traceback" not in captured.err

    def interrupt(args):
        raise KeyboardInterrupt()

    monkeypatch.setattr(entry, "_dispatch", interrupt)
    with pytest.raises(SystemExit) as ei:
        entry.main()
    captured = capsys.readouterr()
    assert ei.value.code == 130
    assert "Error: interrupted" in captured.err
    assert "Traceback" not in captured.err


def test_h07_safe_examples_run_with_isolated_config(tmp_path):
    safe_examples = [
        (["-h"], 0),
        (["-h", "all"], 0),
        (["-v"], 0),
        (["-cfg"], 0),
        (["-cfg", "scan", "--json"], 0),
    ]
    for args, expected in safe_examples:
        proc = run_cli(args, cwd=tmp_path, appdata=tmp_path / "appdata")
        assert proc.returncode == expected, (args, _text(proc))
        assert not _has_cjk(_text(proc))
    assert not (tmp_path / "appdata" / "hqbuddy" / "config.json").exists()


def test_h08_plain_output_readable_without_ansi_or_truncation(tmp_path):
    for args in (
        ["-h"],
        ["-h", "all"],
        ["-h", "implement"],
        ["-h", "-insight_x"],
        ["-h", "-soc"],
        ["-soc", "setup", "--help"],
    ):
        proc = run_cli(args, cwd=tmp_path, appdata=tmp_path / "appdata")
        data = proc.stdout
        assert b"\x1b[" not in data, args
        text = data.decode("utf-8")
        assert "\ufffd" not in text
        assert not _has_cjk(text)
    # Narrow terminal does not alter or truncate static help.
    normal = run_cli(["-h", "-insight_x"]).stdout
    env = os.environ.copy()
    env["COLUMNS"] = "40"
    env["PYTHONPATH"] = str(REPO_ROOT)
    narrow = subprocess.run(
        [sys.executable, "-m", "hqbuddy", "-h", "-insight_x"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        timeout=60,
    )
    assert narrow.returncode == 0 and narrow.stdout == normal
    assert b"capture" in normal


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_project_help_skips_gui(tmp_path, monkeypatch, capsys, flag):
    from hqbuddy import __main__ as cli

    project = tmp_path / "demo.HQPRJ"
    project.touch()
    calls = []
    monkeypatch.setattr(cli, "cmd_gui", calls.append)
    monkeypatch.setattr(sys, "argv", ["hqbuddy", str(project), flag])
    cli.main()
    assert not calls
    assert "Usage:" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["hqbuddy", str(project)])
    cli.main()
    assert calls == [[str(project)]]
