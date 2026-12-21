"""Lossless XPN block offsets plus a read-only physical connectivity index."""

import hashlib
import re
from collections import Counter, defaultdict, deque

from .native import require

NAME = r'"[^"\r\n]*"|[^\s;{},()]+'
BLOCK = re.compile(r"(?m)^([ \t]+)(comp|signal)[ \t]+(" + NAME + r")\s*\{")
PIN = re.compile(r"\(\s*(" + NAME + r")\s*,\s*(" + NAME + r")\s*\)")
PRIM = re.compile(r"\bprimitive\s+(\w+)\s+(" + NAME + r")\s*;")
FIELD = re.compile(r'"(\w+):([^"\r\n]*?)\s*"')
ATTR = re.compile(r'\b([A-Z][A-Z_0-9]*)=([A-Za-z0-9_.+-]+)(?=,|\s|")')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def word(text, key):
    m = re.search(r"(?m)^[ \t]*" + key + r"\s+(" + NAME + r")", text)
    return m[1].strip('"') if m else ""


def parse(text):
    require(text.rstrip().endswith("}"), "XPN ending is incomplete.")
    matches = list(BLOCK.finditer(text))
    require(matches, "No XPN components found.")
    head = text[: matches[0].start()]
    design = word(head, "design")
    device = word(head, "device")
    require(design and device, "XPN is missing the design name or device.")
    cells, nets = {}, {}
    pad_names = dict(re.findall(r'"PINNAME:(\d+)"\s+string\s+"([^"]*)"', head))
    for i, match in enumerate(matches):
        indent, kind, name = match.groups()
        name = name.strip('"')
        start = match.start()
        limit = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        stop = text.rfind("\n" + indent + "}", start, limit)
        require(stop > match.end(), f"Incomplete component or net: {name}")
        stop += len(indent) + 2
        block = text[start:stop]
        if kind == "comp":
            typ = word(block, "cellmodel-name")
            require(
                typ and name not in cells,
                f"Component is missing a type or has a duplicate name: {name}",
            )

            # A new pad can renumber every PINID. Compare resolved references.
            def pad_name(m):
                return "PAD=" + pad_names[m[1]] if m[1] in pad_names else m[0]

            normalized = re.sub(r'"#%PAD%PINID"\s+long\s+(\d+);', pad_name, block)
            cells[name] = dict(
                type=typ,
                site=word(block, "site"),
                primitives=[[k, v.strip('"')] for k, v in PRIM.findall(block)],
                span=[start, stop],
                hash=sha(normalized.encode()),
            )
        else:
            require(name not in nets, f"Duplicate net name: {name}")
            _, _, pins = block.partition("signal-pins")
            _, _, pins = pins.partition("// drivers")
            sources, _, loads = pins.partition("// loads")
            route = re.search(r"(?m)^[ \t]+route\s", loads)
            wires = loads[route.end() :].partition(";")[0] if route else ""
            if route:
                loads = loads[: route.start()]

            def endpoints(part):
                return [[a.strip('"'), b.strip('"')] for a, b in PIN.findall(part)]

            nets[name] = dict(
                drivers=endpoints(sources),
                loads=endpoints(loads),
                routed=bool(wires.strip()),
                hash=sha(block.encode()),
                span=[start, stop],
            )
    require(cells, "No components found.")
    return dict(
        design=design,
        device=device,
        package=word(head, "package"),
        speed=word(head, "performance"),
        architecture=word(head, "architecture"),
        cells=cells,
        nets=nets,
    )


def page(rows, offset, limit):
    return dict(
        total=len(rows),
        offset=offset,
        items=rows[offset : offset + limit],
        next=offset + limit if offset + limit < len(rows) else None,
    )


def pin_clock(pin):
    return pin in ("CLK", "CK", "CLKA", "CLKB", "WCLK", "RCLK", "ECLK", "SCLK")


