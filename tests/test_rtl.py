import json

import pytest

from hqbuddy.rtl import display, options, query, quote, resolve, setup
from hqbuddy.rtl_graph import annotate
from hqbuddy.rtl_html import render


def test_formats():
    assert display("1094861636", "ascii") == "ABCD"
    assert display("0", "ascii") == r"\x00"
    assert display("1", "bin") == "0b1"
    assert display(str(2**80), "hex") == hex(2**80)
    assert display("-23", "oct") == "-0o27"
    assert display("4'b1x00", "hex") == "4'b1x00"


def test_filelist(tmp_path):
    (tmp_path / "my file.sv").touch()
    f = tmp_path / "rtl.f"
    f.write_text("# source\nmy file.sv\n")
    a = options(["params", "-f", str(f), "-top", "demo", "-family", "SEAL", "-DX=2"])
    top, script = setup(a)
    assert top == "demo" and "my file.sv}" in script
    assert "rtl.macro.define {X} {2}" in script
    assert "system_verilog on" in script
    with pytest.raises(ValueError):
        quote("x}; error bad; #")


def test_hierarchy_and_evidence():
    child = dict(children={}, params={"W": "44"})
    root = dict(children={"g[0].u": "leaf[1]", "g[1].u": "leaf[1]", "missing": "leaf[1]"})
    r = dict(top="top", modules={"top": root, "leaf[1]": child}, warnings=[], defines=[])
    ports = {"banana": dict(direction="input", bits=[0])}
    leaf = dict(
        ports=ports,
        cells={
            "reg": dict(type="HQ_$PRIM_DFF$_C", connections={"CLK": [0], "ACLR": [2], "D": [3]}),
            "inv": dict(type="HQ_INV", connections={"I": [1], "O": [2]}),
        },
    )
    parent = dict(
        ports={"ref": dict(direction="input", bits=[7])},
        cells={
            i: dict(
                type="leaf[1]", port_directions={"banana": "input"}, connections={"banana": [7]}
            )
            for i in ("g[0].u", "g[1].u")
        },
    )
    annotate(r, {"top": parent, "leaf[1]": leaf})
    assert resolve(r, "top.g[1].u") == "leaf[1]"
    assert root["domains"][0]["count"] == 2
    assert root["clocks"][0]["name"] == "ref"
    assert root["links"][0]["roles"] == ("clock",)
    assert root["unmapped"] == ["missing"]
    assert "resets" not in child
    assert "resets" not in root
    assert query(r, options(["params", "g[0].u", "--base", "hex"]))["params"] == [
        {"name": "W", "raw": "44", "value": "0x2c"}
    ]
    with pytest.raises(ValueError):
        resolve(r, "absent")


def test_html_embeds_data_safely():
    payload = {"top": "</script><script>alert(1)</script>", "modules": {}}
    page = render(payload)
    assert payload["top"] not in page
    assert json.loads(page.split('id="report">')[1].split("</script>")[0]) == payload
    assert "u_controller" not in page


def test_zero_fill_is_not_clock_and_tied_reset_is_not_a_signal():
    report = dict(
        top="top",
        modules={"top": dict(children={"u": "child"}), "child": dict(children={})},
        warnings=[],
    )
    child = dict(
        ports={
            "clk": dict(direction="input", bits=[0]),
            "addr": dict(direction="output", bits=[0] * 32),
        },
        netnames={"clk": dict(bits=[0])},
        cells={
            "r": dict(type="HQ_$PRIM_DFF$_C", connections={"CLK": [0], "ACLR": [7]}),
            "zero": dict(type="HQ_ZERO", connections={"O": [7]}),
        },
    )
    parent = dict(
        cells={"u": dict(type="child", connections={"clk": [3], "addr": list(range(10, 42))})}
    )
    annotate(report, {"top": parent, "child": child})
    assert [c["bit"] for c in report["modules"]["top"]["clocks"]] == [3]
    assert "resets" not in report["modules"]["child"]
    assert "addr" in report["warnings"][0]


