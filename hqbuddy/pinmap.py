# -*- coding: utf-8 -*-
"""Pin location map: where the pins of a .upc sit on the die IO rows and in
the package, as one self-contained HTML page.

hqbuddy -pinmap [<.hqprj>|<.upc>] [-match <pattern>] [-bank <b[,b..]>]
          [-device <part>] [-o <out.html>] [-no_open]

The page has, for every die edge that carries a selected pin:
  - an edge overview drawn to the real tile-grid column scale: IO banks as
    spans, the hard tiles embedded in the IO row (DDRCTRL etc.) as red blocks;
  - one detail panel per IO bank: each IO tile is a column and its sites are
    stacked (signal name in the cell, ball below), so nothing needs a hover;
plus a package (BGA) view with the same colours.

Data sources, none of which needs a placed design:
  - the UPC is EVALUATED as TCL (pincsv.parse_upc), so board-variant set/if
    branches resolve to their real values;
  - 'udev.pkg.report gives ball -> tile / site / bank / function tags;
  - 'udev.report's site-name grid gives every tile's name at its (row, col).
IO tiles are located by NAME lookup in that grid (no per-device column
formula); an IO row is any grid row that holds IO tiles.

Differential negative sides: a pin whose IO_TYPE is a differential standard
(*D_R, *D, LVDS/TMDS/PPDS/RSDS families) normally constrains the P ball only.  The N ball is the
paired site of the same IO tile (A<->B, C<->D; holds for all 192 DIFFM pins
of SA5T-200-D0-7H676CI); the package function tags (BDQSn_k / BDQSNn_k) are
the fallback.  N balls are drawn with a dashed outline as "not in the UPC".
"""

import fnmatch
import glob
import os
import re
import sys
import tempfile
import webbrowser
from html import escape

from . import device, udev
from .hqprj_parser import parse_hqprj
from .pincsv import parse_upc

# IO tile in the site grid: PT97 / PB196; the package table adds the site
# letter (PB196C).  T/B/L/R = top / bottom / left / right edge of the die.
_IO_TILE_RE = re.compile(r"P[TLBR]\d+")
_PKG_TILE_RE = re.compile(r"(P[TLBR]\d+)([A-Z])$")
_BGA_BALL_RE = re.compile(r"([A-Z]+)(\d+)")
# differential IO standards as named in 'udev.iotype.report: "...D_R" (SSTL15D_R),
# "...D" (HSTL12D, LVCMOS12D) and the LVDS / TMDS / PPDS / RSDS families
_DIFF_P_RE = re.compile(r"(?<![A-Z])D(_|$)|LVDS|TMDS|PPDS|RSDS", re.I)
_DIFF_TAG_RE = re.compile(r"BDQSN?\d_\d")
_SITE_PARTNER = {"A": "B", "B": "A", "C": "D", "D": "C"}

HARD_COLOR = "#c62828"  # hard tiles embedded in an IO row (DDRCTRL ...)
BANK_COLOR = "#dce6f1"
OTHER_COLOR = "#e4e7ec"  # IO tiles of banks that are not drawn
UNUSED_COLOR = "#e4e7ec"
# group colours, assigned by descending pin count
PALETTE = [
    "#4472c4",
    "#b03a9e",
    "#4e9a5e",
    "#e8a33d",
    "#8064a8",
    "#2a9d8f",
    "#7b6f64",
    "#d98cb3",
    "#5b7fa6",
    "#8fbf5f",
    "#1f4e79",
    "#6c5b7b",
    "#1f7a8c",
    "#a24936",
    "#5e6f2e",
    "#9b59b6",
]
# Signal-name keywords -> fixed colour (checked in order, so DQS never falls
# into the DQ rule): memory-style buses get the same colours on every design.
KEYWORD_COLORS = [
    ("dqs", "#b03a9e"),
    ("dq", "#4472c4"),
    ("addr", "#4e9a5e"),
    ("ba", "#a9d18e"),
    ("dm", "#8064a8"),
    ("clk", "#e8a33d"),
]

TW, SH, BH = 64, 44, 26  # panel: tile column width, site cell height, band height
U = 9  # overview: pixels per tile-grid column
CU, CH = 84, 24  # overview: minimum width / height of a hard-tile block
PANEL_REACH = 16  # columns looked past a bank for neighbouring hard tiles
GAP_AFTER = 6  # a hole wider than one IO tile slot (3 columns) is shown as "…"


