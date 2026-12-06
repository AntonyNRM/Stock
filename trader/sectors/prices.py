"""Monthly prices for sector baskets (Yahoo Finance, cached a day).

Each sector = equal-weight basket of its representative stocks, compared with the Nifty 50.
"""
from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor

from trader.data.cache import JsonCache

DAY = 24 * 3600
NIFTY = "^NSEI"


def fetch_monthly(symbol: str) -> dict[str, float]:
    """{'2025-01': close, ...} for about 6 years. Last entry = latest price."""
    import yfinance as yf

    tick = symbol if symbol.startswith("^") else f"{symbol}.NS"
    df = yf.Ticker(tick).history(period="6y", interval="1mo", auto_adjust=True)
    out = {}
    if df is not None and not df.empty:
        for idx, row in df.iterrows():
            c = float(row["Close"])
            if not math.isnan(c) and c > 0:
                out[idx.strftime("%Y-%m")] = round(c, 4)
    return out


def get_monthly(symbols: list[str], cache: JsonCache, fetch=fetch_monthly, workers: int = 4) -> dict[str, dict]:
    res, todo = {}, []
    for s in symbols:
        c = cache.get(f"pxm_{s}", DAY)
        if c is not None:
            res[s] = c
        else:
            todo.append(s)

    def safe(s):
        try:
            return s, fetch(s)
        except Exception:
            return s, {}
    if todo:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            for s, m in ex.map(safe, todo):
                if m:
                    cache.set(f"pxm_{s}", m)
                    res[s] = m
                else:
                    res[s] = cache.get(f"pxm_{s}") or {}     # stale copy beats nothing
    return res


def basket(series: list[dict[str, float]]) -> dict[str, float]:
    """Equal-weight index (starts at 100) from several monthly close series."""
    months = sorted({m for s in series for m in s})
    idx, val, prev = {}, 100.0, None
    for m in months:
        if prev is not None:
            rets = [s[m] / s[prev] - 1 for s in series if m in s and prev in s and s[prev]]
            if rets:
                val *= 1 + sum(rets) / len(rets)
        idx[m] = val
        prev = m
    return idx


def ret(index: dict[str, float], months: int, at: str | None = None) -> float | None:
    """% return over the last `months` months ending at month `at` (default: latest)."""
    keys = sorted(index)
    if at:
        keys = [k for k in keys if k <= at]
    if len(keys) <= months:
        return None
    a, b = index[keys[-1 - months]], index[keys[-1]]
    return (b / a - 1) * 100 if a else None


def cagr(index: dict[str, float], years: int, at: str | None = None) -> float | None:
    r = ret(index, 12 * years, at)
    return None if r is None else ((1 + r / 100) ** (1 / years) - 1) * 100


def monthly_returns(index: dict[str, float]) -> dict[str, float]:
    keys = sorted(index)
    return {keys[i]: (index[keys[i]] / index[keys[i - 1]] - 1) * 100 for i in range(1, len(keys))}
