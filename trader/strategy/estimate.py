"""Approximate profit / loss per lot for every signal, and how it changes live.

How it works (all numbers are ESTIMATES, not promises):
1. Profit at target and loss at stop come straight from the row: |target - entry| x units, |entry - stop| x units.
   Units = 1 lot for futures, options and MCX; the suggested share qty for cash stocks.
2. Win chance starts from the signal strength and is nudged by:
   - Nifty trend (stocks, futures, options)          up to +-6 points
   - India VIX (fear gauge): high VIX = wider swings  -3 to -6 points, and a wider range
   - market / world news mood                         up to +-4 points
   - participation: today's volume vs 20-day average, open interest
   - order book quantity: total buy qty vs total sell qty   up to +-4 points
   - how far the target is vs the move the market usually makes today
   - live news since the scan (refreshed every 30 s)
3. Expected = win chance x profit - (1 - win chance) x loss - approximate charges.
4. Likely range today = one normal day's move (ATR scaled by VIX) on one lot.
"""
from __future__ import annotations

import math

VIX_NORMAL = 15.0


def clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def market_context(vix: float | None, nifty_tech: float | None, nifty_change: float | None,
                   market_news: float, breadth: float | None) -> dict:
    """The market-wide part, shared by every row."""
    v = vix if vix and vix > 0 else None
    regime = ("calm" if v and v < 13 else "normal" if v and v < 18 else "nervous" if v and v < 24
              else "fearful" if v else "unknown")
    return {"vix": round(v, 2) if v else None, "vix_regime": regime,
            "nifty_trend": round(nifty_tech or 0.0, 2), "nifty_change": nifty_change,
            "market_news": round(market_news or 0.0, 2),
            "breadth": round(breadth, 2) if breadth is not None else None}


def flow_from_quote(q: dict | None, avg_volume: float | None) -> dict:
    """Participation and quantity from an Angel FULL quote."""
    q = q or {}
    def f(k):
        try:
            return float(q.get(k)) if q.get(k) not in (None, "") else None
        except (TypeError, ValueError):
            return None
    vol, buy, sell, oi = f("tradeVolume"), f("totBuyQuan"), f("totSellQuan"), f("opnInterest")
    imb = (buy - sell) / (buy + sell) if buy is not None and sell is not None and (buy + sell) > 0 else None
    vr = vol / avg_volume if vol and avg_volume else None
    return {"volume": vol, "volume_vs_avg": round(vr, 2) if vr else None, "buy_qty": buy, "sell_qty": sell,
            "book_imbalance": round(imb, 2) if imb is not None else None, "open_interest": oi,
            "day_change_pct": f("percentChange")}


def charges(kind: str, entry: float, units: float) -> float:
    """Round-trip brokerage + STT + exchange + SEBI + stamp + GST at today's rates (trader/trading/charges.py)."""
    from trader.trading.charges import compute
    ex = "MCX" if kind == "commodity" else "NSE"
    return round(compute(kind, "INTRADAY", ex, "BUY", units, entry, entry)["total"], 0)