# --------------------------------------------------------------------- model


def base_name(signal: str) -> str:
    """'em_ddr_dq[12]' -> 'em_ddr_dq'."""
    return re.sub(r"\[\d+\]$", "", signal.strip())


def bit_index(signal: str) -> str:
    m = re.search(r"\[(\d+)\]$", signal.strip())
    return m.group(1) if m else ""


def group_labels(signals: list) -> dict:
    """{base_name: short label}.  Hierarchical names keep their leaf and the
    longest common prefix is removed on '_' boundaries only, so
    em_ddr_dq / em_ddr_dqs shorten to DQ / DQS (never DQ / DQS -> '' / 'S')."""
    bases = sorted({base_name(s) for s in signals})
    leaves = [b.rsplit("/", 1)[-1] for b in bases]
    pre = os.path.commonprefix(leaves) if len(leaves) > 1 else ""
    pre = pre[: max(pre.rfind("_"), -1) + 1]
    return {b: (leaf[len(pre) :] or leaf).upper() for b, leaf in zip(bases, leaves)}


def pin_label(signal: str, labels: dict) -> str:
    """'em_ddr_dq[12]' -> 'DQ12'; 'clk_in' -> 'CLK_IN'."""
    return labels[base_name(signal)] + bit_index(signal)


def match_signals(signals: list, pattern: str) -> list:
    """Signals that equal / start with / glob-match the pattern (full name or
    leaf of a hierarchical name)."""
    out = []
    for s in signals:
        leaf = s.rsplit("/", 1)[-1]
        for name in (s, leaf):
            if name == pattern or name.startswith(pattern) or fnmatch.fnmatchcase(name, pattern):
                out.append(s)
                break
    return out


def parse_balls(pkg_text: str) -> dict:
    """Package table text -> {ball: {tile, site, bank, desc}}."""
    balls = {}
    for line in pkg_text.splitlines():
        m = udev._PKG_RE.match(line.strip())
        if not m:
            continue
        io, _site, tile, bank, desc = (g.strip() for g in m.groups())
        t = _PKG_TILE_RE.match(tile)
        balls[io] = {
            "tile": t.group(1) if t else tile,
            "site": t.group(2) if t else "",
            "bank": bank,
            "desc": desc,
        }
    return balls


def edge_items(site_grid: list) -> dict:
    """{row: [(col, kind, name)]} for every grid row that holds IO tiles.

    kind is 'io' for IO tiles (named like PT97) and 'hard' for any other
    tile in that row (DDRCTRL, PLL, region, ...).  Sorted by column, i.e.
    left to right in device-architecture coordinates."""
    edges = {}
    for r, row in enumerate(site_grid):
        items = [
            (c, "io" if _IO_TILE_RE.fullmatch(v) else "hard", v)
            for c, v in enumerate(row)
            if v not in (".", "")
        ]
        if any(k == "io" for _, k, _ in items):
            edges[r] = sorted(items)
    return edges


def tile_balls(balls: dict) -> dict:
    """{tile: {site: ball}}."""
    out = {}
    for ball, b in balls.items():
        if b["site"]:
            out.setdefault(b["tile"], {})[b["site"]] = ball
    return out


def diff_partner_site(site: str) -> str:
    """The other site of a differential pair inside one IO tile."""
    return _SITE_PARTNER.get(site, "")


def resolve_negatives(entries: list, balls: dict) -> dict:
    """{P ball: N ball} for the differential P pins among the entries.

    Takes the paired site of the P ball's tile when that is a DIFFS pin;
    falls back to the package function tags (BDQSn_k <-> BDQSNn_k).  P pins
    whose negative side cannot be found are left out."""
    sites = tile_balls(balls)
    by_tag = {}
    for ball, b in balls.items():
        m = _DIFF_TAG_RE.search(b["desc"])
        if m:
            by_tag[m.group(0)] = ball
    neg = {}
    for e in entries:
        if not any(_DIFF_P_RE.search(v) for _k, v in e["attrs"]):
            continue
        b = balls.get(e["ball"])
        if not b:
            continue
        n = sites.get(b["tile"], {}).get(diff_partner_site(b["site"]))
        if n and "DIFFS" in balls[n]["desc"]:
            neg[e["ball"]] = n
            continue
        m = _DIFF_TAG_RE.search(b["desc"])
        if m:
            tag = m.group(0)
            n = by_tag.get(
                tag.replace("BDQSN", "BDQS") if "BDQSN" in tag else tag.replace("BDQS", "BDQSN")
            )
            if n and n != e["ball"]:
                neg[e["ball"]] = n
    return neg


