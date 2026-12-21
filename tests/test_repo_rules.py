"""Tests for repository language scanner, version hook and staged checks."""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import check_language  # noqa: E402
import repo_checks  # noqa: E402

# Chinese sample characters are constructed from code points so this test
# source stays ASCII (the scanner itself must flag CJK text everywhere).
CJK_ZHONG = chr(0x4E2D)
CJK_WEN = chr(0x6587)
CJK_NOTE = chr(0x6CE8) + chr(0x91CA)
CJK_EXT_A = chr(0x3400)
FULLWIDTH_COMMA = chr(0xFF0C)
ESCAPED_CJK = chr(92) + "u4e2d"
ESCAPED_CJK_2 = chr(92) + "u6587"


def test_scan_text_reports_comments_docstrings_and_fstrings():
    text = (
        '"""docstring"""\n'
        "# plain comment\n"
        "x = 1  # " + CJK_NOTE + "\n"
        'value = f"' + CJK_ZHONG + '={x}"\n'
        'full = "' + FULLWIDTH_COMMA + '"\n'
        'ext = "' + CJK_EXT_A + '"\n'
        'ok = "English only ' + chr(0x2713) + " " + chr(92) + 'u00a0"\n'
    )
    issues = check_language.scan_text(text)
    by_line = {line: category for line, category, _ in issues}
    assert by_line == {
        3: "cjk",
        4: "cjk",
        5: "cjk",
        6: "cjk",
    }


def test_scan_text_reports_unicode_escapes():
    issues = check_language.scan_text(
        'msg = "' + ESCAPED_CJK + ESCAPED_CJK_2 + '"\nok = "' + chr(92) + 'u2713"\n'
    )
    assert issues == [(1, "unicode-escape", ESCAPED_CJK)]


def test_scan_bytes_rejects_invalid_utf8():
    raw = ("// " + CJK_WEN + "\n").encode("gbk")
    issues, kind = check_language.scan_bytes("legacy.c", raw)
    assert kind == "code"
    assert issues and issues[0][1] == "encoding"


def test_docs_and_binary_are_classified():
    assert check_language.classify("README.md") == "doc"
    assert check_language.classify("skills/hqfpga/SKILL.md") == "doc"
    assert check_language.classify("templates/a.v") == "code"
    assert check_language.classify("hqbuddy.exe") == "binary"
    issues, kind = check_language.scan_bytes("README.md", (CJK_ZHONG + "\n").encode("utf-8"))
    assert issues == [] and kind == "doc"


def test_cli_returns_nonzero_with_location(tmp_path):
    (tmp_path / "a.py").write_text("# " + CJK_ZHONG + "\nx = 1\n", encoding="utf-8")
    (tmp_path / "ok.py").write_text("x = 1\n", encoding="utf-8")
    result = check_language.scan_files(tmp_path, ["a.py", "ok.py"])
    assert len(result["violations"]) == 1
    item = result["violations"][0]
    assert item["path"] == "a.py" and item["line"] == 1 and item["category"] == "cjk"


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=check,
    )


