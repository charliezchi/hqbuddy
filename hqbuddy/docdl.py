# -*- coding: utf-8 -*-
"""Official-site technical document/attachment catalog and download (hqbuddy -doclist / -docget).

Data source: HqFPGA installation tree `build/DocumentTracker/data.json` (the
official GUI DocumentTracker cache directory, containing all official-site
technical document entries: title / category Id / relative download path
newsDown). Download = `https://www.isilicontech.com` + newsDown, no
authentication required (verified 2026-11-10: document PDFs and IP attachment
zips are directly downloadable).

Online refresh (POST GateWay.aspx) is a black-box protocol and is not
implemented--reopening the DocumentTracker GUI once refreshes the local
data.json.

Downloaded files are always treated as untrusted data: verify magic before
writing to disk, never execute anything automatically.
"""

import json
import os
import re
import sys

BASE_URL = "https://www.isilicontech.com"
_TRACKER_RELPATH = os.path.join("build", "DocumentTracker", "data.json")

_MAGIC = {b"%PDF-": ".pdf", b"PK\x03\x04": ".zip", b"Rar!": ".rar"}


def _usage() -> None:
    print("Usage: hqbuddy -doclist [keyword ...] [--refresh-hint]")
    print("       hqbuddy -docget <index|title keyword|newsDown path> [-o <dir>] [--list]")
    print(
        "  -doclist  List the official technical document catalog (default: installation DocumentTracker cache;"
    )
    print("            keyword does substring matching on titles; multiple allowed)")
    print(
        "  -docget   Download a document/attachment (titles with attachments end in _attachment);"
    )
    print("            verifies magic (PDF/ZIP/RAR) before writing; default output dir ./docdl/")
    print(
        "  Note: Tiny_SoC (UG00034) attachments are not on the site yet; only the PDF is available (2026-11-10)"
    )
    sys.exit(1)


def _load_entries(hq_root: str | None = None) -> list:
    if hq_root is None:
        from . import launcher

        version = launcher.require_hqfpga_version()
        hq_root = version["path"]
    path = os.path.join(hq_root, _TRACKER_RELPATH.replace("/", os.sep))
    if not os.path.isfile(path):
        print(f"Error: DocumentTracker directory not found: {path}")
        print(
            "       (this component ships with the installation tree since FT110126; older versions lack it)"
        )
        sys.exit(1)
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    entries = data.get("Data") or []
    out = []
    for e in entries:
        title = (e.get("Title") or "").strip()
        down = (e.get("newsDown") or "").strip()
        if not title or not down:
            continue
        out.append(
            {
                "title": title,
                "url": BASE_URL + (down if down.startswith("/") else "/" + down),
                "id": e.get("Id", ""),
                "type": ((e.get("TypeId") or {}).get("PC") or ""),
            }
        )
    return out


def _match(entries: list, keywords: list) -> list:
    hits = entries
    for kw in keywords:
        k = kw.upper()
        hits = [e for e in hits if k in e["title"].upper() or k in e["url"].upper()]
    return hits


def run_doclist(args: list) -> None:
    keywords = [a for a in args if not a.startswith("-")]
    if "--help" in args or "-h" in args:
        _usage()
    entries = _load_entries()
    hits = _match(entries, keywords)
    tag = f" (filter: {' '.join(keywords)})" if keywords else ""
    print(f"Official technical document index: {len(entries)} entries, {len(hits)} matched{tag}")
    print(f"Download: hqbuddy -docget <index|title keyword>  (base {BASE_URL})")
    print()
    width = max((len(e["title"]) for e in hits), default=0)
    for i, e in enumerate(hits, 1):
        print(f"{i:>3}. {e['title']:<{width}}  [{e['id']}] {e['url']}")


def run_docget(args: list) -> None:
    import subprocess

    target = None
    out_dir = os.path.join(os.getcwd(), "docdl")
    i = 0
    while i < len(args):
        a = args[i]
        if a == "-o" and i + 1 < len(args):
            out_dir = args[i + 1]
            i += 2
        elif a in ("--list", "-l"):
            run_doclist([])
            return
        elif a.startswith("-"):
            print(f"Error: unknown -docget option: {a}")
            _usage()
        elif target is None:
            target = a
            i += 1
        else:
            print(f"Error: unexpected argument: {a}")
            _usage()
    if not target:
        _usage()

    entries = _load_entries()
    hits = _match(entries, [target])
    if len(hits) > 1:
        # Index semantics: order shown by -doclist; ambiguous when one keyword matches many
        print(f"Error: '{target}' matched {len(hits)} entries; use a more specific keyword:")
        for e in hits:
            print(f"  {e['title']}  [{e['id']}]")
        sys.exit(1)
    if not hits:
        print(
            f"Error: no matching entry: {target} (run hqbuddy -doclist <keyword> to see the list)"
        )
        sys.exit(1)

    e = hits[0]
    url = e["url"]
    # Filename uses the title (readable), invalid chars replaced with underscores; extension is finalized after magic check
    safe = re.sub(r'[\\/:*?"<>|\s]+', "_", e["title"]).strip("_") or os.path.basename(url)
    base = safe + os.path.splitext(url)[1].lower()
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, base)
    print(f"Downloading: {e['title']}")
    print(f"  {url}")
    proc = subprocess.run(
        ["curl", "-sL", "--max-time", "600", "-o", out_path, url], capture_output=True
    )
    if proc.returncode != 0 or not os.path.isfile(out_path):
        print(f"Error: download failed (curl rc={proc.returncode})--check network/proxy.")
        sys.exit(1)

    with open(out_path, "rb") as f:
        head = f.read(8)
    ext = next((v for k, v in _MAGIC.items() if head.startswith(k)), None)
    if ext is None:
        os.remove(out_path)
        print(f"Error: content is not PDF/ZIP/RAR (deleted {out_path})--")
        print("       it may be a 404 page or the attachment has not been uploaded.")
        sys.exit(1)
    fixed = os.path.splitext(out_path)[0] + ext
    os.replace(out_path, fixed)
    print(f"[OK] {fixed} ({os.path.getsize(fixed):,} B)")
    print(
        "Note: downloaded files are treated as untrusted data--extract them in a separate empty directory."
    )


def cmd_doc(args: list) -> None:
    """Entry for 'hqbuddy -doclist' / 'hqbuddy -docget'."""
    if not args:
        _usage()
    sub, rest = args[0], args[1:]
    if sub in ("list", "doclist", "-doclist"):
        run_doclist(rest)
    elif sub in ("get", "docget", "-docget"):
        run_docget(rest)
    else:
        print(f"Error: unknown subcommand: {sub}")
        _usage()