def package_grid(balls: dict):
    """BGA layout: (row_labels, n_cols), or None when the ball names are not
    <letters><digits> (nothing sensible to draw)."""
    named = [m for m in (_BGA_BALL_RE.fullmatch(b) for b in balls) if m]
    rows = {m.group(1) for m in named}
    # BGA rows are one or two letters (A..Y, AA..); 'PIN1'/'IO13' style
    # names of other packages match the pattern but have longer row labels
    if not named or len(named) < 0.9 * len(balls) or len(rows) < 2 or max(len(r) for r in rows) > 2:
        return None
    # BGA rows run A..Y (I, O, ... skipped) then AA, AB, ...: single letters first
    return sorted({m.group(1) for m in named}, key=lambda r: (len(r), r)), max(
        int(m.group(2)) for m in named
    )


def bank_panel(bank: str, row: int, items: list, own: set) -> dict:
    """Columns of one bank's detail panel.

    `own` are the names of the bank's IO tiles on this row.  The panel
    spans them plus up to PANEL_REACH columns on each side to pick up hard
    tiles (DDRCTRL ...) next to the bank, but stops before an IO tile that
    belongs to another bank.  Neighbouring IO tiles are normally 3 columns
    apart, so only a hole wider than one tile slot becomes a 'gap' entry."""
    at = {c: (k, n) for c, k, n in items}

    def extend(c0, step):
        c = c0
        while abs(c + step - c0) <= PANEL_REACH:
            c += step
            if c in at and at[c][0] == "io" and at[c][1] not in own:
                return c - step
        return c

    cols_own = [c for c, _k, n in items if n in own]
    lo, hi = extend(min(cols_own), -1), extend(max(cols_own), +1)
    cols, last = [], None
    for c, k, n in items:
        if c < lo or c > hi:
            continue
        if last is not None and c > last + GAP_AFTER:
            cols.append(("gap", "", c))
        cols.append(("tile" if k == "io" else "hard", n, c))
        last = c
    return {"bank": bank, "row": row, "cols": cols, "span": (min(cols_own), max(cols_own))}


def assign_colors(order: list) -> dict:
    """{base_name: colour} for groups given by descending pin count: a
    KEYWORD_COLORS rule whose keyword is in the (lower-cased) leaf name wins,
    the rest take unused PALETTE entries in order."""
    colors, used = {}, []
    for b in order:
        leaf = b.rsplit("/", 1)[-1].lower()
        for key, col in KEYWORD_COLORS:
            if key in leaf and col not in used:
                colors[b] = col
                used.append(col)
                break
    free = [c for c in PALETTE if c not in used]
    for b in order:
        if b not in colors:
            colors[b] = free.pop(0) if free else PALETTE[len(used) % len(PALETTE)]
            used.append(colors[b])
    return colors


