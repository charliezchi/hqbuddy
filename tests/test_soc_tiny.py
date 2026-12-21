import os
import tempfile

import pytest

from hqbuddy.soc.errors import SocError
from hqbuddy.soc import tiny


def test_split_and_reassemble_lanes():
    with tempfile.TemporaryDirectory() as td:
        data = bytes([0x01, 0x23, 0x45, 0x67, 0x89])  # non-word length
        lanes = tiny.split_fw_bin(data, 4096, td)
        assert len(lanes) == 4
        for k, p in enumerate(lanes):
            rows = open(p).read().splitlines()
            assert len(rows) == 1024
            assert all(len(r) == 8 and set(r) <= {"0", "1"} for r in rows)
        rebuilt = tiny.reassemble_lanes(lanes, 4096)
        assert rebuilt[:5] == data
        assert rebuilt[5:] == b"\x00" * (4096 - 5)


def test_split_rejects_oversize_and_empty():
    with tempfile.TemporaryDirectory() as td:
        with pytest.raises(SocError):
            tiny.split_fw_bin(b"\x00" * 5000, 4096, td)
        with pytest.raises(SocError):
            tiny.split_fw_bin(b"", 4096, td)
        with pytest.raises(SocError):
            tiny.split_fw_bin(b"\x01", 12345, td)
