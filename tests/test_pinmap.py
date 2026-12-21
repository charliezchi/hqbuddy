import unittest

from hqbuddy import pinmap

# A toy device: one IO row (row 0) with two banks and a hard tile between them.
# Columns run 0..14; IO tiles are 3 columns apart, each with sites A-D.
SITE_GRID = [
    ["PT1", ".", ".", "PT2", ".", ".", "XCTRL0", "PT5", ".", ".", "PT6", ".", ".", "PT7"],
    ["PLB"] * 15,
]
PKG_TEXT = """
IO = A1, site = PIO, tile = PT1A, bank = 3, desc = IO|DIFFM|BDQS0_0
IO = A2, site = PIO, tile = PT1B, bank = 3, desc = IO|DIFFS|BDQSN0_0
IO = A3, site = PIO, tile = PT1C, bank = 3, desc = IO
IO = A4, site = PIO, tile = PT1D, bank = 3, desc = IO
IO = B1, site = PIO, tile = PT2A, bank = 3, desc = IO
IO = B2, site = PIO, tile = PT2B, bank = 3, desc = IO
IO = B3, site = PIO, tile = PT2C, bank = 3, desc = IO|DIFFM|CLK1P
IO = B4, site = PIO, tile = PT2D, bank = 3, desc = IO|DIFFS
IO = C1, site = PIO, tile = PT5A, bank = 4, desc = IO
IO = C2, site = PIO, tile = PT5B, bank = 4, desc = IO
IO = C3, site = PIO, tile = PT5C, bank = 4, desc = IO
IO = C4, site = PIO, tile = PT5D, bank = 4, desc = IO
IO = D1, site = PIO, tile = PT6A, bank = 4, desc = IO
IO = D2, site = PIO, tile = PT6B, bank = 4, desc = IO
IO = D3, site = PIO, tile = PT6C, bank = 4, desc = IO
IO = D4, site = PIO, tile = PT6D, bank = 4, desc = IO
IO = E1, site = PIO, tile = PT7A, bank = 4, desc = IO
IO = E2, site = PIO, tile = PT7B, bank = 4, desc = IO
IO = E3, site = PIO, tile = PT7C, bank = 4, desc = IO
IO = E4, site = PIO, tile = PT7D, bank = 4, desc = IO
"""


def entry(signal, ball, iotype="SSTL15"):
    return {
        "signal": signal,
        "ball": ball,
        "attrs": [("IO_TYPE", iotype)],
        "force": False,
        "soft": False,
    }


def toy_model(entries, select=lambda s, b: True):
    return pinmap.build_model(entries, pinmap.parse_balls(PKG_TEXT), SITE_GRID, select)


class NameTests(unittest.TestCase):
    def test_bus_base_name_and_bit(self):
        self.assertEqual(pinmap.base_name("em_ddr_dq[12]"), "em_ddr_dq")
        self.assertEqual(pinmap.bit_index("em_ddr_dq[12]"), "12")
        self.assertEqual(pinmap.bit_index("clk_in"), "")

    def test_dq_and_dqs_get_distinct_labels(self):
        labels = pinmap.group_labels(["em_ddr_dq[0]", "em_ddr_dqs[1]", "em_ddr_dm[2]"])
        self.assertEqual(labels, {"em_ddr_dq": "DQ", "em_ddr_dqs": "DQS", "em_ddr_dm": "DM"})
        self.assertEqual(pinmap.pin_label("em_ddr_dqs[1]", labels), "DQS1")

    def test_prefix_is_only_cut_on_underscore(self):
        # the common prefix is cut on its trailing '_'
        labels = pinmap.group_labels(["bus_a[0]", "bus_b[0]"])
        self.assertEqual(labels, {"bus_a": "A", "bus_b": "B"})
        # ... and never in the middle of a word
        labels = pinmap.group_labels(["dataa[0]", "datab[0]"])
        self.assertEqual(labels, {"dataa": "DATAA", "datab": "DATAB"})

    def test_dqs_keyword_wins_over_dq(self):
        colors = pinmap.assign_colors(["em_ddr_dq", "em_ddr_dqs"])
        self.assertEqual(colors["em_ddr_dqs"], "#b03a9e")
        self.assertEqual(colors["em_ddr_dq"], "#4472c4")
        self.assertEqual(
            len(set(pinmap.assign_colors(["s%d" % i for i in range(12)]).values())), 12
        )

    def test_match_is_prefix_or_glob(self):
        sigs = ["em_ddr_dq[0]", "em_ddr_dqs[1]", "clk_in", "u_x/em_ddr_dm[2]"]
        self.assertEqual(pinmap.match_signals(sigs, "em_ddr_"), sigs[:2] + sigs[3:])
        self.assertEqual(pinmap.match_signals(sigs, "*dq*"), sigs[:2])
        self.assertEqual(pinmap.match_signals(sigs, "em_ddr_dm"), [sigs[3]])
        self.assertEqual(pinmap.match_signals(sigs, "clk_in"), ["clk_in"])


