"""Standalone DDR review, pin table and CLI output."""

import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from html import escape
from pathlib import Path

from . import ddrcheck as ddr

FIELDS = dict(
    signal="Signal",
    pin="Pin",
    declared="CSV bank",
    bank="Bank",
    index="DQ Group",
    group="Memory Byte Group",
    target="Expected group",
    resource="DQS resource",
    role="Role",
    port="Port",
    issues="Findings",
)


def _show(v):
    return escape(str(v)) if v is not None and v != "" else "—"


def _table(labels, rows):
    return (
        "<div class=scroll><table><thead><tr>"
        + "".join(f"<th>{x}</th>" for x in labels)
        + "</tr></thead>"
        + "".join(
            f'<tr class="{style}">' + "".join(f"<td>{_show(x)}</td>" for x in cells) + "</tr>"
            for style, cells in rows
        )
        + "</table></div>"
    )


def _browser() -> str:
    for name, rel in (("msedge", "Microsoft/Edge"), ("chrome", "Google/Chrome")):
        for key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            if root := os.environ.get(key):
                exe = Path(root) / rel / "Application" / (name + ".exe")
                if exe.is_file():
                    return str(exe)
    for name in ("msedge", "google-chrome", "chromium", "chromium-browser"):
        if exe_path := shutil.which(name):
            return exe_path
    raise FileNotFoundError("Install Edge, Chrome or Chromium to generate the PDF.")


@contextmanager
def _profile():
    # Edge may keep profile files locked briefly after the PDF is complete.
    with tempfile.TemporaryDirectory(prefix="hqbuddy-ddr-",ignore_cleanup_errors=True) as profile:
        try:
            yield profile
        finally:
            for _ in range(20):
                try:
                    shutil.rmtree(profile)
                    break
                except OSError:
                    time.sleep(0.1)


