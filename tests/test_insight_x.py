import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import pytest

from hqbuddy import insight_x as x
from hqbuddy import xhardware as hw
from hqbuddy import xinstrument as xi


def module(name, insts, *signals):
    return {
        "module": {"name": name, "inst_mod": [{"inst_name": i, "mod_name": m} for i, m in insts]},
        "normal_signals": [{"name": n, "range_msb": hi, "range_lsb": 0} for n, hi in signals],
    }


@pytest.fixture
def tree():
    return xi.hierarchy(
        [
            module("top", [("a", "mid"), ("b", "mid")], ("clk", 0)),
            module("mid", [("u", "leaf[1]")], ("go", 0)),
            module("leaf[1]", [], ("en", 0), ("q", 7)),
            module("unused", [], ("absent", 0)),
        ],
        "top",
    )


@pytest.fixture
def config():
    return dict(
        clock="top/clk",
        period_ns=10,
        watch={"count": "top/b/u/q[5:3]"},
        drive={"left": "top/a/u/en", "right": "top/b/u/en"},
    )


RTL = r"""module top( clk );
  input clk;
  mid a( .go(clk) );
  mid b( .go(clk) );
endmodule
module mid( go );
  input go;
  \leaf[1] #( .SIZE(8) )
    u( .en(go), .q() );
endmodule
module \leaf[1] ( en,q );
  input wire en;
  output wire [7:0] q;
endmodule
"""


def test_instance_specialization_and_single_core(tree, config):
    assert set(tree) == {"top", "top/a", "top/b", "top/a/u", "top/b/u"}
    spec = xi.plan(tree, config)
    assert spec["inputs"] == 25
    out = xi.instrument(RTL, tree, spec, 123)
    assert out.count("hbix_debug hbix_core(") == 1
    assert "hbix_cmd[1] ? hbix_cmd[0:0]" in out
    assert "hbix_cmd[3] ? hbix_cmd[2:2]" in out
    assert "assign hbix_p1 = q[5:3];" in out
    assert "mid a(" not in out and "mid b(" not in out
    assert "16'h007b" in out
    with pytest.raises(ValueError, match="JTAGF"):
        xi.instrument(RTL + "JTAGF tap();", tree, spec, 1)


@pytest.mark.parametrize(
    "field, value",
    [
        ("watch", {"left": "top/clk"}),
        ("watch", {"bad": "top/b/u/q[8]"}),
        ("clock", "top/a/u/q"),
        ("clock", "top/b/u/en"),
        ("drive", {"x": "top/clk"}),
        ("drive", {"x": "top/a/u/en[0]"}),
        ("depth", 234),
        ("position", 1023),
        ("period_ns", float("nan")),
        ("watch", {"bad": "top/absent"}),
        ("watch", {"AND": "top/clk"}),
    ],
)
def test_invalid_plans(tree, config, field, value):
    with pytest.raises(ValueError):
        xi.plan(tree, {**config, field: value})


def test_reject_output_override(tree, config):
    config["drive"] = {"bad": "top/a/u/q"}
    with pytest.raises(ValueError, match="input port"):
        xi.instrument(RTL, tree, xi.plan(tree, config), 1)


def test_partial_write_release_tag_and_bit_order(tree, config):
    spec = xi.plan(tree, config)
    w = x.update(spec, 0, ["left=0"])
    assert w == 2
    w = x.update(spec, w, ["right=1"])
    assert w == 14
    bits = (123 << 9) | (0b10101 << 4) | w
    read = x.decode(spec, bits, 123)
    assert read["values"] == dict(count=5, left=0, right=1)
    assert read["active"] == dict(left=0, right=1)
    assert x.update(spec, w, ["right"], True) == 2
    assert x.update(spec, w, [], True) == 0
    with pytest.raises(ValueError, match="Hardware ID"):
        x.decode(spec, bits, 124)
    for bad in (["left=-1"], ["right=2"], ["count=1"], ["left=0", "left=1"]):
        with pytest.raises(ValueError):
            x.update(spec, w, bad)


