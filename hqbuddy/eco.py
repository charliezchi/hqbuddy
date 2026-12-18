"""ECO transactions. Baselines are read-only throughout the edit lifecycle."""
from pathlib import Path
import re

from . import ecoedit, xpn2bin
from .native import require
from .physical import ATTR, Index, differences, page, sha
from .xpnwork import read_json


STANDARDS = {"LVCMOS33": "3.3", "LVCMOS25": "2.5", "LVCMOS18": "1.8"}


def probe_site(index, loc, standard):
    from .pincsv import _load_pkg_table
    info = index.info
    part = f"{info['device']}-{info['speed']}{info['package']}"
    table = _load_pkg_table(info["architecture"], part)
    require(loc in table, f"封装表中无此球位 {loc}。")
    site, bank, function = table[loc]
    require(site and bank and "IO" in function.split("|"), "需要用户 IO 球位。")
    sites = {pad for pad, group, _ in table.values() if group == bank}
    voltages = set()
    for name, cell in index.cells.items():
        require(cell["site"] != site, f"{loc} 已由 {name} 占用。")
        if cell["site"] in sites:
            voltage = index.fields(name)[1].get("BANK_VCCIO")
            if voltage and voltage != "NA":
                voltages.add(voltage)
    require(len(voltages) == 1, f"无法从现有网表确定 Bank {bank} 的唯一电压。")
    voltage = voltages.pop()
    require(standard in STANDARDS and STANDARDS[standard] == voltage,
            f"Bank {bank} 网表电压为 {voltage} V，请核实板卡后指定匹配的 --io-type。")
    return dict(ball=loc, site=site, bank=bank, voltage=voltage, io_type=standard)


def check_probe(index, out, net, pin, inv):
    added = [name for name, cell in out.cells.items() if cell["site"] == pin["site"]
             and cell["type"] == "PIO" and name not in index.cells]
    require(len(added) == 1, "未在指定位置找到唯一新增 PIO。")
    target = added[0]
    require(net in out.nets, "原始网络丢失。")
    sinks = {c for c, _ in out.nets[net]["loads"]}
    if inv:
        for c in list(sinks - index.cells.keys()):
            for _, direction, n in out.connections[c]:
                if direction == "drivers":
                    sinks.update(d for d, _ in out.nets[n]["loads"])
    require(target in sinks, "未确认探针与目标网络的连接。")
    # The vendor can emit LVCMOS25 unconditionally, including in a 3.3 V bank.
    fields = {"IO_TYPE": pin["io_type"], "BANK_VCCIO": pin["voltage"]}
    block = out.block(target)
    for key in fields:
        require(sum(m[1] == key for m in ATTR.finditer(block)) == 1, f"无法确认新增 PIO 的 {key}。")
    patched = ATTR.sub(lambda m: m[1]+"="+fields[m[1]] if m[1] in fields else m[0], block)
    start, end = out.cells[target]["span"]
    result = Index((out.text[:start] + patched + out.text[end:]).encode(out.codec))
    require(fields.items() <= result.fields(target)[1].items(), "新增 PIO 的属性回读失败。")
    return result


def structural(ws, index, opts):
    if opts.command == "probe":
        net, loc = opts.net, opts.loc
        require(net in index.nets and not re.search(r"[{}\\\r\n]", net), "网络不存在或名称无法安全传入 Tcl。")
        require(re.fullmatch(r"[A-Za-z]+\d+", loc), "需要明确的目标引脚。")
        pin = probe_site(index, loc, opts.io_type)
        body = f"eco.signal_probe {{{net}}} {loc}" + (" -inv" if opts.inv else "") + "\neco.route"
    else:
        body = Path(opts.script).read_text(encoding="utf-8-sig")
        require(body.strip(), "ECO 脚本为空。")
    script = ('xpn.read input.xpn\neco.init\n'
              'if {[catch {source changes.tcl} err]} { puts "Error: $err"; exit 1 }\n'
              'xpn.write result.xpn\neco.end')
    data = xpn2bin.vendor(ws.work, script, {"input.xpn": index.data, "changes.tcl": body.encode("gbk")},
                          "result.xpn", timeout=3600)
    out = Index(data)
    for key in ("design", "device", "speed", "package", "architecture"):
        require(out.info[key] == index.info[key], f"ECO 改变了设计身份 {key}。")
    patch = dict(script=body, sha256=sha(body.encode()))
    if opts.command == "probe":
        out = check_probe(index, out, net, pin, opts.inv)
        patch["probe"] = pin
    return out, patch


def execute(ws, opts):
    cmd = opts.command
    if cmd == "rollback":
        return ws.rollback(opts.all)
    path = ws.active()
    idx = Index(path.read_bytes())
    if cmd == "status":
        history = []
        for entry in ws.stack:
            patch = entry["patch"]
            summary = {"operations": len(patch)} if isinstance(patch, list) else (
                {k: v for k, v in patch.items() if k != "script"} if isinstance(patch, dict) else patch)
            history.append(dict(entry, patch=summary))
        return dict(base=str(ws.base), xpn=str(path), sha256=idx.key, history=history,
                    bins=ws.record.get("bins", {}))
    if cmd == "diff":
        return page(differences(Index(ws.base.read_bytes()), idx), opts.offset, opts.limit)
    if cmd == "query":
        names = list(dict.fromkeys(idx.resolve(name) for name in opts.names))
        require(len(names) <= 32, "单次厂商查询最多 32 个组件。")
        return xpn2bin.detail(ws.work, idx, names)
    xpn2bin.routed(idx)
    if cmd == "verify":
        _, receipt = xpn2bin.bitgen(ws.work, idx)
        return dict(xpn=str(path), bitgen=receipt, checks=["connectivity", "bitgen", "header"])
    if opts.expect:
        require(opts.expect == idx.key, "当前输入与 --expect 不一致，需重新 plan。")
    if cmd in ("script", "probe"):
        result, patch = structural(ws, idx, opts)
        changes = differences(idx, result)
        require(changes, "结构操作未产生组件或网络变化。")
        xpn2bin.routed(result)
    else:
        if cmd == "force":
            patch = [dict(op="force", instance=opts.instance, value=opts.value)]
        else:
            patch = read_json(Path(opts.patch))
            if isinstance(patch, dict):
                require(set(patch) == {"sha256", "operations"} and patch["sha256"] == idx.key,
                        "补丁输入哈希不匹配或字段不正确。")
                patch = patch["operations"]
        result, changes = ecoedit.plan(idx, patch)
    preview = cmd == "plan" or getattr(opts, "plan", False)
    response = dict(before=idx.key, after=result.key, applied=not preview,
                    changes=page(changes, opts.offset, opts.limit))
    if cmd == "probe":
        response["probe"] = patch["probe"]
    if opts.verify or cmd == "probe":
        _, response["bitgen"] = xpn2bin.bitgen(ws.work, result)
    if not preview:
        ws.apply(idx, result, patch)
        response["xpn"] = str(ws.eco)
    return response
