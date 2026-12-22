"""Live prices for everything on the dashboard, refreshed every few seconds.

The full analysis (charts, news, signals) runs every 5 minutes. Prices should not wait for that, so this
service polls Angel One's market-data API (FULL mode: LTP, day change, bid/ask, volume, OI) for every
instrument shown on the page and the browser pulls them from /api/live every 2 seconds.

Angel caps market-data requests (about 10 a second, 500 a minute, 5,000 an hour) and blocks the whole
account for a while when you go over, so the streaming feed carries the ticks and REST only fills gaps.
"""
from __future__ import annotations

import threading
import time


class LiveQuotes:
    """One shared price cache for the page AND the trade monitor.

    Sources, best first:
    1. Angel's streaming feed (WebSocket, trader/data/stream.py) pushes every tick; no request limits.
    2. REST polling (getMarketData) fills the gaps: contracts the stream has not sent yet, or quiet ones.
       It goes through the shared rate gate in the Angel client (1 call a second at most) and only asks
       for what is due: open markets every `seconds`, closed ones every `closed_seconds`.
    """

    def __init__(self, get_client, get_tokens, is_open, seconds: float = 3.0, closed_seconds: float = 300.0, log=print,
                 get_priority=None, max_calls: int = 4):
        self.get_client = get_client          # -> AngelClient or None
        self.get_tokens = get_tokens          # -> {"NSE": [...], "NFO": [...], ...}
        self.is_open = is_open                # exchange -> bool
        self.get_priority = get_priority      # -> [(exchange, token)] refreshed first (open trades, Nifty)
        self.seconds, self.closed_seconds = seconds, closed_seconds
        self.max_calls = max_calls            # REST calls per round (50 tokens each)
        self.log = log
        self.lock = threading.Lock()
        self.quotes: dict[str, dict] = {}     # "EX:token" -> parsed quote (for the page)
        self.raw: dict[str, dict] = {}        # "EX:token" -> Angel FULL-style quote (for the trade monitor)
        self.last_ts: float | None = None
        self.error: str | None = None
        self.rounds = 0
        self.stream = None                    # AngelStream, when connected
        self.paused_until = 0.0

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
                "bid": best("buy"), "ask": best("sell"), "high": self._f(q, "high"), "low": self._f(q, "low"), "ts": time.time()}

    def ingest(self, ex: str, q: dict, src: str = "rest") -> bool:
        p = self._parse(q)
        if p["ltp"] is None:
            return False
        p["src"] = src
        k = f"{ex}:{q.get('symbolToken')}"
        with self.lock:
            old = self.quotes.get(k)
            p["prev"] = old["ltp"] if old and old.get("ltp") != p["ltp"] else (old or {}).get("prev")
            self.quotes[k] = p
            self.raw[k] = dict(q, _ts=p["ts"])
            self.last_ts = p["ts"]
        return True

    def fresh(self, ex: str, tok: str, max_age: float = 10.0) -> dict | None:
        """Angel FULL-style quote if it is at most `max_age` seconds old."""
        with self.lock:
            q = self.raw.get(f"{ex}:{tok}")
        return q if q and time.time() - q.get("_ts", 0) <= max_age else None

    def _due(self) -> list[tuple[str, str]]:
        now = time.time()
        pri = [(ex, str(t)) for ex, t in (self.get_priority() if self.get_priority else [])]
        allt = [(ex, str(t)) for ex, toks in (self.get_tokens() or {}).items() for t in toks if t]
        seen, due = set(), []
        for ex, t in pri + sorted(allt, key=lambda x: (self.quotes.get(f"{x[0]}:{x[1]}") or {}).get("ts", 0)):
            if (ex, t) in seen:
                continue
            seen.add((ex, t))
            q = self.quotes.get(f"{ex}:{t}")
            age = now - q["ts"] if q else 1e9
            need = self.seconds if self.is_open(ex) else self.closed_seconds
            if q and q.get("src") == "stream":
                need = max(need, 20.0)                   # the stream keeps it fresh; REST only if it goes quiet
            if age >= need - 0.5:
                due.append((ex, t))
        return due[:50 * self.max_calls]

    def run_once(self) -> int:
        c = self.get_client()
        if c is None:
            self.error = "not logged in to Angel One"
            return 0
        if time.time() < self.paused_until:
            return 0
        due = self._due()
        got, errs = 0, []
        for n in range(0, len(due), 50):                # one request can mix exchanges: 50 tokens in all
            chunk: dict[str, list[str]] = {}
            for ex, t in due[n:n + 50]:
                chunk.setdefault(ex, []).append(t)
            try:
                for q in c.quotes(chunk, "FULL"):
                    ex = q.get("exchange") or next((e for e, ts in chunk.items() if str(q.get("symbolToken")) in ts), None)
                    got += bool(ex and self.ingest(ex, q))
            except Exception as e:
                msg = str(e)
                if "rate" in msg.lower():
                    self.paused_until = time.time() + 60   # back off; the stream (if on) keeps prices moving
                    errs.append(f"Angel rate limit: price requests paused 60s ({msg[:80]})")
                    break
                if len(chunk) > 1:                         # one bad exchange must not block the others
                    for ex, ts in chunk.items():
                        try:
                            for q in c.quotes({ex: ts}, "FULL"):
                                got += self.ingest(ex, q)
                        except Exception as e2:
                            errs.append(f"{ex}: {e2}")
                else:
                    errs.append(f"{next(iter(chunk))}: {msg}")
        stream_ok = bool(self.stream and self.stream.connected)
        self.error = "; ".join(errs) or None
        if stream_ok and self.error:
            self.error = None if "rate limit" in self.error else self.error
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
            time.sleep(self.seconds if self.any_open() else min(self.closed_seconds, 30))

    def snapshot(self) -> dict:
        with self.lock:
            st = self.stream
            return {"ts": self.last_ts, "error": self.error, "every": self.seconds, "quotes": dict(self.quotes),
                    "stream": {"connected": bool(st and st.connected), "ticks": getattr(st, "ticks", 0),
                               "error": getattr(st, "error", None)} if st else None}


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
