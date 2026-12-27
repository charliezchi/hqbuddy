"""Digital VCD query regression tests."""

import json
import subprocess
import sys

import pytest

from hqbuddy.vcd import inspect_vcd


@pytest.fixture
def trace(tmp_path):
    path = tmp_path / (chr(0x6CE2) + " trace.vcd")
    path.write_text(
        """$timescale 4 .285700204ns $end
$scope module top $end
$var wire 1 ! clk $end
$var wire 1 " valid $end
$var wire 4 # data [3:0] $end
$var wire 4 # alias [3:0] $end
$scope module sub $end
$var wire 1 % valid $end
$upscope $end
$upscope $end
$enddefinitions $end
$dumpvars
0! 0" bx # 0%
$end
#5 1! 1" b1 #
#5 b10 #
#10 0! b11 #
#15 1! bz #
#20 0! 0"
#25 1! b0 #
#30
""",
        encoding="utf-8",
    )
    return str(path)


def test_summary(trace):
    result = inspect_vcd([trace])
    assert result["timescale"] == "4.285700204ns"
    assert result["end_tick"] == 30
    assert result["rows"][2] == ["top.data[3:0]", 4, 4, "0000", 0]
    assert result["rows"][3][1:] == result["rows"][2][1:]
    page = inspect_vcd([trace, "--match", "VALID", "--limit", "1"])
    assert page["truncated"] and page["total"] == 2


def test_event_window(trace):
    args = [trace, "--clock", "clk", "--signals", "data", "--when", "top.valid=1", "--after", "1"]
    result = inspect_vcd(args)
    assert result["rows"] == [[5, "1", "1", "0010"], [15, "1", "1", "zzzz"]]
    assert inspect_vcd(args + ["--pre"])["hit_tick"] == 15
    assert inspect_vcd(args + ["--nth", "2"])["hit_tick"] == 15
    assert not inspect_vcd(args + ["--nth", "3"])["matched"]


@pytest.mark.parametrize(
    ("predicate", "tick"),
    [
        ("rose(top.valid),data=0x2", 5),
        ("fell(top.valid)", 20),
        ("unknown(data)", 0),
        ("changed(data)", 5),
        ("data=0b11", 10),
    ],
)
def test_find(trace, predicate, tick):
    result = inspect_vcd([trace, "--when", predicate, "--before", "0", "--after", "0"])
    assert result["hit_tick"] == tick and len(result["rows"]) == 1


def test_snapshot(trace):
    assert inspect_vcd([trace, "--signals", "data", "--at", "9"])["rows"] == [[9, "0010"]]


def test_snapshot_before_first_tick(tmp_path):
    trace = tmp_path / "delayed.vcd"
    trace.write_text("$var wire 1 ! a $end\n$enddefinitions $end\n#10 0!\n#20 1!\n")
    with pytest.raises(ValueError, match="before first tick 10"):
        inspect_vcd([str(trace), "--signals", "a", "--at", "9"])


def test_pre_edge_history_without_context(trace):
    result = inspect_vcd(
        [
            trace,
            "--clock",
            "clk",
            "--pre",
            "--when",
            "rose(top.valid),data=3",
            "--before",
            "0",
            "--after",
            "0",
        ]
    )
    assert result["rows"] == [[15, "0", "1", "0011"]]


def test_cli_vcd_skips_unrelated_imports(trace):
    script = (
        "import sys, runpy; sys.argv = ['hqbuddy', '-vcd', sys.argv[1]]; "
        "import atexit; atexit.register(lambda: print('hqbuddy.insight' in sys.modules)); "
        "runpy.run_module('hqbuddy', run_name='__main__')"
    )
    proc = subprocess.run([sys.executable, "-c", script, trace], capture_output=True, text=True)
    assert proc.returncode == 0 and proc.stdout.splitlines()[-1] == "False"


@pytest.mark.parametrize(
    "args",
    [
        ["--signals", "valid"],
        ["--at", "31", "--signals", "data"],
        ["--pre"],
        ["--clock", "data"],
        ["--when", "data=16"],
        ["--after", "201"],
    ],
)
def test_errors(trace, args):
    with pytest.raises(ValueError):
        inspect_vcd([trace, *args])


def test_cli(trace):
    for name, rc in [("data", 0), ("valid", 2)]:
        p = subprocess.run(
            [sys.executable, "-m", "hqbuddy", "-vcd", trace, "--signals", name], capture_output=True
        )
        assert p.returncode == rc
        assert ("error" in json.loads(p.stdout)) == bool(rc)


def test_insight_trigger_and_early_stop(tmp_path):
    file = tmp_path / "capture.vcd"
    file.write_text(
        """$var wire 1 ! trigger_event $end
$var wire 2 @ top/probe0[1:0] $end
$enddefinitions $end
#0 0! b0 @
#1 1! b1 @
#2 0! b10 @
#3
malformed
""",
        encoding="ascii",
    )
    result = inspect_vcd(
        [str(file), "--when", "rose(trigger_event)", "--signals", "probe0", "--after", "1"]
    )
    assert result["rows"] == [[0, "0", "00"], [1, "1", "01"], [2, "0", "10"]]
    with pytest.raises(ValueError):
        inspect_vcd([str(file)])