def _make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "hooks").mkdir()
    (repo / "tools").mkdir()
    (repo / "hqbuddy").mkdir()
    (repo / "hooks" / "pre-commit").write_text(
        (ROOT / "hooks" / "pre-commit").read_text(encoding="utf-8"),
        encoding="utf-8",
        newline="\n",
    )
    for name in ("check_language.py", "repo_checks.py"):
        (repo / "tools" / name).write_text(
            (ROOT / "tools" / name).read_text(encoding="utf-8"), encoding="utf-8"
        )
    (repo / "hqbuddy" / "__init__.py").write_text('__version__ = "3.75.0"\n', encoding="utf-8")
    (repo / "README.md").write_text(
        "<!-- hqbuddy-version -->\n## Version\n\n3.75.0\n", encoding="utf-8"
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")
    _git(repo, "config", "core.hooksPath", "hooks")
    return repo


def _commit(repo: Path, message: str = "change") -> subprocess.CompletedProcess:
    return _git(repo, "commit", "-m", message, check=False)


def test_version_parser_errors():
    version, err = repo_checks.read_readme_version("## Version\n\n1.0.0\n")
    assert version is None and "missing the version marker" in err
    version, err = repo_checks.read_readme_version(
        "<!-- hqbuddy-version -->\n## Version\n\n1.0.0\n<!-- hqbuddy-version -->\n"
    )
    assert version is None and "duplicate" in err
    version, err = repo_checks.read_readme_version(
        "<!-- hqbuddy-version -->\n## Version\n\nnot-a-version\n"
    )
    assert version is None and "not a valid version" in err
    version, err = repo_checks.read_readme_version(
        "<!-- hqbuddy-version -->\n## Version\n\n1.2.3\n"
    )
    assert version == "1.2.3" and err is None


def test_hook_accepts_matching_versions_and_rejects_mismatch(tmp_path):
    repo = _make_repo(tmp_path)
    (repo / "ok.py").write_text("value = 1\n", encoding="utf-8")
    _git(repo, "add", "ok.py")
    assert _commit(repo).returncode == 0

    (repo / "hqbuddy" / "__init__.py").write_text('__version__ = "3.76.0"\n', encoding="utf-8")
    _git(repo, "add", "hqbuddy/__init__.py")
    proc = _commit(repo)
    assert proc.returncode != 0
    assert "README.md version (3.75.0)" in proc.stderr


def test_hook_rejects_missing_and_duplicate_marker(tmp_path):
    repo = _make_repo(tmp_path)
    (repo / "README.md").write_text("## Version\n\n3.75.0\n", encoding="utf-8")
    (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", "README.md", "a.py")
    proc = _commit(repo)
    assert proc.returncode != 0 and "missing the version marker" in proc.stderr

    (repo / "README.md").write_text(
        "<!-- hqbuddy-version -->\n## Version\n\n3.75.0\n<!-- hqbuddy-version -->\n",
        encoding="utf-8",
    )
    _git(repo, "add", "README.md")
    proc = _commit(repo)
    assert proc.returncode != 0 and "duplicate" in proc.stderr


def test_hook_uses_staged_content_not_working_tree(tmp_path):
    repo = _make_repo(tmp_path)
    # Staged content is consistent, working tree is not -> commit allowed.
    (repo / "README.md").write_text(
        "<!-- hqbuddy-version -->\n## Version\n\n3.75.0\n", encoding="utf-8"
    )
    (repo / "ok.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", "README.md", "ok.py")
    (repo / "README.md").write_text(
        "<!-- hqbuddy-version -->\n## Version\n\n9.9.9\n", encoding="utf-8"
    )
    (repo / "ok.py").write_text("# " + CJK_ZHONG + "\n", encoding="utf-8")
    assert _commit(repo).returncode == 0

    # Staged content inconsistent, working tree consistent -> commit rejected.
    (repo / "hqbuddy" / "__init__.py").write_text('__version__ = "3.77.0"\n', encoding="utf-8")
    _git(repo, "add", "hqbuddy/__init__.py")
    (repo / "hqbuddy" / "__init__.py").write_text('__version__ = "3.75.0"\n', encoding="utf-8")
    (repo / "README.md").write_text(
        "<!-- hqbuddy-version -->\n## Version\n\n3.75.0\n", encoding="utf-8"
    )
    proc = _commit(repo)
    assert proc.returncode != 0 and "3.77.0" in proc.stderr
    _git(repo, "reset", "-q", "HEAD", "--", "hqbuddy/__init__.py", "README.md")


def test_hook_staged_language_checks_add_rename_delete(tmp_path):
    repo = _make_repo(tmp_path)
    # Chinese documentation is allowed.
    (repo / "README.md").write_text(
        "<!-- hqbuddy-version -->\n## Version\n\n3.75.0\n\n" + CJK_ZHONG + "\n",
        encoding="utf-8",
    )
    (repo / "docs.md").write_text(CJK_WEN + "\n", encoding="utf-8")
    _git(repo, "add", "README.md", "docs.md")
    assert _commit(repo).returncode == 0

    # Staged Chinese comment in new file rejected with path/line.
    (repo / "new_file.py").write_text("x = 1\n# " + CJK_ZHONG + "\n", encoding="utf-8")
    _git(repo, "add", "new_file.py")
    proc = _commit(repo)
    assert proc.returncode != 0
    assert "new_file.py:2" in proc.stderr

    # Fix the file and verify it passes.
    (repo / "new_file.py").write_text("x = 1\n# ok\n", encoding="utf-8")
    _git(repo, "add", "new_file.py")
    assert _commit(repo).returncode == 0

    # Rename with Chinese content is checked under the new path.
    (repo / "renamed.py").write_text("y = 2\n# " + CJK_ZHONG + "\n", encoding="utf-8")
    _git(repo, "add", "renamed.py")
    proc = _commit(repo)
    assert proc.returncode != 0 and "renamed.py:2" in proc.stderr
    _git(repo, "rm", "--cached", "-q", "renamed.py")
    (repo / "renamed.py").unlink()

    # Deletion does not produce a false positive even if old blob had Chinese.
    _git(repo, "rm", "-q", "new_file.py")
    assert _commit(repo).returncode == 0


@pytest.mark.parametrize(
    ("bad_line", "expected"),
    [
        ("value = '" + CJK_ZHONG + "'\n", "cjk"),
        ('value = "' + ESCAPED_CJK + '"\n', "unicode-escape"),
        ('value = "' + FULLWIDTH_COMMA + '"\n', "cjk"),
    ],
)
def test_scan_text_categories(bad_line, expected):
    issues = check_language.scan_text(bad_line)
    assert issues and issues[0][1] == expected


def test_unicode_names_and_index_renames(tmp_path):
    repo = _make_repo(tmp_path)
    name = CJK_ZHONG + " sample.py"
    _git(repo, "config", "core.quotePath", "true")
    (repo / name).write_text("# " + CJK_NOTE, encoding="utf8")
    _git(repo, "add", name)
    assert check_language.scan_repo(repo)["violations"][0]["path"] == name
    (repo / name).write_text("# clean", encoding="utf8")
    assert check_language.scan_staged(repo)["violations"][0]["path"] == name
    assert _commit(repo).returncode != 0
    _git(repo, "add", name)
    assert _commit(repo).returncode == 0
    renamed = CJK_WEN + ".py"
    _git(repo, "mv", name, renamed)
    assert check_language.scan_staged(repo)["counts"]["code"] == 1
    _git(repo, "rm", "-f", renamed)
    assert not check_language.scan_staged(repo)["violations"]


def test_extension_b_and_utf16_are_not_skipped():
    assert check_language.scan_text(chr(0x20000))
    assert check_language.scan_text(chr(92) + "U00020000")
    for encoding in ("utf-16", "utf-16-le", "utf-16-be"):
        issues, kind = check_language.scan_bytes("code.py", ("# " + CJK_NOTE).encode(encoding))
        assert kind == "code" and issues
