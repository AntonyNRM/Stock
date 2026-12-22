"""Annual revenue (turnover) and net profit from Yahoo Finance, cached for a day.

Angel One doesn't provide company financials, so we use the free `yfinance` package.
"""
from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor

from trader.data.cache import JsonCache

DAY = 24 * 3600


def _clean(v):
    try:
        f = float(v)
        return None if math.isnan(f) else f
    except (TypeError, ValueError):
        return None


def fetch_one(symbol: str) -> dict:
    import yfinance as yf

    t = yf.Ticker(f"{symbol}.NS")
    out: dict = {"symbol": symbol, "years": []}
    try:
        df = t.income_stmt  # columns = fiscal year end dates, newest first
        if df is not None and not df.empty:
            for col in list(df.columns)[:4]:
                rev = _clean(df.at["Total Revenue", col]) if "Total Revenue" in df.index else None
                ni = _clean(df.at["Net Income", col]) if "Net Income" in df.index else None
                out["years"].append({"year": str(col)[:4], "revenue": rev, "net_income": ni})
    except Exception as e:
        out["error"] = f"financials: {type(e).__name__}"
    try:
        fi = t.fast_info
        out["market_cap"] = _clean(getattr(fi, "market_cap", None))
        out["year_high"] = _clean(getattr(fi, "year_high", None))
        out["year_low"] = _clean(getattr(fi, "year_low", None))
    except Exception:
        pass
    ys = [y for y in out["years"] if y["revenue"]]
    if len(ys) >= 2 and ys[1]["revenue"]:
        out["revenue_growth_pct"] = round((ys[0]["revenue"] / ys[1]["revenue"] - 1) * 100, 1)
    ps = [y for y in out["years"] if y["net_income"]]
    if len(ps) >= 2 and ps[1]["net_income"] and ps[1]["net_income"] > 0:
        out["profit_growth_pct"] = round((ps[0]["net_income"] / ps[1]["net_income"] - 1) * 100, 1)
    return out


def get_fundamentals(symbols: list[str], cache: JsonCache, workers: int = 4) -> dict[str, dict]:
    result, todo = {}, []
    for s in symbols:
        c = cache.get(f"fund_{s}", DAY)
        if c is not None:
            result[s] = c
        else:
            todo.append(s)
    if todo:
        def safe(s):
            try:
                return fetch_one(s)
            except Exception as e:
                return {"symbol": s, "years": [], "error": type(e).__name__}
        with ThreadPoolExecutor(max_workers=workers) as ex:
            for f in ex.map(safe, todo):
                result[f["symbol"]] = f
                if f.get("years"):
                    cache.set(f"fund_{f['symbol']}", f)
    return result


def crore(v: float | None) -> str:
    return "–" if v is None else f"₹{v / 1e7:,.0f} Cr"


def summary(f: dict | None) -> str:
    if not f or not f.get("years"):
        return "Financials not available"
    y = f["years"][0]
    parts = [f"FY{y['year']} revenue {crore(y['revenue'])}"]
    if f.get("revenue_growth_pct") is not None:
        parts.append(f"{f['revenue_growth_pct']:+.1f}% YoY")
    if y.get("net_income") is not None:
        parts.append(f"net profit {crore(y['net_income'])}")
    if f.get("profit_growth_pct") is not None:
        parts.append(f"{f['profit_growth_pct']:+.1f}% YoY")
    return ", ".join(parts)
