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
import secrets
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trader.ai.analyst import Analyst  # noqa: E402
from trader.config import ROOT, load_settings  # noqa: E402
from trader.dashboard.render import page  # noqa: E402
from trader.pipeline import Pipeline, market_status, now_ist  # noqa: E402
from trader.sectors.engine import SectorEngine  # noqa: E402
from trader.trading.manager import TradeManager  # noqa: E402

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
        self.analysis_json = b"null"
        self.analysis_status = {"state": "starting", "last_error": None, "next_ts": None}
        self.analysis_wake = threading.Event()
        al = ROOT / "data" / "analysis" / "sectors_latest.json"
        if al.exists():
            self.analysis_json = al.read_bytes()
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


def seconds_to_next_open(t=None) -> float:
    """Seconds until the next market open (MCX 9:00 or NSE 9:15, Mon-Fri) from t (IST)."""
    from datetime import timedelta, time as dtime
    t = t or now_ist()
    for d in range(0, 8):
        day = (t + timedelta(days=d)).date()
        if day.weekday() >= 5:
            continue
        for hh, mm in ((9, 0), (9, 15)):
            at = t.replace(year=day.year, month=day.month, day=day.day, hour=hh, minute=mm, second=0, microsecond=0)
            if at > t:
                return (at - t).total_seconds()
    return 3600.0


def loop(state: State, settings: dict, pipe: Pipeline, log) -> None:
    srv = settings.get("server", {})
    state.pipe = pipe                                 # lets /api/status show the scan's progress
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
        secs = minutes * 60
        if not mk["any_open"]:
            # don't sleep past the opening bell: wake 30 s after MCX (9:00) / NSE (9:15) opens
            secs = min(secs, max(5.0, seconds_to_next_open() + 30))
        state.status["next_update_ts"] = time.time() + secs
        end, last = time.time() + secs, time.time()
        while time.time() < end:
            if state.wake.wait(min(20.0, max(0.5, end - time.time()))):
                break
            if time.time() - last > 90:            # the clock jumped: the Mac was asleep. Scan again right away.
                log(f"Woke after {time.time() - last:.0f}s asleep: starting a fresh scan now")
                break
            last = time.time()
        state.wake.clear()


def analysis_loop(state: State, settings: dict, eng: SectorEngine, log) -> None:
    """Sector analysis (Analysis tab). Slow-moving, so it runs every few hours."""
    cfg = settings.get("analysis", {}) or {}
    time.sleep(20)                                   # let the first trading cycle start first
    while True:
        state.analysis_status["state"] = "updating"
        try:
            p = state.payload or {}
            held = [h["key"] for h in (p.get("recommendations") or {}).get("holdings", [])]
            if not held:
                held = [str(h.get("tradingsymbol", "")).replace("-EQ", "").replace("-BE", "")
                        for h in (eng.cache.get("holdings_latest") or [])]
            res = eng.run(holdings=[h for h in held if h])
            data = json.dumps(res, default=str).encode()
            with state.lock:
                state.analysis_json = data
            state.analysis_status.update(state="live", last_error=None)
            log(f"Sector analysis done in {res['seconds']}s (news archive: {res['archive'].get('articles', 0)} articles)")
            left = res["archive"].get("backfill_left", 0)
        except Exception as e:
            left = 0
            state.analysis_status.update(state="error", last_error=f"{now_ist():%I:%M %p}: {e}")
            log(f"Sector analysis failed: {e}\n{traceback.format_exc()}")
        wait = 600 if left else 3600 * float(cfg.get("refresh_hours", 6))
        state.analysis_status["next_ts"] = time.time() + wait
        state.analysis_wake.wait(wait)
        state.analysis_wake.clear()


def monitor(tm: TradeManager, settings: dict, log) -> None:
    every = float((settings.get("trading") or {}).get("monitor_seconds", 3))
    while True:
        try:
            tm.tick()
        except Exception as e:
            tm.last_tick_error = str(e)
            log(f"Monitor error: {e}")
        time.sleep(every)


def oi_recorder(state: State, settings: dict, pipe: Pipeline, tm: TradeManager, ex_open, log):
    """Saves open interest and the put-call ratio beside each trade. Study data only: nothing reads it to pick trades."""
    from trader.data.instruments import load_instruments
    from trader.data.oi_recorder import OIRecorder

    def trades():
        with tm.lock:
            return [{k: t.get(k) for k in ("id", "state", "created", "closed", "symbol", "exchange", "token")}
                    for t in tm.state["trades"]]
    db = (settings.get("database") or {}).get("path", "data/market.db")
    return OIRecorder(ROOT / db, lambda: pipe.client, trades,
                      lambda: load_instruments(pipe.cache, settings["cache"]["instruments_max_age_hours"]), ex_open,
                      busy=lambda: state.status["state"] in ("starting", "updating"),
                      minutes=float((settings.get("oi_recorder") or {}).get("minutes", 5)), log=log)


