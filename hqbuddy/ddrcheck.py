"""Check one x8-grouped DDR interface against verified SEAL connectivity."""

import csv
import json
import re
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from . import launcher, udev

PART = "SA5T-200-D0-7H676CI"
HEADER = ["Signal", "Pin", "Bank", "Port"]


def load_device(part: str) -> dict:
    if part.upper() != PART:
        raise ValueError(f"Only {PART} has verified Memory Byte Group rules.")
    exe = Path(launcher.require_hqfpga_version()["hqfpga_path"])
    path = exe.parents[2] / "common/device/xist/seal/SA5T-200.pdev"
    data = json.loads(path.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as folder:
        report = udev._run_hqfpga_sections("SEAL", PART, ["pkg"], str(Path(folder) / "ddr"))
    return _device(data, list(csv.DictReader(udev._pkg_csv(report["pkg"]).splitlines())))


def _device(data: dict, pins: list) -> dict:
    package = data["package"]["D0-H676"]
    paths = {}
    io = {}
    for c in data["conn"]:
        key = c["src_cell"], c["src_pin"], c["sink_cell"], c["sink_pin"]
        if key == ("PIO", "PADDI", "IOLOGIC", "DI"):
            io = dict(c["site"])
        if key[0] == "DQS" and key[2] == "IOLOGIC":
            paths[key[1]] = set(map(tuple, c["site"]))
    if not {"DQSR90", "DQSW", "DQSW270"} <= paths.keys() or any(
        p != paths["DQSR90"] for p in paths.values()
    ):
        raise ValueError("Inconsistent DQS read/write connectivity.")
    links = paths["DQSR90"]
    resources = {iol: q for q, iol in links}
    if len(links) != 400 or len(resources) != 400 or not io:
        raise ValueError("Unexpected IOLOGIC connectivity.")
    db = {}
    counts = Counter()
    pairs = {}
    for r in pins:
        ball, site, bank = r["IO"], r["tile"], r["bank"]
        tags = r["desc"].split("|")
        if r["site"] != "PIO" or "IO" not in tags:
            continue
        if package["pad"][ball] != site or site not in package["bank"][bank]:
            raise ValueError(f"Inconsistent package mapping for {ball}.")
        q = resources.get(io.get(site))
        group = polarity = None
        if q and ("DIFFM" in tags or "DIFFS" in tags):
            # PS05402 V1.4 numbers bottom banks in reverse resource order.
            prefix = f"TDQS{int(bank) - 1}" if int(bank) < 8 else f"BDQS{10 - int(bank)}"
            if not re.fullmatch(prefix + r"_[0-3]", q):
                raise ValueError(f"Unexpected resource {q} in bank {bank}.")
            group = int(q[-1]) if q.startswith("T") else 3 - int(q[-1])
            counts[bank, group] += 1
            for side, tag in (("P", q), ("N", q.replace("DQS", "DQSN"))):
                if tag in tags:
                    polarity = side
                    pairs[q, side] = site
        else:
            q = None
        db[ball] = dict(bank=bank, group=group, resource=q, polarity=polarity)
    if (
        counts != Counter({(str(b), g): 12 for b in range(3, 11) for g in range(4)})
        or len(pairs) != 64
    ):
        raise ValueError("Incomplete Memory Byte Group coverage.")
    for q in set(resources.values()):
        if data["diffn"][pairs[q, "P"]] != pairs[q, "N"]:
            raise ValueError(f"Invalid differential pair for {q}.")
    return db


def read_csv(path: Path) -> list[dict]:
    aliases = dict(signal_or_pin_function="signal", fpga_pin="pin", io_bank="bank")
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f, strict=True)
        names = [aliases.get(n.strip().lower(), n.strip().lower()) for n in next(reader, [])]
        if len(set(names)) != len(names) or not {"signal", "pin"} <= set(names):
            raise ValueError("Expected unique CSV headers including Signal and Pin.")
        rows = []
        for values in reader:
            if not values:
                continue
            if len(values) != len(names):
                raise ValueError(f"Wrong field count at CSV line {reader.line_num}.")
            row = dict(zip(names, [v.strip() for v in values]))
            rows.append(
                dict(
                    signal=row["signal"],
                    pin=row["pin"].upper(),
                    declared=row.get("bank", "").upper().removeprefix("B"),
                    port=row.get("port", "") or row["signal"],
                )
            )
        return rows


