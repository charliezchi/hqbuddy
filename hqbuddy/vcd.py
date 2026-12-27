"""Read digital VCD traces in one pass without a vendor installation."""

import argparse
import json
import re
from collections import deque
from collections.abc import Iterator
from pathlib import Path

_BITS = re.compile("[01xz]+")


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise ValueError(message)


def _parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="hqbuddy -vcd",
        allow_abbrev=False,
        description="Inspect digital VCD files. Output is always one JSON object.",
    )
    p.add_argument("file", type=Path)
    p.add_argument(
        "--match", help="List names containing this text (case insensitive, header only)"
    )
    p.add_argument(
        "--limit", type=int, default=20, help="Page size for summary or names (default 20)"
    )
    p.add_argument("--offset", type=int, default=0, help="Skip this many summary or name entries")
    p.add_argument(
        "--signals", help="Comma-separated full paths or unique leaf names, including buses"
    )
    p.add_argument("--clock", help="Sample on known 0 to 1 edges, after all changes at that tick")
    p.add_argument(
        "--pre", action="store_true", help="Label rows with the rising tick but show pre-edge values"
    )
    p.add_argument(
        "--when",
        help="AND comma-separated predicates: valid=1,ready=0 or rose(start),fell(done),changed(data),unknown(bus). Integers accept 0x and 0b.",
    )
    p.add_argument("--nth", type=int, default=1, help="One-based matching sample (default first)")
    p.add_argument("--at", type=int, help="Snapshot at a raw VCD tick, holding previous values")
    p.add_argument("--before", type=int, default=4, help="Previous samples (default 4)")
    p.add_argument("--after", type=int, default=4, help="Following samples (default 4)")
    p.add_argument("--json", action="store_true", help="Accepted for compatibility")
    return p


def help_text() -> str:
    return (
        _parser().format_help()
        + """
Examples:
  hqbuddy -vcd sim.vcd
  hqbuddy -vcd sim.vcd --match fifo
  hqbuddy -vcd sim.vcd --clock clk --when valid=1,ready=0 --signals data,state
  hqbuddy -vcd sim.vcd --when "rose(trigger_event)" --signals data
  hqbuddy -vcd sim.vcd --at 120 --signals data
Without a clock, sample each timestamp. Edge predicates compare consecutive samples.
Ticks are native integers. Multiply by timescale (e.g. 5.9999988ns) for elapsed time.
A bare final timestamp counts here even when it only marks the end of a capture.
Summary counts settled changes after initialization. Values are binary strings.
"""
    )


def _block(tokens: Iterator[str]) -> list[str]:
    parts = []
    for token in tokens:
        if token == "$end":
            return parts
        parts.append(token)
    raise ValueError("Unterminated VCD directive")


def _header(tokens: Iterator[str]) -> tuple[dict, str | None]:
    scope, signals, widths = [], {}, {}
    scale = None
    for tag in tokens:
        parts = _block(tokens)
        if tag == "$enddefinitions":
            if not signals:
                raise ValueError("No digital signals in VCD")
            return signals, scale
        if tag == "$timescale":
            scale = "".join(parts)
            if not re.fullmatch(r"[0-9]+(?:[.][0-9]+)?(?:[munpf]?s)", scale):
                raise ValueError("Invalid VCD timescale")
        elif tag == "$scope":
            scope.append(parts[1])
        elif tag == "$upscope":
            scope.pop()
        elif tag == "$var" and parts[0] not in ("real", "realtime", "string", "shortreal"):
            width, code = int(parts[1]), parts[2]
            name = ".".join([*scope, "".join(parts[3:])])
            if (
                not parts[3:]
                or not 1 <= width <= 1000000
                or widths.setdefault(code, width) != width
            ):
                raise ValueError(f"Invalid declaration for {name}")
            if name in signals and signals[name] != (code, width):
                raise ValueError(f"Duplicate signal path: {name}")
            signals[name] = (code, width)
    raise ValueError("Missing $enddefinitions")


