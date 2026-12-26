"""Short-lived loopback service for the interactive IO Explorer."""

import argparse
import json
import secrets
import subprocess
import threading
import time
import webbrowser
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

from . import iohtml, ioquery


class _Explorer(ThreadingHTTPServer):
    def __init__(self, opt: argparse.Namespace, part: str | None, report: Callable[[dict], dict]):
        self.catalog = ioquery.catalog()
        self.history = ioquery.cache_dir() / "last-device.txt"
        if part and part not in self.catalog["parts"]:
            raise ValueError(f"Unknown device: {part}")
        if not part:
            try:
                recent = self.history.read_text(encoding="utf-8").strip()
                if recent in self.catalog["parts"]:
                    part = recent
            except (OSError, UnicodeError):
                pass
        self.initial = part
        self.current = part
        self.refresh = opt.refresh
        self.opt = opt
        self.report = report
        self.prefix = "/" + secrets.token_urlsafe(24) + "/"
        self.lock = threading.Lock()
        self.jobs: dict[str, threading.Event] = {}
        self.jobs_lock = threading.Lock()
        self.exit_code = 0
        self.stopping = False
        self.touch()
        super().__init__(("127.0.0.1", 0), _Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.timeout = 0.5

    def touch(self) -> None:
        self.deadline = time.monotonic() + 150

    def load(self, part: str, refresh: bool) -> dict:
        ioquery.check_cancelled()
        data = ioquery.capabilities(part, refresh or self.refresh)
        ioquery.check_cancelled()
        self.refresh = False
        report = {}
        if part == self.initial or (not self.initial and not self.opt.project):
            try:
                report = self.report(data)
            except ValueError as exc:
                if self.opt.check or self.opt.port:
                    raise
                report = {"notice": str(exc)}
        ioquery.check_cancelled()
        if self.opt.check and report.get("ports") is not None:
            self.exit_code = int(any(p["status"] == "mismatch" for p in report["ports"]))
        self.current = part
        self.catalog["parts"][part]["cached"] = True
        try:
            self.history.write_text(part, encoding="utf-8")
        except OSError:
            pass
        return dict(data=data, report=report)


class _Handler(BaseHTTPRequestHandler):
    server: _Explorer
    timeout = 10

    def log_message(self, format: str, *args: object) -> None:
        pass

    def _send(self, status: int, body: dict | str) -> None:
        html = isinstance(body, str)
        raw = (body if html else json.dumps(body)).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8" if html else "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        try:
            self.wfile.write(raw)
        except ConnectionError:
            pass

    def do_GET(self) -> None:
        server = self.server
        if self.headers.get("Host") != server.host or self.path != server.prefix:
            self.send_error(404)
            return
        server.touch()
        self._send(200, iohtml.live(server.catalog, server.current, server.opt.dir))

    def do_POST(self) -> None:
        server = self.server
        if (
            self.headers.get("Host") != server.host
            or self.headers.get("Origin") != "http://" + server.host
            or not self.path.startswith(server.prefix)
        ):
            self.send_error(403)
            return
        route = self.path[len(server.prefix) :]
        if route in ("ping", "close", "quit"):
            server.touch()
            if route == "close":
                server.deadline = time.monotonic() + 15
            if route == "quit":
                server.stopping = True
            self._send(200, {})
            return
        action, _, encoded = route.partition("/")
        part = unquote(encoded)
        if action == "cancel":
            with server.jobs_lock:
                event = server.jobs.get(encoded)
                if event:
                    event.set()
            self._send(200, {"canceled": event is not None})
            return
        if action not in ("load", "refresh") or part not in server.catalog["parts"]:
            self._send(400, {"error": "Unknown device or action"})
            return
        job = self.headers.get("X-IO-Request") or secrets.token_hex(16)
        event = threading.Event()
        with server.jobs_lock:
            if job in server.jobs:
                self._send(409, {"error": "Duplicate request"})
                return
            server.jobs[job] = event
        token = ioquery.cancel_event.set(event)
        try:
            with server.lock:
                server.touch()
                result = server.load(part, action == "refresh")
        except InterruptedError:
            self._send(409, {"error": "Device load canceled", "canceled": True})
        except (ValueError, OSError, subprocess.TimeoutExpired, SystemExit) as exc:
            if server.opt.check:
                server.exit_code = 1
            self._send(500, {"error": str(exc)})
        else:
            self._send(200, result)
        finally:
            ioquery.cancel_event.reset(token)
            with server.jobs_lock:
                server.jobs.pop(job, None)


def serve(opt: argparse.Namespace, part: str | None, report: Callable[[dict], dict]) -> None:
    with _Explorer(opt, part, report) as server:
        url = f"http://{server.host}{server.prefix}"
        print(f"IO Explorer: {url}\nKeep this terminal open. Press Ctrl+C to stop.", flush=True)
        webbrowser.open(url)
        while server.lock.locked() or (not server.stopping and time.monotonic() < server.deadline):
            server.handle_request()
        if server.exit_code:
            raise SystemExit(server.exit_code)
