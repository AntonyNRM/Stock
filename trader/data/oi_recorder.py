"""Records open interest (OI) and the put-call ratio beside each trade, for later study only.

Nothing here is read by the signals, Auto buy or the exits (23 Dec 2026): the aim is to collect one or two weeks
of data and then check whether OI would have kept us out of losing trades.

Tables in data/market.db
  trade_oi  one row per trade: which contract and which near-month future to look up in oi_bars
  oi_bars   5-minute OI history from Angel One, for the traded contract and its underlying's near-month future
  pcr_marks put-call ratio by underlying (Angel lists it under the future's symbol): indices + names traded today

Kept out of the way of the live scan: its own thread, one request every `gap` seconds, none while a scan is
running, and a long pause when Angel says the access rate is exceeded.
"""
from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from trader.data.candles import _rate_wait
from trader.universe import _parse_expiry

IST = timezone(timedelta(hours=5, minutes=30))
FUTURE_TYPES = {"FUTSTK", "FUTIDX", "FUTCOM"}
INDEX_NAMES = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX", "BANKEX"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS trade_oi (trade_id TEXT PRIMARY KEY, day TEXT, symbol TEXT, name TEXT, exchange TEXT,
    token TEXT, fut_exchange TEXT, fut_token TEXT, fut_symbol TEXT);