def _role(signal: str) -> tuple[str, int | None]:
    s = re.sub(r"^(?:EM_)?DDR[234]?_", "", signal.upper())
    s = re.sub(r"\[(\d+)\]", r"\1", s).replace("_", "")
    if m := re.fullmatch(r"DQ?(\d+)", s):
        n = int(m[1])
        return f"DQ{n % 8}", n // 8
    if m := re.fullmatch(r"DM(\d+)", s):
        return "DM", int(m[1])
    if m := re.fullmatch(r"DQS([PN]?)(\d+)([PN]?)", s):
        if not (m[1] and m[3]):
            return "DQS" + (m[1] or m[3] or "P"), int(m[2])
    if s.startswith(("VREF", "ODTREF")) or "/ODTREF" in s:
        return "Reference", None
    if re.fullmatch(r"(?:CLK|CK)N\d*", s):
        return "Clock N", None
    if re.fullmatch(r"(?:CLK|CK)P?\d*", s):
        return "Clock", None
    if re.fullmatch(r"(?:ADDR|A|BA|BG)\d*", s):
        return "Address", None
    if re.fullmatch(
        r"(?:WE|CAS|RAS|ACT|ALERT|CKE|CS|ODT|PAR|RST|RESET|TEN|ZQ|PARITY)\d*N?\d*(?:/A\d+)?", s
    ):
        return "Control", None
    return "Unknown", None


def check(rows: list[dict], db: dict) -> dict:
    records = []
    groups = defaultdict(list)
    pins = Counter(r["pin"] for r in rows)
    ports = Counter()
    errors = []
    export_errors = []
    for row in rows:
        pin = row["pin"]
        role, index = _role(row["signal"])
        info = db.get(pin, {})
        issues = []
        if not info:
            issues.append("Unknown or non-IO pin")
        if pins[pin] > 1:
            issues.append("Duplicate pin")
        if row["declared"] and row["declared"] != info.get("bank"):
            issues.append("Bank mismatch")
        if role == "Unknown":
            issues.append("Unrecognized signal")
        export = role not in {"DQSN", "Clock N", "Reference", "Unknown"}
        if export:
            ports[row["port"]] += 1
        rec = dict(
            **row,
            role=role,
            index=index,
            bank=info.get("bank"),
            group=info.get("group"),
            resource=info.get("resource"),
            target=None,
            issues=issues,
            export=export,
        )
        records.append(rec)
        if index is not None:
            groups[index].append(rec)
            if not rec["resource"]:
                issues.append("No Memory Byte Group")
            if role.startswith("DQS") and info.get("polarity") != role[-1]:
                issues.append("Invalid DQS pin or polarity")
    if not groups or sorted(groups) != list(range(len(groups))):
        errors.append("Expected consecutive DQ groups starting at zero")
    expected = [f"DQ{i}" for i in range(8)] + ["DM", "DQSP", "DQSN"]
    summaries = []
    used = Counter(r["resource"] for r in records if r["role"] == "DQSP")
    for i, items in sorted(groups.items()):
        issues = []
        counts = Counter(r["role"] for r in items)
        for role in expected:
            if counts[role] != 1:
                issues.append(f"{role}: expected one, found {counts[role]}")
        p = next((r for r in items if r["role"] == "DQSP"), {})
        q = p.get("resource")
        if q and used[q] > 1:
            issues.append("Shared DQS resource")
        for r in items:
            r["target"] = p.get("group")
            if r["bank"] != p.get("bank"):
                r["issues"].append("Different bank from DQS P")
            if not q or r["resource"] != q:
                r["issues"].append("Memory Byte Group mismatch or missing DQS P")
            if r["resource"] and not used[r["resource"]]:
                r["issues"].append("No assigned DQS in this group")
        summaries.append(
            dict(
                index=i,
                bank=p.get("bank"),
                group=p.get("group"),
                resource=q,
                issues=issues,
                failed=sum(bool(r["issues"]) for r in items),
            )
        )
    for r in records:
        if r["export"] and (
            ports[r["port"]] > 1
            or not re.fullmatch(r"[a-zA-Z_][\w$]*(?:\[\d+\])*", r["port"], re.ASCII)
        ):
            export_errors.append(f"Provide a unique RTL Port for {r['signal']} ({r['pin']})")
    passed = (
        not errors
        and not any(r["issues"] for r in records)
        and not any(g["issues"] for g in summaries)
    )
    return dict(
        device=PART,
        status="PASS" if passed else "FAIL",
        errors=errors,
        export_errors=export_errors,
        groups=summaries,
        rows=records,
    )


def positions(result: dict) -> str:
    if result["status"] != "PASS" or result["export_errors"]:
        raise ValueError("UPC export requires PASS.")
    sections = defaultdict(list)
    for r in result["rows"]:
        if r["export"]:
            title = (
                r["role"]
                if r["index"] is None
                else (f"DQ Group {r['index']} / Bank {r['bank']} / Memory Byte Group {r['group']}")
            )
            sections[title].append(f"phycst.pin.set {{{r['port']}}} {r['pin']}")
    return (
        "\n\n".join("# " + title + "\n" + "\n".join(lines) for title, lines in sections.items())
        + "\n"
    )