def build_model(entries: list, balls: dict, site_grid: list, select) -> dict:
    """Everything the renderer needs.  `select(signal, bank) -> bool` picks
    the pins to draw (bank is '' when the ball is not in the package table)."""
    chosen = [e for e in entries if select(e["signal"], balls.get(e["ball"], {}).get("bank", ""))]
    labels = group_labels([e["signal"] for e in chosen])
    counts = {}
    for e in chosen:
        counts[base_name(e["signal"])] = counts.get(base_name(e["signal"]), 0) + 1
    order = [b for b, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]
    colors = assign_colors(order)

    neg = resolve_negatives(chosen, balls)
    pins = {}
    for e in chosen:
        b = balls.get(e["ball"])
        pins[e["ball"]] = {
            "label": pin_label(e["signal"], labels),
            "ball": e["ball"],
            "group": base_name(e["signal"]),
            "signal": e["signal"],
            "attrs": " ".join("%s=%s" % kv for kv in e["attrs"]),
            "constrained": True,
            "bank": b["bank"] if b else "",
        }
    for p, n in neg.items():
        pins[n] = dict(
            pins[p],
            label=pins[p]["label"] + "N",
            ball=n,
            signal="(N of %s)" % pins[p]["signal"],
            constrained=False,
            bank=balls[n]["bank"],
        )

    sites = tile_balls(balls)
    edges = edge_items(site_grid)
    tile_bank = {}
    for _ball, b in balls.items():
        tile_bank.setdefault(b["tile"], set()).add(b["bank"])
    edge_tiles = {n for items in edges.values() for _c, _k, n in items}

    panels = []
    for row, items in sorted(edges.items()):
        for bank in sorted(
            {bk for _c, _k, n in items for bk in tile_bank.get(n, ())}, key=lambda bk: (len(bk), bk)
        ):
            own = {n for _c, k, n in items if k == "io" and bank in tile_bank.get(n, ())}
            hit = any(
                p["bank"] == bank
                for n in own
                for p in (pins[b] for b in sites.get(n, {}).values() if b in pins)
            )
            if own and hit:
                panels.append(bank_panel(bank, row, items, own))
    return {
        "pins": pins,
        "groups": labels,
        "counts": counts,
        "colors": colors,
        "neg": neg,
        "edges": edges,
        "sites": sites,
        "tile_bank": tile_bank,
        "panels": panels,
        "n_total": len(entries),
        "n_chosen": len(chosen),
        "missing": [e["signal"] for e in chosen if e["ball"] not in balls],
        "unplaced": [
            e["signal"]
            for e in chosen
            if e["ball"] in balls and balls[e["ball"]]["tile"] not in edge_tiles
        ],
    }


# ------------------------------------------------------------------ rendering


def _luma(hex_color: str) -> int:
    r, g, b = (int(hex_color[i : i + 2], 16) for i in (1, 3, 5))
    return (299 * r + 587 * g + 114 * b) // 1000


def _fg(hex_color: str) -> str:
    """Readable text colour for a fill."""
    return "#222" if _luma(hex_color) > 150 else "#fff"


def _pin_tip(p: dict) -> str:
    return escape("%s · %s<br>%s<br>bank %s" % (p["label"], p["ball"], p["signal"], p["bank"]))


def _dashed(p: dict, scale: str) -> str:
    return (
        ""
        if p["constrained"]
        else (' stroke="#fff" stroke-width="2.5" stroke-dasharray="%s"' % scale)
    )


def _edge_title(row: int, rows: list) -> str:
    """'top' / 'bottom' for the outermost IO rows, else just the row number."""
    if len(rows) > 1 and row == rows[0]:
        return "top (IO row %d)" % row
    if len(rows) > 1 and row == rows[-1]:
        return "bottom (IO row %d)" % row
    return "IO row %d" % row


def _overview(row: int, items: list, model: dict) -> str:
    """One IO row to scale: hard tiles red and wide enough for their name,
    drawn banks tinted, tiles holding a selected pin outlined in their colour."""
    pins, sites, tile_bank = model["pins"], model["sites"], model["tile_bank"]
    panels = [p for p in model["panels"] if p["row"] == row]
    if not panels:
        return ""
    drawn = {p["bank"] for p in panels}
    # crop to the drawn banks plus a little context; an uncropped IO row can
    # be far wider than the panels
    first = min(p["span"][0] for p in panels) - 6 * 3
    last = max(p["span"][1] for p in panels) + 6 * 3
    items = [(c, k, n) for c, k, n in items if first <= c <= last]
    clo = items[0][0]
    xs, x = [], 0
    for i, (c, k, n) in enumerate(items):
        span = (items[i + 1][0] - c) if i + 1 < len(items) else 3
        w = max(span * U, CU if k == "hard" else 0)
        x = max(x, (c - clo) * U)
        xs.append((x, w))
        x += w
    out = []
    for (c, k, n), (x, w) in zip(items, xs):
        if k == "hard":
            out.append(
                '<rect x="%d" y="0" width="%d" height="%d" fill="%s"/>' % (x, w, CH, HARD_COLOR)
            )
            out.append('<text x="%d" y="16" class="hdr">%s</text>' % (x + w / 2, escape(n)))
            continue
        own = sorted(tile_bank.get(n, ()))
        if not own:
            continue
        fill = BANK_COLOR if own[0] in drawn else OTHER_COLOR
        out.append('<rect x="%d" y="4" width="%d" height="18" fill="%s"/>' % (x, w, fill))
        hit = next((pins[b] for b in sites.get(n, {}).values() if b in pins), None)
        if hit:
            out.append(
                '<rect x="%d" y="4" width="%d" height="18" fill="none" stroke="%s" stroke-width="2"/>'
                % (x, w, model["colors"][hit["group"]])
            )
    for p in panels:
        tiles = [
            i
            for i, (c, k, n) in enumerate(items)
            if k == "io" and p["bank"] in tile_bank.get(n, ())
        ]
        a, z = xs[tiles[0]][0], xs[tiles[-1]][0] + xs[tiles[-1]][1]
        out.append('<rect x="%d" y="30" width="%d" height="5" fill="#90a4ae"/>' % (a, z - a))
        out.append('<text x="%d" y="49" class="tn">Bank %s</text>' % ((a + z) / 2, p["bank"]))
    return (
        '<h2>IO Row Overview — %s</h2><div class="x"><svg width="%d" height="54" '
        'style="max-width:none">%s</svg></div>'
        % (_edge_title(row, sorted(model["edges"])), x + 2, "".join(out))
    )