def make_handler(state: State, tm: TradeManager, token: str, allow_orders: bool):
    html = page(token=token).encode()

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
            elif self.path.startswith("/api/analysis"):
                with state.lock:
                    body = state.analysis_json
                self._send(200, b'{"status":' + json.dumps(state.analysis_status).encode() + b',"data":' + body + b'}',
                           "application/json")
            elif self.path.startswith("/api/status"):
                st = dict(state.status, market=market_status(),
                          progress=getattr(getattr(state, "pipe", None), "progress", None) if state.status.get("state") == "updating" else None)       # market open/closed as of NOW, not the last scan
                self._send(200, json.dumps(st, default=str).encode(), "application/json")
            elif self.path.startswith("/api/live"):
                lq = getattr(state, "live", None)
                self._send(200, json.dumps(lq.snapshot() if lq else {"quotes": {}}, default=str).encode(), "application/json")
            elif self.path.startswith("/api/estimates"):
                self._send(200, json.dumps(tm.live_estimates(), default=str).encode(), "application/json")
            elif self.path.startswith("/api/trades"):
                self._send(200, json.dumps(tm.snapshot(), default=str).encode(), "application/json")
            elif self.path.startswith("/api/chart"):
                from urllib.parse import parse_qs, urlparse
                q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
                res = tm.chart_view(q["ex"], q["token"]) if q.get("token") else {"list": tm.chart_list()}
                self._send(200, json.dumps(res, default=str).encode(), "application/json")
            elif self.path.startswith("/api/decisions"):
                from urllib.parse import parse_qs, urlparse
                q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
                rows = tm.dlog.read(q.get("day"), q.get("trade"), q.get("symbol"),
                                    q["kind"].split(",") if q.get("kind") else None, int(q.get("limit") or 3000))
                self._send(200, json.dumps({"days": tm.dlog.days()[:60], "rows": rows}, default=str).encode(), "application/json")
            elif self.path.startswith("/api/journal.csv"):
                body = tm.journal.read_bytes() if tm.journal.exists() else b"no trades yet\n"
                self.send_response(200)
                self.send_header("Content-Type", "text/csv")
                self.send_header("Content-Disposition", "attachment; filename=trade_journal.csv")
                self.end_headers()
                self.wfile.write(body)
            else:
                self._send(404, b"not found", "text/plain")

        def do_POST(self):
            # Custom header + random token: blocks other websites from sending orders via your browser.
            if self.headers.get("X-Token") != token:
                return self._send(403, b'{"error":"bad token - reload the page"}', "application/json")
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
            except Exception:
                return self._send(400, b'{"error":"bad request"}', "application/json")
            try:
                if self.path.startswith("/api/refresh"):
                    state.wake.set()
                    res = {"ok": True}
                elif self.path.startswith("/api/analysis/refresh"):
                    state.analysis_wake.set()
                    res = {"ok": True}
                elif self.path.startswith("/api/ask"):
                    res = tm.ask(body.get("question", ""), body.get("history") or [])
                elif not allow_orders:
                    raise ValueError("Orders are disabled when the dashboard is opened from another device")
                elif self.path.startswith("/api/order"):
                    res = tm.place(body)
                elif self.path.startswith("/api/trade/exit"):
                    res = tm.exit(body["id"], body.get("reason") or "manual exit")
                elif self.path.startswith("/api/trade/update"):
                    res = tm.update(body["id"], body.get("fields") or {})
                elif self.path.startswith("/api/kill"):
                    res = {"ok": True, "report": tm.set_kill(bool(body.get("on")))}
                elif self.path.startswith("/api/bestbuy"):
                    res = (tm.best_schedule(body["schedule"]) if "schedule" in body else
                           tm.set_min_sure(body.get("mode", "paper"), body["min_sure"]) if "min_sure" in body else
                           tm.set_min_conf(body.get("mode", "paper"), body["min_conf"]) if "min_conf" in body else
                           tm.set_thin_rest(body.get("mode", "paper"), body["thin_rest"]) if "thin_rest" in body else tm.best_buy(body))
                elif self.path.startswith("/api/scalp"):
                    res = tm.scalp_set(body)
                elif self.path.startswith("/api/autotrade"):
                    res = tm.autotrade(body)
                elif self.path.startswith("/api/switches"):
                    if "ai_engine" in body:
                        tm.analyst.set_engine(body["ai_engine"])
                    res = tm.set_switches({k: body[k] for k in ("allow_live", "ai_on", "rules", "claude", "paper_reset") if k in body})
                elif self.path.startswith("/api/ai/balance"):
                    res = tm.analyst.set_balance(body.get("balance_usd"), body.get("daily_budget_usd"))
                else:
                    return self._send(404, b"not found", "text/plain")
                self._send(200, json.dumps(res, default=str).encode(), "application/json")
            except Exception as e:
                self._send(400, json.dumps({"error": str(e)}).encode(), "application/json")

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
    claude = Analyst(settings, log=log)
    log(f"Claude analyst: {'ON (' + claude.model + ')' if claude.enabled else 'off (no ANTHROPIC_API_KEY)'}")
    # Claude or the local engine (Ollama + FinBERT + Chronos), switched from the top bar
    from trader.ai.local import AIRouter, LocalAnalyst
    pipe_ref = {}
    (ROOT / "logs").mkdir(exist_ok=True)
    settings.setdefault("local_ai", {}).setdefault("log_dir", str(ROOT / "logs"))
    local = LocalAnalyst(settings, get_client=lambda: pipe_ref["p"].client if "p" in pipe_ref else None, log=log) \
        if (settings.get("local_ai") or {}).get("enabled", True) else None
    analyst = AIRouter(claude, local, ROOT / "data" / "ai_engine.json", log=log)
    log(f"AI engine: {analyst.engine}")
    pipe = Pipeline(settings, offline="--offline" in sys.argv, log=log, analyst=analyst)
    pipe_ref["p"] = pipe
    eng = SectorEngine(settings, ROOT, pipe.cache, analyst=analyst, log=log)
    pipe.archive = eng.archive                   # every article the dashboard reads is archived
    tm = TradeManager(settings, ROOT / "data" / "trades", lambda: pipe.client, lambda: state.payload, analyst, log)
    from trader.ai.memory import Memory
    tm.memory = Memory(ROOT, settings.get("ai_memory") or {}, log=log) if (settings.get("ai_memory") or {}).get("enabled", True) else None
    if local is not None:
        from trader.ai import playbook
        def _pb():
            try:
                local.playbook = playbook.build(settings, tm.memory, tm.lessons_text())
            except Exception as e:
                log(f"playbook: {e}")
        _pb()
        tm.playbook_refresh = _pb                # rebuilt after each loss review, so the AI sees its new lessons
    threading.Thread(target=loop, args=(state, settings, pipe, log), daemon=True).start()
    if not pipe.offline:
        threading.Thread(target=analysis_loop, args=(state, settings, eng, log), daemon=True).start()
    if not pipe.offline:
        from trader.news.live import LiveNews
        names = lambda: {r["key"]: r.get("name") or r["key"]
                         for r in ((state.payload or {}).get("recommendations") or {}).get("all", [])}
        live = LiveNews(settings, lambda: tm.snapshot()["open"], names, db=pipe.db, on_breaking=tm.on_breaking, log=log)
        tm.live = live
        threading.Thread(target=live.loop, daemon=True).start()
    threading.Thread(target=monitor, args=(tm, settings, log), daemon=True).start()
    from trader.data.livequotes import LiveQuotes, tokens_from_payload

    def live_tokens():
        extra = [("NSE", "99926000"), ("NSE", "99926017")]                 # Nifty 50, India VIX
        extra += [(t["exchange"], t["token"]) for t in tm.snapshot()["open"]]
        return tokens_from_payload(state.payload, extra)

    def ex_open(ex):
        m = market_status()
        return m["mcx_open"] if ex == "MCX" else m["nse_open"]
    lq_cfg = settings.get("live_quotes") or {}
    def priority():
        snap = tm.snapshot()
        return [("NSE", "99926000")] + [(t["exchange"], t["token"]) for t in snap["open"]]
    lq = LiveQuotes(lambda: pipe.client, live_tokens, ex_open, float(lq_cfg.get("seconds", 3)),
                    float(lq_cfg.get("closed_seconds", 300)), log=log, get_priority=priority)
    state.live = lq
    tm.feed = lq                                   # the trade monitor reads the same prices: no extra requests
    if not pipe.offline:
        threading.Thread(target=lq.loop, daemon=True).start()
        if lq_cfg.get("stream", True):             # Angel WebSocket: every tick, no request limits
            from trader.data.stream import AngelStream
            def stream_log(m):
                log(m)
                tm.dlog.write("FEED", f"live stream: {m}"[:300], None)
            st = AngelStream(lambda: pipe.client, live_tokens, lq, log=stream_log)
            threading.Thread(target=st.loop, daemon=True).start()
    if not pipe.offline and (settings.get("oi_recorder") or {}).get("enabled", True):
        try:
            rec = oi_recorder(state, settings, pipe, tm, ex_open, log)
            threading.Thread(target=rec.loop, daemon=True).start()
        except Exception as e:                     # a record, never a reason not to start
            log(f"OI recorder unavailable: {e}")
    # page token survives restarts (./update.sh), so an open browser tab keeps working; kept out of git in data/
    tok_file = Path(tm.dir) / ".page_token"
    try:
        token = tok_file.read_text().strip() if tok_file.exists() else ""
    except OSError:
        token = ""
    if len(token) < 32:
        token = secrets.token_hex(16)
        try:
            tok_file.write_text(token)
            tok_file.chmod(0o600)
        except OSError:
            pass
    allow_orders = host in ("127.0.0.1", "localhost") or bool((settings.get("trading") or {}).get("allow_remote_orders"))
    server = ThreadingHTTPServer((host, port), make_handler(state, tm, token, allow_orders))
    log(f"Dashboard running at http://{'localhost' if host == '127.0.0.1' else host}:{port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log("Stopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