def _write_pdf(html: str, target: Path) -> None:
    """Print only locally generated markup, using a disposable browser profile."""
    browser = _browser()
    with tempfile.TemporaryDirectory(dir=target.parent.resolve()) as tmp, _profile() as profile:
        folder = Path(tmp)
        source = folder / "review.html"
        source.write_text(html, encoding="utf-8")
        output = folder / "review.pdf"
        subprocess.run(
            [
                browser,
                "--headless",
                "--disable-gpu",
                "--disable-background-networking",
                "--no-first-run",
                "--no-default-browser-check",
                "--no-pdf-header-footer",
                f"--user-data-dir={profile}",
                f"--print-to-pdf={output}",
                source.as_uri(),
            ],
            check=True,
            timeout=60,
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        _publish_pdf(output, target)


def _publish_pdf(output: Path, target: Path, timeout: float = 30) -> None:
    # Edge may hand printing to a child and return before the PDF is closed.
    deadline = time.monotonic() + timeout
    while True:
        try:
            content = output.read_bytes()
            if content.startswith(b"%PDF-") and content.rstrip().endswith(b"%%EOF"):
                output.replace(target)
                return
        except (FileNotFoundError, PermissionError):
            pass
        if time.monotonic() >= deadline:
            raise ValueError("Browser did not finish writing the PDF.")
        time.sleep(0.1)


def _print_details(rows):
    html = ""
    short = {
        "Memory Byte Group mismatch or missing DQS P": "Group mismatch",
        "No assigned DQS in this group": "No assigned DQS",
    }
    for data, title in ((True, "DQ, DM and DQS"), (False, "Other pins")):
        items = [r for r in rows if (r["index"] is not None) == data]
        for start in range(0, len(items), 22):
            chunk = items[start : start + 22]
            html += f"<section><small>{ddr.PART} / PIN REVIEW</small><h2>{title} · {start + 1}–{start + len(chunk)} of {len(items)}</h2>"
            html += (
                "<p>Actual and target are Memory Byte Group numbers. The target follows DQS P.</p>"
                if data
                else "<p>Only pin validity, uniqueness and bank were checked.</p>"
            )
            html += _table(
                ["Signal", "Pin", "Bank", "DQ Group", "Actual", "Target", "Resource", "Findings"],
                [
                    (
                        "bad" if r["issues"] else "",
                        [
                            r[k]
                            for k in (
                                "signal",
                                "pin",
                                "bank",
                                "index",
                                "group",
                                "target",
                                "resource",
                            )
                        ]
                        + [
                            "; ".join(
                                short.get(msg, msg) if r["target"] is not None else msg
                                for msg in r["issues"]
                            )
                            or "OK"
                        ],
                    )
                    for r in chunk
                ],
            )
            html += "</section>"
    return html


def _html(result, source, upc, *, printing=False):
    rows = result["rows"]
    groups = result["groups"]
    status = result["status"]
    failed = sum(bool(g["issues"] or g["failed"]) for g in groups)
    html = """<!doctype html><html lang=en><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>DDR Memory Byte Group review</title><style>
*{box-sizing:border-box}body{font:15px/1.5 'Segoe UI',sans-serif;color:#16374b;background:#edf3f6;margin:0}
main{max-width:1150px;margin:auto;background:white;padding:3%;border-top:6px solid #08796e}
h1{line-height:1.2;font-size:28px}h2{font-size:19px;margin:26px 0 8px}
.scroll,pre{overflow:auto}table{width:100%;border-collapse:collapse;text-align:left;font-size:13px}
th,td{padding:8px;border-bottom:1px solid #dae5ea}th{background:#183d54;color:white}
.FAIL,.bad{color:#a3281c;background:#fff0e9}.PASS{color:#006552;background:#e4f6ed}
header,pre{padding:15px;background:#edf5f7}header{font-weight:600}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:8px}
article{padding:12px;border:1px solid #cadae0;border-radius:6px}span{display:inline-block;margin:3px;padding:2px 5px}
button{background:#086d63;color:white;padding:9px 14px;border:0;cursor:pointer}
@media print{button{display:none}.scroll,pre{overflow:visible}tr,article{break-inside:avoid}td{overflow-wrap:anywhere}table{table-layout:fixed;font-size:10px}}
@page{size:A4;margin:12mm}
@media print{
body{background:white;print-color-adjust:exact;-webkit-print-color-adjust:exact;font:12px/1.35 "Segoe UI",sans-serif}
main{padding:0}h1{font-size:22px}h2{font-size:16px;margin:14px 0 6px}h3{margin:8px 0 4px}
.grid{grid-template-columns:repeat(4,1fr);break-inside:avoid}article{padding:6px;font-size:11px}
span{margin:1px;padding:1px 3px}table{table-layout:auto;font-size:11px}
td,th{padding:5px 4px;overflow-wrap:anywhere}h2,h3{break-after:avoid}
section{break-before:page;border-top:5px solid #08796e;padding-top:14px}
section td:last-child{width:29%}section td{padding:4px}section th:first-child{width:21%}
}
</style><main>"""
    html += f"""<small>{ddr.PART} &nbsp; / &nbsp; {_show(source)}</small>
<h1>DDR Memory Byte Group (Byte Lane) verification</h1>
<header class={status}>{status} &nbsp; · &nbsp; {failed} of {len(groups)} DQ groups failed
 &nbsp; · &nbsp; {len(rows)} pins reviewed</header>
<p>Memory Byte Group is the physical byte lane in PS05402 V1.4. Each logical DQ Group
uses eight consecutive data bits, DM and DQS P/N. The positive strobe sets the expected bank and group.
Other signals receive pin and bank checks only. Confirm net names against the DRAM schematic.</p>"""
    html += '<div class="grid">'
    for title, roles in (
        ("DQ", {f"DQ{i}" for i in range(8)}),
        ("DM", {"DM"}),
        ("DQS pins", {"DQSP", "DQSN"}),
    ):
        items = [r for r in rows if r["role"] in roles]
        count = sum(bool(r["issues"]) for r in items)
        html += (
            f"<article><strong>{title}</strong><br>{count} of {len(items)} pins flagged</article>"
        )
    uncovered = sum("No assigned DQS in this group" in r["issues"] for r in rows)
    html += f"<article><strong>Without assigned DQS</strong><br>{uncovered} pins</article></div>"
    for msg in result["errors"]:
        html += f"<p class=bad>{_show(msg)}</p>"
    html += "<h2>DQ Group results</h2>" + _table(
        ["DQ Group", "Bank", "Expected group", "DQS resource", "Pin errors", "Result"],
        [
            (
                "bad" if g["issues"] or g["failed"] else "",
                [
                    g["index"],
                    g["bank"],
                    g["group"],
                    g["resource"],
                    g["failed"],
                    " / ".join(g["issues"]) or ("FAIL" if g["failed"] else "PASS"),
                ],
            )
            for g in groups
        ],
    )
    if printing and len(groups) > 4:
        html += '<div style="break-before:page"></div>'
    html += (
        "<h2>Physical distribution</h2><p>Highlighted signals have findings in the pin table.</p>"
    )
    for bank in sorted({r["bank"] for r in rows if r["index"] is not None and r["bank"]}, key=int):
        html += f"<h3>Bank {_show(bank)}</h3><div class=grid>"
        for i in range(4):
            items = [
                r for r in rows if r["bank"] == bank and r["group"] == i and r["index"] is not None
            ]
            html += f"<article><strong>Memory Byte Group {i}</strong><br>"
            if items and not any(r["role"] == "DQSP" for r in items):
                html += "<b class=bad>No assigned DQS</b><br>"
            for r in items:
                style = "bad" if r["issues"] else ""
                html += f'<span class="{style}">{_show(r["signal"])}</span>'
            html += "</article>" if items else "Unused</article>"
        html += "</div>"
    if printing:
        html += (
            "<p>UPC positions available in the HTML report.</p>"
            if upc
            else "<p>UPC export blocked. "
            + " / ".join(map(escape, result["export_errors"]))
            + "</p>"
        )
        return html + _print_details(rows) + "</main></html>"
    html += "<h2>Pin review</h2>" + _table(
        FIELDS.values(),
        [
            (
                "bad" if r["issues"] else "",
                [r[k] for k in FIELDS if k != "issues"] + [" / ".join(r["issues"]) or "OK"],
            )
            for r in rows
        ],
    )
    html += "<h2>UPC · positions only</h2>"
    if upc:
        html += (
            """<p>Review RTL names before use. Differential negative pins and references are omitted.</p>
<button onclick="navigator.clipboard.writeText(document.querySelector('pre').textContent).then(()=>this.textContent='Copied')">Copy UPC</button>
<button onclick="let a=document.createElement('a');a.download='ddr_pins.upc';a.href=URL.createObjectURL(new Blob([document.querySelector('pre').textContent]));a.click()">Download UPC</button>
<pre>"""
            + escape(upc)
            + "</pre>"
        )
    else:
        html += "Export blocked. " + (
            " / ".join(map(escape, result["export_errors"])) or "Resolve verification failures."
        )
    return html + "</main></html>"


def _run(args):
    parser = argparse.ArgumentParser(prog="hqbuddy -ddrcheck", allow_abbrev=False)
    parser.add_argument("input", nargs="?", type=Path)
    parser.add_argument("-template", action="store_true")
    parser.add_argument("-device")
    parser.add_argument("-export_upc", action="store_true")
    parser.add_argument("-o", type=Path)
    opt = parser.parse_args(args)
    if opt.template:
        if opt.input or opt.export_upc or opt.device:
            parser.error("Use -template alone or with -o <directory>.")
        folder = opt.o or Path.cwd()
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "ddr_template.csv"
        with path.open("x", encoding="utf-8", newline="") as f:
            csv.writer(f).writerow(ddr.HEADER)
        print(f"Template: {path}")
        return 0
    if not opt.input or not opt.device:
        parser.error("Specify a CSV file and -device <part>.")
    rows = ddr.read_csv(opt.input)
    result = ddr.check(rows, ddr.load_device(opt.device))
    result["source"] = opt.input.name
    upc = (
        ddr.positions(result) if result["status"] == "PASS" and not result["export_errors"] else ""
    )
    folder = opt.o or opt.input.parent / (opt.input.stem + "_ddrcheck")
    folder.mkdir(parents=True, exist_ok=True)
    base = folder / "ddr_check"
    if any(
        base.with_suffix(ext).resolve() == opt.input.resolve()
        for ext in (".csv", ".json", ".html", ".pdf")
    ):
        raise ValueError("Choose an output directory separate from the input CSV.")
    base.with_suffix(".html").write_text(_html(result, opt.input.name, upc), encoding="utf-8")
    base.with_suffix(".json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with base.with_suffix(".csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(FIELDS.values())
        for r in result["rows"]:
            writer.writerow([r[k] for k in FIELDS if k != "issues"] + [" / ".join(r["issues"])])
    print(f"{result['status']} | {len(result['groups'])} DQ groups | {base.with_suffix('.html')}")
    pdf = base.with_suffix(".pdf")
    try:
        _write_pdf(_html(result, opt.input.name, upc, printing=True), pdf)
        print(f"PDF: {pdf}")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"Warning: PDF not updated ({exc}). Use the HTML report.", file=sys.stderr)
    target = folder / "ddr_pins.upc"
    if target.exists():
        print(f"Existing UPC left unchanged: {target}")
    if opt.export_upc:
        if not upc:
            print("UPC export blocked. See report.")
            return 1
        with target.open("x", encoding="utf-8") as f:
            f.write(upc)
        print(f"UPC: {target}")
    return int(result["status"] != "PASS")


def run_ddrcheck(args: list[str]) -> None:
    try:
        code = _run(args)
    except (OSError, ValueError, KeyError, csv.Error, TypeError) as exc:
        print(f"Error: DDR check failed: {exc}", file=sys.stderr)
        code = 1
    if code:
        raise SystemExit(code)