def test_command_frame_preserves_drive_only_in_tdi(tmp_path):
    f = tmp_path / "arm.svf"
    f.write_text(
        "SIR 8 TDI (13);\nSDR 10 TDI (243) TDO (243) MASK (000);\n"
        "SIR 8 TDI (14);\nSDR 10 TDI (000);\n"
    )
    hw._pad_la_command_frames(str(f), 4, command_ir=0x13, drive=14)
    assert "SDR 14 TDI (2437) TDO (2430) MASK (0000);" in f.read_text()
    assert "SDR 10 TDI (000);" in f.read_text()


def test_capture_timeout_restores_previous_vector(tmp_path, tree, config, monkeypatch):
    spec = xi.plan(tree, config)
    (tmp_path / "vio_init.svf").write_text("SIR 8 TDI (13);")
    monkeypatch.setattr(hw, "session", lambda *args: {"hqins_dir": str(tmp_path)})
    calls = []
    monkeypatch.setattr(x, "set_vector", lambda prj, m, vec: calls.append(vec))

    def timeout(*args, **kwargs):
        raise SystemExit(1)

    monkeypatch.setattr(x.insight, "run_capture", timeout)
    with pytest.raises(SystemExit):
        x.capture(
            "test",
            {"spec": spec},
            tmp_path,
            SimpleNamespace(when=None, force=True, timeout=1, assign=["right=1"]),
            {"vector": 2},
        )
    assert calls == [14, 2]


@pytest.mark.parametrize("timeout", [False, True])
def test_capture_restore_error_keeps_both_outcomes(tmp_path, monkeypatch, capsys, timeout):
    project = tmp_path / "test.hqprj"
    project.touch()
    (tmp_path / "vio_init.svf").write_text("SIR 8 TDI (13);")
    monkeypatch.setattr(hw, "session", lambda *args: {"hqins_dir": str(tmp_path)})
    calls = []

    def restore(prj, manifest, vector):
        calls.append(vector)
        print("Error: Restore readback lost")
        raise SystemExit(1)

    def grab(*args, **kwargs):
        if timeout:
            print(
                "Error: trigger timed out (1s); add -force to capture the current waveform immediately."
            )
            raise SystemExit(1)
        return {"vcd": "raw_0.vcd"}

    def execute(project, root, opts):
        return x.capture("test", {"spec": {}}, root, opts, {"vector": 2})

    monkeypatch.setattr(x, "set_vector", restore)
    monkeypatch.setattr(x.insight, "run_capture", grab)
    monkeypatch.setattr(x, "execute", execute)
    with pytest.raises(SystemExit) as failure:
        x.run(["--json", "capture", "--force", str(project)])
    result = json.loads(capsys.readouterr().out)
    assert failure.value.code == 1 and calls == [2]
    assert not result["ok"] and result["code"] == "operation_failed"
    assert "Restore readback lost" in result["error"]
    assert ("trigger timed out" if timeout else "raw_0.vcd") in result["error"]
    if timeout:
        assert "add --force" in result["error"]
    assert "Drive state unconfirmed" in Path(result["log"]).read_text(encoding="utf8")
    assert not list(tmp_path.rglob("summary.json"))


@pytest.mark.parametrize("legacy", [False, True])
def test_capture_timeout_json_and_force_hint(tmp_path, monkeypatch, capsys, legacy):
    project = tmp_path / "demo.hqprj"
    project.touch()

    def execute(*args):
        if legacy:
            print(f"Error: {x._TIMEOUT_TEXT} {x._FORCE_HINT}")
        else:
            print(
                "Error: trigger timed out (1s); add -force to capture the current waveform immediately."
            )
        raise SystemExit(1)

    monkeypatch.setattr(x, "execute", execute)
    with pytest.raises(SystemExit) as failure:
        x.run(["capture", "--json", str(project)])
    result = json.loads(capsys.readouterr().out)
    assert failure.value.code == 1 and result["code"] == "trigger_timeout"
    assert "--force" in result["error"]
    assert x.arguments(["capture", "--force", str(project)])[1].force


def test_agent_error_is_one_json_object(tmp_path, capsys):
    with pytest.raises(SystemExit):
        x.run(["--json", "write", "bad=0", str(tmp_path / "missing.hqprj")])
    result = json.loads(capsys.readouterr().out)
    assert not result["ok"] and result["error"]


