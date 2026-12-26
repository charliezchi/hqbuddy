"""Layered English help rendering driven by the central command index."""

from __future__ import annotations

import difflib
import importlib

from .. import __version__
from .commands import BY_NAME, COMMANDS, GROUPS, group_commands, resolve_topic

MAIN_HELP_MAX_LINES = 45


def _provider_help(entry: dict) -> str | None:
    dotted = entry.get("help_provider")
    if not dotted:
        return None
    module_name, _, attr = dotted.partition(":")
    module = importlib.import_module(module_name)
    provider = getattr(module, attr)
    return provider(*entry.get("provider_args", [])).rstrip()


def _common_footer(entry: dict) -> list[str]:
    lines = []
    if entry.get("details"):
        lines.extend(["", entry["details"]])
    lines.extend(["", "Dependencies: " + _needs_text(entry.get("needs_install"))])
    lines.append("Side effects: " + entry.get("writes", "none"))
    lines.append("JSON output: " + entry.get("json", "no"))
    lines.append("Exit codes: " + entry.get("exit_codes", "0,1"))
    if entry.get("aliases"):
        lines.append("Aliases: " + ", ".join(entry["aliases"]))
    if entry.get("examples"):
        lines.append("Examples:")
        for example in entry["examples"]:
            lines.append("  " + example)
    lines.append("Group: " + entry["group"] + " (hqbuddy -h " + entry["group"] + ")")
    return lines


def _needs_text(value: str) -> str:
    if value == "yes":
        return "requires an HqFpga installation"
    if value == "partial":
        return "some operations require an HqFpga installation"
    return "no HqFpga installation required"


def command_help(entry: dict) -> str:
    """Render detailed help for one command from its authoritative parser or metadata."""
    provider = _provider_help(entry)
    if provider:
        lines = [provider]
        lines.extend(_common_footer(entry))
        return "\n".join(lines) + "\n"
    lines = [
        "Usage: " + entry["usage"],
        "",
        entry["summary"],
    ]
    if entry.get("options"):
        lines.extend(["", "Options:"])
        for option in entry["options"]:
            lines.append("  " + option)
    lines.extend(_common_footer(entry))
    return "\n".join(lines) + "\n"


def main_help() -> str:
    """Render the compact main help (target 24-40 lines, hard maximum 45)."""
    lines = [
        "HqBuddy " + __version__ + " - command-line toolkit for XiST HqFpga",
        "",
        "Usage:",
        "  hqbuddy -h [all|<group>|<command>]    Layered help (see groups below)",
        "  hqbuddy <command> [options]           Run one command",
        "  hqbuddy <project.hqprj>               Open a project in HqFpga GUI",
        "",
        "Common workflows:",
        "  First time:   hqbuddy -cfg scan          discover HqFpga installations",
        "                hqbuddy -cfg use <path>    pin a specific installation",
        "                hqbuddy -root             verify the selected root path",
        "  New project:  hqbuddy -new_prj demo -device SA5Z-30-D1-8U213C",
        "  Build FPGA:   hqbuddy -native demo.hqprj   or   hqbuddy -build demo.hqprj",
        "  SoC:          hqbuddy -soc new demo --target tinysoc",
        "  Diagnose:     hqbuddy -doctor demo.hqprj   hqbuddy -status demo.hqprj",
        "",
        "Command groups:",
        "  setup       Config, install selection, toolchains, GUI launch, self-checks",
        "  project     Project creation, editing, inspection, migration, device data",
        "  implement   Flow scripts, native/build flows, OOC synthesis, IP and encryption",
        "  analysis    Reports, RTL/FSM, netlists, ECO, timing, pins and optimization",
        "  simulation  Gate-level simulation, VCD queries and HQWave viewing",
        "  debug       HqInsight, Insight X, resident session, cable and downloader",
        "  soc         Unified ARM and Tiny_SoC workflows",
        "  utility     Cleanup, documentation, PMIC and regression helpers",
        "",
        "More help:",
        "  hqbuddy -h all            Index of every public command and alias",
        "  hqbuddy -h <group>        Commands in one group with examples",
        "  hqbuddy -h <command>      Detailed help for one command",
        "  hqbuddy <command> -h      Same detailed command help",
        "  hqbuddy -v                Print version (" + __version__ + ")",
    ]
    if len(lines) > MAIN_HELP_MAX_LINES:  # pragma: no cover - guarded by tests
        raise AssertionError("main help exceeds line limit")
    return "\n".join(lines) + "\n"