CREATE TABLE IF NOT EXISTS oi_bars (exchange TEXT, token TEXT, ts REAL, oi REAL, PRIMARY KEY (exchange, token, ts));
CREATE TABLE IF NOT EXISTS pcr_marks (name TEXT, ts REAL, fut_symbol TEXT, pcr REAL, PRIMARY KEY (name, ts));
"""


def near_futures(instruments: list[dict], today) -> dict[str, dict]:
    """{underlying name: its nearest future that has not expired}."""
    out: dict[str, dict] = {}
    for i in instruments:
        if i.get("exch_seg") not in ("NFO", "BFO", "MCX") or (i.get("instrumenttype") or "").upper() not in FUTURE_TYPES:
            continue
        exp, name = _parse_expiry(i.get("expiry", "")), str(i.get("name") or "").upper()
        if not name or not exp or exp < today:
            continue
        if name not in out or exp < out[name]["expiry"]:
            out[name] = {"exchange": i["exch_seg"], "token": str(i["token"]), "symbol": i.get("symbol"), "expiry": exp}
    return out


def name_of(symbol: str, names) -> str | None:
    """'NIFTY24DEC26000PE' -> 'NIFTY', 'RELIANCE-EQ' -> 'RELIANCE' (only names that have a future)."""
    s = str(symbol or "").upper()
    base = s.rsplit("-", 1)[0] if s.endswith(("-EQ", "-BE")) else s
    if base in names:
        return base
    hits = [n for n in names if s.startswith(n) and s[len(n):len(n) + 1].isdigit()]
    return max(hits, key=len) if hits else None


def parse_oi(rows) -> list[tuple[float, float]]:
    out = []
    for r in rows or []:
        try:
            when, oi = (r["time"], r["oi"]) if isinstance(r, dict) else (r[0], r[1])
            d = datetime.fromisoformat(str(when))
            out.append(((d if d.tzinfo else d.replace(tzinfo=IST)).timestamp(), float(oi)))
        except (KeyError, IndexError, TypeError, ValueError):
            continue
    return out


def _ts(text) -> float | None:
    try:
        return datetime.strptime(str(text)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=IST).timestamp()
    except ValueError:
        return None


class OIRecorder:
    def __init__(self, path: str | Path, get_client: Callable, get_trades: Callable[[], list[dict]],
                 get_instruments: Callable[[], list[dict]], ex_open: Callable[[str], bool],
                 busy: Callable[[], bool] = lambda: False, minutes: float = 5, gap: float = 2.0, log=print):
        self.get_client, self.get_trades, self.get_instruments = get_client, get_trades, get_instruments
        self.ex_open, self.busy, self.every, self.gap, self.log = ex_open, busy, minutes * 60, gap, log
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        # its own connection, opened for short writes only, so the trade monitor never waits for a request here
        self.con = sqlite3.connect(path, check_same_thread=False)
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.executescript(SCHEMA)
        self.futures: dict[str, dict] = {}
        self._futures_day = None
        self._next: dict = {}           # key -> earliest next request
        self._ok: dict = {}             # key -> last successful request
        self._fails: dict = {}
        self._open_seen: dict[str, float] = {}
        self._linked: set[str] = set()
        self.paused_until = 0.0

    # ---- what to record --------------------------------------------------------------------
    def _load_futures(self, now: datetime) -> None:
        if self._futures_day != now.date():
            self.futures = near_futures(self.get_instruments() or [], now.date())
            self._futures_day = now.date() if self.futures else None

    def _link(self, t: dict) -> list[tuple[str, str]]:
        """Remember which contracts belong to this trade; returns the (exchange, token) pairs to record."""
        name = name_of(t.get("symbol"), self.futures)
        fut = self.futures.get(name) or {}
        ex, tok = t["exchange"], str(t["token"])
        if t["id"] not in self._linked:
            with self.con:
                # IGNORE: a trade kept past the monthly expiry stays linked to the future it started with
                self.con.execute("INSERT OR IGNORE INTO trade_oi VALUES (?,?,?,?,?,?,?,?,?)",
                                 (t["id"], str(t.get("created") or "")[:10], t.get("symbol"), name, ex, tok,
                                  fut.get("exchange"), fut.get("token"), fut.get("symbol")))
            self._linked.add(t["id"])
        keys = [(ex, tok)] if ex in ("NFO", "BFO", "MCX") else []       # shares have no OI of their own
        if fut:
            keys.append((fut["exchange"], fut["token"]))
        return keys

    def _due(self, now: datetime) -> list[tuple[str, str]]:
        day, ts = now.strftime("%Y-%m-%d"), now.timestamp()
        until: dict[tuple, float] = {}
        for t in self.get_trades():
            is_open = t.get("state") in ("OPEN", "EXITING")
            closed_today = t.get("state") == "CLOSED" and str(t.get("closed") or "").startswith(day)
            if not (is_open or closed_today) or not t.get("token") or not t.get("exchange"):
                continue
            # keep going for 30 minutes after the exit, to see what OI did next
            end = float("inf") if is_open else (_ts(t["closed"]) or 0) + 1800
            for k in self._link(t):
                until[k] = max(until.get(k, 0), end)
        out = []
        for k, end in until.items():
            ok = self._ok.get(k, 0)
            if self.ex_open(k[0]):
                self._open_seen[k[0]] = ts
            elif ok > self._open_seen.get(k[0], 0):
                continue                                    # exchange closed and the day is already complete
            if ts >= self._next.get(k, 0) and ok < end:
                out.append(k)
        return out

    # ---- requests --------------------------------------------------------------------------
    def _ask(self, key, fn, now_ts: float):
        """Run one request with the bookkeeping. Returns the data, or None if it failed."""
        try:
            data = fn()
        except Exception as e:
            n = self._fails[key] = self._fails.get(key, 0) + 1
            self._next[key] = now_ts + min(3600, self.every * 2 ** n)
            if "access rate" in str(e).lower():
                self.paused_until = now_ts + 900
            if n == 1:
                self.log(f"OI recorder: {key} failed: {e}")
            return None
        self._fails.pop(key, None)
        self._ok[key], self._next[key] = now_ts, now_ts + self.every
        return data

    def run_once(self, now: datetime | None = None) -> int:
        """One pass; returns how many requests were made."""
        now = now or datetime.now(IST)
        ts, client = now.timestamp(), self.get_client()
        start = now.replace(hour=9, minute=0, second=0, microsecond=0)
        if client is None or self.busy() or ts < self.paused_until or now < start:
            return 0
        self._load_futures(now)
        keys, made = self._due(now), 0
        if self.ex_open("NSE") and ts >= self._next.get("pcr", 0):
            keys.insert(0, "pcr")
        for k in keys:
            if made:
                time.sleep(self.gap)
            if self.busy() or ts < self.paused_until:
                break                                       # the live scan goes first; carry on next time
            made += 1
            if k == "pcr":
                rows = self._ask(k, client.put_call_ratio, ts)
                self._save_pcr(rows, ts)
                continue
            _rate_wait(0.34)                                # shares Angel's 3-a-second limit with the candles
            rows = self._ask(k, lambda: client.oi_history(k[0], k[1], "FIVE_MINUTE", start, now), ts)
            bars = parse_oi(rows)
            if bars:
                with self.con:
                    self.con.executemany("INSERT OR REPLACE INTO oi_bars VALUES (?,?,?,?)", [(*k, b, oi) for b, oi in bars])
        return made

    def _save_pcr(self, rows, ts: float) -> None:
        with_trades = {r[0] for r in self.con.execute(
            "SELECT DISTINCT name FROM trade_oi WHERE name IS NOT NULL AND day >= date('now', '-7 day')")}
        keep, out = INDEX_NAMES | with_trades, []
        for r in rows or []:
            try:
                name = name_of(r["tradingSymbol"], self.futures)
                if name in keep and r["tradingSymbol"] == self.futures[name]["symbol"]:
                    out.append((name, ts, r["tradingSymbol"], float(r["pcr"])))
            except (KeyError, TypeError, ValueError):
                continue
        if out:
            with self.con:
                self.con.executemany("INSERT OR REPLACE INTO pcr_marks VALUES (?,?,?,?)", out)

    def summary(self) -> str:
        t, b, p = (self.con.execute(f"SELECT COUNT(*) FROM {x}").fetchone()[0] for x in ("trade_oi", "oi_bars", "pcr_marks"))
        return f"{t} trades linked, {b} OI readings, {p} put-call readings saved"

    def loop(self) -> None:
        said = 0.0
        while True:
            time.sleep(30)
            try:
                if self.run_once() and time.time() - said > 3600:
                    said = time.time()
                    self.log(f"OI recorder: {self.summary()}")
            except Exception as e:                          # a record, never a reason to disturb trading
                self.log(f"OI recorder: {e}")
                time.sleep(300)
