"""Tests for shared file reading and hashing helpers."""

from __future__ import annotations

import hashlib

import pytest

from hqbuddy import utils
from hqbuddy.hqprj_parser import read_ddf_depth

GBK_TEXT = chr(0x4E2D) + chr(0x6587)


def test_read_text_uses_explicit_encoding(tmp_path):
    path = tmp_path / "note.txt"
    path.write_text("\ufeffhello\n", encoding="utf-8")
    assert utils.read_text(path, encoding="utf-8-sig") == "hello\n"


def test_read_text_fallback_utf8_and_gbk(tmp_path):
    utf8 = tmp_path / "utf8.txt"
    utf8.write_text("alpha", encoding="utf-8")
    gbk = tmp_path / "gbk.txt"
    gbk.write_bytes(GBK_TEXT.encode("gbk"))
    assert utils.read_text_fallback(utf8) == "alpha"
    assert utils.read_text_fallback(gbk) == GBK_TEXT
    with pytest.raises(UnicodeDecodeError):
        utils.read_text_fallback(gbk, ("utf-8",))
    with pytest.raises(FileNotFoundError):
        utils.read_text_fallback(tmp_path / "missing.txt")


def test_sha256_file_matches_hashlib_across_chunks(tmp_path):
    path = tmp_path / "blob.bin"
    payload = bytes(range(256)) * 10
    path.write_bytes(payload)
    expected = hashlib.sha256(payload).hexdigest()
    assert utils.sha256_file(path) == expected
    assert utils.sha256_file(path, chunk_size=7) == expected
    with pytest.raises(OSError):
        utils.sha256_file(tmp_path / "missing.bin")


def test_read_ddf_depth(tmp_path):
    ddf = tmp_path / "top.ddf"
    ddf.write_text("<root>\n  <depth>2048</depth>\n</root>\n", encoding="utf-8")
    assert read_ddf_depth(str(ddf)) == 2048
    ddf.write_text("<root><depth>bad</depth></root>", encoding="utf-8")
    assert read_ddf_depth(str(ddf)) is None
    assert read_ddf_depth(str(tmp_path / "missing.ddf")) is None
