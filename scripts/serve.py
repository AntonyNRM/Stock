"""Live dashboard: keeps analysing in the background and serves the page.

Start:  python scripts/serve.py            then open http://localhost:8000
Options: --port 8000  --host 0.0.0.0 (to open from your phone on the same Wi-Fi)  --offline

The loop runs every 5 minutes while markets are open and every 30 minutes when closed
(change in config/settings.yaml -> server). News refreshes every 15 minutes.
PAPER MODE: never places orders.
"""
from __future__ import annotations

import json
import logging
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trader.config import ROOT, load_settings  # noqa: E402
from trader.dashboard.render import page  # noqa: E402
from trader.pipeline import Pipeline, market_status, now_ist  # noqa: E402

OUT = ROOT / "data" / "output"
LOGS = ROOT / "logs"


def arg(name: str, default: str) -> str:
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.payload: dict | None = None
        self.payload_json = b"{}"
        self.status = {"state": "starting", "last_update": None, "last_update_ts": None,
                       "next_update_ts": None, "last_error": None, "market": market_status()}
        self.wake = threading.Event()
        latest = OUT / "signals_latest.json"
        if latest.exists():                      # show the last result immediately after a restart
            try:
                self.set_payload(json.loads(latest.read_text()))
            except Exception:
                pass

    def set_payload(self, p: dict) -> None:
        data = json.dumps(p, default=str).encode()
        with self.lock:
            self.payload, self.payload_json = p, data
            self.status["last_update"] = p.get("generated")
            self.status["last_update_ts"] = p.get("generated_ts")


def loop(state: State, settings: dict, offline: bool, log) -> None:
    srv = settings.get("server", {})
    pipe = Pipeline(settings, offline=offline, log=log)
    failures = 0
    while True:
        state.status["state"] = "updating"
        try:
            payload = pipe.run_cycle()
            OUT.mkdir(parents=True, exist_ok=True)
            (OUT / "signals_latest.json").write_text(json.dumps(payload, default=str))
            state.set_payload(payload)
            state.status["last_error"] = None
            state.status["state"] = "live"
            failures = 0
        except Exception as e:
            failures += 1
            state.status["last_error"] = f"{now_ist():%I:%M %p}: {e}"
            state.status["state"] = "error"
            log(f"Cycle failed: {e}\n{traceback.format_exc()}")
        mk = market_status()
        state.status["market"] = mk
        minutes = float(srv.get("refresh_minutes_open", 5) if mk["any_open"] else srv.get("refresh_minutes_closed", 30))
        if failures:
            minutes = min(minutes, 2 * failures)      # retry sooner after an error
        state.status["next_update_ts"] = time.time() + minutes * 60
        state.wake.wait(minutes * 60)
        state.wake.clear()


def make_handler(state: State):
    html = page().encode()

    class H(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                self._send(200, html, "text/html; charset=utf-8")
            elif self.path.startswith("/api/signals"):
                with state.lock:
                    body = state.payload_json
                self._send(200, body, "application/json")
            elif self.path.startswith("/api/status"):
                self._send(200, json.dumps(state.status, default=str).encode(), "application/json")
            else:
                self._send(404, b"not found", "text/plain")

        def do_POST(self):
            if self.path.startswith("/api/refresh"):
                state.wake.set()
                self._send(200, b'{"ok":true}', "application/json")
            else:
                self._send(404, b"not found", "text/plain")

        def log_message(self, *a):   # keep the console quiet
            pass

    return H


def main() -> int:
    settings = load_settings()
    srv = settings.get("server", {})
    host = arg("--host", srv.get("host", "127.0.0.1"))
    port = int(arg("--port", str(srv.get("port", 8000))))
    LOGS.mkdir(exist_ok=True)
    logging.basicConfig(filename=LOGS / "server.log", level=logging.INFO,
                        format="%(asctime)s %(message)s")

    def log(msg: str) -> None:
        line = f"[{now_ist():%H:%M:%S}] {msg}"
        print(line, flush=True)
        logging.info(msg)

    state = State()
    threading.Thread(target=loop, args=(state, settings, "--offline" in sys.argv, log), daemon=True).start()
    server = ThreadingHTTPServer((host, port), make_handler(state))
    log(f"Dashboard running at http://{'localhost' if host == '127.0.0.1' else host}:{port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log("Stopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
