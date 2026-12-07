"""Live prices for everything on the dashboard, refreshed every few seconds.

The full analysis (charts, news, signals) runs every 5 minutes. Prices should not wait for that, so this
service polls Angel One's market-data API (FULL mode: LTP, day change, bid/ask, volume, OI) for every
instrument shown on the page and the browser pulls them from /api/live every 2 seconds.

Angel allows about 10 market-data requests a second with up to 50 tokens each; a page with ~150 instruments
is 3-4 requests per round, so a 2-second round stays well inside the limit.
"""
from __future__ import annotations

import threading
import time


class LiveQuotes:
    def __init__(self, get_client, get_tokens, is_open, seconds: float = 2.0, closed_seconds: float = 30.0, log=print):
        self.get_client = get_client          # -> AngelClient or None
        self.get_tokens = get_tokens          # -> {"NSE": [...], "NFO": [...], ...}
        self.is_open = is_open                # exchange -> bool
        self.seconds, self.closed_seconds = seconds, closed_seconds
        self.log = log
        self.lock = threading.Lock()
        self.quotes: dict[str, dict] = {}     # "EX:token" -> quote
        self.last_ts: float | None = None
        self.error: str | None = None
        self.rounds = 0

    @staticmethod
    def _f(q: dict, k: str):
        try:
            v = q.get(k)
            return float(v) if v not in (None, "") else None
        except (TypeError, ValueError):
            return None

    def _parse(self, q: dict) -> dict:
        d = q.get("depth") or {}
        def best(side):
            for lvl in d.get(side) or []:
                p = self._f(lvl, "price")
                if p:
                    return p
            return None
        return {"ltp": self._f(q, "ltp"), "chg": self._f(q, "netChange"), "pct": self._f(q, "percentChange"),
                "close": self._f(q, "close"), "vol": self._f(q, "tradeVolume"), "oi": self._f(q, "opnInterest"),
                "bid": best("buy"), "ask": best("sell"), "ts": time.time()}

    def run_once(self) -> int:
        c = self.get_client()
        if c is None:
            self.error = "not logged in to Angel One"
            return 0
        got, errs = 0, []
        for ex, toks in (self.get_tokens() or {}).items():
            toks = sorted({str(t) for t in toks if t})
            for n in range(0, len(toks), 50):
                try:
                    for q in c.quotes({ex: toks[n:n + 50]}, "FULL"):
                        tok = str(q.get("symbolToken"))
                        p = self._parse(q)
                        if p["ltp"] is None:
                            continue
                        with self.lock:
                            old = self.quotes.get(f"{ex}:{tok}")
                            p["prev"] = old["ltp"] if old and old.get("ltp") != p["ltp"] else (old or {}).get("prev")
                            self.quotes[f"{ex}:{tok}"] = p
                        got += 1
                except Exception as e:
                    errs.append(f"{ex}: {e}")
        self.error = "; ".join(errs) or None
        if got:
            self.last_ts = time.time()
        self.rounds += 1
        return got

    def any_open(self) -> bool:
        try:
            return any(self.is_open(ex) for ex in (self.get_tokens() or {}))
        except Exception:
            return False

    def loop(self) -> None:
        while True:
            try:
                self.run_once()
            except Exception as e:
                self.error = str(e)
            time.sleep(self.seconds if self.any_open() else self.closed_seconds)

    def snapshot(self) -> dict:
        with self.lock:
            return {"ts": self.last_ts, "error": self.error, "every": self.seconds, "quotes": dict(self.quotes)}


def tokens_from_payload(payload: dict | None, extra: list[tuple[str, str]] | None = None) -> dict[str, list[str]]:
    """Every instrument the page shows: signal rows (contract + underlying), holdings, indices, open trades."""
    out: dict[str, set] = {}
    recs = (payload or {}).get("recommendations") or {}
    for cat, rows in recs.items():
        if not isinstance(rows, list):
            continue
        for r in rows:
            o = r.get("order") or {}
            if o.get("token") and o.get("exchange"):
                out.setdefault(o["exchange"], set()).add(str(o["token"]))
            if r.get("u_token") and r.get("u_ex"):
                out.setdefault(r["u_ex"], set()).add(str(r["u_token"]))
    for ex, tok in extra or []:
        out.setdefault(ex, set()).add(str(tok))
    return {ex: sorted(v) for ex, v in out.items()}