def _panel(pnl: dict, model: dict, balls: dict, rows: list) -> str:
    """Detail panel of one bank: a column per tile, sites A-D stacked."""
    pins, sites, tile_bank = model["pins"], model["sites"], model["tile_bank"]
    bank, cols = pnl["bank"], pnl["cols"]
    xs, x = {}, 0
    for _kind, _n, c in cols:
        xs[c] = x
        x += TW if _kind != "gap" else 26
    W = x
    Y0, YT, YS = 18, 18 + BH + 20, 18 + BH + 24
    H = YS + 4 * SH + 6
    parts = [
        '<rect x="0" y="0" width="%d" height="18" fill="url(#hatch)"/>' % W,
        '<text x="%d" y="13" class="die">die core</text>' % (W / 2),
    ]
    for kind, name, c in cols:
        x, w = xs[c], TW if kind != "gap" else 26
        if kind == "gap":
            parts.append('<text x="%d" y="%d" class="tn">…</text>' % (x + w / 2, YT))
            continue
        if kind == "hard":
            parts.append(
                '<rect x="%d" y="%d" width="%d" height="%d" fill="%s"/>'
                % (x, Y0, w, BH, HARD_COLOR)
            )
        else:
            parts.append(
                '<rect x="%d" y="%d" width="%d" height="%d" fill="%s"/>'
                % (x, Y0, w, BH, BANK_COLOR if bank in tile_bank.get(name, ()) else OTHER_COLOR)
            )
        parts.append('<text x="%d" y="%d" class="tn">%s</text>' % (x + w / 2, YT, escape(name)))
        if kind == "hard":
            parts.append(
                '<rect x="%d" y="%d" width="%d" height="%d" fill="%s" '
                'data-tip="%s: hard-core tile embedded between IO tiles in the IO row"/>'
                % (x, YS, w, 4 * SH, HARD_COLOR, escape(name))
            )
            continue
        for i, site in enumerate("ABCD"):
            y = YS + i * SH
            ball = sites.get(name, {}).get(site)
            if ball is None:
                parts.append(
                    '<rect x="%d" y="%d" width="%d" height="%d" fill="#f7f7f5"/>'
                    % (x, y, w, SH - 2)
                )
                continue
            p = pins.get(ball)
            if p:
                f = model["colors"][p["group"]]
                parts.append(
                    '<rect x="%d" y="%d" width="%d" height="%d" fill="%s"%s data-tip="%s"/>'
                    % (x, y, w, SH - 2, f, _dashed(p, "5 3"), _pin_tip(p))
                )
                parts.append(
                    '<text x="%d" y="%d" class="sig" fill="%s">%s</text>'
                    % (x + w / 2, y + 18, _fg(f), escape(p["label"]))
                )
            else:
                parts.append(
                    '<rect x="%d" y="%d" width="%d" height="%d" fill="%s" '
                    'data-tip="%s&lt;br&gt;bank %s (unassigned)"/>'
                    % (x, y, w, SH - 2, UNUSED_COLOR, ball, balls[ball]["bank"])
                )
            parts.append(
                '<text x="%d" y="%d" class="ball">%s</text>'
                % (x + w / 2, y + 35, site + " " + ball)
            )
    a, z = pnl["span"]
    parts.append(
        '<text x="%d" y="%d" class="bank">Bank %s</text>'
        % ((xs[a] + xs[z] + TW) / 2, Y0 + 18, bank)
    )
    for xx in (xs[a], xs[z] + TW):
        parts.append(
            '<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" stroke-width="2.5"/>'
            % (xx, Y0, xx, H - 2, HARD_COLOR)
        )
    return '<h2>Bank %s — %s</h2><div class="x"><svg width="%d" height="%d">%s</svg></div>' % (
        bank,
        _edge_title(pnl["row"], rows),
        W,
        H,
        "".join(parts),
    )