def test_nested_include_and_manifest_tampering(tmp_path, monkeypatch):
    folder = tmp_path / "run_test"
    (folder / "hqins_run").mkdir(parents=True)
    src = tmp_path / "params.vh"
    src.write_text("first")
    (folder / "hqins_run/hq_srcfile.f").write_text(str(src), encoding="utf8")
    project = tmp_path / "p.hqprj"
    m = dict(
        build_id="run_test",
        dependencies=x.dependencies(folder),
        project=str(project),
        fingerprint="sig",
    )
    monkeypatch.setattr(x, "fingerprint", lambda *args: "sig")
    assert x.fresh_build(project, {}, {}, m)
    src.write_text("second")
    assert not x.fresh_build(project, {}, {}, m)
    (folder / "hq_run").mkdir()
    manifest = folder / "hq_run/.build_manifest.json"
    x.save_json(manifest, m)
    x.save_json(tmp_path / "current.json", dict(id="run_test", sha256=x.digest(manifest)))
    assert x.current(tmp_path)[1] == m
    manifest.write_text("{}")
    with pytest.raises(ValueError, match="manifest"):
        x.current(tmp_path)


def test_alias_wave_summary(tmp_path):
    f = tmp_path / "raw.vcd"
    f.write_text(
        "$var wire 2 ! top/probe0[1:0] $end\n$enddefinitions $end\n"
        "#0\nb00 !\n#1\nb10 !\n#2\nb01 !\n"
    )
    spec = {"position": 1, "probes": [{"port": "probe0", "alias": "sample", "width": 2}]}
    summary = x.describe_capture(f, spec)
    assert summary["raw_tick_fs"] is summary["vcd_tick_fs"] is None
    assert summary["changes"]["sample"] == 2
    assert summary["at_offset"]["sample"] == 2
    assert " sample $end" in Path(summary["vcd"]).read_text()


