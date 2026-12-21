# -*- coding: utf-8 -*-
"""Structured results, errors and stable exit codes for ``hqbuddy -soc``.

Exit code contract (design R04):

* 0 - success
* 2 - argument or project error
* 3 - missing environment or unavailable capability
* 4 - tool or artifact failure
* 5 - simulation assertion / expected output failure
* 6 - timeout
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import sys
from typing import Any, Optional

OK = 0
EXIT_ARG = 2
EXIT_ENV = 3
EXIT_TOOL = 4
EXIT_SIM = 5
EXIT_TIMEOUT = 6

# code -> default exit code
CODE_EXIT = {
    # arguments / project
    "BAD_ARGUMENT": EXIT_ARG,
    "UNKNOWN_TARGET": EXIT_ARG,
    "UNKNOWN_PRESET": EXIT_ARG,
    "UNKNOWN_SUBCOMMAND": EXIT_ARG,
    "PROJECT_NOT_FOUND": EXIT_ARG,
    "PROJECT_AMBIGUOUS": EXIT_ARG,
    "PROJECT_INVALID": EXIT_ARG,
    "PROJECT_CONFLICT": EXIT_ARG,
    "PROJECT_PATH_ESCAPE": EXIT_ARG,
    "UNKNOWN_SCHEMA": EXIT_ARG,
    "TARGET_MISMATCH": EXIT_ARG,
    "ALREADY_EXISTS": EXIT_ARG,
    "INVALID_PACKAGE": EXIT_ARG,
    "UNSUPPORTED_ARCHIVE": EXIT_ARG,
    "BAD_REMAP": EXIT_ARG,
    "BAD_FORMAT": EXIT_ARG,
    # environment / capability
    "TOOL_MISSING": EXIT_ENV,
    "TOOL_CONFIG_INVALID": EXIT_ENV,
    "TOOL_ARCH_MISMATCH": EXIT_ENV,
    "PROJECT_NOT_ADAPTED": EXIT_ENV,
    "UNSUPPORTED": EXIT_ENV,
    "PRELOAD_UNAVAILABLE": EXIT_ENV,
    "SIMLIB_MISSING": EXIT_ENV,
    "MODEL_MISSING": EXIT_ENV,
    "MODEL_UNTRUSTED": EXIT_ENV,
    "LICENSE_UNAVAILABLE": EXIT_ENV,
    "MISSING_OFFLINE_PACKAGE": EXIT_ENV,
    # tool / artifact / install
    "TOOL_FAILED": EXIT_TOOL,
    "ARTIFACT_INVALID": EXIT_TOOL,
    "ARTIFACT_STALE": EXIT_TOOL,
    "MERGE_FAILED": EXIT_TOOL,
    "CHECKSUM_FAILED": EXIT_TOOL,
    "VERIFY_FAILED": EXIT_TOOL,
    "INSTALL_FAILED": EXIT_TOOL,
    "INSTALL_PERMISSION_DENIED": EXIT_TOOL,
    "UNTRUSTED_PACKAGE": EXIT_TOOL,
    "CONCURRENT_BUILD": EXIT_TOOL,
    # simulation semantics
    "SIM_MISMATCH": EXIT_SIM,
    "UART_MISMATCH": EXIT_SIM,
    "ASSERTION_FAILED": EXIT_SIM,
    "TIMEOUT": EXIT_TIMEOUT,
}


class SocError(Exception):
    """Structured error carrying the CLI result contract fields."""

    def __init__(self, code: str, message: str, *,
                 exit_code: Optional[int] = None,
                 stage: Optional[str] = None,
                 next: Optional[str] = None,
                 target: Optional[str] = None,
                 mode: Optional[str] = None,
                 details: Optional[dict] = None,
                 tools: Optional[list] = None,
                 artifacts: Optional[list] = None,
                 warnings: Optional[list] = None,
                 log: Optional[str] = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.exit_code = exit_code if exit_code is not None else CODE_EXIT.get(code, EXIT_TOOL)
        self.stage = stage
        self.next = next
        self.target = target
        self.mode = mode
        self.details = details or {}
        self.tools = list(tools or [])
        self.artifacts = list(artifacts or [])
        self.warnings = list(warnings or [])
        self.log = log

    def to_result(self, command: str) -> "Result":
        return Result(
            command=command,
            target=self.target,
            mode=self.mode,
            ok=False,
            exit_code=self.exit_code,
            code=self.code,
            stage=self.stage,
            message=self.message,
            tools=self.tools,
            artifacts=self.artifacts,
            warnings=self.warnings,
            log=self.log,
            next=self.next,
            details=self.details,
        )


@dataclass
class Result:
    """Machine-readable result of one ``-soc`` invocation."""

    command: str
    target: Optional[str] = None
    mode: Optional[str] = None
    ok: bool = True
    exit_code: int = OK
    code: str = "OK"
    stage: Optional[str] = None
    message: str = ""
    tools: list = field(default_factory=list)
    artifacts: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    log: Optional[str] = None
    next: Optional[str] = None
    details: dict = field(default_factory=dict)
    schema: int = 1

    def to_dict(self) -> dict:
        obj: dict[str, Any] = {
            "schema": self.schema,
            "command": self.command,
            "target": self.target,
            "mode": self.mode,
            "ok": self.ok,
            "exit_code": self.exit_code,
            "code": self.code,
            "stage": self.stage,
            "message": self.message,
            "tools": self.tools,
            "artifacts": self.artifacts,
            "warnings": self.warnings,
            "log": self.log,
            "next": self.next,
        }
        # Only add details when present so the common shape stays compact.
        if self.details:
            obj["details"] = self.details
        return obj

    def emit_json(self, stream=None) -> None:
        stream = stream or sys.stdout
        text = json.dumps(self.to_dict(), ensure_ascii=False, indent=2)
        stream.write(text + "\n")
        stream.flush()

    def emit_human(self, stream=None) -> None:
        """Human readable rendering with stable English anchors."""
        stream = stream or sys.stdout
        if self.ok:
            anchor = "[OK]"
        else:
            anchor = "[FAIL]"
        if self.message:
            stream.write(f"{anchor} {self.message}\n")
        for item in self.tools:
            if isinstance(item, dict):
                name = item.get("name") or item.get("key") or "tool"
                state = item.get("status") or ("ok" if item.get("ok") else "missing")
                detail = item.get("detail") or item.get("exe") or ""
                version = item.get("version") or ""
                source = item.get("source") or ""
                parts = [f"{name}: {state}"]
                if detail:
                    parts.append(str(detail))
                if version:
                    parts.append(f"version={version}")
                if source:
                    parts.append(f"source={source}")
                stream.write("  " + "  ".join(parts) + "\n")
            else:
                stream.write(f"  {item}\n")
        for item in self.artifacts:
            if isinstance(item, dict):
                path = item.get("path") or item.get("file") or ""
                stream.write(f"  [artifact] {path}\n")
            else:
                stream.write(f"  [artifact] {item}\n")
        for warn in self.warnings:
            if isinstance(warn, dict):
                warn = warn.get("message") or json.dumps(warn, ensure_ascii=False)
            stream.write(f"Warning: {warn}\n")
        if self.log:
            stream.write(f"  [log] {self.log}\n")
        if self.next and not self.ok:
            stream.write(f"Next: {self.next}\n")
        if self.stage:
            stream.write(f"Stage: {self.stage}\n")
        stream.flush()
