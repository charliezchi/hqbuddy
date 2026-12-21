# -*- coding: utf-8 -*-
"""8N1 UART waveform decoder for SoC simulation verification (R10/A19).

The decoder works purely from timestamped TX-line level events (``0``/``1``/
``x``/``z``), samples at the centre of each bit using the configured baud
rate, records frame errors and timestamps, and rejects X/Z levels.  Nothing
here inspects transcript text or expected strings, so a testbench/transcript
cannot forge a successful UART match by printing the expected text.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Optional


@dataclass
class UartFrame:
    start_ns: float
    end_ns: float
    byte: int
    stop_bit: str
    error: str = ""
    frame_error: bool = False
    bits: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "start_ns": self.start_ns,
            "end_ns": self.end_ns,
            "byte": self.byte,
            "hex": f"0x{self.byte:02x}",
            "stop_bit": self.stop_bit,
            "error": self.error,
            "frame_error": self.frame_error,
            "bits": self.bits,
        }


@dataclass
class UartDecodeResult:
    ok: bool
    baud: float
    bit_ns: float
    start_ns: float
    end_ns: float
    frames: list = field(default_factory=list)
    bytes: bytes = b""
    text: str = ""
    errors: list = field(default_factory=list)
    frame_errors: int = 0
    xz_events: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "baud": self.baud,
            "bit_ns": self.bit_ns,
            "start_ns": self.start_ns,
            "end_ns": self.end_ns,
            "bytes": list(self.bytes),
            "text": self.text,
            "frames": [f.to_dict() for f in self.frames],
            "errors": list(self.errors),
            "frame_errors": self.frame_errors,
            "xz_events": list(self.xz_events),
        }


def _norm_val(v) -> str:
    s = str(v).strip().lower()
    if s in ("1", "0", "x", "z"):
        return s
    if s in ("high", "h"):
        return "1"
    if s in ("low", "l"):
        return "0"
    # Some VCD-like values may be e.g. '01' — reject as multi-bit
    return "x"


def decode_uart_8n1(
    events: Iterable[tuple[float, str]],
    *,
    baud: float,
    start_ns: float = 0.0,
    end_ns: Optional[float] = None,
    require_idle_high: bool = True,
) -> UartDecodeResult:
    """Decode 8N1 frames from (time_ns, level) events.

    ``events`` must be timestamped non-decreasing.  The decoder ignores levels
    before ``start_ns`` (except using them to derive the level at start_ns),
    rejects X/Z at or after ``start_ns``, and marks truncated/trailing frames
    before ``end_ns`` as errors.
    """
    if baud is None or baud <= 0:
        raise ValueError("baud must be > 0")
    bit_ns = 1_000_000_000.0 / float(baud)
    raw = [(float(t), _norm_val(v)) for t, v in events]
    if not raw:
        res = UartDecodeResult(
            False, float(baud), bit_ns, start_ns, end_ns if end_ns is not None else start_ns
        )
        res.errors.append("no TX waveform events")
        return res
    # stable sort, collapse same timestamp to last value
    raw.sort(key=lambda x: x[0])
    times: list[float] = []
    vals: list[str] = []
    for t, v in raw:
        if times and abs(t - times[-1]) < 1e-9:
            vals[-1] = v
        else:
            times.append(t)
            vals.append(v)

    import bisect

    def level_at(t: float) -> str:
        idx = bisect.bisect_right(times, t + 1e-9) - 1
        if idx < 0:
            return vals[0]
        return vals[idx]

    res = UartDecodeResult(
        True, float(baud), bit_ns, float(start_ns), end_ns if end_ns is not None else times[-1]
    )
    # X/Z events after start_ns are always fatal
    for t, v in zip(times, vals):
        if t + 1e-9 >= start_ns and v in ("x", "z"):
            res.xz_events.append({"time_ns": t, "value": v})
    if res.xz_events:
        res.ok = False
        res.errors.append(
            f"X/Z detected on TX line ({len(res.xz_events)} occurrences, first at t={res.xz_events[0]['time_ns']:.1f}ns)"
        )

    cur = level_at(start_ns)
    if require_idle_high and cur != "1":
        if cur in ("x", "z"):
            res.errors.append(f"TX is {cur.upper()} at start (idle state must be 1)")
        else:
            res.errors.append("TX is 0 at start (idle state must be 1)")
        res.ok = False

    # Build ordered falling-edge candidates strictly after start_ns
    edges: list[float] = []
    prev = cur
    for t, v in zip(times, vals):
        if t <= start_ns + 1e-9:
            prev = v
            continue
        if prev == "1" and v == "0":
            edges.append(t)
        prev = v
    # A transition to 0 from unknown state is already covered by X/Z error.
    cursor = float(start_ns)
    decoded = bytearray()
    frames: list[UartFrame] = []
    # Allow ~2% bit-period tolerance so an approximate synthetic/baud clock
    # does not shift the next frame's start edge into the previous frame.
    tol = max(1e-3, bit_ns * 0.02)
    for idx, t_start in enumerate(edges):
        if t_start < cursor - tol:
            continue
        frame_end = t_start + 10.0 * bit_ns
        if res.end_ns is not None and frame_end > res.end_ns + tol:
            res.errors.append(
                f"incomplete UART frame (start t={t_start:.1f}ns, needs to reach t={frame_end:.1f}ns > simulation end {res.end_ns:.1f}ns)"
            )
            res.ok = False
            break
        # sample bits
        start_sample = level_at(t_start + 0.5 * bit_ns)
        bits = []
        bad = ""
        if start_sample != "0":
            bad = f"start bit sampled as {start_sample}"
        for bi in range(8):
            v = level_at(t_start + (1.5 + bi) * bit_ns)
            bits.append(v)
        stop = level_at(t_start + 9.5 * bit_ns)
        byte_val = 0
        for bi, v in enumerate(bits):
            if v == "1":
                byte_val |= 1 << bi
            elif v != "0":
                bad = bad or f"data bit D{bi} is {v}"
        frame_err = False
        if stop != "1":
            frame_err = True
            bad = bad or (
                f"stop bit is {stop} (frame error)" if stop == "0" else f"stop bit is {stop}"
            )
        fr = UartFrame(
            t_start, frame_end, byte_val, stop, error=bad, frame_error=frame_err, bits=bits
        )
        frames.append(fr)
        if bad:
            res.ok = False
            res.frame_errors += 1
            res.errors.append(f"t={t_start:.1f}ns frame error: {bad} (data=0x{byte_val:02x})")
        else:
            decoded.append(byte_val)
        cursor = frame_end
    res.frames = frames
    res.bytes = bytes(decoded)
    res.text = res.bytes.decode("utf-8", errors="replace")
    if res.xz_events:
        res.ok = False
    return res