def _package(model: dict, balls: dict) -> str:
    """BGA view, top side, ball A1 at the top-left corner."""
    grid = package_grid(balls)
    if not grid:
        return ""
    rows, n_cols = grid
    pins = model["pins"]
    cells = []
    for ri, r in enumerate(rows):
        for col in range(1, n_cols + 1):
            ball = "%s%d" % (r, col)
            p = pins.get(ball)
            if p:
                f = model["colors"][p["group"]]
                cells.append(
                    '<rect x="%d" y="%d" width="30" height="30" rx="4" fill="%s"%s data-tip="%s"/>'
                    '<text x="%d" y="%d" class="pkg" fill="%s">%s</text>'
                    % (
                        col * 30,
                        ri * 30,
                        f,
                        _dashed(p, "4 3"),
                        _pin_tip(p),
                        col * 30 + 15,
                        ri * 30 + 19,
                        _fg(f),
                        escape(p["label"]),
                    )
                )
            elif ball in balls:
                cells.append(
                    '<circle cx="%d" cy="%d" r="4" fill="#c9cdd3" data-tip="%s"/>'
                    % (col * 30 + 15, ri * 30 + 15, ball)
                )
    W, H = (n_cols + 1) * 30 + 12, len(rows) * 30 + 12
    return (
        "<h2>Package Ball Map (top view, A1 at top-left)</h2>"
        '<div class="sub">Dashed outline = N side: the UPC constrains only the P side; the N side is inferred from the paired site in the P side\'s tile.</div>'
        '<svg viewBox="0 0 %d %d" style="width:min(100%%,760px)">'
        '<rect x="2" y="2" width="%d" height="%d" rx="14" fill="#e9ebee" stroke="#9aa0a6" stroke-width="1.5"/>'
        '%s<circle cx="31" cy="31" r="11" fill="none" stroke="#000" stroke-width="1.5"/></svg>'
        % (W, H, W - 4, H - 4, "".join(cells))
    )


_CSS = """
body{font-family:Segoe UI,Microsoft YaHei,sans-serif;background:#fafaf9;margin:0;padding:24px;color:#2b2b2b}
h1{font-size:20px;margin:0 0 4px} h2{font-size:15px;margin:26px 0 8px;color:#34495e}
.sub{color:#666;font-size:13px;margin:4px 0 12px;line-height:1.6}
svg{background:#fff;border:1px solid #d9dce1;border-radius:8px}
.x{overflow-x:auto}
text{font-family:Segoe UI,Arial;text-anchor:middle;pointer-events:none}
text.die{font-size:10px;fill:#6b7785} text.hdr{font-size:11px;font-weight:700;fill:#fff}
text.bank{font-size:14px;font-weight:700;fill:#1d4e89}
text.tn{font-size:11px;fill:#555}
text.sig{font-size:13px;font-weight:700} text.ball{font-size:10.5px;fill:#333}
text.pkg{font-size:9px;font-weight:600}
.legend{display:flex;flex-wrap:wrap;gap:8px 16px;font-size:13px;margin:6px 0 14px}
.legend i{display:inline-block;width:14px;height:14px;border-radius:3px;margin-right:6px;vertical-align:-2px}
#tip{position:fixed;display:none;background:#222;color:#fff;padding:6px 10px;border-radius:6px;font-size:12px;
pointer-events:none;z-index:9;white-space:nowrap;line-height:1.5}
.note{font-size:12px;color:#666;max-width:1100px;line-height:1.7}
"""


