"""Live news watcher for open trades (runs in the background while the dashboard is up).

Every 30 seconds (news.live_seconds): pulls world / market headlines and the latest news for every
stock or contract you have an open trade in. New items are scored (trust + sentiment), saved to
the database, and kept for the trade monitor and for Claude. Strong trusted news about an open
trade makes Claude re-check that trade straight away (if Claude SL / Claude exit is ticked).
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone

from trader.news.credibility import RuleBasedFilter
from trader.news.rss import GoogleNewsSource
from trader.news.sentiment import score_text

WORLD_QUERIES = ["Sensex Nifty stock market live", "global markets Fed crude oil war tariffs"]


class LiveNews:
    def __init__(self, settings: dict, get_trades, get_names, db=None, on_breaking=None, log=print, fetch=None):
        ns = settings.get("news", {}) or {}
        self.every = float(ns.get("live_seconds", 30))
        self.get_trades = get_trades            # -> list of open trades
        self.get_names = get_names              # -> {key: company name}
        self.db = db
        self.on_breaking = on_breaking
        self.log = log
        self.fetch = fetch or (lambda q: GoogleNewsSource(q, window="when:1d").fetch())
        self.flt = RuleBasedFilter()
        self.lock = threading.Lock()
        self.world: list[dict] = []
        self.by_key: dict[str, list[dict]] = {}
        self.seen: set[str] = set()
        self.last_run = None
        self.requests = 0

    def _score(self, arts) -> list:
        out = []
        for a in arts:
            if not a.title or a.title in self.seen:
                continue
            self.seen.add(a.title)
            a.trust_score = self.flt.score(a)
            a.sentiment = score_text(f"{a.title} {a.summary[:300]}")
            out.append(a)
        return out

    @staticmethod
    def _item(a) -> dict:
        pub = a.published or datetime.now(timezone.utc)
        return {"title": a.title, "url": a.url, "source": a.source, "trust": round(a.trust_score or 0, 2),
                "sentiment": round(a.sentiment, 2), "published": pub.isoformat(),
                "seen": datetime.now(timezone.utc).isoformat()}

    def run_once(self, first: bool = False) -> None:
        new_world = []
        for q in WORLD_QUERIES:
            try:
                self.requests += 1
                new_world += self._score(self.fetch(q))
            except Exception:
                pass
        names = self.get_names() or {}
        keys = sorted({t.get("key") for t in self.get_trades() if t.get("key")})
        fresh: dict[str, list] = {}
        for k in keys:
            try:
                self.requests += 1
                arts = self._score(self.fetch(f'"{names.get(k, k)}"'))
            except Exception:
                continue
            for a in arts:
                a.symbols = [k]
            fresh[k] = arts
        with self.lock:
            self.world = ([self._item(a) for a in new_world] + self.world)[:40]
            for k, arts in fresh.items():
                self.by_key[k] = ([self._item(a) for a in arts] + self.by_key.get(k, []))[:30]
            self.last_run = time.time()
        if self.db is not None:
            try:
                from trader.graph.events import detect
                self.db.add_news(new_world + [a for v in fresh.values() for a in v], detect)
            except Exception:
                pass
        if not first and self.on_breaking:
            for k, arts in fresh.items():
                strong = [a for a in arts if (a.trust_score or 0) >= 0.6 and abs(a.sentiment) >= 0.3]
                if strong:
                    self.on_breaking(k, self._item(strong[0]))

    def loop(self) -> None:
        first = True
        while True:
            try:
                self.run_once(first)
            except Exception as e:
                self.log(f"Live news error: {e}")
            first = False
            time.sleep(self.every)

    def snapshot(self, key: str | None = None) -> dict:
        with self.lock:
            return {"world": self.world[:10], "symbol": self.by_key.get(key, [])[:10] if key else [],
                    "last_run": self.last_run, "every_seconds": self.every, "requests": self.requests}
