"""Plan precise edits against one immutable, routed XPN."""

import re

from .native import require
from .physical import ATTR, FIELD, Index

IO = {
    "SLEWRATE": {"SLOW", "FAST"},
    "PULLMODE": {"UP", "DOWN", "NONE"},
    "DRIVE": {"2", "4", "6", "8", "12", "16", "24"},
}


def equation(value, slot, old):
    """Validate the Boolean grammar and refuse newly required input routes."""
    require(isinstance(value, str) and 0 < len(value) <= 2048, "Invalid LUT equation length.")
    expr = re.sub(r"\s+", "", value)
    tokens = re.findall(r"[A-D][1-6]|[~()*+@]", expr)
    require("".join(tokens) == expr, "LUT expression supports only pins, parentheses, ~, *, +, @.")
    depth = 0
    operand = True
    for token in tokens:
        if operand:
            if token == "(":
                depth += 1
            elif token != "~":
                require(
                    len(token) == 2
                    and token[0] == slot[0]
                    and token[1] <= slot[1]
                    and token in old,
                    f"Input {token} is not part of the original equation; it may require new routing.",
                )
                operand = False
        elif token == ")":
            depth -= 1
            require(depth >= 0, "Unbalanced parentheses in LUT expression.")
        else:
            require(token in ("*", "+", "@"), "LUT operator missing.")
            operand = True
    require(not operand and not depth, "LUT expression is incomplete.")
    return expr


def truth_expr(inputs, value):
    """Expand a small truth table. The first input is the low address bit."""
    require(
        isinstance(inputs, list)
        and 1 <= len(inputs) <= 6
        and all(isinstance(k, str) and re.fullmatch(r"[ABCD][1-6]", k) for k in inputs)
        and len(set(inputs)) == len(inputs),
        "Truth table requires 1 to 6 distinct input pins.",
    )
    require(
        isinstance(value, str) and re.fullmatch("0[xX][a-fA-F0-9]+", value),
        "Truth table must be a hex string with 0x prefix.",
    )
    count = 1 << len(inputs)
    bits = int(value, 16)
    require(bits < 1 << count, "Truth table exceeds the range for the number of inputs.")
    if bits in (0, (1 << count) - 1):
        return f"({inputs[0]}{'+' if bits else '*'}(~{inputs[0]}))"
    terms = []
    for row in range(count):
        if bits & (1 << row):
            terms.append(
                "("
                + "*".join(pin if row & (1 << i) else "~" + pin for i, pin in enumerate(inputs))
                + ")"
            )
    return "(" + "+".join(terms) + ")"


def plan(index, operations):
    require(isinstance(operations, list) and 0 < len(operations) <= 256, "Expected 1 to 256 edits.")
    edits, changes, used = [], [], set()
    for op in operations:
        require(isinstance(op, dict), "Edit must be an object.")
        kind = op.get("op")
        required = {
            "force": {"instance", "value"},
            "lut": {"cell", "slot", "equation"},
            "io": {"cell", "field", "value"},
            "truth": {"cell", "slot", "inputs", "value"},
        }
        require(
            kind in required and set(op) == required[kind] | {"op"},
            f"Invalid edit type or fields: {kind}.",
        )
        if kind == "force":
            name, slot = index.resolve(op["instance"], ff=True)
        else:
            name = index.resolve(op["cell"])
            slot = op.get("slot")
        cell = index.cells[name]
        block = index.block(name)
        fields, attrs = index.fields(name)
        patch = {}
        notes = []
        if kind == "force":
            value = op["value"]
            require(type(value) is int and value in (0, 1), "Force value must be 0 or 1.")
            require(
                cell["type"] == "SLICEL" and re.fullmatch("[AB]5?FF", slot),
                f"Taking over {cell['type']}/{slot} is not supported yet.",
            )
            group = slot[0]
            require(
                fields.get(slot) == "#FF" and fields.get(slot + "MUX") == group + "X",
                "FF does not use the direct D input; cannot switch safely.",
            )
            for suffix in ("5LUT", "6LUT", "OUTMUX", "USED", "CY0", "FF" if "5" in slot else "5FF"):
                require(
                    fields.get(group + suffix) == "#OFF",
                    f"{group + suffix} is occupied or unknown; refusing to overwrite shared resources.",
                )
            require(
                not any(
                    pin in (group, group + "MUX") and side == "drivers"
                    for pin, side, _ in index.connections[name]
                ),
                "LUT output already has loads.",
            )
            size = "5" if "5" in slot else "6"
            pin = group + size
            patch[slot + "MUX"] = "O" + size
            patch[pin + "LUT"] = f"#LUT:O{size}=({pin}{'+' if value else '*'}(~{pin}))"
            notes.append(
                "Only the D input is modified; actual Q is constrained by clock, enable and reset."
            )
        elif kind in ("lut", "truth"):
            require(
                cell["type"] == "SLICEL"
                and isinstance(slot, str)
                and re.fullmatch("[ABCD][56]LUT", slot),
                "Only SLICEL A5LUT to D6LUT are supported.",
            )
            prefix = "#LUT:O" + slot[1] + "="
            old = fields.get(slot, "")
            require(
                old.startswith(prefix),
                "Target LUT is not enabled or its equation format is unsupported.",
            )
            sibling = slot[0] + ("5" if slot[1] == "6" else "6") + "LUT"
            require(
                fields.get(sibling) == "#OFF",
                f"{sibling} is occupied; refusing to modify shared LUT.",
            )
            expr = op["equation"] if kind == "lut" else truth_expr(op["inputs"], op["value"])
            patch[slot] = prefix + equation(expr, slot, old)
            notes.append("All fanout of this LUT will be affected.")
        else:
            key, value = op["field"], str(op["value"])
            require(
                cell["type"] == "PIO" and key in IO and value in IO[key],
                "Unsupported PIO attribute or value.",
            )
            require(
                key in attrs and attrs[key] != "NA", "This attribute is not configured on the PIO."
            )
            patch[key] = value
            notes.append(
                "Verify board-level electrical requirements and Bank compatibility separately."
            )
        for key, new in patch.items():
            matches = [m for m in (ATTR if kind == "io" else FIELD).finditer(block) if m[1] == key]
            require(
                len(matches) == 1 and (name, key) not in used,
                f"{name}/{key} is not unique or is edited more than once.",
            )
            used.add((name, key))
            m = matches[0]
            require(m[2] != new, f"{name}/{key} did not change.")
            start = cell["span"][0]
            edits.append((start + m.start(2), start + m.end(2), new))
            changes.append(
                dict(
                    cell=name,
                    site=cell["site"],
                    field=key,
                    before=m[2],
                    after=new,
                    notes=notes,
                    outputs=[n for _, side, n in index.connections[name] if side == "drivers"],
                )
            )
    chunks, pos = [], 0
    for lo, hi, new in sorted(edits):
        require(lo >= pos, "Overlapping edit ranges.")
        chunks.extend((index.text[pos:lo], new))
        pos = hi
    chunks.append(index.text[pos:])
    result = Index("".join(chunks).encode(index.codec))
    for change in changes:
        actual = result.fields(change["cell"])
        require(
            any(d.get(change["field"]) == change["after"] for d in actual),
            "Read-back mismatch after edit.",
        )
    return result, changes