def estimate(row: dict, s, mkt: dict, flow: dict | None) -> dict | None:
    """Per-lot estimate for one signal row. `s` is the Scored object behind the row."""
    entry, stop, target = row.get("entry"), row.get("stop"), row.get("target")
    if not entry or not stop or not target or s.action not in ("BUY", "SELL"):
        return None
    kind = (row.get("order") or {}).get("kind", "stock")
    units = row.get("qty") if kind == "stock" else (row.get("units") or row.get("lot") or 1)   # units: MCX contract size
    units = max(1, int(units or 1))
    d = 1 if s.action == "BUY" else -1           # direction of the underlying we are betting on
    flow = flow or {}
    drivers: list[dict] = []

    def add(label: str, pts: float, note: str, always: bool = False) -> None:
        if always or abs(pts) >= 0.005:
            drivers.append({"label": label, "points": round(pts * 100, 1), "note": note})

    edge = d * s.final
    p = 0.42 + 0.45 * edge
    drivers.append({"label": "Signal strength", "points": round((p - 0.5) * 100, 1),
                    "note": f"overall score {s.final:+.2f} (chart + news + crowd)"})
    a = 0.06 * (s.tech.alignment - 0.5)
    p += a; add("Timeframes agree", a, f"{round(s.tech.alignment * 100)}% of the timeframes (1m to 1 month) point the same way")

    if s.u.category != "commodity":
        nt = mkt.get("nifty_trend") or 0.0
        x = clamp(0.06 * d * nt / 0.5, -0.06, 0.06) if s.u.key != "NIFTY" else 0.0
        p += x; add("Nifty trend", x, f"index chart score {nt:+.2f}")
        mn = mkt.get("market_news") or 0.0
        x = clamp(0.04 * d * mn / 0.3, -0.04, 0.04)
        p += x; add("Market / world news", x, f"mood {mn:+.2f}")
        br = mkt.get("breadth")
        if br is not None:
            x = clamp(0.03 * d * (br - 0.5) / 0.25, -0.03, 0.03)
            p += x; add("Market breadth", x, f"{round(br * 100)}% of Nifty stocks up today")

    vix = mkt.get("vix")
    vix_f = clamp((vix or VIX_NORMAL) / VIX_NORMAL, 0.7, 2.0)
    if vix and vix >= 18:
        x = -0.03 if vix < 24 else -0.06
        if kind == "option_sell":
            x *= 2                                   # selling options in a fearful market is riskier
        p += x; add("India VIX", x, f"VIX {vix:.1f} ({mkt.get('vix_regime')}): bigger swings, stops hit more often")
    elif vix:
        add("India VIX", 0.0, f"VIX {vix:.1f} ({mkt.get('vix_regime')}): normal swings", True)

    imb = flow.get("book_imbalance")
    if imb is not None:
        x = clamp(0.04 * d * imb / 0.3, -0.04, 0.04)
        p += x; add("Buy vs sell quantity", x, f"order book {flow.get('buy_qty') or 0:,.0f} buy vs {flow.get('sell_qty') or 0:,.0f} sell")
    vr, dc = flow.get("volume_vs_avg"), flow.get("day_change_pct")
    if vr and dc is not None and vr >= 1.3:
        x = 0.03 if d * dc > 0 else -0.03
        p += x; add("Participation (volume)", x, f"volume {vr:.1f}x the 20-day average, price {dc:+.2f}% today")
    elif vr:
        add("Participation (volume)", 0.0, f"volume {vr:.1f}x the 20-day average", True)
    if flow.get("open_interest"):
        add("Open interest", 0.0, f"{flow['open_interest']:,.0f} open (participation in this contract)", True)

    # can the target be reached today? compare with one normal day's move
    d_atr = s.tech.per_tf.get("1d")
    day_pct = ((d_atr.atr / s.price) if d_atr and d_atr.atr and s.price else 0.015) * vix_f
    under_need = abs(row.get("underlying_target", target) - (s.price if "underlying_target" in row else entry))
    under_need_pct = under_need / (s.price if "underlying_target" in row else entry) if entry else 0
    if kind not in ("option_sell",) and day_pct and under_need_pct > day_pct:
        x = -0.05 * min(2.0, under_need_pct / day_pct - 1)
        p += x; add("Target distance", x, f"target needs {under_need_pct * 100:.1f}%, a normal day moves {day_pct * 100:.1f}%")
    if kind == "option_sell":
        p += 0.08; add("Option seller edge", 0.08, "time decay works for the seller")
    if row.get("expiry_day"):
        x = -0.06 if kind == "option_buy" else 0.03
        p += x; add("Expiry day", x, "contract expires today: premium decays fastest, moves are sharp")

    p = clamp(p, 0.2, 0.75)
    profit = abs(target - entry) * units
    loss = abs(entry - stop) * units
    ch = charges(kind, entry, units)
    exp = p * profit - (1 - p) * loss - ch
    move = day_pct * (s.price if kind.startswith("option") else entry)
    if kind == "option_buy":
        move *= 0.5                                  # ATM option moves about half the underlying
    rng = move * units
    if kind == "option_buy":
        rng = min(rng, entry * units)                # can't lose more than the premium paid
    return {"per": "1 lot" if kind != "stock" else f"{units} shares", "units": units, "kind": kind,
            "profit_at_target": round(profit), "loss_at_stop": round(loss), "charges": ch,
            "win_prob": round(p * 100), "expected": round(exp), "range_today": round(rng),
            "base_prob": round(p * 100), "drivers": drivers,
            "basis": {"vix": vix, "nifty_trend": mkt.get("nifty_trend"), "market_news": mkt.get("market_news")}}


