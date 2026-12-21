import pytest

from hqbuddy.soc.errors import SocError
from hqbuddy.soc.sim_arm import adapt_star_wrapper


WRAPPER = """
// STAR u_star ( comment must stay untouched)
module STAR_Processor(input clk, input rst);
  // STAR u_star (
  core6708 #(.A(1)) u_core (.CLK(clk));
  STAR u_star (
    .CLK(clk),
    .FABRIC_CPU_RSTN(rst)
  );
  /* STAR u_star ( ) */
endmodule
"""


def test_adapt_adds_missing_ports_and_is_idempotent():
    r = adapt_star_wrapper(WRAPPER, source_name="w.v")
    assert r["changed"] is True
    assert "xsSTAR u_star (" in r["text"]
    assert "// STAR u_star ( comment must stay untouched)" in r["text"]
    assert "u_core (.CLK(clk));" in r["text"]
    for p in ("DONE_GWE", "SRAMTEST", "power_enable", "power_enable1",
              "power_enable2", "power_enable3"):
        assert f".{p}(" in r["text"]
    assert ".DONE_GWE(1'b1)" in r["text"]
    assert ".SRAMTEST(80'd0)" in r["text"]
    assert r["original_sha256"] != r["adapted_sha256"]
    r2 = adapt_star_wrapper(r["text"], source_name="w.v")
    assert r2["changed"] is False
    assert r2["text"] == r["text"]


def test_preserves_existing_connections_and_validates_conflicts():
    txt = WRAPPER.replace(".FABRIC_CPU_RSTN(rst)",
                          ".FABRIC_CPU_RSTN(rst), .DONE_GWE(1'b1), .SRAMTEST(80'd0)")
    r = adapt_star_wrapper(txt)
    assert "DONE_GWE" in r["preserved_ports"]
    assert "DONE_GWE" not in r["added_ports"]
    assert r["text"].count(".DONE_GWE(") == 1
    with pytest.raises(SocError) as ei:
        adapt_star_wrapper(WRAPPER.replace(".FABRIC_CPU_RSTN(rst)",
                                           ".FABRIC_CPU_RSTN(rst), .DONE_GWE()"))
    assert ei.value.exit_code == 5
    with pytest.raises(SocError):
        adapt_star_wrapper(WRAPPER.replace(".FABRIC_CPU_RSTN(rst)",
                                           ".FABRIC_CPU_RSTN(rst), .DONE_GWE(1'b0)"))
    with pytest.raises(SocError):
        adapt_star_wrapper(WRAPPER.replace(".FABRIC_CPU_RSTN(rst)",
                                           ".FABRIC_CPU_RSTN(rst), .SRAMTEST(80'h1)"))


def test_duplicate_instance_and_comment_only_rejected():
    dup = WRAPPER + "\nmodule extra; STAR u_star (.CLK(1'b0)); endmodule\n"
    with pytest.raises(SocError):
        adapt_star_wrapper(dup)
    only_comment = "module STAR_Processor; // STAR u_star (\nendmodule\n"
    with pytest.raises(SocError):
        adapt_star_wrapper(only_comment)
    unknown = "module STAR_Processor; OTHER u_star (.CLK(1'b0)); endmodule\n"
    with pytest.raises(SocError):
        adapt_star_wrapper(unknown)