def all_help() -> str:
    """Render the grouped index of all public commands."""
    lines = [
        "HqBuddy " + __version__ + " - all public commands",
        "",
        "Use 'hqbuddy -h <command>' or 'hqbuddy <command> -h' for details.",
    ]
    for group, meta in GROUPS.items():
        lines.extend(["", meta["title"] + " (" + group + "):"])
        for entry in group_commands(group):
            names = entry["name"]
            if entry["aliases"]:
                names += " (" + ", ".join(entry["aliases"]) + ")"
            lines.append("  " + names.ljust(30) + entry["summary"])
    return "\n".join(lines) + "\n"


def group_help(group: str) -> str:
    """Render one command group with purposes and one or two examples."""
    meta = GROUPS[group]
    lines = [meta["title"] + " (" + group + ")", meta["summary"], ""]
    entries = group_commands(group)
    if not entries:
        lines.append("(no commands in this group)")
        return "\n".join(lines) + "\n"
    for entry in entries:
        lines.append("  " + entry["name"] + " - " + entry["summary"])
        for example in entry["examples"][:2]:
            lines.append("      example: " + example)
    lines.extend(["", "Details: hqbuddy -h <command>   All commands: hqbuddy -h all"])
    return "\n".join(lines) + "\n"


def lookup_help(topic: str) -> tuple[int, str]:
    """Resolve one help topic; return (exit_code, text)."""
    if topic.strip().lower() == "all":
        return 0, all_help()
    kind, entry = resolve_topic(topic)
    if kind == "command" and entry is not None:
        return 0, command_help(entry)
    if kind == "group":
        return 0, group_help(topic.strip().lower())
    choices = []
    for item in COMMANDS:
        if not item["internal"]:
            choices.append(item["name"])
            choices.extend(item["aliases"])
    choices.extend(GROUPS.keys())
    suggestion = difflib.get_close_matches(topic, choices, n=3, cutoff=0.5)
    message = "Error: unknown help topic: " + repr(topic)
    if suggestion:
        message += "\nDid you mean: " + ", ".join(suggestion)
    message += "\nNext: hqbuddy -h all"
    return 2, message + "\n"


def help_flag_for_command(token: str) -> bool:
    """Return True when a leading command token is registered in the index."""
    return token in BY_NAME or token in GROUPS


# Commands whose parsers own nested subcommand help (only intercept the direct
# "<command> -h/--help" form and delegate deeper help to the parser).
_PARSER_OWNED_HELP = {
    "-soc",
    "-rtl",
    "-fsm",
    "-insight_x",
    "-xpn",
    "-xpn2bin",
    "-eco",
    "-wave",
    "-gatesim",
    "-gen_hqip",
    "-encrypt",
    "-serv",
}
# Commands that pass raw arguments through to external tools or scripts.
_PASSTHROUGH_ARGS = {"-hqui", "-cmd", "-cable", "-dl"}


def route_help(argv: list[str]) -> tuple[int, str] | None:
    """Return ``(exit_code, text)`` for a help request, or None to dispatch normally.

    Valid help requests are handled before configuration reads, tool discovery
    or any business side effect.  Arguments after ``--`` and script/expression
    arguments passed to passthrough commands are never interpreted as help.
    """
    if not argv:
        return 0, main_help()
    first = argv[0]
    if first in ("-h", "--help"):
        if len(argv) == 1:
            return 0, main_help()
        return lookup_help(argv[1])
    if not first.startswith("-") and first.lower().endswith(".hqprj"):
        for token in argv[1:]:
            if token == "--":
                break
            if token in ("-h", "--help"):
                return 0, command_help(BY_NAME["-hqui"])
        return None
    entry = BY_NAME.get(first)
    if entry is None:
        return None
    if len(argv) >= 2 and argv[1] in ("-h", "--help"):
        return 0, command_help(entry)
    if first in _PASSTHROUGH_ARGS or first in _PARSER_OWNED_HELP:
        return None
    for token in argv[1:]:
        if token == "--":
            break
        if token in ("-h", "--help"):
            return 0, command_help(entry)
    return None