def build_html(part: str, source: str, model: dict, balls: dict) -> str:
    """The complete page."""
    rows = sorted(model["edges"])
    order = sorted(model["groups"], key=lambda b: (-model["counts"][b], b))
    legend = "".join(
        '<span><i style="background:%s"></i>%s (%d)</span>'
        % (model["colors"][b], escape(model["groups"][b]), model["counts"][b])
        for b in order
    )
    if model["neg"]:
        legend += (
            '<span><i style="background:#fff;border:2px dashed #000"></i>'
            "N side (unconstrained by UPC, inferred from P-side pairing, %d)</span>"
            % len(model["neg"])
        )
    legend += (
        '<span><i style="background:%s"></i>Hard-core tiles in IO rows (DDRCTRL, etc.)</span>'
        '<span><i style="background:%s"></i>Unassigned IO</span>' % (HARD_COLOR, UNUSED_COLOR)
    )
    overviews = "".join(_overview(r, model["edges"][r], model) for r in rows)
    panels = "".join(_panel(p, model, balls, rows) for p in model["panels"])
    meta = (
        "Device %s &middot; Constraint source %s &middot; %d pin.set entries, %d drawn%s, %d N sides inferred"
        % (
            escape(part),
            escape(source),
            model["n_total"],
            model["n_chosen"],
            (", in Banks " + " / ".join(p["bank"] for p in model["panels"]))
            if model["panels"]
            else "",
            len(model["neg"]),
        )
    )
    return """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>%(title)s — Pin Location Map</title><style>%(css)s</style></head><body>
<svg width="0" height="0"><defs><pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
<rect width="6" height="6" fill="#eef1f4"/><line x1="0" y1="0" x2="0" y2="6" stroke="#d3dae2" stroke-width="2"/></pattern></defs></svg>
<h1>%(part)s — Pin Location Map</h1>
<div class="sub">%(meta)s</div>
<div class="legend">%(legend)s</div>
%(overviews)s%(panels)s%(pkg)s
<p class="note">Coordinates use HqFpga device-architecture coordinates ('udev.report grid: rows top to bottom, columns left to right); their correspondence to the package orientation is unverified.
sites A–D are listed alphabetically top to bottom and do not map to actual physical placement. The "..." between columns marks omitted pinless tiles;
in the overview, hard-core tile blocks are drawn wider than actual so their names fit; all other tiles are scaled to true column spacing.</p>
<div id="tip"></div>
<script>
const tip=document.getElementById('tip');
document.querySelectorAll('[data-tip]').forEach(e=>{e.addEventListener('mousemove',ev=>{tip.innerHTML=e.dataset.tip;
tip.style.display='block';tip.style.left=(ev.clientX+14)+'px';tip.style.top=(ev.clientY+14)+'px';});
e.addEventListener('mouseleave',()=>tip.style.display='none');});
</script></body></html>""" % dict(
        title=escape(part),
        css=_CSS,
        part=escape(part),
        meta=meta,
        legend=legend,
        overviews=overviews,
        panels=panels,
        pkg=_package(model, balls),
    )


# ----------------------------------------------------------------------- CLI


def _single_project() -> str | None:
    cands = sorted(glob.glob("*.hqprj"))
    return cands[0] if len(cands) == 1 else None


