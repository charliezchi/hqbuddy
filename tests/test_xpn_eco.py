import json
from types import SimpleNamespace

import pytest

from hqbuddy import ecoedit, physical, xpn, xpn2bin, xpnwork
from hqbuddy.physical import Index

DATA = b"""design top
{
   device
   {
      architecture SEAL;
      device SA5T-200-D0;
      package H676;
      performance "7";
   }
   comp "u0/packed[0]"
   {
      logical
      {
         cellmodel-name SLICEL;
         program "A5LUT:#OFF "
                 "A6LUT:#OFF "
                 "A5FF:#OFF "
                 "AFF:#FF "
                 "AFFMUX:AX "
                 "AOUTMUX:#OFF "
                 "AUSED:#OFF "
                 "ACY0:#OFF "
                 "B5LUT:#OFF "
                 "B6LUT:#LUT:O6=(B1@B2) ";
         primitive AFF "u0/reg[0]";
         primitive B6LUT "u0/lut";
      }
      site R1C2M;
   }
   comp data
   {
      logical
      {
         cellmodel-name PIO;
         program "IOBUF:::PULLMODE=NONE,DRIVE=8,SLEWRATE=SLOW ";
      }
      site P3;
   }
   signal "u0/out"
   {
      signal-pins
         // drivers
         ("u0/packed[0]", AQ),
         // loads
         (data, CLK);
      route
         R1.A;
   }
}
""".replace(b"\n", b"\r\n")
FORCE = dict(op="force", instance="u0/reg[0]", value=1)
LUT = dict(op="lut", cell="u0/lut", slot="B6LUT", equation="B1")
IO = dict(op="io", cell="data", field="DRIVE", value=4)


@pytest.fixture
def base(tmp_path):
    path = tmp_path / bytes.fromhex("e5b7a5e7a88b205b315d2e78706e").decode(
        "utf-8"
    )  # Chinese project filename
    path.write_bytes(DATA)
    return path


def call(capsys, mode, *args, fail=False):
    args = list(map(str, args)) + ["--json"]
    if fail:
        with pytest.raises(SystemExit) as error:
            xpn.run(mode, args)
        assert error.value.code != 0
    else:
        xpn.run(mode, args)
    obj = json.loads(capsys.readouterr().out)
    assert obj["ok"] != fail
    return obj.get("result", obj.get("error"))


def test_query_and_corrupt_cache(base, capsys):
    args = ["--xpn", base]
    found = call(capsys, "-xpn", "find", "reg[", "--type", "FF", *args)
    assert found["items"][0]["instance"] == FORCE["instance"]
    (base.parent / "hq_xpn/.work/index.gz").write_bytes(b"broken")
    cell = call(capsys, "-xpn", "cell", "u0/lut", *args)
    assert cell["program"]["B6LUT"] == "#LUT:O6=(B1@B2)"
    assert call(capsys, "-xpn", "clock", *args)["items"][0]["clock_pins"] == 1
    assert (
        call(capsys, "-xpn", "trace", "data", "--backward", *args)["items"][0]["target"][1] == "AQ"
    )
    assert call(capsys, "-xpn", "net", "u0/out", *args)["loads"]["total"] == 1
    assert call(capsys, "-xpn", "inspect", base)["io"]["total"] == 1
    assert call(capsys, "-xpn", "find", "--limit", 1, *args)["next"] == 1
    call(capsys, "-xpn", "cell", "unknown", *args, fail=True)
    call(capsys, "-xpn", "net", *args, fail=True)