class DeviceModelTests(unittest.TestCase):
    def test_balls_are_parsed_with_tile_and_site(self):
        balls = pinmap.parse_balls(PKG_TEXT)
        self.assertEqual(len(balls), 20)
        self.assertEqual(
            balls["A1"], {"tile": "PT1", "site": "A", "bank": "3", "desc": "IO|DIFFM|BDQS0_0"}
        )

    def test_edge_rows_hold_io_and_hard_tiles_in_column_order(self):
        edges = pinmap.edge_items(SITE_GRID)
        self.assertEqual(list(edges), [0])
        self.assertEqual(
            edges[0],
            [
                (0, "io", "PT1"),
                (3, "io", "PT2"),
                (6, "hard", "XCTRL0"),
                (7, "io", "PT5"),
                (10, "io", "PT6"),
                (13, "io", "PT7"),
            ],
        )

    def test_negative_side_is_the_paired_site(self):
        balls = pinmap.parse_balls(PKG_TEXT)
        neg = pinmap.resolve_negatives(
            [entry("dqs[0]", "A1", "SSTL15D_R"), entry("clk", "B3", "LVDS"), entry("dq[0]", "A3")],
            balls,
        )
        self.assertEqual(neg, {"A1": "A2", "B3": "B4"})

    def test_negative_side_falls_back_to_function_tags(self):
        balls = pinmap.parse_balls(PKG_TEXT)
        # A2 is not a DIFFS pin any more: the pair tag BDQS0_0/BDQSN0_0 decides
        balls["A2"]["desc"] = "IO|BDQSN0_0"
        neg = pinmap.resolve_negatives([entry("dqs[0]", "A1", "SSTL15D_R")], balls)
        self.assertEqual(neg, {"A1": "A2"})

    def test_differential_standard_names(self):
        diff = pinmap._DIFF_P_RE
        for t in (
            "SSTL15D_R",
            "SSTL135D_R",
            "HSTL12D",
            "LVCMOS12D",
            "HSUL12D",
            "LVDS25",
            "BLVDS25E",
            "MLVDS25E",
            "TMDS33",
            "PPDS25",
            "RSDS25E",
        ):
            self.assertTrue(diff.search(t), t)
        for t in ("SSTL15", "LVCMOS15", "LVCMOS15R25", "HSTL15_I", "HSTL18_II", "PCI33"):
            self.assertFalse(diff.search(t), t)

    def test_single_ended_pins_get_no_negative(self):
        neg = pinmap.resolve_negatives([entry("dq[0]", "A3")], pinmap.parse_balls(PKG_TEXT))
        self.assertEqual(neg, {})

    def test_panels_cover_whole_bank_and_reach_hard_tiles(self):
        m = toy_model(
            [
                entry("em_ddr_dq[0]", "A3"),
                entry("em_ddr_dq[1]", "C1"),
                entry("em_ddr_dqs[0]", "A1", "SSTL15D_R"),
            ]
        )
        by_bank = {p["bank"]: p for p in m["panels"]}
        self.assertEqual(sorted(by_bank), ["3", "4"])
        self.assertEqual(
            [n for k, n, _ in by_bank["3"]["cols"] if k != "gap"], ["PT1", "PT2", "XCTRL0"]
        )
        self.assertEqual(
            [n for k, n, _ in by_bank["4"]["cols"] if k != "gap"], ["XCTRL0", "PT5", "PT6", "PT7"]
        )
        self.assertEqual([k for k, _, _ in by_bank["3"]["cols"]].count("gap"), 0)

    def test_panel_stops_at_another_bank(self):
        # bank 4 selected only: its panel reaches the hard tile, never bank 3's tiles
        m = toy_model([entry("em_ddr_dq[1]", "C1")])
        self.assertEqual([p["bank"] for p in m["panels"]], ["4"])
        self.assertEqual(
            [n for k, n, _ in m["panels"][0]["cols"] if k != "gap"], ["XCTRL0", "PT5", "PT6", "PT7"]
        )

    def test_select_filters_pins_and_banks(self):
        entries = [entry("em_ddr_dq[0]", "A3"), entry("clk_in", "C1")]
        m = toy_model(entries, lambda s, b: s.startswith("em_ddr"))
        self.assertEqual(m["n_chosen"], 1)
        self.assertEqual([p["bank"] for p in m["panels"]], ["3"])
        m = toy_model(entries, lambda s, b: b == "4")
        self.assertEqual([p["bank"] for p in m["panels"]], ["4"])

    def test_negative_pins_are_marked_unconstrained(self):
        m = toy_model([entry("em_ddr_dqs[0]", "A1", "SSTL15D_R"), entry("em_ddr_dq[0]", "A3")])
        self.assertTrue(m["pins"]["A1"]["constrained"])
        self.assertFalse(m["pins"]["A2"]["constrained"])
        self.assertEqual(m["pins"]["A2"]["label"], "DQS0N")
        self.assertEqual(m["pins"]["A2"]["signal"], "(N of em_ddr_dqs[0])")

    def test_pins_outside_the_package_are_reported(self):
        m = toy_model([entry("em_ddr_dq[0]", "A3"), entry("em_ddr_dq[1]", "Z9")])
        self.assertEqual(m["missing"], ["em_ddr_dq[1]"])


