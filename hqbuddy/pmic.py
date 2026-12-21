"""XiST eval-board power management chip control (-pmic).

SCPI-like protocol over UART 115200:
  BOARD?        -> board id (e.g. IST176_80K256_0V85_0V75), used to find the COM port
  LOAD_CONFIG   -> JSON: ch_num/comment/sampleable/v_init/pow_chip/pow_chip_channel
  INST:SEL n    -> select channel
  SOUR:VOLT?    -> measure voltage (V)
  SOUR:CURR?    -> measure current (A)
  SOUR:VOLT <v> -> set voltage (guarded: v_init +/-10%, --force to override)
"""

import json
import sys
import time

BAUD = 115200
RESPONSE_WAIT = 0.4  # s, per command round-trip
PORT_RANGE = range(1, 33)
VOLT_TOL = 0.10  # allowed deviation from v_init (fraction)


def _open(port: str):
    import serial

    return serial.Serial(port, BAUD, timeout=1)


def find_port(explicit: str | None = None) -> str:
    """Scan COM ports for the PMIC board (answers BOARD?)."""
    ports = [explicit] if explicit else [f"COM{n}" for n in PORT_RANGE]
    for p in ports:
        try:
            s = _open(p)
        except Exception:
            continue
        try:
            if "IST" in _cmd(s, "BOARD?"):
                return p
        finally:
            s.close()
    return ""


def _cmd(s, cmd: str, wait: float = RESPONSE_WAIT) -> str:
    s.reset_input_buffer()
    s.write((cmd + "\n").encode())
    s.flush()
    time.sleep(wait)
    return s.read(8192).decode(errors="replace").strip()


class Pmic:
    def __init__(self, port: str | None = None):
        self.port = port or find_port()
        if not self.port:
            print(
                "Error: Power management chip not found (scanned BOARD? on COM1..32, no response); "
                "specify --port."
            )
            sys.exit(1)
        self.s = _open(self.port)
        time.sleep(0.3)
        self.board = _cmd(self.s, "BOARD?")
        self.config = None
        try:
            self.config = json.loads(_cmd(self.s, "LOAD_CONFIG", wait=1.0))
        except Exception:
            pass

    def close(self):
        self.s.close()

    def select(self, ch: int):
        _cmd(self.s, f"INST:SEL {ch}", wait=0.2)

    def volt(self) -> float:
        try:
            return float(_cmd(self.s, "SOUR:VOLT?"))
        except ValueError:
            return float("nan")

    def curr(self) -> float:
        try:
            return float(_cmd(self.s, "SOUR:CURR?"))
        except ValueError:
            return float("nan")

    def set_volt(self, ch: int, v: float) -> float:
        self.select(ch)
        _cmd(self.s, f"SOUR:VOLT {v:.4f}")
        return self.volt()


def _fmt_ch(cfg: dict | None, ch: int) -> str:
    if not cfg or ch >= cfg.get("ch_num", 0):
        return ""
    return cfg["comment"][ch]


def cmd_list(port: str | None) -> None:
    p = find_port(port)
    if not p:
        print("Error: Power management chip not found (BOARD? no response).")
        sys.exit(1)
    s = _open(p)
    try:
        board = _cmd(s, "BOARD?")
    finally:
        s.close()
    print(f"[OK] {p} @ {BAUD}: {board}")


def cmd_status(port: str | None) -> None:
    pm = Pmic(port)
    try:
        print(f"[i] {pm.port} @ {BAUD}: {pm.board}")
        cfg = pm.config
        if not cfg:
            print("Error: Failed to parse LOAD_CONFIG.")
            sys.exit(1)
        n = cfg["ch_num"]
        print(f"[i] {n} channels:")
        print("  ch  Name                Sampleable  Set V    Measured V  Measured A")
        for ch in range(n):
            pm.select(ch)
            v, i = pm.volt(), pm.curr()
            sampleable = cfg["sampleable"][ch] == "True"
            print(
                f"  {ch:<3} {cfg['comment'][ch]:<18} {'yes' if sampleable else 'no':<6}"
                f" {cfg['v_init'][ch]:>7.3f}  {v:>7.4f}  {i:>7.4f}"
            )
    finally:
        pm.close()


def cmd_set(ch: int, v: float, port: str | None, force: bool) -> None:
    pm = Pmic(port)
    try:
        cfg = pm.config
        if not cfg or not (0 <= ch < cfg["ch_num"]):
            print(f"Error: Channel out of range (0..{(cfg or {}).get('ch_num', '?')}).")
            sys.exit(1)
        v_init = float(cfg["v_init"][ch])
        lo, hi = v_init * (1 - VOLT_TOL), v_init * (1 + VOLT_TOL)
        if not force and not (lo <= v <= hi):
            print(
                f"Error: {v:.4f}V exceeds the safe limit {lo:.4f}~{hi:.4f}V"
                f"(v_init={v_init:.3f}V ±{int(VOLT_TOL * 100)}%);"
                f" add --force if you are sure."
            )
            sys.exit(1)
        cur = (pm.select(ch), pm.volt())[1]
        new = pm.set_volt(ch, v)
        i = pm.curr()
        if abs(new - v) > 0.02:
            print(f"Error: Readback {new:.4f}V deviates too much from target {v:.4f}V.")
            sys.exit(1)
        print(
            f"[OK] ch{ch}({cfg['comment'][ch]}): {cur:.4f} -> {new:.4f}V, measured current {i:.4f}A"
        )
    finally:
        pm.close()


def run_pmic(args: list) -> None:
    if not args or args[0] in ("-h", "--help", "help"):
        print(
            "Usage: hqbuddy -pmic <sub> [options]\n"
            "  list                     Scan COM ports for the power management chip\n"
            "  status [--port COMn]     List all channel voltages/currents\n"
            "  set <ch> <volt> [--port COMn] [--force]\n"
            "                           Set channel voltage (limit v_init±10%)"
        )
        sys.exit(0 if args else 1)
    sub, rest = args[0], args[1:]
    port = None
    if "--port" in rest:
        i = rest.index("--port")
        port = rest[i + 1]
        rest = rest[:i] + rest[i + 2 :]
    if sub == "list":
        cmd_list(port)
    elif sub == "status":
        cmd_status(port)
    elif sub == "set":
        if len(rest) < 2:
            print("Error: set requires <ch> <volt>.")
            sys.exit(1)
        cmd_set(int(rest[0]), float(rest[1]), port, "--force" in rest)
    else:
        print(f"Error: Unknown subcommand {sub} (run -pmic with no arguments for usage).")
        sys.exit(1)