def test_plan_apply_verify_rollback(base, capsys, monkeypatch):
    opts = ["--xpn", base]
    ws = xpnwork.Workspace(base)
    plan = call(capsys, "-eco", "force", FORCE["instance"], 1, "--plan", *opts)
    assert plan["changes"]["total"] == 2 and not ws.eco.exists()
    call(capsys, "-eco", "force", FORCE["instance"], 1, "--expect", "stale", *opts, fail=True)
    applied = call(capsys, "-eco", "force", FORCE["instance"], 1, "--expect", plan["before"], *opts)
    first = ws.eco.read_bytes()
    assert first == DATA.replace(b"AFFMUX:AX", b"AFFMUX:O6").replace(
        b"A6LUT:#OFF", b"A6LUT:#LUT:O6=(A6+(~A6))"
    )
    assert plan["after"] == applied["after"]
    patch = base.with_suffix(".json")
    patch.write_text(json.dumps(dict(sha256=plan["after"], operations=[IO, LUT])))
    assert not call(capsys, "-eco", "plan", patch, *opts)["applied"]

    def broken(*args):
        raise ValueError("bitgen")

    monkeypatch.setattr(xpn2bin, "bitgen", broken)
    call(capsys, "-eco", "apply", patch, "--verify", *opts, fail=True)
    assert ws.eco.read_bytes() == first
    call(capsys, "-eco", "apply", patch, *opts)
    assert call(capsys, "-eco", "diff", *opts)["total"] == 2
    call(capsys, "-eco", "rollback", *opts)
    assert ws.eco.read_bytes() == first
    call(capsys, "-eco", "rollback", "--all", *opts)
    assert not ws.eco.exists() and base.read_bytes() == DATA
    assert not list((ws.work / "history").glob("*.gz"))


@pytest.mark.parametrize(
    "op",
    [
        dict(FORCE, value=2),
        dict(FORCE, instance="reg[0]"),
        dict(IO, field="IO_TYPE"),
        dict(LUT, equation="B3"),
        dict(LUT, equation="B1)"),
        dict(LUT, equation='B1";'),
        dict(LUT, equation="(B1@)"),
        dict(LUT, slot="B5LUT"),
        dict(IO, value=999),
    ],
)
def test_reject_bad_edits(op):
    with pytest.raises(ValueError):
        ecoedit.plan(Index(DATA), [op])


def test_shared_resource_and_ambiguous_instance():
    for data in [
        DATA.replace(b"A6LUT:#OFF", b"A6LUT:#LUT:O6=A1"),
        DATA.replace(b"AOUTMUX:#OFF", b"AOUTMUX:O5"),
        DATA.replace(b"site P3;", b'primitive AFF "u0/reg[0]";\n      site P3;'),
    ]:
        with pytest.raises(ValueError):
            ecoedit.plan(Index(data), [FORCE])
    with pytest.raises(ValueError):
        ecoedit.plan(Index(DATA), [LUT, LUT])


def test_truth_and_connectivity():
    result, _ = ecoedit.plan(
        Index(DATA),
        [dict(op="truth", cell="u0/lut", slot="B6LUT", inputs=["B1", "B2"], value="0x6")],
    )
    assert "((B1*~B2)+(~B1*B2))" in result.text
    assert len(physical.differences(Index(DATA), result)) == 1
    with pytest.raises(ValueError):
        xpn2bin.routed(Index(DATA.replace(b"(data,", b"(absent,")))
    with pytest.raises(ValueError):
        xpn2bin.routed(Index(DATA.replace(b"route", b"unrouted")))


def test_bin_ownership_and_failed_generation(base, capsys, monkeypatch):
    ws = xpnwork.Workspace(base)
    out = ws.root / (base.stem + ".bin")
    monkeypatch.setattr(xpn2bin, "program", lambda *a: pytest.fail("unexpected JTAG"))
    monkeypatch.setattr(
        xpn2bin,
        "bitgen",
        lambda work, idx: (b"new", dict(sha256=physical.sha(b"new"), source_sha256=idx.key)),
    )
    out.write_bytes(b"manual")
    call(capsys, "-xpn2bin", base, fail=True)
    assert out.read_bytes() == b"manual"
    call(capsys, "-xpn2bin", base, "--overwrite")
    assert out.read_bytes() == b"new"
    monkeypatch.setattr(
        xpn2bin, "bitgen", lambda *args: (_ for _ in ()).throw(ValueError("failed"))
    )
    call(capsys, "-xpn2bin", base, fail=True)
    assert out.read_bytes() == b"new"


def test_no_fallback_to_old_bin(base, monkeypatch):
    ws = xpnwork.Workspace(base)
    (ws.root / "result.bin").write_bytes(b"old")
    monkeypatch.setattr(xpn2bin.launcher, "require_hqfpga_version", lambda: {"hqfpga_path": "fake"})
    monkeypatch.setattr(
        xpn2bin.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=0, stdout=b"@@XPN-OK@@"),
    )
    with pytest.raises(ValueError, match="did not generate"):
        xpn2bin.bitgen(ws.work, Index(DATA))
    assert not list(ws.work.glob("job_*"))


