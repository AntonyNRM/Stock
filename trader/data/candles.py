"""Fetch candles from SmartAPI, cache them as JSON, and build every timeframe we analyse.

Angel gives 5m, 10m, 30m, 1h and 1d candles directly. The others are built from them:
  5m  -> 10m, 20m, 30m
  1h  -> 2h, 3h, 4h
  1d  -> 1 month
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta

from trader.data.cache import JsonCache

# Candle = (datetime, open, high, low, close, volume)
Candle = tuple

TIMEFRAMES = ["5m", "10m", "20m", "30m", "1h", "2h", "3h", "4h", "1d", "1M"]

# base interval -> (Angel interval name, days of history, cache max age in seconds)
BASE = {
    "5m": ("FIVE_MINUTE", 12, 5 * 60),
    "1h": ("ONE_HOUR", 90, 30 * 60),
    "1d": ("ONE_DAY", 800, 6 * 3600),
}


def parse_rows(rows: list[list]) -> list[Candle]:
    out = []
    for r in rows or []:
        try:
            ts = datetime.fromisoformat(str(r[0]))
            out.append((ts, float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5] or 0)))
        except (ValueError, TypeError, IndexError):
            continue
    out.sort(key=lambda c: c[0])
    return out


def _merge(group: list[Candle]) -> Candle:
    return (group[0][0], group[0][1], max(c[2] for c in group), min(c[3] for c in group),
            group[-1][4], sum(c[5] for c in group))


def resample_intraday(candles: list[Candle], minutes: int) -> list[Candle]:
    """Group bars into `minutes` buckets, anchored at each day's first bar (works for NSE and MCX)."""
    out: list[Candle] = []
    day_start = None
    current_key = None
    group: list[Candle] = []
    for c in candles:
        d = c[0].date()
        if day_start is None or day_start.date() != d:
            day_start = c[0]
        key = (d, int((c[0] - day_start).total_seconds() // 60) // minutes)
        if key != current_key and group:
            out.append(_merge(group))
            group = []
        current_key = key
        group.append(c)
    if group:
        out.append(_merge(group))
    return out


def resample_monthly(candles: list[Candle]) -> list[Candle]:
    out, group, key = [], [], None
    for c in candles:
        k = (c[0].year, c[0].month)
        if k != key and group:
            out.append(_merge(group))
            group = []
        key = k
        group.append(c)
    if group:
        out.append(_merge(group))
    return out


def build_timeframes(base: dict[str, list[Candle]]) -> dict[str, list[Candle]]:
    m5, h1, d1 = base.get("5m", []), base.get("1h", []), base.get("1d", [])
    return {
        "5m": m5,
        "10m": resample_intraday(m5, 10),
        "20m": resample_intraday(m5, 20),
        "30m": resample_intraday(m5, 30),
        "1h": h1,
        "2h": resample_intraday(h1, 120),
        "3h": resample_intraday(h1, 180),
        "4h": resample_intraday(h1, 240),
        "1d": d1,
        "1M": resample_monthly(d1),
    }


@dataclass
class CandleStore:
    client: object            # AngelClient (or None for offline use)
    cache: JsonCache
    pause: float = 0.4        # SmartAPI allows ~3 candle requests / second

    def base_candles(self, exchange: str, token: str, offline: bool = False) -> dict[str, list[Candle]]:
        out = {}
        for tf, (interval, days, max_age) in BASE.items():
            key = f"candles_{exchange}_{token}_{tf}"
            rows = self.cache.get(key, None if offline else max_age)
            if rows is None and self.client is not None:
                old = self.cache.get(key) or []
                rows = self._fetch_update(exchange, token, interval, days, old)
                if rows:
                    self.cache.set(key, rows)
            if rows is None or rows == []:
                rows = self.cache.get(key) or []   # stale cache is better than nothing
            out[tf] = parse_rows(rows)
        return out

    def prefetch(self, items: list[tuple[str, str, bool]], workers: int = 3, progress=None) -> dict[str, dict]:
        """Fetch candles for many instruments at once (3 at a time, still within Angel's ~3 requests/second).
        items: (exchange, token, offline). Returns {token: base candles}. Same data as one by one, just faster."""
        out: dict[str, dict] = {}
        done = [0]
        lock = threading.Lock()

        def one(it):
            ex, tok, off = it
            try:
                res = self.base_candles(ex, tok, offline=off)
            except Exception:
                res = None
            with lock:
                done[0] += 1
                if res is not None:
                    out[f"{ex}:{tok}"] = res
                if progress:
                    progress(done[0], len(items))

        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(one, items))
        return out

    def _fetch_update(self, exchange: str, token: str, interval: str, days: int, old: list[list]) -> list[list]:
        """Only download what is new: from the start of the last cached day to now, then merge with the cache.
        Falls back to the full history when there is no usable cache."""
        if old:
            try:
                last = datetime.fromisoformat(str(old[-1][0]))
                last = last.replace(tzinfo=None)
                if datetime.now() - last < timedelta(days=days - 1):
                    since = last.replace(hour=0, minute=0, second=0, microsecond=0)
                    new = self._fetch(exchange, token, interval, None, start=since)
                    if new:
                        keep = [r for r in old if datetime.fromisoformat(str(r[0])).replace(tzinfo=None) < since]
                        cutoff = datetime.now() - timedelta(days=days)
                        merged = [r for r in keep if datetime.fromisoformat(str(r[0])).replace(tzinfo=None) >= cutoff] + new
                        return merged
                    return []
            except (ValueError, TypeError, IndexError):
                pass
        return self._fetch(exchange, token, interval, days)

    def _fetch(self, exchange: str, token: str, interval: str, days: int | None, start: datetime | None = None) -> list[list]:
        end = datetime.now()
        start = start or end - timedelta(days=days)
        for attempt in range(4):
            try:
                _rate_wait(self.pause * (1 + attempt * 2) if attempt else 0.34)
                return self.client.candles(exchange, token, interval, start, end)
            except Exception:
                continue
        return []


_RATE_LOCK = threading.Lock()
_RATE_NEXT = [0.0]


def _rate_wait(gap: float) -> None:
    """All candle requests, from every thread, at least `gap` seconds apart (Angel: ~3 per second)."""
    with _RATE_LOCK:
        now = time.time()
        wait = max(0.0, _RATE_NEXT[0] - now)
        _RATE_NEXT[0] = max(now, _RATE_NEXT[0]) + gap
    if wait:
        time.sleep(wait)
