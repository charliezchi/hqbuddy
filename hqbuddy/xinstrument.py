"""Instance-specific taps and input overrides on the vendor static RTL dump."""

import math
import re
from collections import defaultdict

from .native import require

IDENT = r"[A-Za-z_][A-Za-z_0-9$]*"
MODULE = re.compile(r"^module\s+(\\?\S+?)\s*\([^;]*?\);.*?^\s*endmodule\b", re.M | re.S)


def hierarchy(modules, top):
    by_name = {m["module"]["name"]: m for m in modules}
    tree = {}

    def visit(name, path, stack):
        require(
            name not in stack and path not in tree,
            f"Hierarchy recursion or duplicate instance name: {path}",
        )
        m = by_name[name]
        tree[path] = m
        for child in m["module"].get("inst_mod", []):
            if child["mod_name"] in by_name and child.get("mod_property") != "blackbox":
                visit(child["mod_name"], path + "/" + child["inst_name"], stack | {name})

    require(top in by_name, f"Top module not found in signal library: {top}")
    visit(top, top, set())
    return tree


def signals(tree):
    for path, mod in tree.items():
        for s in mod.get("normal_signals", []):
            if re.fullmatch(IDENT, s["name"]):
                yield dict(
                    path=path + "/" + s["name"],
                    msb=s.get("range_msb", 0),
                    lsb=s.get("range_lsb", 0),
                    module=mod["module"]["name"],
                )


def resolve(catalog, path):
    require(isinstance(path, str) and path, "A full top/instance/signal path is required.")
    match = re.fullmatch(r"(.+?)(?:\[(\d+)(?::(\d+))?\])?", path)
    require(
        match and match[1] in catalog,
        f"Endpoint not found: {path}; use ls to query the full instance path.",
    )
    s = catalog[match[1]]
    hi, lo = s["msb"], s["lsb"]
    if match[2]:
        hi, lo = int(match[2]), int(match[3] or match[2])
    require(
        s["msb"] >= hi >= lo >= s["lsb"] >= 0,
        f"Slice out of range or unsupported direction: {path}",
    )
    return dict(s, hi=hi, lo=lo, width=hi - lo + 1)


def plan(tree, config):
    require(
        isinstance(config, dict)
        and set(config) <= {"clock", "period_ns", "depth", "position", "watch", "drive"},
        "Supported configuration fields are only clock, period_ns, depth, position, watch, drive.",
    )
    catalog = {s["path"]: s for s in signals(tree)}
    clock = resolve(catalog, config.get("clock", ""))
    require(clock["width"] == 1, "Sampling clock must be 1 bit wide.")
    depth, position = config.get("depth", 1024), config.get("position", 128)
    require(
        type(depth) is int and depth in {2**n for n in range(8, 17)},
        "Depth must be a power of two from 256 to 65536.",
    )
    require(
        type(position) is int and 0 <= position <= depth - 5, "Trigger position is out of range."
    )
    period = config.get("period_ns")
    require(
        type(period) in (int, float) and math.isfinite(period) and period > 0,
        "Provide a valid period_ns.",
    )
    probes, used, bits = [], set(), 0
    for role in ("watch", "drive"):
        group = config.get(role, {})
        require(
            isinstance(group, dict), f"{role} must be a mapping from names to full instance paths."
        )
        for alias, path in group.items():
            require(
                re.fullmatch(IDENT, alias)
                and alias not in used
                and alias.upper()
                not in {"AND", "OR", "NOT", "TRIGGER_EVENT", "CLOCK_CYCLE", "REF_CLK"},
                f"Invalid, reserved, or duplicate alias: {alias}",
            )
            used.add(alias)
            pin = resolve(catalog, path)
            if role == "drive":
                require(
                    pin["path"].count("/") >= 2
                    and pin["path"] == path
                    and pin["path"] != clock["path"],
                    f"Only full submodule input ports other than the sampling clock can be driven: {path}",
                )
                require(
                    not any(p["path"] == path and p["role"] == role for p in probes),
                    f"Duplicate drive: {path}",
                )
                pin["offset"] = bits
                bits += pin["width"] + 1
            probes.append(dict(pin, alias=alias, role=role, port=f"probe{len(probes)}"))
    require(probes, "Specify at least one watch or drive.")
    outputs = max(bits, 1)
    inputs = sum(p["width"] for p in probes) + outputs + 16
    drives = [p for p in probes if p["role"] == "drive"]
    drive = sum(p["width"] for p in drives)
    budget = dict(
        watch_bits=inputs - outputs - 16 - drive,
        drive_bits_in_inputs=2 * drive,
        enable_bits=len(drives),
        reserved_bits=16,
        padding_bits=int(not drives),
        total=inputs,
        limit=256,
        remaining=256 - inputs,
    )
    require(
        inputs <= 256,
        f"VIO probe_in width {inputs} exceeds the joint IP generator limit of 256 bits; "
        f"{budget}. Use bit slices on wide watch signals or reduce probe count.",
    )
    return dict(
        clock=clock,
        depth=depth,
        position=position,
        period_ns=period,
        probes=probes,
        outputs=outputs,
        inputs=inputs,
        budget=budget,
    )


def _ident(name):
    return name if re.fullmatch(IDENT, name) else "\\" + name + " "