class JointCaptureFrameTests(unittest.TestCase):
    def test_only_la_command_register_gets_zero_vio_field(self):
        pure = (
            "SIR 8 TDI (E0);\nSDR 32 TDI (00000000) TDO (0C30C7FD) MASK (FFFFFFFF);\n"
            "SIR 8 TDI (32);\nSDR 10 TDI (227);\n"
            "SDR 10 TDI (223) TDO (223) MASK (000);\n"
            "SIR 8 TDI (38);\nSDR 10 TDI (304);\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "arm.svf"
            path.write_text(pure, encoding="ascii")
            hw._pad_la_command_frames(str(path), 5)
            self.assertEqual(
                path.read_text(encoding="ascii"),
                pure.replace("SDR 10 TDI (227)", "SDR 15 TDI (44E0)").replace(
                    "SDR 10 TDI (223) TDO (223) MASK (000)",
                    "SDR 15 TDI (4460) TDO (4460) MASK (0000)",
                ),
            )

    def test_unrecognized_frame_is_rejected_before_file_changes(self):
        contents = "SIR 8 TDI (32);\nSDR 11 TDI (227);\n"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "arm.svf"
            path.write_text(contents, encoding="ascii")
            with self.assertRaises(ValueError):
                hw._pad_la_command_frames(str(path), 5)
            self.assertEqual(path.read_text(encoding="ascii"), contents)


@pytest.mark.parametrize("target", ["design.bin", "hbix_debug.hqip"])
def test_verify_only_accepted_build_files(tmp_path, target):
    (tmp_path / "hq_run").mkdir()
    bit = tmp_path / "hq_run/design.bin"
    ip = tmp_path / "hbix_debug.hqip"
    bit.write_bytes(b"accepted")
    ip.write_bytes(b"contract")
    m = dict(
        outputs=dict(bin=str(bit), bin_sha256=x.digest(bit), vla=dict(contract_sha256=x.digest(ip)))
    )
    (tmp_path / "other.hqip").write_bytes(b"unrelated")
    hw.verify(tmp_path, m)
    (bit if target == bit.name else ip).write_bytes(b"changed")
    with pytest.raises(ValueError, match="verification failed"):
        hw.verify(tmp_path, m)


@pytest.mark.parametrize("tdo", [[], ["100"], ["invalid"]])
def test_bad_readback_is_rejected(monkeypatch, tdo):
    monkeypatch.setattr(hw, "context", lambda prj: {})
    monkeypatch.setattr(hw, "transfer", lambda *args: tdo)
    with pytest.raises(ValueError, match="readback"):
        hw.read("p", {"spec": {"inputs": 8}})


def test_single_vector_bit_order(monkeypatch):
    monkeypatch.setattr(hw, "context", lambda prj: {})
    monkeypatch.setattr(hw, "transfer", lambda *args: ["01", "03"])
    assert hw.read("p", {"spec": {"inputs": 8}}) == 0xC0
    assert "4'b0011" in hw.write_op(4, 3)
    with pytest.raises(ValueError):
        hw.write_op(4, 16)


def test_board_package_matches_explicit_and_missing_package():
    part = "SA5T-200-D0-7H676CI"
    assert x.board_package_matches(part, "Package : SA5T-200-D0\nDevice Model : SA200K\n")
    assert not x.board_package_matches(part, "Package : SA5T-100\nDevice Model : SA100K\n")
    fallback = "Device ID : 0C3407FD\n...detect Device Model : SA200K\nWarning! no package info\n"
    assert x.board_package_matches(part, fallback)
    assert not x.board_package_matches(part, fallback.replace("SA200K", "SA100K"))
    assert not x.board_package_matches(part, "Device ID : 0C3407FD\n")


def test_plan_rejects_probe_in_above_256(tree, config):
    cfg = dict(config, drive={}, watch={f"w{i}": "top/b/u/q" for i in range(29)})
    ok = xi.plan(tree, cfg)
    assert ok["inputs"] <= 256
    cfg = dict(config, drive={}, watch={f"w{i}": "top/b/u/q" for i in range(30)})
    with pytest.raises(ValueError, match="256"):
        xi.plan(tree, cfg)


def test_joint_budget(tree, config):
    assert xi.plan(tree, config)["budget"] == dict(
        watch_bits=3,
        drive_bits_in_inputs=4,
        enable_bits=2,
        reserved_bits=16,
        padding_bits=0,
        total=25,
        limit=256,
        remaining=231,
    )


def test_programmed_run_survives_new_build_and_missing_sources(tmp_path, monkeypatch):
    from contextlib import nullcontext

    project = tmp_path / "demo.hqprj"
    project.touch()
    monkeypatch.setattr(x.launcher, "require_hqfpga_version", lambda: {})
    monkeypatch.setattr(x.jtag, "jtag_lock", lambda *_: nullcontext())
    monkeypatch.setattr(x.jtag, "combined_program_record", lambda: "a" * 64)
    for name in ("run_a", "run_b"):
        folder = tmp_path / name
        run = folder / "hq_run"
        run.mkdir(parents=True)
        (run / "test.bin").write_text(name)
        (folder / "hbix_debug.hqip").write_text(name)
        sha = x.digest(run / "test.bin")
        manifest = run / ".build_manifest.json"
        x.save_json(
            manifest,
            dict(
                build_id=name,
                project=str(project),
                spec={},
                outputs=dict(
                    timing={}, bin="test.bin", bin_sha256=sha, vla=dict(contract_sha256=sha)
                ),
            ),
        )
        record = dict(id=name, sha256=x.digest(manifest))
        x.save_json(folder / "accepted.json", record)
        x.save_json(tmp_path / "current.json", record)
        if name == "run_a":
            x.save_json(tmp_path / "programmed.json", record)

    def execute(*args):
        return x.execute(project, tmp_path, x.arguments([*args, str(project)])[1])

    status = execute("status")
    assert status["build"] == "run_a" and status["current_build"] == "run_b" and not status["fresh"]
    with pytest.raises(ValueError, match="Download record"):
        execute("read")
    with pytest.raises(ValueError, match="allow-stale"):
        execute("program")
    (tmp_path / "programmed.json").unlink()
    monkeypatch.setattr(x, "program", lambda *args: dict(bin_sha256="a" * 64))
    execute("program", "--id", "run_a", "--allow-stale")
    assert x.load(tmp_path / "current.json")["id"] == "run_b"
    assert execute("status")["programmed_record"]
    monkeypatch.setattr(x, "_poll", lambda prj, *args: Path(prj).parent.name)
    assert execute("read") == "run_a"
    (tmp_path / "run_a" / "hbix_debug.hqip").write_text("changed")
    with pytest.raises(ValueError, match="verification"):
        execute("read")


def test_single_read_also_exposes_per_sample_list(tmp_path, monkeypatch):
    svf = tmp_path / "read.svf"
    svf.write_bytes(b"read")

    def generate(ctx, op):
        return dict(cable_path="mock"), str(tmp_path), str(svf)

    replies = iter([None, "1"])

    def play(*args, **kwargs):
        value = next(replies)
        if value is None:
            raise x.jtag.CablePlaybackError(1)
        return [value]

    monkeypatch.setattr(hw, "context", lambda p: {})
    monkeypatch.setattr(hw, "_generate", generate)
    monkeypatch.setattr(hw.insight, "_play_svf", play)
    monkeypatch.setattr(x.time, "sleep", lambda t: None)
    m = dict(spec=dict(inputs=17, outputs=1, probes=[]), tag=32768)
    result = x._poll("demo", m, SimpleNamespace(repeat=1, interval_ms=200))
    # The legacy top-level fields stay; scripts can always use result.samples.
    assert result["retries"] == 1 and len(result["samples"]) == 1
    only = result["samples"][0]
    assert only["retries"] == 1 and only["vector"] == result["vector"]
    assert only["values"] == result["values"] and only["active"] == result["active"]
    assert only["read_ms"] == result["read_ms"] and only["elapsed_ms"] >= 0


@pytest.mark.parametrize("join", ["and", "AND", "&&"])
def test_trigger_expression_accepts_symbolic_joiners(join):
    parsed = x.insight.parse_trig_expr([f"md EQ 2 {join} rv EQ 1"])
    assert parsed["combine"] == "AND" and len(parsed["conds"]) == 2
    assert [c["signal"] for c in parsed["conds"]] == ["md", "rv"]
    assert [c["value"] for c in parsed["conds"]] == [2, 1]


def test_trigger_expression_keeps_or_and_rejects_mixed_joiners():
    parsed = x.insight.parse_trig_expr(["md EQ 2 || rv EQ 1"])
    assert parsed["combine"] == "OR"
    with pytest.raises(SystemExit):
        x.insight.parse_trig_expr(["md EQ 2 && rv EQ 1 || a EQ 3"])


def test_read_help_states_shift_sampling_and_bit_budget():
    text = x.help_text()
    flat = " ".join(text.split())
    assert "not one coherent cycle" in flat and "coherent" in flat and "result.samples" in flat
    assert "watch + 2 x drive + enables + 16, limit 256" in flat
    assert "&& and ||" in flat


def test_polling_reuses_svf_and_retries_only_cable_errors(tmp_path, monkeypatch):
    svf = tmp_path / "read.svf"
    svf.write_bytes(b"read")
    generations = []

    def generate(ctx, op):
        generations.append(op)
        return dict(cable_path="mock"), str(tmp_path), str(svf)

    replies = iter([None, "1", "1", "0"])

    def play(*args, **kwargs):
        value = next(replies)
        if value is None:
            raise x.jtag.CablePlaybackError(1)
        return [value]

    monkeypatch.setattr(hw, "context", lambda p: {})
    monkeypatch.setattr(hw, "_generate", generate)
    monkeypatch.setattr(hw.insight, "_play_svf", play)
    monkeypatch.setattr(x.time, "sleep", lambda t: None)
    m = dict(spec=dict(inputs=17, outputs=1, probes=[]), tag=32768)
    opts = SimpleNamespace(repeat=2, interval_ms=200)
    result = x._poll("demo", m, opts)
    assert result["retries"] == 1 and len(result["samples"]) == 2
    assert [item["retries"] for item in result["samples"]] == [1, 0]
    assert result["prepare_ms"] >= 0 and result["samples"][0]["read_ms"] >= 0
    assert generations == ["vio_read -bit_length 17"]
    with pytest.raises(ValueError, match="Hardware ID"):
        x._poll("demo", m, opts)


def test_fractional_capture_preserves_raw_and_aliases(tmp_path):
    from hqbuddy.vcd import iter_vcd_samples

    raw = tmp_path / "raw.vcd"
    text = (
        "$timescale 4 .285700204ns $end\n$var wire 2 # top/probe0[1:0] $end\n"
        "$enddefinitions $end\n$dumpvars\nb0 #\n$end\n#0\n#1\nb11 #\n#10\nbx #\n"
    )
    raw.write_text(text)
    spec = dict(position=1, probes=[dict(port="probe0", alias="data", width=2)])
    result = x.describe_capture(raw, spec)
    path = Path(result["vcd"])
    assert raw.read_text() == text
    assert result["raw_tick_fs"] == result["vcd_tick_fs"] == pytest.approx(4285700.204)
    assert path.read_text().startswith(
        "$timescale 1 ns $end\n$comment hqbuddy raw_tick_fs=4285700.204 $end\n"
    )
    assert list(iter_vcd_samples(path, ["data"])) == [
        (0, {"data": "00"}),
        (1, {"data": "11"}),
        (10, {"data": "xx"}),
    ]


@pytest.mark.parametrize(
    "scale,tick_fs",
    [("5 .9999988ns", 5999998.8), ("10 ps", 10000)],
)
def test_capture_end_time_is_not_a_sample(tmp_path, scale, tick_fs):
    from hqbuddy.vcd import iter_vcd_samples

    raw = tmp_path / "raw.vcd"
    text = (
        f"$timescale {scale} $end\n$var wire 1 ! top/probe0 $end\n"
        "$enddefinitions $end\n#0\n0!\n#1\n1!\n#2\n\n"
    )
    raw.write_text(text)
    spec = dict(depth=2, position=1, probes=[dict(port="probe0", alias="data", width=1)])
    result = x.describe_capture(raw, spec)
    assert (result["raw_tick_fs"], result["vcd_tick_fs"]) == (
        pytest.approx(tick_fs),
        pytest.approx(tick_fs),
    )
    assert raw.read_text() == text
    assert len(list(iter_vcd_samples(raw, ["top/probe0"]))) == 3
    assert list(iter_vcd_samples(result["vcd"], ["data"])) == [
        (0, {"data": "0"}),
        (1, {"data": "1"}),
    ]
    raw.write_text(text + "0!\n")
    result = x.describe_capture(raw, spec)
    assert len(list(iter_vcd_samples(result["vcd"], ["data"]))) == 3
    assert result["last"] == {"data": 0}


def test_external_bin_header_and_opt_in(tmp_path, monkeypatch):
    from hqbuddy import downloader

    project = tmp_path / "test.hqprj"
    project.touch()
    image = tmp_path / "test.bin"
    image.write_bytes(b"x" * 600)
    with pytest.raises(ValueError, match="confirm-layout"):
        x.arguments(["program", "--bin", str(image), str(project)])
    header = dict(size=600, design="demo", device="A", architecture="B", status="Final")
    monkeypatch.setattr(downloader, "read_bitstream_header", lambda path: header)
    assert x._external_bin(image, image) == x.digest(image)
    header["status"] = "Incomplete"
    with pytest.raises(ValueError, match="Final"):
        x._external_bin(image, image)


@pytest.mark.parametrize(
    "device,accepted",
    [
        ("SA5T-200-D0-7H676CI", True),
        ("SA5T-200-D0-7H676", True),
        ("SA5T-200-D0-7H676C", False),
        ("SA5T-200-D0-7H676I", False),
        ("SA5T-200-D0-7H6760", False),
        ("SA5T-200-D0-8H676", False),
        ("SA5T-200-D0-7F676", False),
        ("SA5T-100-D0-7H676", False),
        ("", False),
    ],
)
def test_derivative_device_header(tmp_path, monkeypatch, device, accepted):
    from hqbuddy import downloader

    base = tmp_path / "base.bin"
    image = tmp_path / "derived.bin"
    image.write_bytes(b"x" * 600)
    header = dict(
        size=600,
        design="demo",
        device="SA5T-200-D0-7H676CI",
        architecture="SEAL",
        status="Final Version 1.0",
    )
    changed = dict(header, device=device)
    monkeypatch.setattr(
        downloader, "read_bitstream_header", lambda path: header if Path(path) == base else changed
    )
    if accepted:
        assert x._external_bin(image, base) == x.digest(image)
        changed["architecture"] = "SEALION"
    with pytest.raises(ValueError, match="Final"):
        x._external_bin(image, base)


def test_mirrored_write_template_replaces_old_empty_cache(tmp_path, monkeypatch):
    import hashlib

    exe = tmp_path / "mock.exe"
    exe.touch()
    ctx = dict(hqins_dir=str(tmp_path), die="SA5T-200-D0")
    m = dict(build_id="run_old", outputs=dict(vla=dict(contract_sha256="abc")))
    key = [1, "write", "run_old", "abc", ctx["die"], 43, str(exe), exe.stat().st_mtime_ns]
    cache = tmp_path / "vio_write_template.json"
    cache.write_text(json.dumps(dict(key=key, data="", sha256=hashlib.sha256(b"").hexdigest())))
    calls = []

    def vendor(ctx, op, generate_only):
        assert generate_only
        calls.append(op)
        vector = op.split("'b")[1].split()[0]
        word = 0x02000000000000
        for index, bit in enumerate(vector):
            word |= int(bit) << index
        return f"SDR 53 TDI ({word:014X}) TDO ({word:014X}) MASK (00000000000000);\r\n".encode()

    monkeypatch.setattr(hw, "transfer", vendor)
    zero = hw._template(ctx, m, 43, str(exe), "write")
    assert zero and json.loads(cache.read_text())["data"]
    assert hw._patch_write(zero, 43, 1) == (
        b"SDR 53 TDI (02040000000000) TDO (02040000000000) MASK (00000000000000);\r\n"
    )
    assert hw._template(ctx, m, 43, str(exe), "write") == zero
    assert len(calls) == 8


def test_write_does_not_patch_real_tdo_comparisons():
    for tdo, mask in [(b"2430", b"FFFF"), (b"1000", b"0000")]:
        frame = b"SDR 14 TDI (2430) TDO (" + tdo + b") MASK (" + mask + b");"
        assert hw._patch_write(frame, 4, 1) == frame.replace(b"TDI (2430)", b"TDI (2438)")


def test_write_templates_and_invalidations(tmp_path, monkeypatch):
    exe = tmp_path / "tool.exe"
    exe.touch()
    ctx = dict(hqins_dir=str(tmp_path), die="demo")
    manifest = dict(
        build_id="run_one", outputs=dict(vla=dict(contract_sha256="abc")), spec=dict(outputs=4)
    )
    generated = []
    played = []

    def vendor(ctx, op, generate_only):
        assert generate_only
        generated.append(op)
        if op.startswith("vio_read"):
            return b"read"
        bits = op.split("'b")[1].split()[0]
        return f"SIR 8 TDI (32);\nSDR 14 TDI (243{int(bits[::-1], 2):X}) MASK (0000);\n".encode()

    def play(cable, path, session):
        played.append(Path(path).read_bytes())
        return ["01"]

    monkeypatch.setattr(hw, "context", lambda prj: ctx)
    monkeypatch.setattr(
        hw.launcher, "require_hqfpga_version", lambda: dict(hqfpga_path=str(exe), cable_path="mock")
    )
    monkeypatch.setattr(hw, "transfer", vendor)
    monkeypatch.setattr(hw.insight, "_play_svf", play)
    for value in [3, 7]:
        read = hw.prepare_reader("test", 4, manifest=manifest)
        write = hw.prepare_writer("test", manifest, value)
        assert read() == 8
        write()
    assert len(generated) == 5
    assert played == [
        b"read",
        b"SIR 8 TDI (32);\nSDR 14 TDI (243C) MASK (0000);\n",
        b"read",
        b"SIR 8 TDI (32);\nSDR 14 TDI (243E) MASK (0000);\n",
    ]
    (tmp_path / "vio_write_template.json").write_text("{}")
    hw.prepare_writer("test", manifest, 1)
    assert len(generated) == 9
    manifest["build_id"] = "run_two"
    hw.prepare_writer("test", manifest, 1)
    assert len(generated) == 13
    monkeypatch.setattr(hw, "transfer", lambda *args, **kw: b"SDR 14 TDI (2430);")
    assert hw._verify_writer(ctx, 4) == b""


@pytest.mark.parametrize(
    ("observed", "error", "plays", "outcome"),
    [
        ([0, 3], x.jtag.CablePlaybackError, 1, True),
        ([0, 0, 3], x.jtag.CablePlaybackError, 2, False),
        ([0, 0, 0, 0], x.jtag.CablePlaybackError, 3, x.jtag.CablePlaybackError),
        ([0, 0], x.jtag.CableTimeout, 1, x.jtag.CableTimeout),
        ([0, 2], x.jtag.CablePlaybackError, 1, ValueError),
        ([0, 3], x.jtag.CableTimeout, 1, True),
    ],
)
def test_guarded_write(monkeypatch, observed, error, plays, outcome):
    spec = dict(outputs=2, inputs=19, probes=[dict(role="drive", alias="en", width=1, offset=0)])
    manifest = dict(spec=spec, tag=1)
    states = iter((1 << 3) | ((v & 1) << 2) | v for v in observed)
    calls = []

    def send():
        calls.append(1)
        if len(calls) == 1 or outcome is x.jtag.CablePlaybackError:
            raise error(1)

    monkeypatch.setattr(hw, "prepare_reader", lambda *args, **kwargs: lambda: next(states))
    monkeypatch.setattr(hw, "prepare_writer", lambda *args: send)
    monkeypatch.setattr(x.time, "sleep", lambda t: None)
    if isinstance(outcome, bool):
        result = x._write_checked("test", manifest, ["en=1"])
        assert result["recovered"] is outcome
        assert result["retries"] == result["write_retries"] == plays - 1
    else:
        with pytest.raises(outcome):
            x._write_checked("test", manifest, ["en=1"])
    assert len(calls) == plays


def test_read_timeout_is_bounded(monkeypatch):
    calls = []

    def timeout():
        calls.append(1)
        raise x.jtag.CableTimeout(1)

    monkeypatch.setattr(x.time, "sleep", lambda t: None)
    stats = {"retries": 0}
    with pytest.raises(x.jtag.CableTimeout):
        x._read_checked(timeout, {"spec": {}}, stats)
    assert len(calls) == 2 and stats["retries"] == 1


def test_project_contention_reports_owner_in_json(tmp_path, monkeypatch, capsys):
    project = tmp_path / "demo.hqprj"
    project.touch()
    path = tmp_path / "hqins_x/session.lock"
    monkeypatch.setattr(x.jtag, "_pid_alive", lambda pid: True)
    with x.jtag.Lock(str(path), "insight_x", "-insight_x build"):
        holder = json.loads(path.read_text())
        with pytest.raises(SystemExit):
            x.run(["read", str(project), "--json"])
        response = json.loads(capsys.readouterr().out)
        assert not response["ok"]
        for field in (
            f"holder pid={holder['pid']}",
            "command=-insight_x build",
            "started=",
            "held=",
        ):
            assert field in response["error"]
        assert json.loads(path.read_text()) == holder
    assert not path.exists()


def test_nested_jtag_lock_preserves_outer_command(tmp_path, monkeypatch):
    monkeypatch.setattr(x.jtag.tempfile, "gettempdir", lambda: str(tmp_path))
    path = tmp_path / "hqbuddy/jtag.lock"
    with x.jtag.jtag_lock({}, "-insight_x read"):
        with x.jtag.jtag_lock({}, "SVF playback"):
            assert json.loads(path.read_text())["command"] == "-insight_x read"
        assert path.exists()
    assert not path.exists()


def test_partial_lock_is_not_stolen(tmp_path, monkeypatch, capsys):
    path = tmp_path / "session.lock"
    path.write_text("{")
    clock = iter([0, 0.1, 3.1])
    monkeypatch.setattr(x.jtag.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(x.jtag.time, "sleep", lambda _: None)
    with pytest.raises(SystemExit), x.jtag.Lock(str(path), "insight_x"):
        pytest.fail("Incomplete owner record must not grant access")
    assert "unreadable after 3s" in capsys.readouterr().out
    assert path.read_text() == "{"


def test_legacy_and_stale_lock(tmp_path, monkeypatch, capsys):
    path = tmp_path / "session.lock"
    path.write_text(json.dumps(dict(pid=123, op="legacy", time=1)))
    monkeypatch.setattr(x.jtag, "_pid_alive", lambda _: True)
    with pytest.raises(SystemExit), x.jtag.Lock(str(path), "insight_x"):
        pytest.fail("Live lock must not be reclaimed")
    assert "command=legacy" in capsys.readouterr().out
    monkeypatch.setattr(x.jtag, "_pid_alive", lambda _: False)
    with x.jtag.Lock(str(path), "insight_x", "-insight_x status"):
        assert json.loads(path.read_text())["command"] == "-insight_x status"
    assert not path.exists()