class Index:
    def __init__(self, data, parsed=None):
        self.data = data
        self.key = sha(data)
        try:
            self.text = data.decode("utf8")
            self.codec = "utf8"
        except UnicodeDecodeError:
            self.text = data.decode("gbk")
            self.codec = "gbk"
        self.info = parsed or parse(self.text)
        self.cells, self.nets = self.info["cells"], self.info["nets"]
        self.connections = defaultdict(list)
        for name, net in self.nets.items():
            for side in ("drivers", "loads"):
                for comp, pin in net[side]:
                    self.connections[comp].append([pin, side, name])

    def summary(self):
        return dict(
            **{k: v for k, v in self.info.items() if k not in ("cells", "nets")},
            sha256=self.key,
            components=len(self.cells),
            nets=len(self.nets),
            routed_nets=sum(n["routed"] for n in self.nets.values()),
            types=dict(Counter(c["type"] for c in self.cells.values())),
        )

    def block(self, name, net=False):
        table = self.nets if net else self.cells
        require(name in table, f"Not found: {'net' if net else 'component'} {name}")
        a, b = table[name]["span"]
        return self.text[a:b]

    def fields(self, name):
        block = self.block(name)
        return dict(FIELD.findall(block)), dict(ATTR.findall(block))

    def resolve(self, target, ff=False):
        if not ff and target in self.cells:
            return target
        hits = [
            (n, k)
            for n, c in self.cells.items()
            for k, v in c["primitives"]
            if v == target and (not ff or k.endswith("FF"))
        ]
        require(
            len(hits) == 1, f"Instance {target} has {len(hits)} exact matches; use find to verify."
        )
        return hits[0] if ff else hits[0][0]

    def find(self, query, kind, site):
        q, k = query.casefold(), kind.upper()
        rows = []
        for name, cell in self.cells.items():
            if site and site != cell["site"]:
                continue
            common = dict(cell=name, site=cell["site"])
            if k in ("", cell["type"]) and q in name.casefold():
                rows.append(dict(common, type=cell["type"]))
            for slot, instance in cell["primitives"]:
                if (
                    not k
                    or k == slot
                    or (k in ("FF", "LUT") and slot.endswith(k) and slot != "TIEOFF")
                ) and q in instance.casefold():
                    rows.append(dict(common, type=slot, instance=instance))
        if not site and k in ("", "NET"):
            rows.extend(dict(type="NET", net=n) for n in self.nets if q in n.casefold())
        return rows

    def trace(self, target, backward, depth, cap=5000):
        direction = "loads" if backward else "drivers"
        queue = deque()
        seen, rows = set(), []
        if target in self.nets:
            for node, pin in self.nets[target]["drivers" if backward else "loads"]:
                rows.append(dict(depth=1, origin=None, net=target, target=[node, pin]))
                if len(rows) >= cap:
                    return rows, True
                queue.append((node, 1))
        else:
            queue.append((self.resolve(target), 0))
        while queue:
            node, level = queue.popleft()
            if level >= depth or node in seen:
                continue
            seen.add(node)
            for pin, side, name in self.connections[node]:
                if side != direction:
                    continue
                for dest, other in self.nets[name]["drivers" if backward else "loads"]:
                    rows.append(
                        dict(depth=level + 1, origin=[node, pin], net=name, target=[dest, other])
                    )
                    if len(rows) >= cap:
                        return rows, True
                    queue.append((dest, level + 1))
        return rows, False


def differences(left, right):
    changes = []
    for field in ("design", "device", "package", "speed", "architecture"):
        if left.info[field] != right.info[field]:
            changes.append(dict(kind=field, before=left.info[field], after=right.info[field]))
    for table in ("cells", "nets"):
        a, b = left.info[table], right.info[table]
        for key in sorted(a.keys() | b.keys()):
            if key not in a or key not in b:
                changes.append(
                    dict(kind=table, name=key, change="added" if key in b else "removed")
                )
            elif a[key]["hash"] != b[key]["hash"]:
                delta = {
                    k: [a[key][k], b[key][k]]
                    for k in a[key]
                    if k not in ("span", "hash", "loads", "drivers") and a[key][k] != b[key][k]
                }
                if table == "cells":
                    for old, new in zip(left.fields(key), right.fields(key)):
                        delta.update(
                            {
                                f: [old.get(f), new.get(f)]
                                for f in old.keys() | new.keys()
                                if old.get(f) != new.get(f)
                            }
                        )
                else:
                    delta["pins_changed"] = any(
                        a[key][f] != b[key][f] for f in ("drivers", "loads")
                    )
                changes.append(dict(kind=table, name=key, change="modified", fields=delta))
    return changes
