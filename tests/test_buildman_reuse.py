"""Offline coverage for instrumentation reuse."""

import os
from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from hqbuddy import buildman, insight, insight_x


def _inputs(project):
    return buildman.compute_inputs(
        {
            "hqprj": str(project),
            "work_dir": str(project.parent),
            "hqins_dir": str(project.parent / "hqins_run"),
        },
        {},
        [],
        {},
    )


def test_project_encoding_and_shadow_output(tmp_path):
    project = tmp_path / "top.hqprj"
    a, b = bytes.fromhex("d6d0cec4"), bytes.fromhex("b2e2cad4")

    def fingerprints(out, top, bom=False):
        raw = b"OUT_DIR=" + out + b"\r\nTOP_MODULE=" + top + b"\r\n"
        project.write_bytes(raw.decode("gbk").encode("utf-8-sig") if bom else raw)
        return _inputs(project)["project"], insight_x.fingerprint(project, {}, {})

    standard, shadow = fingerprints(a, a)
    changed, same = fingerprints(b, a)
    assert standard != changed and same == shadow
    other, different = fingerprints(a, b)
    assert standard != other and shadow != different
    assert fingerprints(a, a, True) == (standard, shadow)
    assert fingerprints(b"hq_run", b"top") == fingerprints(b"hq_run", b"top", True)


def test_nested_includes_and_vendor_dependencies(tmp_path):
    project = tmp_path / "top.hqprj"
    project.write_text("FILE_SRC=rtl/top.v\n")
    rtl = tmp_path / "rtl"
    rtl.mkdir()
    (rtl / "top.v").write_text('`include "first.vh"\n')
    (rtl / "first.vh").write_text('`include "second.vh"\n')
    nested = rtl / "second.vh"
    nested.write_text('`include "first.vh"\n// 0\n')
    old = _inputs(project)
    assert buildman.inputs_match({"inputs": old}, _inputs(project)) == (True, [])
    stamp = nested.stat().st_mtime_ns
    nested.write_text('`include "first.vh"\n// 1\n')
    os.utime(nested, ns=(stamp, stamp))
    assert not buildman.inputs_match({"inputs": old}, _inputs(project))[0]
    listing = tmp_path / "hqins_run/hq_srcfile.f"
    listing.parent.mkdir()
    extra = tmp_path / "extra.vh"
    extra.write_text("// a")
    listing.write_text("$WORK_DIR$/extra.vh\nrtl/top.v\n", encoding="utf-8-sig")
    old = _inputs(project)
    extra.write_text("// b")
    assert not buildman.inputs_match({"inputs": old}, _inputs(project))[0]
    extra.unlink()
    assert not buildman.inputs_match({"inputs": old}, _inputs(project))[0]


def test_only_existing_constraints_reuse_intact_instrumentation(tmp_path):
    project = tmp_path / "top.hqprj"
    project.write_text("FILE_TC=timing.sdc\nFILE_PC=pins.upc\n")
    for name in ("timing.sdc", "pins.upc"):
        path = tmp_path / name
        path.touch()
        old = _inputs(project)
        path.write_text("# updated")
        fresh, diffs = buildman.inputs_match({"inputs": old}, _inputs(project))
        assert not fresh and insight._constraint_only(diffs, True)
        assert not insight._constraint_only(diffs, False)
        assert not insight._constraint_only(
            diffs + ["Modified source files: Constraint file"], True
        )
        path.unlink()
        _, diffs = buildman.inputs_match({"inputs": old}, _inputs(project))
        assert not insight._constraint_only(diffs, True)


def test_constraint_changes_in_run_flow(tmp_path, monkeypatch):
    project = tmp_path / "top.hqprj"
    project.write_text("FILE_TC=top.sdc\n")
    sdc = tmp_path / "top.sdc"
    sdc.touch()
    folder = tmp_path / "hqins_run"
    imp = folder / "hq_import"
    imp.mkdir(parents=True)
    (imp / "hq_import_with_bscan.v").touch()
    ip = imp / "insight_ip.v"
    ip.touch()
    proj = {"hqprj": str(project), "work_dir": str(tmp_path), "hqins_dir": str(folder)}
    version = {"hqfpga_path": ""}
    buildman.save(proj, {"inputs": buildman.compute_inputs(proj, version, [], {})})
    sdc.write_text("# updated")
    monkeypatch.setattr(insight.launcher, "require_hqfpga_version", lambda: version)
    monkeypatch.setattr(insight.jtag, "build_lock", lambda _: nullcontext())
    monkeypatch.setattr(insight, "_probe_fp_list", lambda _: [])
    monkeypatch.setattr(insight, "_storage_params", lambda _: {})
    refresh = Mock()
    monkeypatch.setattr(insight, "run_refresh", refresh)
    stop = Mock(side_effect=RuntimeError("stop before implementation"))
    monkeypatch.setattr(insight.probes_mod, "build_probe_map", stop)
    with pytest.raises(SystemExit) as exc:
        insight.run_flow(proj, reuse_only=True)
    assert exc.value.code == 1
    stop.assert_not_called()
    with pytest.raises(RuntimeError, match="stop before implementation"):
        insight.run_flow(proj)
    refresh.assert_not_called()
    ip.unlink()
    with pytest.raises(RuntimeError, match="stop before implementation"):
        insight.run_flow(proj)
    refresh.assert_called_once_with(proj)