def _frames(tokens: Iterator[str], widths: dict[str, int]) -> Iterator[tuple[int, dict]]:
    tick, pending, started = 0, {}, False
    for token in tokens:
        kind = token[0].lower()
        if kind == "#":
            new = int(token[1:])
            if new < tick:
                raise ValueError("Non-monotonic VCD timestamps")
            if new != tick and started:
                yield tick, pending
                pending = {}
            tick, started = new, True
        elif kind == "$":
            if token not in ("$dumpvars", "$dumpall", "$dumpon", "$dumpoff", "$end"):
                _block(tokens)
        elif kind in "rs":
            if next(tokens, None) is None:
                raise ValueError("Missing value identifier")
        else:
            if kind == "b":
                bits, code = token[1:].lower(), next(tokens, None)
            elif kind in "01xz":
                bits, code = kind, token[1:]
            else:
                raise ValueError(f"Unsupported VCD token: {token[:60]}")
            if not code or not bits:
                raise ValueError("Incomplete digital value")
            width = widths.get(code)
            if width is not None:
                if len(bits) > width or (kind == "b" and not _BITS.fullmatch(bits)):
                    raise ValueError(f"Invalid value at tick {tick}")
                if len(bits) < width:
                    bits = bits.rjust(width, bits[0] if bits[0] in "xz" else "0")
                pending[code] = bits
            started = True
    if not started:
        raise ValueError("No VCD samples")
    yield tick, pending


def _resolve(signals: dict, key: str) -> str:
    if key in signals:
        return key
    matches = []
    for name in signals:
        leaf = re.split(r"[./]", name)[-1]
        if key in (leaf, re.sub(r"\[\d+:\d+\]$", "", name), re.sub(r"\[\d+:\d+\]$", "", leaf)):
            matches.append(name)
    if len(matches) != 1:
        raise ValueError(f"Expected one signal for {key}, found {len(matches)}: {matches[:6]}")
    return matches[0]


def iter_vcd_samples(
    path: str | Path, signals: list[str]
) -> Iterator[tuple[int, dict[str, str | None]]]:
    """Yield settled tick and binary values keyed by requested names, including X/Z."""
    with Path(path).open(encoding="utf-8-sig") as stream:
        tokens = (token for line in stream for token in line.split())
        declarations, _ = _header(tokens)
        selected = {key: declarations[_resolve(declarations, key)] for key in signals}
        values = {}
        for tick, delta in _frames(tokens, dict(selected.values())):
            values.update(delta)
            yield tick, {key: values.get(code) for key, (code, _) in selected.items()}


def _select(a: argparse.Namespace, signals: dict) -> tuple[list, list, str | None]:
    names, tests = [], []

    def add(key: str) -> tuple[str, int]:
        name = _resolve(signals, key.strip())
        if name not in names:
            names.append(name)
        return signals[name]

    clock, clock_width = add(a.clock) if a.clock is not None else (None, 1)
    if clock_width != 1:
        raise ValueError("Clock must be one bit")
    if a.when is not None:
        for term in a.when.split(","):
            match = re.fullmatch(r"(rose|fell|changed|unknown)\((.+)\)", term.strip())
            if match:
                op, key = match.groups()
                code, width = add(key)
                if op in ("rose", "fell") and width != 1:
                    raise ValueError("Edges require one bit")
                tests.append((op, code, None))
            else:
                key, _, value = term.partition("=")
                code, width = add(key)
                number = int(value, 0)
                if number < 0 or number.bit_length() > width:
                    raise ValueError(f"Value out of range for {key}")
                tests.append(("eq", code, format(number, f"0{width}b")))
    if a.signals is not None:
        for key in a.signals.split(","):
            add(key)
    if not 1 <= len(names) <= 64:
        raise ValueError("Select 1 to 64 signals")
    return names, tests, clock


def _matches(tests: list, prev: dict, cur: dict) -> bool:
    for op, code, target in tests:
        new = cur.get(code)
        if new is None:
            return False
        if op == "eq":
            matched = new == target
        elif op == "unknown":
            matched = "x" in new or "z" in new
        elif op == "changed":
            old = prev.get(code)
            matched = old is not None and old != new
        elif op == "rose":
            matched = new == "1" and prev.get(code) == "0"
        else:
            matched = new == "0" and prev.get(code) == "1"
        if not matched:
            return False
    return True