class PackageTests(unittest.TestCase):
    def test_bga_rows_run_single_letters_before_double(self):
        rows, n_cols = pinmap.package_grid({"A1": 1, "B2": 1, "Y26": 1, "AA1": 1, "AF3": 1})
        self.assertEqual(rows, ["A", "B", "Y", "AA", "AF"])
        self.assertEqual(n_cols, 26)

    def test_non_bga_names_are_not_drawn(self):
        self.assertIsNone(pinmap.package_grid({"PIN1": 1, "PIN2": 1, "IO13": 1}))


class HtmlTests(unittest.TestCase):
    def test_page_lists_every_selected_pin_with_its_ball(self):
        entries = [
            entry("em_ddr_dq[0]", "A3"),
            entry("em_ddr_dq[1]", "C1"),
            entry("em_ddr_dqs[0]", "A1", "SSTL15D_R"),
            entry("em_ddr_clk", "B3", "SSTL15D_R"),
        ]
        m = toy_model(entries)
        page = pinmap.build_html("TOY-1", "toy.upc", m, pinmap.parse_balls(PKG_TEXT))
        for text in (
            ">DQ0<",
            ">DQ1<",
            ">DQS0<",
            ">DQS0N<",
            ">CLK<",
            ">CLKN<",
            "C A3",
            "A C1",
            "XCTRL0",
            "Bank 3",
            "Bank 4",
            "toy.upc",
        ):
            self.assertIn(text, page)
        self.assertIn('stroke-dasharray="5 3"', page)

    def test_group_keywords_do_not_share_a_colour(self):
        m = toy_model([entry("em_ddr_dq[0]", "A3"), entry("em_ddr_dqs[0]", "B1")])
        self.assertNotEqual(m["colors"]["em_ddr_dq"], m["colors"]["em_ddr_dqs"])


if __name__ == "__main__":
    unittest.main()
