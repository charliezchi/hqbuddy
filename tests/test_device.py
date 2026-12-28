"""Tests for device parsing against dv_list.xml metadata."""

import xml.etree.ElementTree as ET

import pytest

from hqbuddy import device, projectedit, syncprj

DEVICE_XML = """<root>
  <family name="SEALION">
    <order_parts>
      <part name="SL2E-2V-32SY" die="SL2E-2V" pkg="32SY" spd="" cond=""/>
    </order_parts>
  </family>
  <family name="SEAL">
    <order_parts>
      <part name="SA5Z-30-D0-8U324C" die="SA5Z-30-D0" pkg="U324" spd="8" cond="C"/>
    </order_parts>
  </family>
</root>
"""


def fake_dv_list():
    return ET.fromstring(DEVICE_XML)


def test_part_fields_reads_library_entry_for_empty_speed_condition(monkeypatch):
    monkeypatch.setattr(device, "_get_device_list_xml", fake_dv_list)
    assert device.part_fields("SL2E-2V-32SY") == {
        "FAMILY": "SEALION",
        "DIE": "SL2E-2V",
        "PACKAGES": "32SY",
        "SPEEDS": "",
        "CONDITION": "",
    }


def test_part_fields_keeps_standard_fast_path(monkeypatch):
    monkeypatch.setattr(
        device, "_get_device_list_xml", lambda: pytest.fail("unexpected dv_list read")
    )
    assert device.part_fields("SA5T-100-D0-7F676CI") == {
        "DIE": "SA5T-100-D0",
        "PACKAGES": "F676",
        "SPEEDS": "7",
        "CONDITION": "CI",
    }


def test_get_device_allows_empty_speed_and_condition(tmp_path):
    path = tmp_path / "sl2e.hqprj"
    path.write_text(
        "DIE=SL2E-2V\nPACKAGES=32SY\nSPEEDS=\nCONDITION=\n",
        encoding="utf-8",
    )
    assert device.get_device(str(path)) == "SL2E-2V-32SY"


def test_get_device_requires_die_and_packages(tmp_path):
    path = tmp_path / "broken.hqprj"
    path.write_text("DIE=SL2E-2V\nPACKAGES=\nSPEEDS=\nCONDITION=\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        device.get_device(str(path))


def test_create_and_set_sl2e_project_with_empty_speed_condition(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(device, "_get_device_list_xml", fake_dv_list)
    monkeypatch.setattr(projectedit.launcher, "resolve_hqfpga_version", lambda: None)

    projectedit.create("sl2e", "SL2E-2V-32SY")
    path = tmp_path / "sl2e.hqprj"
    text = path.read_text(encoding="utf-8")
    assert "FAMILY=SEALION\n" in text
    assert "DIE=SL2E-2V\n" in text
    assert "PACKAGES=32SY\n" in text
    assert "SPEEDS=\n" in text
    assert "CONDITION=\n" in text
    assert device.get_device(str(path)) == "SL2E-2V-32SY"

    projectedit.create("board", "SA5Z-30-D0-8U324C")
    board = tmp_path / "board.hqprj"
    device.set_device(str(board), "SL2E-2V-32SY", update_ip=False)
    text = board.read_text(encoding="utf-8")
    assert "FAMILY=SEALION\n" in text and "DIE=SL2E-2V\n" in text
    assert "PACKAGES=32SY\n" in text and "SPEEDS=\n" in text and "CONDITION=\n" in text
    assert device.get_device(str(board)) == "SL2E-2V-32SY"


def test_syncprj_splits_sl2e_from_library(tmp_path, monkeypatch):
    monkeypatch.setattr(device, "_get_device_list_xml", fake_dv_list)
    tcl = tmp_path / "run.tcl"
    tcl.write_text("dv.setup SEALION SL2E-2V-32SY\n", encoding="utf-8")
    parsed = syncprj.parse_tcl(str(tcl))
    assert parsed["warnings"] == []
    assert parsed["updates"] == {
        "FAMILY": "SEALION",
        "DIE": "SL2E-2V",
        "SPEEDS": "",
        "PACKAGES": "32SY",
        "CONDITION": "",
    }