def _instance(body, name, module):
    # Only accept named connections in the elaborator's canonical layout.
    regex = (
        r"(?m)^[ \t]*"
        + re.escape(_ident(module).rstrip())
        + r"\s+(?:#\s*\([^;]*?\)\s*)?"
        + re.escape(_ident(name).rstrip())
        + r"\s*\(\s*(?=\.)"
    )
    found = list(re.finditer(regex, body))
    require(
        len(found) == 1,
        f"Cannot uniquely locate instance {module} / {name}; refusing to guess connections.",
    )
    return found[0]


def instrument(rtl, tree, spec, tag):
    """Specialize only selected paths. Other instances keep their definition."""
    require(
        not re.search(r"\b(?:JTAGF|INSIGHT|hbix_\w+)\b|HQ_V(?:LA0|IO)\s*=", rtl),
        "The design already uses JTAGF, a debug core, or hbix_ reserved names; use a source project without a debug core.",
    )
    modules = {}
    for match in MODULE.finditer(rtl):
        key = match[1].lstrip("\\")
        require(key not in modules, f"Duplicate module: {key}")
        modules[key] = match
    top = next(iter(tree))
    routes, overrides = defaultdict(list), defaultdict(dict)
    for i, pin in enumerate([spec["clock"]] + spec["probes"]):
        path, name = pin["path"].rsplit("/", 1)
        wire = f"hbix_p{i}"
        expr = name
        if (pin["hi"], pin["lo"]) != (pin["msb"], pin["lsb"]):
            expr += f"[{pin['hi']}:{pin['lo']}]"
        if pin.get("role") == "drive":
            parent, child = path.rsplit("/", 1)
            overrides[parent][child, name] = pin
        while True:
            routes[path].append((wire, pin["width"], expr))
            if path == top:
                break
            path = path.rsplit("/", 1)[0]
            expr = None  # Port connected by the selected child instance.
    children = defaultdict(list)
    for path in routes:
        if path != top:
            children[path.rsplit("/", 1)[0]].append(path)
    names = {path: f"hbix_m{i}" for i, path in enumerate(routes)}
    ow = spec["outputs"]
    extras = []
    for path, taps in routes.items():
        module = tree[path]["module"]["name"]
        require(module in modules, f"Elaborated RTL is missing module {module}")
        block = modules[module]
        body = block[0]
        header = body.index(");")
        ports, decl, logic = [], [], []
        if path != top:
            ports.append("hbix_cmd")
            decl.append(f"input [{ow - 1}:0] hbix_cmd;")
        else:
            decl += [f"wire [{ow - 1}:0] hbix_raw;", f"reg [{ow - 1}:0] hbix_meta, hbix_cmd;"]
            logic += [
                "initial begin hbix_meta = 0; hbix_cmd = 0; end",
                "always @(posedge hbix_p0) begin hbix_meta <= hbix_raw; hbix_cmd <= hbix_meta; end",
            ]
        for wire, width, expr in taps:
            direction = "wire" if path == top else "output wire"
            decl.append(f"{direction} [{width - 1}:0] {wire};")
            if path != top:
                ports.append(wire)
            if expr is not None:
                logic.append(f"assign {wire} = {expr};")
        for child in children[path]:
            inst = child.rsplit("/", 1)[1]
            mod = tree[child]["module"]["name"]
            require(mod in modules, f"Elaborated RTL is missing module {mod}")
            loc = _instance(body, inst, mod)
            end = body.index(";", loc.end())
            args = body[loc.end() : end]
            for (target, port), pin in overrides[path].items():
                if target != inst:
                    continue
                require(
                    re.search(
                        r"(?m)^\s*input\s+[^;]*?\b" + re.escape(port) + r"\s*;", modules[mod][0]
                    ),
                    f"Drive target is not an input port: {pin['path']}",
                )
                pattern = r"(\." + re.escape(port) + r"\s*\()\s*([^()]+?)\s*\)"
                off, width = pin["offset"], pin["width"]
                mux = (
                    rf"\g<1>hbix_cmd[{off + width}] ? hbix_cmd[{off + width - 1}:{off}] : (\g<2> ))"
                )
                args, count = re.subn(pattern, mux, args)
                require(
                    count == 1, f"Port connection missing or expression too complex: {pin['path']}"
                )
            pins = [".hbix_cmd(hbix_cmd)"] + [f".{w}({w})" for w, _, _ in routes[child]]
            head = loc[0].replace(_ident(mod).rstrip(), names[child], 1)
            body = body[: loc.start()] + head + ", ".join(pins) + ", " + args + body[end:]
        if path == top:
            pins = [".ref_clk(hbix_p0)", ".probe_out0(hbix_raw)"]
            taps = [f"hbix_p{i + 1}" for i in range(len(spec["probes"]))]
            pins += [f".probe{i}({w})" for i, w in enumerate(taps)]
            pins.append(".probe_in0({" + ", ".join([f"16'h{tag:04x}", *taps, "hbix_cmd"]) + "})")
            logic.append("hbix_debug hbix_core(" + ", ".join(pins) + ");")
        body = (
            body[:header]
            + ("," + ",".join(ports) if ports else "")
            + ");\n  "
            + "\n  ".join(decl)
            + "\n"
            + body[header + 2 : -len("endmodule")]
            + "\n  "
            + "\n  ".join(logic)
            + "\nendmodule"
        )
        if path != top:
            extras.append(body.replace(block[1], names[path], 1))
        else:
            new_top = body
    root = modules[top]
    return rtl[: root.start()] + new_top + rtl[root.end() :] + "\n" + "\n".join(extras) + "\n"
