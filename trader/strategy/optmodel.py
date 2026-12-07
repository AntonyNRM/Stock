"""Fair value of an option from its index / stock price (Black-Scholes).

Used when an option hardly trades: no recent trade and only one side of the order book
(e.g. bid empty, ask far away). The volatility is backed out from the price we actually paid,
so the model starts exactly at the entry price and then moves with the underlying and time decay.
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
RATE = 0.065
_SYM = re.compile(r"(\d{2})([A-Z]{3})(\d{2})(\d+(?:\.\d+)?)(CE|PE)$")
_WEEKLY = re.compile(r"[A-Z](\d{2})([1-9OND])(\d{2})(\d+(?:\.\d+)?)(CE|PE)$")
_MON = {m: i for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}


def parse(symbol: str) -> dict | None:
    """'NIFTYNXT5029DEC2673400CE' -> strike 73400, call, expiry 29 Dec 2026 15:30 IST."""
    sym = str(symbol or "").upper()
    m = _SYM.search(sym)
    if m and m.group(2) in _MON:
        exp = datetime(2000 + int(m.group(3)), _MON[m.group(2)], int(m.group(1)), 15, 30, tzinfo=IST)
        return {"strike": float(m.group(4)), "call": m.group(5) == "CE", "expiry": exp}
    w = _WEEKLY.search(sym)                      # weekly style: SENSEX26D1083900CE = 10 Dec 2026, strike 83900
    if w:
        mon = {"O": 10, "N": 11, "D": 12}.get(w.group(2)) or int(w.group(2))
        try:
            exp = datetime(2000 + int(w.group(1)), mon, int(w.group(3)), 15, 30, tzinfo=IST)
        except ValueError:
            return None
        return {"strike": float(w.group(4)), "call": w.group(5) == "CE", "expiry": exp}
    return None


def _cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def years_left(expiry: datetime, now: datetime | None = None) -> float:
    now = now or datetime.now(IST)
    return max((expiry - now).total_seconds() / (365 * 86400), 1 / (365 * 24 * 4))   # at least 15 minutes


def price(spot: float, strike: float, t: float, vol: float, call: bool) -> float:
    vol = max(vol, 1e-4)
    d1 = (math.log(spot / strike) + (RATE + vol * vol / 2) * t) / (vol * math.sqrt(t))
    d2 = d1 - vol * math.sqrt(t)
    if call:
        return spot * _cdf(d1) - strike * math.exp(-RATE * t) * _cdf(d2)
    return strike * math.exp(-RATE * t) * _cdf(-d2) - spot * _cdf(-d1)


def implied_vol(prem: float, spot: float, strike: float, t: float, call: bool) -> float:
    lo, hi = 0.01, 3.0
    intrinsic = max(0.0, spot - strike) if call else max(0.0, strike - spot)
    if prem <= intrinsic + 1e-6:
        return 0.05
    for _ in range(80):
        mid = (lo + hi) / 2
        if price(spot, strike, t, mid, call) > prem:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def fair(symbol: str, spot: float, vol: float, now: datetime | None = None) -> float | None:
    o = parse(symbol)
    if not o or not spot or not vol:
        return None
    return round(price(spot, o["strike"], years_left(o["expiry"], now), vol, o["call"]), 2)


def calibrate(symbol: str, prem: float, spot: float, now: datetime | None = None) -> float | None:
    o = parse(symbol)
    if not o or not prem or not spot:
        return None
    return implied_vol(prem, spot, o["strike"], years_left(o["expiry"], now), o["call"])