def test_tampered_history_and_publish_failure(base, monkeypatch):
    ws = xpnwork.Workspace(base)
    before = Index(DATA)
    after, _ = ecoedit.plan(before, [FORCE])
    original = xpnwork.write

    def fail_meta(path, data):
        if path == ws.meta:
            raise PermissionError("locked")
        original(path, data)

    monkeypatch.setattr(xpnwork, "write", fail_meta)
    with pytest.raises(PermissionError):
        ws.apply(before, after, [FORCE])
    assert not ws.eco.exists()
    monkeypatch.undo()
    ws = xpnwork.Workspace(base)
    ws.apply(before, after, [FORCE])
    ws.eco.write_bytes(b"manual")
    with pytest.raises(ValueError):
        ws.rollback(True)
    assert ws.eco.read_bytes() == b"manual"


def test_ambiguous_selection(tmp_path, monkeypatch, capsys, base):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "b.xpn").write_bytes(DATA)
    call(capsys, "-xpn2bin", fail=True)
    call(capsys, "-xpn", "inspect", fail=True)


def test_probe_voltage_site_and_connectivity(monkeypatch):
    from hqbuddy import eco, pincsv

    base = Index(DATA.replace(b"DRIVE=8", b"DRIVE=8,BANK_VCCIO=3.3"))
    table = {"D24": ("P4", "5", "IO|DIFFS"), "E24": ("P3", "5", "IO")}
    monkeypatch.setattr(pincsv, "_load_pkg_table", lambda *a: table)
    with pytest.raises(ValueError, match="occupied"):
        eco.probe_site(base, "E24", "LVCMOS33")
    with pytest.raises(ValueError, match="3.3"):
        eco.probe_site(base, "D24", "LVCMOS25")
    pin = eco.probe_site(base, "D24", "LVCMOS33")
    extra = b"""   comp tap
   {
      logical
      {
         cellmodel-name PIO;
         program "IOBUF:::IO_TYPE=LVCMOS25,BANK_VCCIO=2.5 ";
      }
      site P4;
   }
"""
    raw = base.data.replace(b"   signal ", extra + b"   signal ")
    with pytest.raises(ValueError, match="connection"):
        eco.check_probe(base, Index(raw), "u0/out", pin, False)
    out = Index(raw.replace(b"(data, CLK);", b"(data, CLK), (tap, PADDO);"))
    fixed = eco.check_probe(base, out, "u0/out", pin, False)
    assert fixed.fields("tap")[1] == {"IO_TYPE": "LVCMOS33", "BANK_VCCIO": "3.3"}
    assert fixed.block("data") == base.block("data")


def test_pad_reference_normalized_only_for_same_pin():
    first = DATA.replace(b"   device", b'   "PINNAME:7" string "input";\n   device', 1).replace(
        b"site P3;", b'"#%PAD%PINID" long 7;\n      site P3;'
    )
    moved = first.replace(b"PINNAME:7", b"PINNAME:8").replace(b"long 7", b"long 8")
    assert not physical.differences(Index(first), Index(moved))
    changed = moved.replace(b'"input"', b'"different"')
    assert physical.differences(Index(first), Index(changed))[0]["name"] == "data"


def test_history_bound_and_invalidation(base):
    idx = Index(DATA)
    for i in range(13):
        ws = xpnwork.Workspace(base)
        patch = [dict(IO, value=4 if i % 2 == 0 else 8)]
        new, _ = ecoedit.plan(idx, patch)
        ws.apply(idx, new, patch)
        idx = new
    assert len(ws.stack) <= 10
    dest = ws.eco.with_suffix(".bin")
    ws.save_bin(
        ws.eco, dest, b"bit", dict(sha256=physical.sha(b"bit"), source_sha256=idx.key), False
    )
    ws.rollback(True)
    assert not dest.exists() and base.read_bytes() == DATA


def test_cli_rejects_duplicate_json(base, capsys):
    patch = base.with_suffix(".json")
    patch.write_text('[{"op":"force","op":"io"}]')
    assert "duplicate" in call(capsys, "-eco", "plan", patch, "--xpn", base, fail=True)


