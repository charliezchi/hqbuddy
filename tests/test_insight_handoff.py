"""Native HqInsight file handoff without an FPGA installation."""

import json
import xml.etree.ElementTree as ET

import pytest

from hqbuddy import insight as ins


@pytest.fixture
def project(tmp_path):
    h = tmp_path / "hq_import.hqins"
    h.write_text(
        "[CLOCK FREQUENCY]\n0_LA:25\n\n\n[GUI EXTRA]\nkeep\n\n"
        "[TRIGGER MULTI-WINDOW]\n0_LA:2\n\n[ADD REGISTER]\n0_LA:YES\n",
        encoding="utf8",
    )
    return dict(
        hqins=str(h),
        hqins_dir=str(tmp_path),
        ddf=str(tmp_path / "top.ddf"),
        top="top",
        family="SEAL",
    )


def test_clock_roundtrip(project):
    assert ins._storage_params(project)["freq_mhz"] == 25
    ins.sync_sample_freq(project, explicit_period=40)
    first = ins.read_hqins(project["hqins"])
    assert first["CLOCK FREQUENCY"][0] == "25"
    ins._write_hqins(project, first)
    assert ins.read_hqins(project["hqins"]) == first
    assert first["GUI EXTRA"][0] == "keep"
    ins.sync_sample_freq(project, explicit_period=8)
    assert ins._storage_params(project)["freq_mhz"] == 125


def test_gui_sample_only_then_add_trigger(project, monkeypatch):
    catalog = [
        dict(name=n, module="top", msb=w - 1, lsb=0, hier="top")
        for n, w in [("clk", 1), ("led", 8), ("rst", 1)]
    ]
    monkeypatch.setattr(ins, "_signal_catalog", lambda p: catalog)
    monkeypatch.setattr(ins, "_load_dump_json", lambda p: [])
    monkeypatch.setattr(ins, "_rebuild_instrumented", lambda *args: None)
    signal = dict(signal_name="led", sample_type=2, raw_msb=7, raw_lsb=0, slice_msb=5, slice_lsb=3)
    mod = dict(
        module_name="top",
        sample_list=["led"],
        normal_signals=[signal],
        trigger_list=[],
        sample_and_trigger_list=[],
    )
    group = dict(clk_module_name="top", clk_signal_name="clk", modules_sample_data=[mod])
    info = dict(module_sample_list=[group])
    ins._rewrite_hqins_section_value(project, "SIGNAL JSON INFO", json.dumps(info))
    before = ins._probe_fp_list(project)
    ins.add_signal(project, "rst", "clk", 4, "top")
    saved, la = ins._la_info_path(project)
    assert not ins._restore_gui_samples(project, saved, la)
    core = la["la_list"][0]
    assert len(core["data_in_order"]) == 2
    assert core["s_list"][0]["show_name"] == "led[5:3]"
    storage = ET.parse(project["ddf"]).find(".//storage")
    assert storage.findtext("window_num") == "2"
    assert "led[5:3]" in [e.text for e in storage.iter("show_name")]
    signal["slice_msb"] = 6
    ins._rewrite_hqins_sections(project, info, la)
    assert before != ins._probe_fp_list(project)


def test_ignore_disabled_clock_constraints(tmp_path):
    sdc = tmp_path / "timing.sdc"
    sdc.write_text(
        "# create_clock -period 10 -name clk\n"
        "  create_clock -period 40 [get_ports {clk}] -name {clk}\n"
    )
    assert ins._extract_sdc_periods([sdc]) == {"clk": 40}


def test_gui_save_clears_comparators_and_resets_period(project, tmp_path):
    project["hqins_dir"] = str(tmp_path)
    folder = tmp_path / "hq_import"
    folder.mkdir()
    expr = {"conditions": {"0": [{"trigger_levels": [{"edge_type": ""}]}]}}
    (folder / "trigger_expr.json").write_text(json.dumps(expr))
    ddf = tmp_path / "top.ddf"
    ddf.write_text(
        "<root><la_core><refclk><period>10ns</period></refclk>"
        "<trigger><condition><ignore>yes</ignore></condition></trigger>"
        "</la_core></root>"
    )
    with pytest.raises(SystemExit):
        ins._prepare_native_capture(project, False)
    expr["conditions"]["0"][0]["trigger_levels"][0]["edge_type"] = "X"
    assert not ins._trigger_reset(project, expr)
    ddf.write_text(ddf.read_text().replace("yes", "no"))
    ins._prepare_native_capture(project, False)
    assert ET.parse(ddf).findtext("./la_core/refclk/period") == "40ns"


