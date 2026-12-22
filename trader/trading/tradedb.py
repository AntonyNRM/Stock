"""Trade history in the market database (data/market.db, SQLite; plain tables, easy to move to PostgreSQL later).

Tables
  trade_marks   one row per open trade per minute: price, bid/ask, P&L %, net ₹ (the path each trade took)
  trades_closed one row per closed trade: entry/exit, best % reached (peak), what it kept, exit reason, liquidity

The profit lock (manager._profit_lock) learns from trades_closed: how far trades of each kind usually run before
they turn, so exits take a decent profit instead of waiting for a fixed rupee amount (22 Dec, Antony).
"""
from __future__ import annotations

import json
import sqlite3
import statistics
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS trade_marks (trade_id TEXT, ts REAL, ltp REAL, bid REAL, ask REAL, pnl_pct REAL,
    net REAL, PRIMARY KEY (trade_id, ts));
CREATE TABLE IF NOT EXISTS trades_closed (trade_id TEXT PRIMARY KEY, day TEXT, symbol TEXT, kind TEXT, side TEXT,
    mode TEXT, source TEXT, exchange TEXT, qty REAL, entry REAL, exit REAL, peak_pct REAL, pnl_pct REAL, net REAL,
    charges REAL, liquidity INTEGER, sure REAL, confidence REAL, opened TEXT, closed TEXT, exit_reason TEXT, raw TEXT);
CREATE INDEX IF NOT EXISTS ix_closed_kind ON trades_closed(kind, day);
"""


def source_of(t: dict) -> str:
    b = str(t.get("bot") or "")
    if t.get("scalp") or b.startswith("scalp:"):
        return "scalp"
    if b.startswith("best:"):
        return "auto_buy"
    if b:
        return "auto_trade"
    if t.get("claude_full"):
        return "claude"
    return "armed" if t.get("armed_from") or t.get("entry_mode") else "hand"


class TradeDB:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.con = sqlite3.connect(self.path, check_same_thread=False)
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.executescript(SCHEMA)
        self._last_mark: dict[str, float] = {}
        self._stats: dict | None = None
        self._stats_at = 0.0

    def mark(self, t: dict, every: float = 60.0) -> None:
        """Save where an open trade stands, at most once a minute."""
        now = time.time()
        if now - self._last_mark.get(t["id"], 0) < every or not t.get("ltp"):
            return
        self._last_mark[t["id"]] = now
        bk = t.get("book") or {}
        try:
            with self.lock, self.con:
                self.con.execute("INSERT OR REPLACE INTO trade_marks VALUES (?,?,?,?,?,?,?)",
                                 (t["id"], now, t.get("ltp"), bk.get("bid"), bk.get("ask"), t.get("pnl_pct"), t.get("net_pnl")))
        except sqlite3.Error:
            pass

    def closed(self, t: dict) -> None:
        """Save a closed trade (idempotent)."""
        if t.get("state") != "CLOSED" or not t.get("entry_price"):
            return
        sig = t.get("signal") or {}
        liq = (t.get("liquidity") or {}).get("score")
        row = (t["id"], str(t.get("created") or "")[:10], t["symbol"], t.get("kind"), t.get("side"), t.get("mode"),
               source_of(t), t.get("exchange"), t.get("qty"), t.get("entry_price"), t.get("exit_price"),
               t.get("peak_pct"), t.get("pnl_pct"), t.get("net_pnl", t.get("pnl")), (t.get("charges") or {}).get("total"),
               liq, sig.get("sure"), sig.get("confidence"), t.get("opened"), t.get("closed"), t.get("exit_reason"),
               json.dumps({k: t.get(k) for k in ("target", "soft_stop", "max_loss_pct", "stop_mode", "peak_net")}, default=str))
        try:
            with self.lock, self.con:
                self.con.execute("INSERT OR REPLACE INTO trades_closed VALUES (" + ",".join("?" * 22) + ")", row)
            self._stats = None
        except sqlite3.Error:
            pass

    def backfill(self, trades: list[dict]) -> int:
        n = 0
        for t in trades:
            if t.get("state") == "CLOSED":
                self.closed(t)
                n += 1
        return n

    def run_stats(self, max_age: float = 600.0) -> dict:
        """How far trades of each kind ran (peak %) before they closed: median and 60th percentile, plus how often
        a trade that was up gave it all back. {kind: {n, peak_med, peak_p60, gave_back_pct}}."""
        if self._stats is not None and time.time() - self._stats_at < max_age:
            return self._stats
        out: dict = {}
        try:
            with self.lock:
                rows = self.con.execute("SELECT kind, peak_pct, pnl_pct FROM trades_closed "
                                        "WHERE peak_pct IS NOT NULL AND source != 'scalp'").fetchall()
        except sqlite3.Error:
            rows = []
        by: dict[str, list] = {}
        for k, pk, pl in rows:
            by.setdefault(k or "?", []).append((float(pk or 0), float(pl or 0)))
        runner = {"option_buy": 5.0, "option_sell": 5.0, "stock": 0.5, "future": 0.4}
        for k, xs in by.items():
            peaks = sorted(p for p, _ in xs)
            up = [(p, pl) for p, pl in xs if p > 0]
            # trades that really got going (options +5%, stocks +0.5%): how far did they run?
            run = sorted(p for p, _ in xs if p >= runner.get(k, 0.5))
            out[k] = {"n": len(xs), "peak_med": statistics.median(peaks) if peaks else 0.0,
                      "peak_p60": peaks[int(0.6 * (len(peaks) - 1))] if peaks else 0.0,
                      "runners": len(run), "runner_med": statistics.median(run) if run else 0.0,
                      "gave_back_pct": round(100 * sum(1 for p, pl in up if pl <= 0) / len(up)) if up else None}
        self._stats, self._stats_at = out, time.time()
        return out
