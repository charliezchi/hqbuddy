#!/usr/bin/env python3
"""Scan repository files for Chinese text in code and report precise locations.

The scanner treats Markdown documentation (including the Chinese README and
user guides) and plain-text vendor notes as documentation.  Every other text
file is code: Python, tests, build scripts, hooks, templates, generated
sources, Tcl/C/Verilog/BAT/linker/constraint/project files and extensionless
scripts.  Binary assets are classified as binary and skipped.

Usage:
    python tools/check_language.py            # scan tracked + untracked files
    python tools/check_language.py --staged   # scan the Git index only
    python tools/check_language.py --root DIR # scan a directory (e.g. export)
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

# Basic CJK, extension A, compatibility ideographs, CJK punctuation,
# full-width forms and small/full-width punctuation commonly used in Chinese.
_CJK_RANGES = (
    (0x3000, 0x303F),
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xF900, 0xFAFF),
    (0xFE10, 0xFE1F),
    (0xFE30, 0xFE4F),
    (0xFF01, 0xFF60),
    (0xFFE0, 0xFFE6),
    (0x20000, 0x2A6DF),
    (0x2A700, 0x2EE5F),
    (0x2F800, 0x2FA1F),
    (0x30000, 0x3347F),
)
CJK_CLASS = "".join(chr(lo) + "-" + chr(hi) for lo, hi in _CJK_RANGES)
CJK_RE = re.compile("[" + CJK_CLASS + "]")
ESCAPE_RE = re.compile(r"\\(?:u([0-9a-fA-F]{4})|U([0-9a-fA-F]{8}))")

DOC_EXTENSIONS = {".md", ".markdown", ".txt", ".pdf"}
BINARY_EXTENSIONS = {
    ".exe",
    ".dll",
    ".zip",
    ".gz",
    ".7z",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".ico",
    ".pdf",
    ".bin",
    ".bit",
    ".vp",
    ".edif",
    ".xpn",
    ".dat",
    ".o",
    ".obj",
    ".pyc",
    ".pyo",
    ".so",
    ".pyd",
    ".db",
    ".sqlite",
}


def _cjk_escape(match: re.Match) -> str | None:
    hex_digits = match.group(1) or match.group(2)
    try:
        char = chr(int(hex_digits, 16))
    except (ValueError, OverflowError):
        return None
    return char if CJK_RE.match(char) else None


def scan_text(text: str) -> list[tuple[int, str, str]]:
    """Return (line_number, category, detail) for each violation in text."""
    issues: list[tuple[int, str, str]] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        match = CJK_RE.search(line)
        if match:
            issues.append((lineno, "cjk", "U+%04X" % ord(match.group(0))))
            continue
        for esc in ESCAPE_RE.finditer(line):
            if _cjk_escape(esc):
                issues.append((lineno, "unicode-escape", esc.group(0)))
                break
    return issues


def classify(path: str) -> str:
    """Return 'doc', 'binary', or 'code' for a repository relative path."""
    suffix = Path(path).suffix.lower()
    if suffix in BINARY_EXTENSIONS:
        return "binary"
    if suffix in DOC_EXTENSIONS:
        return "doc"
    return "code"


def scan_bytes(path: str, data: bytes) -> tuple[list[tuple[int, str, str]], str]:
    """Scan raw bytes; return issues and the classification used."""
    kind = classify(path)
    if kind == "binary":
        return [], "binary"
    if b"\x00" in data:
        return [(0, "encoding", "NUL bytes in text; UTF-8 required")], kind
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        return [(0, "encoding", f"not valid UTF-8 ({exc.reason})")], "code"
    if chr(0xFFFD) in text:
        return [(0, "encoding", "Unicode replacement character in text")], kind
    if kind == "doc":
        return [], "doc"
    return scan_text(text), "code"


def scan_files(root: Path, paths: list[str]) -> dict:
    """Scan the given repository-relative file paths under root."""
    violations: list[dict] = []
    counts = {"code": 0, "doc": 0, "binary": 0}
    for rel in paths:
        full = root / rel
        data = full.read_bytes()
        issues, kind = scan_bytes(rel, data)
        counts[kind] = counts.get(kind, 0) + 1
        for lineno, category, detail in issues:
            violations.append(
                {
                    "path": rel,
                    "line": lineno,
                    "category": category,
                    "detail": detail,
                }
            )
    return {"violations": violations, "counts": counts}


def _git_paths(root: Path, *args: str) -> list[str]:
    """Read NUL-delimited names without Git quoting or whitespace loss."""
    raw = subprocess.check_output(["git", *args, "-z"], cwd=root)
    return [os.fsdecode(name) for name in raw.split(b"\0") if name]


def tracked_files(root: Path) -> list[str]:
    paths = _git_paths(root, "ls-files", "-co", "--exclude-standard")
    deleted = set(_git_paths(root, "ls-files", "--deleted"))
    return [path for path in paths if path not in deleted]


def scan_repo(root: Path) -> dict:
    """Scan all tracked and untracked non-ignored files in the repository."""
    return scan_files(root, tracked_files(root))


def scan_staged(root: Path) -> dict:
    """Scan only content staged in the Git index (added/copied/modified/renamed)."""
    names = _git_paths(root, "diff", "--cached", "--name-only", "--diff-filter=ACMR")
    violations: list[dict] = []
    counts = {"code": 0, "doc": 0, "binary": 0}
    for rel in names:
        data = subprocess.check_output(["git", "show", ":" + rel], cwd=root)
        issues, kind = scan_bytes(rel, data)
        counts[kind] = counts.get(kind, 0) + 1
        for lineno, category, detail in issues:
            violations.append(
                {
                    "path": rel,
                    "line": lineno,
                    "category": category,
                    "detail": detail,
                }
            )
    return {"violations": violations, "counts": counts}


def format_result(result: dict) -> str:
    lines = []
    for item in result["violations"]:
        lines.append("FAIL {path}:{line}: {category} ({detail})".format(**item))
    counts = result["counts"]
    lines.append(
        "[check_language] code={code} doc={doc} binary={binary} violations={n}".format(
            n=len(result["violations"]), **counts
        )
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scan code files for Chinese text.")
    parser.add_argument("--staged", action="store_true", help="scan the Git index only")
    parser.add_argument("--root", default=".", help="repository or directory root")
    parser.add_argument("paths", nargs="*", help="optional relative paths to scan")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    if args.staged:
        result = scan_staged(root)
    elif args.paths:
        result = scan_files(root, args.paths)
    elif (root / ".git").exists():
        result = scan_repo(root)
    else:
        paths = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in ("__pycache__", ".git")]
            for name in filenames:
                paths.append(os.path.relpath(os.path.join(dirpath, name), root))
        result = scan_files(root, paths)
    stream = sys.stderr if args.staged else sys.stdout
    print(format_result(result), file=stream)
    return 1 if result["violations"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