def test_native_probe_roundtrip_and_module_edit(project, monkeypatch, capsys):
    catalog = [
        dict(name=n, module=m, msb=hi, lsb=0, hier=path)
        for n, m, hi, path in [
            ("clk", "top", 0, "top"),
            ("rst", "top", 0, "top"),
            ("rst", "leaf[1]", 0, "top/u/v"),
            ("bus", "leaf[1]", 7, "top/u/v"),
            ("err", "leaf[1]", 3, "top/u/v"),
        ]
    ]
    monkeypatch.setattr(ins, "_signal_catalog", lambda p: catalog)
    monkeypatch.setattr(ins, "_load_dump_json", lambda p: [])
    monkeypatch.setattr(ins, "_rebuild_instrumented", lambda *args: None)
    ins.add_signal(project, "rst", "clk", 4, "top")
    ins.list_signals(project, "rst")
    assert capsys.readouterr().out.count("* rst") == 1
    ins.add_signal(project, "bus[5:3]", None, 2, "leaf[1]")
    ins.add_signal(project, "err[2]", None, 3, "leaf[1]")
    ins.add_signal(project, "rst", None, 2, "leaf[1]")
    info, la = ins._la_info_path(project)
    core = la["la_list"][0]
    assert core["st_list"][0]["show_hier_name"] == "rst[0]"
    assert core["s_list"][0]["show_hier_name"] == "top/u/v/bus[5:3]"
    assert (core["s_list"][0]["msb"], core["s_list"][0]["lsb"]) == (2, 0)
    assert core["trig_in_order"] == [ins._ip_name("rst", "top"), ins._ip_name("err", "leaf[1]")]
    ins._check_trigger_signals(project, ins.parse_trig_expr(["err", "RISE"]))
    with pytest.raises(SystemExit):
        ins._check_trigger_signals(project, ins.parse_trig_expr(["err", "EQ", "2"]))
    with pytest.raises(SystemExit):
        ins.del_signal(project, "rst")
    with pytest.raises(SystemExit):
        ins.add_signal(project, "bus[9:8]", None, 3, "leaf[1]", edit=True)
    assert ins._la_info_path(project) == (info, la)
    ins.del_signal(project, "rst", "leaf[1]")
    ins.add_signal(project, "bus", None, 4, "leaf[1]", edit=True)
    ins.add_signal(project, "bus[2:1]", None, None, edit=True)
    core = ins._la_info_path(project)[1]["la_list"][0]
    assert [e["show_name"] for e in core["st_list"]] == ["rst[0]", "bus[2:1]"]
    assert not core["s_list"]


def test_gui_import_and_definition_metadata(tmp_path):
    dump = tmp_path / "dump.json"
    child = dict(mod_name="leaf", inst_name="u", first_line=90)
    modules = [
        {"module": dict(name="top", first_line=1, inst_mod=[child])},
        {
            "module": dict(name="leaf", first_line=7, inst_mod=[]),
            "one_unpacked_array_signals": [{"name": "mem"}],
        },
    ]
    dump.write_text(json.dumps(dict(modules=modules)))
    meta = ins._dump_metadata(dump)
    assert meta["expanded_module_inst"][0]["inst_list"][0]["line_num"] == 7
    assert meta["module_signals_name"][1]["signal_list"] == ["mem"]
    proj = dict(work_dir=str(tmp_path), hqins_dir=str(tmp_path), family="SEAL", top="top")
    ins._write_import_tcls(proj, [(tmp_path / "rtl/top.v").as_posix()])
    script = tmp_path / "hq_impor_t.tcl"
    assert b"lappend vfiles $WORK_DIR/rtl/top.v" in script.read_bytes()
    ins._check_import_root(proj, script)
    with pytest.raises(SystemExit):
        ins._check_import_root(dict(work_dir=str(tmp_path / "copy")), script)
