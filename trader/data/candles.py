"""Fetch candles from SmartAPI, cache them as JSON, and build every timeframe we analyse.

Angel gives 1m, 5m, 10m, 30m, 1h and 1d candles directly. The others are built from them:
  1m  -> 2m, 3m, 4m   (today and the last 2 sessions: the minute-by-minute picture)
  5m  -> 10m, 20m, 30m
  1h  -> 2h, 3h, 4h
  1d  -> 1 month
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timedelta

from trader.data.cache import JsonCache

# Candle = (datetime, open, high, low, close, volume)
Candle = tuple

TIMEFRAMES = ["1m", "2m", "3m", "4m", "5m", "10m", "20m", "30m", "1h", "2h", "3h", "4h", "1d", "1M"]

# base interval -> (Angel interval name, days of history, cache max age in seconds)
BASE = {
    "1m": ("ONE_MINUTE", 3, 60),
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
    m1, m5, h1, d1 = base.get("1m", []), base.get("5m", []), base.get("1h", []), base.get("1d", [])
    return {
        "1m": m1,
        "2m": resample_intraday(m1, 2),
        "3m": resample_intraday(m1, 3),
        "4m": resample_intraday(m1, 4),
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
                rows = self._fetch(exchange, token, interval, days)
                if rows:
                    self.cache.set(key, rows)
            if rows is None:
                rows = self.cache.get(key) or []   # stale cache is better than nothing
            out[tf] = parse_rows(rows)
        return out

    def _fetch(self, exchange: str, token: str, interval: str, days: int) -> list[list]:
        end = datetime.now()
        start = end - timedelta(days=days)
        for attempt in range(4):
            try:
                time.sleep(self.pause * (1 + attempt * 2))
                return self.client.candles(exchange, token, interval, start, end)
            except Exception:
                continue
        return []
