#!/usr/bin/env python3
"""Pre-commit checks for hqbuddy.

Validates the staged hqbuddy/__init__.py version against the version line in
staged README.md (located by the ``<!-- hqbuddy-version -->`` marker), then
runs the staged language scan.  Uses only the standard library and Python 3.8
compatible syntax so the hook works without development dependencies.

Exit status 0 allows the commit; 1 rejects it with an actionable message.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_language  # noqa: E402

MARKER = "<!-- hqbuddy-version -->"
VERSION_RE = re.compile(r'^__version__\s*=\s*["\']([^"\']+)["\']', re.MULTILINE)
README_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")


def _staged(root: Path, rel: str) -> str | None:
    proc = subprocess.run(["git", "show", ":" + rel], cwd=str(root), capture_output=True)
    if proc.returncode != 0:
        return None
    return proc.stdout.decode("utf-8-sig", "replace")


def read_readme_version(text: str) -> tuple[str | None, str | None]:
    """Return (version, error) parsed from marked README content."""
    count = text.count(MARKER)
    if count == 0:
        return None, "README.md is missing the version marker " + MARKER
    if count > 1:
        return None, "README.md contains duplicate " + MARKER + " markers"
    after = text.split(MARKER, 1)[1]
    lines = after.splitlines()
    heading = None
    for i, line in enumerate(lines):
        if line.strip():
            heading = i
            break
    if heading is None or not lines[heading].strip().startswith("#"):
        return None, "README.md must place a '## ...' version heading after " + MARKER
    for line in lines[heading + 1 :]:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            break
        if not README_VERSION_RE.match(stripped):
            return None, "README.md version line is not a valid version: %r" % stripped
        return stripped, None
    return None, "README.md is missing the version line under the version heading"


def check_versions(root: Path) -> list[str]:
    errors: list[str] = []
    init_text = _staged(root, "hqbuddy/__init__.py")
    if init_text is None:
        errors.append("hqbuddy/__init__.py is missing from the staged commit")
    readme_text = _staged(root, "README.md")
    if readme_text is None:
        errors.append("README.md is missing from the staged commit")
    if errors:
        return errors
    match = VERSION_RE.search(init_text)
    if not match:
        errors.append("hqbuddy/__init__.py has no __version__ assignment")
        init_version = None
    else:
        init_version = match.group(1)
    readme_version, err = read_readme_version(readme_text)
    if err:
        errors.append(err)
    if init_version and readme_version and init_version != readme_version:
        errors.append(
            "README.md version (%s) != hqbuddy/__init__.py __version__ (%s)"
            % (readme_version, init_version)
        )
    return errors


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "--staged":
        root = Path.cwd()
    else:
        root = Path.cwd()
    errors = check_versions(root)
    result = check_language.scan_staged(root)
    for item in result["violations"]:
        errors.append("%(path)s:%(line)s: Chinese text in code (%(category)s %(detail)s)" % item)
    if errors:
        print("commit rejected:", file=sys.stderr)
        for err in errors:
            print("  - " + err, file=sys.stderr)
        print("Fix the problems above and retry the commit.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
