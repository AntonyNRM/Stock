"""Option maths done in code (Black-Scholes), handed to the AI as numbers.

Language models are poor at arithmetic, so the app calculates and the model only reads the results:
fair premium, implied volatility (IV), time decay (theta), delta, gamma, vega, break-even, and a small
"what if the underlying moves" table. Works for NSE/BSE index and stock options and MCX options.
"""
from __future__ import annotations

import math
from datetime import datetime

from trader.strategy import optmodel
from trader.strategy.optmodel import RATE, _cdf, years_left


def _pdf(x: float) -> float:
    return math.exp(-x * x / 2) / math.sqrt(2 * math.pi)


def greeks(spot: float, strike: float, t: float, vol: float, call: bool) -> dict:
    """Per 1 unit of the underlying. theta = rupees lost per calendar day, vega = rupees per 1% IV."""
    vol = max(vol, 1e-4)
    st = vol * math.sqrt(t)
    d1 = (math.log(spot / strike) + (RATE + vol * vol / 2) * t) / st
    d2 = d1 - st
    disc = math.exp(-RATE * t)
    if call:
        delta = _cdf(d1)
        theta = -spot * _pdf(d1) * vol / (2 * math.sqrt(t)) - RATE * strike * disc * _cdf(d2)
    else:
        delta = _cdf(d1) - 1
        theta = -spot * _pdf(d1) * vol / (2 * math.sqrt(t)) + RATE * strike * disc * _cdf(-d2)
    return {"delta": delta, "gamma": _pdf(d1) / (spot * st), "theta_day": theta / 365,
            "vega_1pct": spot * _pdf(d1) * math.sqrt(t) / 100, "prob_itm": _cdf(d2) if call else _cdf(-d2)}


def analyse(symbol: str, premium: float | None, spot: float | None, normal_vol: float | None = None,
            lot: int | float | None = None, now: datetime | None = None, max_iv_ratio: float = 1.5) -> dict | None:
    """Everything about one option contract. normal_vol = the underlying's usual volatility (20-day HV, or
    India VIX for an index), as a fraction (0.15 = 15%). Returns None when the symbol cannot be read."""
    o = optmodel.parse(symbol)
    if not o or not spot or spot <= 0:
        return None
    spot, k, call = float(spot), o["strike"], o["call"]
    t = years_left(o["expiry"], now)
    days = t * 365
    intrinsic = max(0.0, spot - k) if call else max(0.0, k - spot)
    out: dict = {"symbol": symbol, "type": "CALL" if call else "PUT", "strike": k, "spot": round(spot, 2),
                 "expiry": o["expiry"].strftime("%d %b %Y %H:%M"), "days_left": round(days, 2),
                 "moneyness": ("in the money" if intrinsic > 0 else "out of the money") + f" by {abs(spot - k) / spot * 100:.2f}%",
                 "intrinsic": round(intrinsic, 2)}
    iv = None
    if premium and premium > 0:
        premium = float(premium)
        out["premium"] = round(premium, 2)
        out["time_value"] = round(max(0.0, premium - intrinsic), 2)
        out["break_even_at_expiry"] = round(k + premium if call else k - premium, 2)
        out["move_needed_to_break_even_pct"] = round(((k + premium) / spot - 1 if call else 1 - (k - premium) / spot) * 100, 2)
        if premium > intrinsic + 1e-6:
            iv = optmodel.implied_vol(premium, spot, k, t, call)
            out["implied_vol_pct"] = round(iv * 100, 1)
    vol = iv or normal_vol
    if vol:
        g = greeks(spot, k, t, vol, call)
        out.update({"delta": round(g["delta"], 3), "gamma": round(g["gamma"], 5),
                    "theta_per_day": round(g["theta_day"], 2), "vega_per_1pct_iv": round(g["vega_1pct"], 2),
                    "chance_expires_in_money_pct": round(g["prob_itm"] * 100, 1)})
        if premium:
            out["theta_pct_of_premium_per_day"] = round(-g["theta_day"] / premium * 100, 2)
        # premium if the underlying moves today (same IV, 1 hour later)
        t2 = max(t - 1 / (365 * 24), 1 / (365 * 24 * 4))
        out["what_if_underlying_moves"] = {f"{m:+.1f}%": round(optmodel.price(spot * (1 + m / 100), k, t2, vol, call), 2)
                                           for m in (-1.0, -0.5, 0.5, 1.0)}
        out["premium_tomorrow_if_nothing_moves"] = round(optmodel.price(spot, k, max(t - 1 / 365, 1 / (365 * 24 * 4)), vol, call), 2)
    if normal_vol:
        out["normal_vol_pct"] = round(normal_vol * 100, 1)
        fair = optmodel.price(spot, k, t, normal_vol, call)
        out["fair_premium_at_normal_vol"] = round(fair, 2)
        if premium and iv:
            ratio = iv / normal_vol
            out["iv_vs_normal"] = round(ratio, 2)
            out["price_verdict"] = ("OVERPRICED: premium likely to shrink even if the direction is right"
                                    if ratio > max_iv_ratio else "CHEAP: low implied volatility" if ratio < 0.8 else "fair")
            out["premium_vs_fair_pct"] = round((premium / fair - 1) * 100, 1) if fair > 0 else None
    if lot and out.get("theta_per_day") is not None:
        out["lot"] = lot
        out["theta_per_lot_per_day_rs"] = round(out["theta_per_day"] * float(lot), 0)
    out["note"] = "Calculated by the app (Black-Scholes, 6.5% rate). Use these numbers; do not recalculate."
    return out