def _window(a: argparse.Namespace, signals: dict, tokens: Iterator[str]) -> dict:
    names, tests, clock = _select(a, signals)
    widths = dict(signals[n] for n in names)
    values, prev = {}, {}
    history = deque(maxlen=a.before)
    needs_previous = any(op in ("changed", "rose", "fell") for op, _, _ in tests)
    rows = []
    count = 0
    hit = start = end = None

    def row(tick: int, state: dict) -> list:
        return [tick, *(state.get(signals[n][0]) for n in names)]

    for tick, delta in _frames(tokens, widths):
        if start is None:
            start = tick
            if a.at is not None and a.at < start:
                raise ValueError(f"Tick outside trace (before first tick {start})")
        end = tick
        if a.at is not None:
            if tick > a.at:
                break
            values.update(delta)
            continue
        edge = not clock or (values.get(clock), delta.get(clock)) == ("0", "1")
        if not edge:
            values.update(delta)
            continue
        state = values.copy() if a.pre else values
        values.update(delta)
        if hit is None:
            if _matches(tests, prev, state):
                count += 1
            if count == a.nth:
                hit = tick
                rows = list(history)
            else:
                if a.before:
                    history.append(row(tick, state))
                if needs_previous:
                    prev = state if a.pre else state.copy()
                continue
        rows.append(row(tick, state))
        if len(rows) == len(history) + 1 + a.after:
            break
    if a.at is not None:
        if not start <= a.at <= end:
            raise ValueError(f"Tick outside trace ({start}..{end})")
        hit, rows = a.at, [row(a.at, values)]
    return dict(
        columns=["tick", *names],
        rows=rows,
        hit_tick=hit,
        sample="pre" if a.pre else "settled",
        matched=hit is not None,
    )


def _summary(a: argparse.Namespace, signals: dict, tokens: Iterator[str]) -> dict:
    selected = [n for n in signals if a.match is None or a.match.casefold() in n.casefold()]
    page = selected[a.offset : a.offset + a.limit]
    data = dict(
        total=len(selected), offset=a.offset, truncated=a.offset + len(page) < len(selected)
    )
    if a.match is not None:
        return dict(data, columns=["name", "width"], rows=[[n, signals[n][1]] for n in page])
    widths = dict(signals.values())
    last, changes, unknown = {}, {}, {}
    start = None
    for tick, delta in _frames(tokens, widths):
        if start is None:
            start = tick
        for code, value in delta.items():
            if code in last and last[code] != value:
                changes[code] = changes.get(code, 0) + 1
            if "x" in value or "z" in value:
                unknown.setdefault(code, tick)
            last[code] = value
    rows = []
    for name in page:
        code, width = signals[name]
        rows.append([name, width, changes.get(code, 0), last.get(code), unknown.get(code)])
    return dict(
        data,
        start_tick=start,
        end_tick=tick,
        columns=["name", "width", "changes", "last", "first_xz_tick"],
        rows=rows,
    )


def inspect_vcd(args: list[str]) -> dict:
    """Return a bounded summary, signal page, snapshot or event window."""
    a = _parser().parse_args(args)
    query = any(x is not None for x in (a.clock, a.signals, a.when, a.at))
    if query and (a.offset or a.limit != 20):
        raise ValueError("Use --before and --after for event windows, not pagination")
    if (not query or a.at is not None) and (a.before != 4 or a.after != 4 or a.nth != 1):
        raise ValueError("Context and --nth require a window query")
    if (
        a.pre
        and not a.clock
        or a.nth < 1
        or min(a.before, a.after, a.offset) < 0
        or a.before + a.after > 200
        or not 1 <= a.limit <= 200
    ):
        raise ValueError(
            "Use --pre with --clock, positive --nth, limit 1..200 and up to 200 context samples"
        )
    if (
        query
        and a.match is not None
        or a.at is not None
        and (a.clock or a.when is not None or a.nth != 1)
    ):
        raise ValueError("Use --match alone or --at with --signals only")
    with a.file.open(encoding="utf-8-sig") as stream:
        tokens = (t for line in stream for t in line.split())
        try:
            signals, scale = _header(tokens)
        except IndexError as exc:
            raise ValueError("Malformed VCD declaration") from exc
        result = (_window if query else _summary)(a, signals, tokens)
        return dict(timescale=scale, **result)


def run(args: list[str]) -> None:
    """Render a single JSON response."""
    try:
        result = inspect_vcd(args)
    except (ValueError, OSError) as exc:
        print(json.dumps({"error": str(exc)}))
        raise SystemExit(2) from exc
    print(json.dumps(result, separators=(",", ":")))
