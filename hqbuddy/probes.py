"""Shared probe model (P0-A2): endpoint mapping between the registered probe
selection (.hqins), the RTL elaboration database (static-elab dump), and the
exported instrumented netlist (signal.inf).

The model records, for every probe: instance endpoint path, signal, bitslice,
direction (sample/trigger), sampling domain and hardware order — plus the
hardware net name the probe maps to.  Ambiguity is exposed structurally: a
module instantiated more than once yields an ambiguous endpoint (per-instance
selection arrives with the P2/D cross-hierarchy work; this model makes the
limitation explicit instead of hiding it behind sorted short identities).
"""

import json
import os
import re
import sys

# escaped identifier: leading backslash — treat the whole name as opaque
_ESC_RE = re.compile(r"^\\.*\\$")
_SLICE_RE = re.compile(r"^(.+)\[(\d+)(?::(\d+))?\]$")


def parse_probe_ref(name: str) -> dict:
    """Structurally parse 'name', 'name[N]' or 'name[M:N]'.

    Escaped identifiers (\\odd.name[0]\\) are returned opaque: the bracket is
    part of the identifier, never a slice."""
    if _ESC_RE.match(name):
        return {"base": name, "slice": None, "escaped": True}
    m = _SLICE_RE.match(name)
    if not m:
        return {"base": name, "slice": None, "escaped": False}
    msb = int(m.group(2))
    lsb = int(m.group(3)) if m.group(3) is not None else msb
    return {"base": m.group(1), "slice": (msb, lsb), "escaped": False}


def _instance_paths(modules: list, top: str) -> dict:
    """module name -> [instance paths] (structural; array instances keep
    their [N] index inside the path segment)."""
    top_mod = next((m for m in modules if m["module"]["name"].split("[")[0] == top), None)
    paths: dict = {}

    def walk(mod: dict, prefix: str, seen: set):
        for inst in mod["module"].get("inst_mod", []):
            path = f"{prefix}/{inst['inst_name']}" if prefix else inst["inst_name"]
            child = next((m for m in modules if m["module"]["name"] == inst["mod_name"]), None)
            if child is None or id(child) in seen:
                continue
            paths.setdefault(child["module"]["name"], []).append(path)
            walk(child, path, seen | {id(child)})

    if top_mod:
        walk(top_mod, "", {id(top_mod)})
    return paths


def build_probe_map(proj: dict, build_id: str | None = None) -> dict:
    """Build the probe endpoint map from .hqins selection + elaboration dump.

    Fails with concrete endpoints when a registered signal no longer exists,
    its slice no longer fits, or the sampling clock vanished (P0-A2: renamed/
    deleted/width-changed selections must be reported, never silently kept)."""
    from . import insight

    info = insight._load_signal_info(proj)
    if info is None:
        print("Error: .hqins has no [SIGNAL JSON INFO]--run -insight -init first.")
        sys.exit(1)
    sigs = insight._collect_signals(info)
    _, la_info = insight._la_info_path(proj)
    modules = insight._load_dump_json(proj)

    paths = _instance_paths(modules, proj["top"])
    catalog: dict = {}
    for m in modules:
        mod_name = m["module"]["name"]
        for s in m.get("normal_signals", []):
            catalog.setdefault((mod_name, s["name"]), s)

    la = la_info["la_list"][0] if la_info.get("la_list") else {}
    clk_entry = (info.get("module_sample_list") or [{}])[0]
    clk_name = clk_entry.get("clk_signal_name", "")

    entries = []
    order_nets = []
    for role, key in (("sample", "s_list"), ("trigger", "t_list"), ("sample+trigger", "st_list")):
        for e in la.get(key, []):
            order_nets.append((e["ip_signal_name"], role, e))

    if not sigs:
        print("Error: no probes registered--run -insight -add first.")
        sys.exit(1)

    for net, role, e in order_nets:
        sig = next(
            (
                s
                for s in sigs
                if s["name"] == e["raw_signal_name"] and s["module"] == e.get("module_name")
            ),
            None,
        )
        if sig is None:
            print(
                f"Error: probe {e['raw_signal_name']} is missing from the signal selection list (.hqins inconsistent)."
            )
            sys.exit(1)
        key = (sig["module"], sig["name"])
        cat = catalog.get(key)
        insts = paths.get(sig["module"], [])
        if cat is None:
            print(
                f"Error: registered signal does not exist in the current design: {sig['name']} (module {sig['module']})"
                f"--after an RTL rename or delete, use -del on the old name and re-add."
            )
            sys.exit(1)
        raw_hi, raw_lo = cat.get("range_msb", 0), cat.get("range_lsb", 0)
        hi, lo = insight._selected_range(sig)
        if hi > raw_hi or lo < raw_lo:
            print(
                f"Error: probe slice out of range: {sig['name']}[{hi}:{lo}],"
                f" current design width {sig['name']}[{raw_hi}:{raw_lo}] (module {sig['module']})"
                f"--after a width change, use -del/-add again."
            )
            sys.exit(1)
        entries.append(
            {
                "net": net,
                "role": role,
                "raw": sig["name"],
                "module": sig["module"],
                "endpoint_signal": sig["name"],
                "slice": [hi, lo],
                "width": hi - lo + 1,
                "sample_type": sig["sample_type"],
                "clk": clk_name,
                "instances": insts,
                "ambiguous": len(insts) > 1,
                "show": e.get("show_hier_name", sig["name"]),
            }
        )

    # sampling clock existence: must resolve by name somewhere in the design
    if clk_name:
        found = any(s["name"] == clk_name for m in modules for s in m.get("normal_signals", []))
        if not found:
            print(
                f"Error: sampling clock {clk_name} does not exist in the current design--"
                f"after a clock rename, clear probes and register them again."
            )
            sys.exit(1)

    amb = [e for e in entries if e["ambiguous"]]
    if amb:
        for e in amb:
            print(
                f"Warning: probe {e['raw']} in module {e['module']} has "
                f"{len(e['instances'])} instances ({'/'.join(e['instances'])})--"
                "instrumentation is currently per-module and cannot distinguish instances (per-instance selection across hierarchy arrives in P2)."
            )

    return {
        "build_id": build_id,
        "top": proj["top"],
        "clk": {"signal": clk_name, "instances": paths.get(_clk_module(info, modules), [])},
        "probes": entries,
        "data_in_order": [e["net"] for e in entries if e["role"] != "trigger"],
        "trig_in_order": [e["net"] for e in entries if e["role"] != "sample"],
    }


def _clk_module(info: dict, modules: list) -> str | None:
    entry = (info.get("module_sample_list") or [{}])[0]
    return entry.get("clk_module_name")


def write_probe_map(proj: dict, probe_map: dict) -> str:
    path = os.path.join(proj["hqins_dir"], "hq_import", "probe_map.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(probe_map, f, indent=2, ensure_ascii=False)
    return path
