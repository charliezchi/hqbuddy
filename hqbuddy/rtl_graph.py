"""Module-local evidence. Bit IDs are scoped to one netlist module."""

import re
from collections import Counter, defaultdict, deque

TIES = {"VCC", "GND", "HQ_VCC", "HQ_GND", "HQ_ZERO", "HQ_ONE", "HQ_DC"}


def anonymous_regions(cells, children, ports):
    """Join unlocated cells only across internal data nets, never shared controls."""
    parent = {}
    nets = defaultdict(list)
    boundary_bits = {b for port in ports.values() for b in port["bits"]}

    def root(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    for inst, cell in cells.items():
        conn = cell["connections"]
        if (
            inst in children
            or inst.lstrip("$").split("/")[0] in children
            or cell["type"] in TIES
            or cell.get("attributes", {}).get("src")
        ):
            boundary_bits.update(b for bits in conn.values() for b in bits)
            continue
        parent[inst] = inst
        for pin, bits in conn.items():
            if pin.upper() in {"CLK", "CE", "SCLR", "ACLR", "SSET", "ASET", "RST"}:
                continue
            for bit in bits:
                if isinstance(bit, int):
                    nets[bit].append(inst)
    for bit, members in nets.items():
        if bit not in boundary_bits and 1 < len(members) <= 16:
            first = root(members[0])
            for inst in members[1:]:
                parent[root(inst)] = first
    return {k: root(k) for k in parent}


def logic_groups(module, cells, ports):
    """Group local operators by source line. Keep flattened children opaque."""
    owners, groups, by_source = {}, {}, {}
    children = module["children"]
    regions = anonymous_regions(cells, children, ports)
    for inst, cell in cells.items():
        if inst in children or cell["type"] in TIES:
            continue
        prefix, sep, _ = inst.lstrip("$").partition("/")
        if sep and prefix in children:
            owners[inst] = prefix
            continue
        src = cell.get("attributes", {}).get("src", "")
        match = re.match(r"^(.+):(\d+)\.\d+", src)
        source = (
            match.groups() if match else (None, re.sub(r"\[\d+\]$", "", regions.get(inst, inst)))
        )
        if source not in by_source:
            uid = f"@RTL{len(groups) + 1}"
            while uid in children or uid in groups:
                uid += "_"
            by_source[source] = uid
            groups[uid] = dict(
                file=source[0], line=source[1] if match else None, types=Counter(), cells=[]
            )
        uid = owners[inst] = by_source[source]
        groups[uid]["types"][cell["type"]] += 1
        groups[uid]["cells"].append(inst)
    module["logic"] = groups
    return owners


def pin_role(kind, pin):
    if kind.startswith(("HQ_$PRIM_DFF$", "MACRO_DFF_", "HQ_DFF_", "MACRO_RAM_")):
        if pin in ("CLK", "CLKA", "CLKB", "WCLK", "RCLK"):
            return "clock"
    if kind.startswith(("EHXPLLJ", "EHXPLLL")):
        if pin in ("CLKI", "CLKFB", "CLKOP", "CLKOS", "CLKOS2", "CLKOS3"):
            return "clock"


def annotate(report, net, *, clocks=True):
    modules = report["modules"]
    if report["top"] not in net:
        raise ValueError("Netlist is missing the top module")
    summaries = {}
    visiting = set()

    def visit(name):
        if name in summaries:
            return summaries[name]
        if name in visiting or name not in modules:
            return {}
        visiting.add(name)
        m = modules[name]
        block = net.get(name, {})
        ports = block.get("ports", {})
        cells = block.get("cells", {})
        m["ports"] = {k: [v["direction"], len(v["bits"])] for k, v in ports.items()}
        if m.get("boundary"):
            m.update(coverage="boundary", logic={}, links=[], unmapped=[], clocks=[], domains=[])
            visiting.remove(name)
            summaries[name] = {}
            return {}
        owners = logic_groups(m, cells, ports)
        m["coverage"] = "cells" if cells else "ports_only" if ports else "missing"
        m["unmapped"] = [
            k
            for k, v in m["children"].items()
            if v in modules and cells.get(k, {}).get("type") != v
        ]
        if m["unmapped"] or not cells:
            report["warnings"].append(
                f"{name}: some hierarchy was flattened, empty, or not exported; connectivity and clock information may be incomplete"
            )
        labels = {}
        for key, obj in block.get("netnames", {}).items():
            for bit in obj["bits"]:
                labels.setdefault(bit, key)
        endpoints = defaultdict(set)
        evidence = defaultdict(set)
        upstream = defaultdict(list)
        sinks = defaultdict(set)
        descendants = defaultdict(dict)
        constants = set()

        def attach(inst, pin, direction, bits):
            for b in bits:
                if isinstance(b, int):
                    endpoints[b].add((inst, pin, direction))

        # FT121726 may fill a missing bus in either direction with zeros, even when bit
        # zero is a real input clock. Never propagate such an ambiguous alias.
        unresolved = {
            pin
            for pin, obj in ports.items()
            if obj["bits"].count(0) > 1 and pin not in block.get("netnames", {})
        }
        if unresolved:
            report["warnings"].append(
                f"{name}: ignored ports with ambiguous mapping {sorted(unresolved)}"
            )
        for pin, obj in ports.items():
            if pin in unresolved:
                continue
            attach("", pin, obj["direction"], obj["bits"])
            for b in obj["bits"]:
                labels.setdefault(b, pin)
        for inst, cell in cells.items():
            kind = cell["type"]
            conn = cell["connections"]
            child = kind in modules and m["children"].get(inst) == kind
            summary = visit(kind) if child else {}
            if kind in ("HQ_INV", "HQ_BUF"):
                for src, dst in zip(conn.get("I", []), conn.get("O", [])):
                    upstream[dst].append((src, inst))
            if kind in TIES:
                constants.update(b for bits in conn.values() for b in bits)
            for pin, bits in conn.items():
                if m["children"].get(inst) == kind:
                    attach(inst, pin, cell.get("port_directions", {}).get(pin, "?"), bits)
                elif inst in owners:
                    # Use the signal as a virtual boundary pin, not the primitive pin.
                    for bit in bits:
                        attach(
                            owners[inst],
                            labels.get(bit, f"#{bit}"),
                            cell.get("port_directions", {}).get(pin, "?"),
                            [bit],
                        )
                if not clocks or (inst in owners and owners[inst] in m["children"]):
                    continue
                role = None if kind in modules else pin_role(kind, pin)
                for i, bit in enumerate(bits):
                    if not isinstance(bit, int):
                        continue
                    if role:
                        evidence[bit, role].add(f"{inst}.{pin} ({kind})")
                        if role == "clock" and not kind.startswith("EHXPLL"):
                            sinks[bit].add(inst)
                    tags, child_bit, loads = summary.get((pin, i), ((), None, 0))
                    if loads:
                        # Ports may alias one child net. Count it only once.
                        descendants[bit][inst, child_bit] = loads
                    for tag in tags:
                        evidence[bit, tag].add(f"{inst}.{pin} ({kind})")

        # Only traverse unary buffers/inverters. A mux or arbitrary logic is a boundary.
        queue = deque(evidence)
        while queue:
            bit, role = queue.popleft()
            for src, inst in upstream[bit]:
                if isinstance(src, int) and (src, role) not in evidence:
                    evidence[src, role].add(f"{inst} → #{bit}")
                    queue.append((src, role))
        roles = defaultdict(set)
        m.update(clocks=[], domains=[])
        totals = {}
        for (bit, role), proof in sorted(evidence.items()):
            if bit in constants:
                continue
            roles[bit].add(role)
            signal = dict(
                bit=bit, name=labels.get(bit, f"#{bit}"), endpoints=sorted(endpoints.get(bit, ()))
            )
            m[role + "s"].append(dict(signal, evidence=sorted(proof)))
            if role == "clock" and (sinks.get(bit) or descendants.get(bit)):
                totals[bit] = len(sinks[bit]) + sum(descendants[bit].values())
                branches = [
                    dict(instance=k, bit=b, count=n)
                    for (k, b), n in sorted(descendants[bit].items())
                ]
                m["domains"].append(
                    dict(signal, count=totals[bit], cells=sorted(sinks[bit]), branches=branches)
                )
        # A bus is grouped only when the participating endpoints and roles match.
        groups = defaultdict(list)
        for bit, ends in endpoints.items():
            if len({e[0] for e in ends}) >= 2 and bit not in constants:
                groups[
                    labels.get(bit, f"#{bit}"),
                    tuple(sorted(ends)),
                    tuple(sorted(roles.get(bit, ()))),
                ].append(bit)
        m["links"] = [
            dict(name=k, endpoints=e, roles=r, bits=bits) for (k, e, r), bits in groups.items()
        ]
        summaries[name] = {
            (pin, i): (roles[b], b, totals.get(b, 0))
            for pin, obj in ports.items()
            for i, b in enumerate(obj["bits"])
            if b in roles and pin not in unresolved
        }
        visiting.remove(name)
        return summaries[name]

    for name in modules:
        visit(name)
