from hqbuddy.soc.uart import decode_uart_8n1


def _wave(data, bit=8680.555555555555, start=10000.0):
    ev = [(0.0, "1")]
    t = start
    lvl = "1"
    for b in data:
        if lvl != "0":
            ev.append((t, "0"))
            lvl = "0"
        for i in range(8):
            v = "1" if (b >> i) & 1 else "0"
            if v != lvl:
                ev.append((t + (1 + i) * bit, v))
                lvl = v
        if lvl != "1":
            ev.append((t + 9 * bit, "1"))
            lvl = "1"
        t += 10 * bit
    return ev, t


def test_uart_bytes_and_timestamps():
    ev, end = _wave([0x00, 0x55, 0xFF, 0x41])
    r = decode_uart_8n1(ev, baud=115200, start_ns=0, end_ns=end)
    assert r.ok
    assert list(r.bytes) == [0x00, 0x55, 0xFF, 0x41]
    assert r.text == "\x00U\ufffdA"
    assert len(r.frames) == 4
    assert r.frames[0].frame_error is False
    assert r.frames[1].start_ns > r.frames[0].start_ns


def test_uart_bad_stop_fails():
    bit = 8680.555555555555
    ev = [(0.0, "1"), (5000.0, "0")]
    # keep stop bit low
    ev.append((5000.0 + 9 * bit, "0"))
    ev.append((5000.0 + 10 * bit, "1"))
    r = decode_uart_8n1(ev, baud=115200, start_ns=0, end_ns=5000.0 + 11 * bit)
    assert not r.ok
    assert r.frame_errors == 1


def test_uart_xz_fails_and_expected_text_cannot_be_forged():
    ev, end = _wave([ord("O"), ord("K")])
    # prepend a fake log-like expected string is irrelevant: decoder only sees events
    ev = ev + [(end - 100.0, "x")]
    r = decode_uart_8n1(ev, baud=115200, start_ns=0, end_ns=end)
    assert not r.ok
    assert r.xz_events