def test_view_uses_only_top_hierarchy(monkeypatch, tmp_path):
    from hqbuddy import rtl

    a = options(["view", "-o", str(tmp_path / "tree.html")])
    monkeypatch.setattr(rtl, "setup", lambda _: ("top", "start"))
    monkeypatch.setattr(rtl.launcher, "resolve_hqfpga_version", lambda: {"hqfpga_path": "test"})

    def execute(exe, folder, script, expected):
        if expected == "net.json":
            return {
                "modules": {
                    "top": {
                        "ports": {"x": {"direction": "input", "bits": [2]}},
                        "cells": {
                            "u": {
                                "type": "child",
                                "connections": {"p": [2]},
                                "port_directions": {"p": "input"},
                            }
                        },
                    },
                    "unreachable_module": {},
                }
            }
        assert script.endswith("-hier")
        (folder / "rtl_macro.json").write_text('{"macros":[],"ifdefs":[]}')
        return {
            "modules": [
                {"module": {"name": "top", "inst_mod": [{"inst_name": "u", "mod_name": "child"}]}},
                {"module": {"name": "child", "params": [{"name": "SIZE", "actual_value": "32"}]}},
                {"module": {"name": "unreachable_module"}},
            ]
        }

    monkeypatch.setattr(rtl, "execute", execute)
    query(rtl.analyze(a), a)
    page = a.o.read_text(encoding="utf8")
    assert "unreachable_module" not in page and "SIZE" in page
    assert "links" in page and "diagram" in page
    assert "ASCII" in page and "HEX" in page
    with pytest.raises(ValueError):
        options(["resets"])


def test_packed_ascii_and_html_defaults():
    params = {
        "ORDERING": "56'b01010010010001010100110001000001010110000100010101000100",
        "UI_ORDERING": "48'b010100110101010001010010010010010100001101010100",
        "COUNT": "4",
    }
    report = {"top": "core", "modules": {"core": {"params": params}}}
    page = render(report)
    values = json.loads(page.split('id="report">')[1].split("</script>")[0])["formats"]
    for name, text in (("ORDERING", "RELAXED"), ("UI_ORDERING", "STRICT")):
        raw = params[name]
        assert display(raw, "ascii") == text
        assert values[raw]["auto"] == "ASCII"
        assert values[raw]["ASCII"] == text
        assert values[raw]["RAW"] == raw
    assert "auto" not in values["4"]
    assert display("16'h00_41", "ascii") == r"\x00A"
    assert display("8'o101", "ascii") == "A"
    assert display("8'd65", "hex") == "0x41"
    assert display("8'b10xz", "ascii") == "8'b10xz"


def test_ip_and_generated_netlist(tmp_path):
    from hqbuddy.rtl import boundary

    v = tmp_path / "plain.v"
    v.write_text("module plain(); endmodule")
    assert boundary(v) is None
    v.write_text("//  Verilog file generated by HqFpga(TM) v3\nmodule plain(); endmodule")
    assert boundary(v)["kind"] == "NETLIST"
    v.with_suffix(".hqip").touch()
    assert boundary(v)["kind"] == "IP"
    report = dict(
        top="plain", modules={"plain": dict(children={}, boundary=boundary(v))}, warnings=[]
    )
    annotate(report, {"plain": {"cells": {"hidden": {}}}})
    assert report["modules"]["plain"]["logic"] == {}


def test_register_and_mux_are_not_dropped():
    top = dict(children={})
    report = dict(top="demo", modules={"demo": top}, warnings=[])
    ports = {"d": dict(direction="input", bits=[1]), "q": dict(direction="output", bits=[3])}
    cells = {
        "reg": dict(
            type="HQ_$PRIM_DFF$",
            connections={"D": [1], "Q": [2]},
            attributes={"src": "demo.v:10.1-10.5"},
        ),
        "mux": dict(
            type="HQ_MUX",
            connections={"in0": [2], "out": [3]},
            attributes={"src": "demo.v:11.1-11.5"},
        ),
    }
    annotate(report, {"demo": dict(ports=ports, cells=cells, netnames={"middle": {"bits": [2]}})})
    assert {x["line"] for x in top["logic"].values()} == {"10", "11"}
    assert {x["name"] for x in top["links"]} == {"d", "middle", "q"}
    assert not top["children"]


def test_large_html_scope_preserves_interface_without_label():
    m = dict(
        children={str(i): "leaf" for i in range(65)},
        params={"W": "24"},
        ports={"a": ["input", 24]},
        links=[],
        logic={},
    )
    page = render(dict(top="top", modules={"top": m}))
    result = json.loads(page.split('id="report">')[1].split("</script>")[0])["modules"]["top"]
    assert result["collapsed"] and result["ports"] == m["ports"]
    legacy_whole = "[" + chr(0x6574) + chr(0x4F53) + "]"  # legacy Chinese "whole" label
    legacy_group_signals = (
        chr(0x7EC4) + chr(0x4FE1) + chr(0x53F7)
    )  # legacy Chinese "group signals" label
    assert legacy_whole not in page and legacy_group_signals not in page
    assert "collapsed" not in m