def refresh(est: dict | None, live: dict) -> dict | None:
    """Re-score an estimate with what changed since the scan (live VIX, Nifty move, fresh news)."""
    if not est:
        return None
    e = dict(est)
    p = est["base_prob"] / 100
    d = 1 if live.get("direction", 1) >= 0 else -1
    notes = []
    vix0, vix1 = (est.get("basis") or {}).get("vix"), live.get("vix")
    if vix0 and vix1 and abs(vix1 - vix0) >= 0.5:
        x = clamp(-0.01 * (vix1 - vix0), -0.05, 0.05)
        p += x; notes.append(f"VIX {vix0:.1f} → {vix1:.1f} ({x * 100:+.0f} pts)")
    mc = live.get("nifty_change")
    if mc is not None and est.get("kind") and live.get("follows_market", True):
        x = clamp(0.02 * d * mc, -0.05, 0.05)
        p += x; notes.append(f"Nifty {mc:+.2f}% today ({x * 100:+.0f} pts)")
    ns = live.get("news_score")
    if ns:
        x = clamp(0.08 * d * ns, -0.08, 0.08)
        p += x; notes.append(f"fresh news mood {ns:+.2f} ({x * 100:+.0f} pts)")
    p = clamp(p, 0.15, 0.85)
    e["win_prob"] = round(p * 100)
    e["expected"] = round(p * est["profit_at_target"] - (1 - p) * est["loss_at_stop"] - est["charges"])
    e["live_notes"] = notes
    return e


def open_trade(t: dict, base: dict | None, live: dict) -> dict | None:
    """For an open trade: what is still to gain or lose from here, for the whole position.

    Start from where the price sits between stop and target (closer to the stop = lower chance), add the
    edge the signal had at entry, then adjust for what changed since: fresh news, Nifty move, VIX.
    """
    ltp, tgt, stp = t.get("ltp"), t.get("target"), t.get("soft_stop")
    if not ltp or not tgt or not stp:
        return None
    sgn = 1 if t["side"] == "BUY" else -1
    up = max(0.0, (tgt - ltp) * sgn) * t["qty"] * (t.get("mult") or 1)
    down = max(0.0, (ltp - stp) * sgn) * t["qty"] * (t.get("mult") or 1)
    if up + down <= 0:
        return None
    p = down / (up + down)                                   # pure position between stop and target
    p += 0.5 * ((base or {}).get("base_prob", 50) - 50) / 100  # half of the edge the signal had at entry
    d = live.get("direction", sgn)
    ns, mc, vix = live.get("news_score"), live.get("nifty_change"), live.get("vix")
    notes, adj = [], 0.0
    if ns:
        x = clamp(0.08 * d * ns, -0.08, 0.08); adj += x; notes.append(f"fresh news {ns:+.2f} ({x * 100:+.0f} pts)")
    if mc is not None and live.get("follows_market", True):
        x = clamp(0.02 * d * mc, -0.05, 0.05); adj += x; notes.append(f"Nifty {mc:+.2f}% ({x * 100:+.0f} pts)")
    if vix and vix >= 20:
        adj -= 0.03; notes.append(f"VIX {vix:.1f} high (-3 pts)")
    p = clamp(p + adj, 0.05, 0.95)
    exp = p * up - (1 - p) * down
    return {"to_target": round(up), "to_stop": round(down), "win_prob": round(p * 100), "expected": round(exp),
            "adj_pts": round(adj * 100, 1), "notes": notes, "now_pnl": t.get("pnl")}