def run_pinmap(args: list) -> None:
    """Entry for 'hqbuddy -pinmap [<.hqprj>|<.upc>] [-match <pattern>]
    [-bank <b[,b..]>] [-device <part>] [-o <out.html>] [-no_open]'."""
    usage = (
        "Usage: hqbuddy -pinmap [<.hqprj>|<.upc>] [-match <pattern>] "
        "[-bank <b[,b..]>] [-device <part>] [-o <out.html>] [-no_open]"
    )
    target = out = part = pattern = None
    banks = None
    open_page = True
    i = 0
    VALUE_FLAGS = {"-match": "pattern", "-bank": "banks", "-device": "part", "-o": "out"}
    while i < len(args):
        a = args[i]
        flag, eq, val = a.partition("=")
        if a == "-no_open":
            open_page = False
        elif flag in VALUE_FLAGS and (eq or i + 1 < len(args)):
            val = val if eq else args[i + 1]
            if not val:
                print(f"Error: {flag} requires a value")
                sys.exit(1)
            if not eq:
                i += 1
            if flag == "-match":
                pattern = val
            elif flag == "-bank":
                banks = [
                    re.sub(r"(?i)^bank\s*", "", b.strip()) for b in val.split(",") if b.strip()
                ]
            elif flag == "-device":
                part = val
            else:
                out = val
        elif a.startswith("-"):
            print(f"Error: unknown -pinmap option: {a}")
            print("  " + usage)
            sys.exit(1)
        elif target is None:
            target = a
        else:
            print(f"Error: unexpected argument: {a}")
            print("  " + usage)
            sys.exit(1)
        i += 1

    # ---- target: project (UPC + device from it) or a bare .upc
    prj = None
    if target is None:
        target = _single_project()
        if not target:
            print(
                "Error: No .hqprj/.upc specified and the current directory is not a unique project directory; specify one explicitly."
            )
            sys.exit(1)
    if not os.path.isfile(target):
        print(f"Error: file not found: {target}")
        sys.exit(1)
    if target.lower().endswith(".upc"):
        upc_path = target
        work_dir = os.path.dirname(os.path.abspath(target))
        stem = os.path.splitext(os.path.basename(target))[0]
        if not part:
            hq = _single_project()
            if not hq:
                print(
                    "Error: Cannot determine the device from a .upc input—provide -device <part>, "
                    "or run in a directory containing a single .hqprj."
                )
                sys.exit(1)
            part = device.get_device(hq)
    else:
        prj = parse_hqprj(target)
        if not prj["pc"]:
            print(
                "Error: Project has no FILE_PC (physical constraints)—no pin assignments to draw."
            )
            sys.exit(1)
        upc_path = prj["pc"][0]
        work_dir = prj["work_dir"]
        stem = os.path.splitext(os.path.basename(prj["path"]))[0]
        part = part or device.get_device(target)
    family = device.get_family_for_device(part)
    if not family:
        print(f"Error: unknown part '{part}' (not in this version's dv_list.xml).")
        sys.exit(1)
    out_path = os.path.abspath(out if out else os.path.join(work_dir, stem + "_pinmap.html"))

    # ---- data: evaluated UPC + package table + tile grid
    entries, _calls = parse_upc(upc_path)
    if not entries:
        print(f"Error: {upc_path} has no phycst.pin.set pin assignments after evaluation.")
        sys.exit(1)
    print(f"Device: {part} (family {family})")
    print(f"UPC: {upc_path}  ({len(entries)} pin.set entries, evaluated as TCL)")
    print("Reading device package table + tile grid ('udev.pkg.report / 'udev.report) ...")
    sys.stdout.flush()
    with tempfile.TemporaryDirectory(prefix="hqbuddy_pinmap_") as td:
        sections = udev._run_hqfpga_sections(family, part, ["pkg", "arch"], os.path.join(td, part))
    balls = parse_balls(sections["pkg"])
    _tile_grid, site_grid = udev._parse_grids(sections["arch"])
    if not balls or not site_grid:
        print(
            "Error: Device package table or tile grid is empty—cannot locate pins (check the device part)."
        )
        sys.exit(1)

    matched = set(match_signals([e["signal"] for e in entries], pattern)) if pattern else set()

    def select(signal, bank):
        if pattern and signal not in matched:
            return False
        return not banks or bank in banks

    model = build_model(entries, balls, site_grid, select)
    if not model["pins"]:
        print(
            "Error: No matching pins to draw"
            + (" (-match %s" % pattern if pattern else "")
            + (" -bank %s" % ",".join(banks) if banks else "")
            + ")."
        )
        sys.exit(1)
    for s in model["missing"]:
        print(f"Warning: Ball is not in the device package table; cannot locate: {s}")
    for s in model["unplaced"]:
        print(f"Warning: Ball's tile is not on a device IO row; cannot locate: {s}")

    with open(out_path, "w", encoding="utf-8") as f:
        f.write(build_html(part, upc_path, model, balls))
    print(f"[OK] pinmap written: {out_path}")
    for p in model["panels"]:
        own = [n for k, n, _c in p["cols"] if k == "tile"]
        hard = [n for k, n, _c in p["cols"] if k == "hard"]
        print(
            f"     Bank {p['bank']}: {len(own)} IO tile(s)"
            + (f", adjacent hard-core tiles {' / '.join(hard)}" if hard else "")
        )
    print(
        f"     Drew {model['n_chosen']} pin.set entries, inferred {len(model['neg'])} N sides; groups: "
        + ", ".join(
            "%s %d" % (model["groups"][b], model["counts"][b])
            for b in sorted(model["groups"], key=lambda b: -model["counts"][b])
        )
    )
    if open_page:
        webbrowser.open("file:///" + out_path.replace(os.sep, "/"))
