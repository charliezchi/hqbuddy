#!/usr/bin/env python3
"""Export an offline hqbuddy source distribution package (for users without GitHub access).

Usage:
    python export.py                 # package into the repository root
    python export.py -o <dir>        # specify output directory

Produces hqbuddy_v<version>_src.zip; after extraction it contains a hqbuddy_v<version>/ directory:
    build.py            one-click build script (the recipient runs python build.py to build the exe)
    hqbuddy/            Python source package (requires Python 3.10+)
    templates/          project templates (needed by -new_prj / -soc etc., already embedded in the exe)
    reference/          public user guides and command reference (Chinese Markdown)
    skills/             AI Agent skill files
    install_skill.py    skill installation script
    README.md           usage instructions
    LICENSE             license

Note: the package does not include hqbuddy.exe — the recipient runs `python build.py` in the
extracted directory (which automatically installs PyInstaller, builds hqbuddy.exe, and registers it on PATH).
"""

import os
import re
import sys
import zipfile

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PKG_DIR = os.path.join(SCRIPT_DIR, "hqbuddy")

BUNDLED = [
    ("build.py", "build.py"),
    ("README.md", "README.md"),
    ("LICENSE", "LICENSE"),
    ("install_skill.py", "install_skill.py"),
    ("AGENTS.md", "AGENTS.md"),
    ("pyproject.toml", "pyproject.toml"),
    ("requirements-dev.txt", "requirements-dev.txt"),
]

TREES = ["hqbuddy", "templates", "skills", "reference", "tools", "hooks"]


def get_version() -> str:
    m = re.search(
        r'__version__\s*=\s*"([^"]+)"',
        open(os.path.join(PKG_DIR, "__init__.py"), encoding="utf-8").read(),
    )
    if not m:
        print("[FAIL] cannot read version from hqbuddy/__init__.py")
        sys.exit(1)
    return m.group(1)


def iter_tree(subdir: str):
    """Walk a repository subdirectory, skipping __pycache__ and bytecode files."""
    root = os.path.join(SCRIPT_DIR, subdir)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for name in filenames:
            if name.endswith((".pyc", ".pyo")):
                continue
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, SCRIPT_DIR)
            yield full, rel


def main():
    out_dir = SCRIPT_DIR
    args = sys.argv[1:]
    i = 0
    while i < len(args):
        if args[i] in ("-o", "--out"):
            if i + 1 >= len(args):
                print("[FAIL] -o requires an output directory argument")
                sys.exit(1)
            out_dir = args[i + 1]
            i += 2
        else:
            print(f"[FAIL] unknown argument: {args[i]} (supported: -o <dir>)")
            sys.exit(1)

    version = get_version()
    zip_name = f"hqbuddy_v{version}_src.zip"
    zip_path = os.path.join(out_dir, zip_name)
    top = f"hqbuddy_v{version}"
    os.makedirs(out_dir, exist_ok=True)

    print(f"Generating {zip_path} ...")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for src, arc in BUNDLED:
            full = os.path.join(SCRIPT_DIR, src)
            if not os.path.isfile(full):
                print(f"[FAIL] missing file: {full}")
                sys.exit(1)
            z.write(full, f"{top}/{arc}")
        for subdir in TREES:
            for full, rel in iter_tree(subdir):
                z.write(full, f"{top}/{rel.replace(os.sep, '/')}")

    n_files = len(zipfile.ZipFile(zip_path).namelist())
    size_mb = os.path.getsize(zip_path) / 1024 / 1024
    print(f"[OK] export complete: {zip_path}")
    print(f"     {n_files} files, {size_mb:.1f} MB")
    print(
        "     contents: build.py / hqbuddy/ source / templates/ / README.md / "
        "LICENSE / install_skill.py / skills/ / reference/ / tools/ / hooks/"
    )
    print(
        "     After extracting, the recipient runs python build.py in the directory to build "
        "hqbuddy.exe (requires Python 3.10+; PyInstaller is installed automatically)."
    )


if __name__ == "__main__":
    main()