def test_bitgen_identity_and_status(monkeypatch, tmp_path):
    from hqbuddy import downloader

    monkeypatch.setattr(xpn2bin, "vendor", lambda *a: b"x" * 1024)
    header = dict(
        architecture="SEAL", device="SA5T-200-D0-7H676", design="top", status="Final Version 1.0"
    )
    monkeypatch.setattr(downloader, "read_bitstream_header", lambda *a: header)
    assert xpn2bin.bitgen(tmp_path, Index(DATA))[1]["bytes"] == 1024
    for key, bad in (
        ("device", "SA5T-200-D0-7H6760"),
        ("device", "SA5T-200-D0-8H676"),
        ("design", "other"),
        ("status", "incomplete"),
        ("architecture", "other"),
    ):
        with monkeypatch.context() as m:
            m.setitem(header, key, bad)
            with pytest.raises(ValueError):
                xpn2bin.bitgen(tmp_path, Index(DATA))


def test_export_never_clobbers_active_or_unmanaged(base):
    ws = xpnwork.Workspace(base)
    idx = Index(DATA)
    new, _ = ecoedit.plan(idx, [IO])
    with pytest.raises(ValueError):
        ws.export(new, {}, False)
    assert base.read_bytes() == DATA
    ws.apply(idx, new, [IO])
    with pytest.raises(ValueError):
        ws.export(new, {}, True)
    assert base.read_bytes() == DATA


def test_vendor_failure_with_success_marker(tmp_path, monkeypatch):
    monkeypatch.setattr(xpn2bin.launcher, "require_hqfpga_version", lambda: {"hqfpga_path": "fake"})
    monkeypatch.setattr(
        xpn2bin.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=0, stdout=b"ERROR(BIT-11): failed\n@@XPN-OK@@"),
    )
    with pytest.raises(ValueError, match="log"):
        xpn2bin.vendor(tmp_path, "noop", {})
    assert (tmp_path / "last_failure.log").exists()


def test_unknown_io_value_warning_uses_cache_only(tmp_path, monkeypatch):
    from hqbuddy import ioquery

    monkeypatch.setattr(ioquery.launcher, "require_hqfpga_version", lambda: {"hqfpga_path": "mock"})
    monkeypatch.setattr(ioquery, "cache_dir", lambda: tmp_path)
    monkeypatch.setattr(ioquery, "_cache_key", lambda *args: "cache")
    (tmp_path / "cache.json").write_text(
        json.dumps(
            dict(
                key="cache",
                device="part",
                attributes={"INPUT": {"SSTL": {"ODT": ["OFF"], "SLEWRATE": ["SLOW"]}}},
            )
        )
    )
    index = Index(DATA.replace(b"A5LUT:#OFF", b"ODT:TYPO"))
    assert "ODT=TYPO" in xpn2bin._io_warnings(index, "part")[0]
    assert not xpn2bin._io_warnings(Index(DATA.replace(b"A5LUT:#OFF", b"ODT:OFF")), "part")


def test_sa5t_payload_warning_independent_of_catalog(monkeypatch, tmp_path):
    from hqbuddy import ioquery

    monkeypatch.setattr(ioquery.launcher, "require_hqfpga_version", lambda: {"hqfpga_path": "mock"})
    monkeypatch.setattr(ioquery, "cache_dir", lambda: tmp_path)
    monkeypatch.setattr(ioquery, "_cache_key", lambda *args: "cache")
    index = Index(DATA.replace(b"A5LUT:#OFF", b"ODT:RTT40").replace(b"A6LUT:#OFF", b"VREF:I475"))
    part = "SA5T-200-D0-7H676CI"
    for present in (False, True):
        if present:
            (tmp_path / "cache.json").write_text(
                json.dumps(
                    dict(
                        key="cache",
                        device=part,
                        attributes={"INPUT": {"SSTL": {"ODT": ["RTT40"], "VREF": ["I475"]}}},
                    )
                )
            )
        warnings = xpn2bin._io_warnings(index, part)
        assert any("ODT=OFF" in message for message in warnings)
        assert any("shared a payload" in message for message in warnings)
    assert not any("payload" in message for message in xpn2bin._io_warnings(index, "SA5T-100"))
