"""Offline tests for generated Tcl project synchronization."""

import pytest

from hqbuddy import syncprj


@pytest.mark.parametrize("codec", ["utf-8-sig", "utf-8", "gbk"])
def test_header_and_spaced_assignments(tmp_path, codec):
    tcl = tmp_path / "run.tcl"
    project = tmp_path / "Ω demo.hqprj"
    stem = "src/Ω {rev}"
    tcl.write_bytes(
        (
            f"#[hqprj2tcl] Converted from {project}\r\n"
            f"set SDC_FILE {{{stem}.sdc}}\r\n"
            f'set UPC_FILE "{stem}.upc"\r\n'
            f"set RTL_FILES {{{stem}.v}}\r\n"
        ).encode(codec)
    )
    assert syncprj.prj_from_header(str(tcl)) == str(project)
    assert syncprj.parse_tcl(str(tcl))["file_lists"] == {
        "FILE_TC": [stem + ".sdc"],
        "FILE_PC": [stem + ".upc"],
        "FILE_SRC": [stem + ".v"],
    }


@pytest.mark.parametrize(
    "expr,expected",
    [
        ("{a.v b.v}", ["a.v", "b.v"]),
        ("{a.v {b 2.v}}", ["a.v", "b 2.v"]),
        ('{{a 1.v} "b 2.v"}', ["a 1.v", "b 2.v"]),
        ("[list {a 1.v} {b 2.v}]", ["a 1.v", "b 2.v"]),
        ('""\nlappend RTL_FILES {a 1.v} {b 2.v}', ["a 1.v", "b 2.v"]),
        ("{}", []),
    ],
)
def test_ordered_file_lists(tmp_path, expr, expected):
    tcl = tmp_path / "run.tcl"
    tcl.write_text(f"set RTL_FILES {expr}\n")
    assert syncprj.parse_tcl(str(tcl))["file_lists"] == {"FILE_SRC": expected}


def test_ambiguous_and_malformed_input_never_published(tmp_path):
    tcl = tmp_path / "run.tcl"
    project = tmp_path / "demo.hqprj"
    project.write_bytes(b"sentinel")
    for name in ["a.v", "b.v", "a.v b.v"]:
        (tmp_path / name).touch()
    for value in [b"{a.v b.v}", b"{broken", b'"broken', b"[exec foo]", b"\xff"]:
        tcl.write_bytes(b"set RTL_FILES " + value)
        with pytest.raises(ValueError):
            syncprj.sync_prj(str(tcl), str(project))
        assert project.read_bytes() == b"sentinel"


def test_unknown_flag_does_not_reset_unrelated_keys(tmp_path):
    tcl = tmp_path / "run.tcl"
    tcl.write_text("rtl.set -future_option on -infer_ram off\n")
    parsed = syncprj.parse_tcl(str(tcl))
    assert parsed["warnings"] == ["rtl.set: ignored option -future_option on"]
    assert parsed["updates"] == {"RTL_1": "false"}


def test_relative_file_uses_project_directory(tmp_path):
    assert syncprj._relativize("rtl/top.v", str(tmp_path)) == "$WORK_DIR$rtl/top.v"
