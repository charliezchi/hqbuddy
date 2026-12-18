"""Plan precise edits against one immutable, routed XPN."""
import re

from .native import require
from .physical import ATTR, FIELD, Index

IO = {"SLEWRATE": {"SLOW", "FAST"}, "PULLMODE": {"UP", "DOWN", "NONE"},
      "DRIVE": {"2", "4", "6", "8", "12", "16", "24"}}


def equation(value, slot, old):
    """Validate the Boolean grammar and refuse newly required input routes."""
    require(isinstance(value, str) and 0 < len(value) <= 2048, "LUT 方程长度无效。")
    expr = re.sub(r"\s+", "", value)
    tokens = re.findall(r"[A-D][1-6]|[~()*+@]", expr)
    require("".join(tokens) == expr, "LUT 表达式仅支持引脚、括号、~、*、+、@。")
    depth = 0
    operand = True
    for token in tokens:
        if operand:
            if token == "(":
                depth += 1
            elif token != "~":
                require(len(token) == 2 and token[0] == slot[0] and token[1] <= slot[1]
                        and token in old, f"输入 {token} 不属于原方程，可能需要新增布线。")
                operand = False
        elif token == ")":
            depth -= 1
            require(depth >= 0, "LUT 括号不匹配。")
        else:
            require(token in ("*", "+", "@"), "LUT 缺少运算符。")
            operand = True
    require(not operand and not depth, "LUT 表达式不完整。")
    return expr


def truth_expr(inputs, value):
    """Expand a small truth table. The first input is the low address bit."""
    require(isinstance(inputs, list) and 1 <= len(inputs) <= 6
            and all(isinstance(k, str) and re.fullmatch(r"[ABCD][1-6]", k) for k in inputs)
            and len(set(inputs)) == len(inputs), "真值表需要 1 至 6 个不同的输入引脚。")
    require(isinstance(value, str) and re.fullmatch("0[xX][a-fA-F0-9]+", value),
            "真值表须使用 0x 前缀的十六进制字符串。")
    count = 1 << len(inputs)
    bits = int(value, 16)
    require(bits < 1 << count, "真值表超出输入位数对应的范围。")
    if bits in (0, (1 << count)-1):
        return f"({inputs[0]}{'+' if bits else '*'}(~{inputs[0]}))"
    terms = []
    for row in range(count):
        if bits & (1 << row):
            terms.append("(" + "*".join(pin if row & (1 << i) else "~"+pin
                                        for i, pin in enumerate(inputs)) + ")")
    return "(" + "+".join(terms) + ")"


def plan(index, operations):
    require(isinstance(operations, list) and 0 < len(operations) <= 256, "需要 1 至 256 条修改。")
    edits, changes, used = [], [], set()
    for op in operations:
        require(isinstance(op, dict), "修改必须为对象。")
        kind = op.get("op")
        required = {"force": {"instance", "value"}, "lut": {"cell", "slot", "equation"},
                    "io": {"cell", "field", "value"}, "truth": {"cell", "slot", "inputs", "value"}}
        require(kind in required and set(op) == required[kind] | {"op"}, f"修改类型或字段不正确 {kind}。")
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
            require(type(value) is int and value in (0, 1), "强制值只能为 0 或 1。")
            require(cell["type"] == "SLICEL" and re.fullmatch("[AB]5?FF", slot),
                    f"暂不支持接管 {cell['type']}/{slot}。")
            group = slot[0]
            require(fields.get(slot) == "#FF" and fields.get(slot+"MUX") == group+"X",
                    "FF 未使用直连 D 输入，不能安全切换。")
            for suffix in ("5LUT", "6LUT", "OUTMUX", "USED", "CY0", "FF" if "5" in slot else "5FF"):
                require(fields.get(group+suffix) == "#OFF", f"{group+suffix} 已占用或未知，拒绝覆盖共享资源。")
            require(not any(pin in (group, group+"MUX") and side == "drivers"
                            for pin, side, _ in index.connections[name]), "LUT 输出已有负载。")
            size = "5" if "5" in slot else "6"
            pin = group + size
            patch[slot+"MUX"] = "O"+size
            patch[pin+"LUT"] = f"#LUT:O{size}=({pin}{'+' if value else '*'}(~{pin}))"
            notes.append("仅修改 D 输入，实际 Q 受时钟、使能和复位约束。")
        elif kind in ("lut", "truth"):
            require(cell["type"] == "SLICEL" and isinstance(slot, str) and re.fullmatch("[ABCD][56]LUT", slot),
                    "仅支持 SLICEL 的 A5LUT 至 D6LUT。")
            prefix = "#LUT:O" + slot[1] + "="
            old = fields.get(slot, "")
            require(old.startswith(prefix), "目标 LUT 未启用或方程格式不支持。")
            sibling = slot[0] + ("5" if slot[1] == "6" else "6") + "LUT"
            require(fields.get(sibling) == "#OFF", f"{sibling} 已占用，拒绝修改共享 LUT。")
            expr = op["equation"] if kind == "lut" else truth_expr(op["inputs"], op["value"])
            patch[slot] = prefix + equation(expr, slot, old)
            notes.append("该 LUT 的全部扇出均会受影响。")
        else:
            key, value = op["field"], str(op["value"])
            require(cell["type"] == "PIO" and key in IO and value in IO[key], "不支持的 PIO 属性或取值。")
            require(key in attrs and attrs[key] != "NA", "该 PIO 未配置该属性。")
            patch[key] = value
            notes.append("请另行核对板级电气要求及所在 Bank 的兼容性。")
        for key, new in patch.items():
            matches = [m for m in (ATTR if kind == "io" else FIELD).finditer(block) if m[1] == key]
            require(len(matches) == 1 and (name, key) not in used, f"{name}/{key} 不唯一或重复修改。")
            used.add((name, key))
            m = matches[0]
            require(m[2] != new, f"{name}/{key} 未发生变化。")
            start = cell["span"][0]
            edits.append((start+m.start(2), start+m.end(2), new))
            changes.append(dict(cell=name, site=cell["site"], field=key, before=m[2], after=new,
                                notes=notes, outputs=[n for _, side, n in index.connections[name]
                                                      if side == "drivers"]))
    chunks, pos = [], 0
    for lo, hi, new in sorted(edits):
        require(lo >= pos, "修改区间重叠。")
        chunks.extend((index.text[pos:lo], new))
        pos = hi
    chunks.append(index.text[pos:])
    result = Index("".join(chunks).encode(index.codec))
    for change in changes:
        actual = result.fields(change["cell"])
        require(any(d.get(change["field"]) == change["after"] for d in actual), "修改后回读不匹配。")
    return result, changes
