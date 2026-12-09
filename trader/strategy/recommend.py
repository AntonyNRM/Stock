"""Turn chart + news scores into clear, plain-English trade signals per category.

Rules (in order of priority):
1. Trusted news counts most (45%), chart next (40%), social chatter least (15%).
   If there is no trusted news, the chart decides (85%) with lower confidence.
2. Strong negative news blocks a BUY, strong positive news blocks a SELL.
3. Score >= +0.20 -> BUY, <= -0.20 -> SELL, otherwise WAIT.
4. Stop-loss = 1.5 x ATR (30-min bars). Target = 2 x the risk.

These are signals for paper trading, not guarantees.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Callable

from trader.analysis.technicals import TechSummary
from trader.strategy.estimate import estimate, flow_from_quote
from trader.news.aggregate import SymbolNews
from trader.universe import (WEEKLY_INDEX, mcx_mult, Underlying, nearest_contract, option_chain, option_expiries,
                             option_type, strike_of, tick_of)

BUY_T, SELL_T = 0.20, -0.20
NEWS_VETO = 0.35
QuoteFn = Callable[[dict[str, list[str]]], dict[str, dict]]


@dataclass
class Scored:
    u: Underlying
    tech: TechSummary
    news: SymbolNews
    market_news: float
    price: float
    final: float = 0.0
    action: str = "WAIT"
    confidence: int = 0
    reasons: list | None = None
    world: list | None = None          # world / market headlines (dicts)
    fund: dict | None = None           # annual revenue / profit
    links: dict | None = None          # related companies + court cases / events (trader/graph/links.py)
    news_part: float = 0.0


LINK_W, EVENT_W = 0.12, 0.10       # related-company news and own events adjust the score


def score(u: Underlying, tech: TechSummary, news: SymbolNews, market_news: float, price: float,
          world: list | None = None, fund: dict | None = None, links: dict | None = None) -> Scored:
    s = Scored(u, tech, news, market_news, price, world=world or [], fund=fund, links=links)
    reasons: list[str] = []
    news_part = news.news_score
    if u.category == "stock":
        news_part = max(-1.0, min(1.0, news_part + 0.3 * market_news))
    has_news = news.trusted_count > 0 or (u.category == "stock" and abs(market_news) > 0.05)
    if has_news:
        final = 0.45 * news_part + 0.40 * tech.score + 0.15 * news.social_score
    else:
        final = 0.85 * tech.score + 0.15 * news.social_score

    if news.trusted_count:
        mood = "positive" if news.news_score > 0.1 else "negative" if news.news_score < -0.1 else "neutral"
        reasons.append(f"News {mood} ({news.trusted_count} trusted articles, {len(news.publishers)} outlets)")
    else:
        reasons.append("No trusted news for this name: chart-only signal")
    if news_part <= -NEWS_VETO and final > 0:
        final = min(final, 0.1); reasons.append("Negative news overrides the bullish chart")
    if news_part >= NEWS_VETO and final < 0:
        final = max(final, -0.1); reasons.append("Positive news overrides the bearish chart")

    if links:
        adj = LINK_W * links.get("score", 0) + EVENT_W * links.get("events_score", 0)
        if abs(adj) >= 0.01:
            final = max(-1.0, min(1.0, final + adj))
            reasons.append(f"Related companies / events {'add' if adj > 0 else 'subtract'} {abs(adj):.2f}")

    trend = "bullish" if tech.score > 0.1 else "bearish" if tech.score < -0.1 else "sideways"
    reasons.append(f"Chart {trend} on {round(tech.alignment * 100)}% of timeframes")
    reasons += tech.key_notes[:2]
    reasons += [f for f in news.flags if f.startswith("POSSIBLE")]

    s.news_part = news_part
    s.final = round(final, 3)
    s.action = "BUY" if final >= BUY_T else "SELL" if final <= SELL_T else "WAIT"
    agree = news.trusted_count and (news_part * tech.score > 0)
    s.confidence = int(min(90, 100 * abs(final) * (0.6 + 0.4 * tech.alignment) + (10 if agree else 0)))
    s.reasons = reasons
    return s


def _atr30(s: Scored) -> float:
    r = s.tech.per_tf.get("30m")
    if r and r.atr:
        return r.atr
    r = s.tech.per_tf.get("1h")
    if r and r.atr:
        return r.atr * 0.7
    return s.price * 0.01


def _daily_atr(s: Scored) -> float:
    r = s.tech.per_tf.get("1d")
    return r.atr if r and r.atr else s.price * 0.015


def levels(price: float, atr: float, action: str) -> dict:
    risk = 1.5 * atr
    if action == "BUY":
        return {"entry": round(price, 2), "stop": round(price - risk, 2), "target": round(price + 2 * risk, 2)}
    if action == "SELL":
        return {"entry": round(price, 2), "stop": round(price + risk, 2), "target": round(price - 2 * risk, 2)}
    return {"entry": round(price, 2), "stop": None, "target": None}


def _tf_strip(t: TechSummary) -> dict:
    return {tf: (None if r.score is None else round(r.score, 2)) for tf, r in t.per_tf.items()}


def _trend_word(x: float) -> str:
    return "bullish" if x > 0.1 else "bearish" if x < -0.1 else "sideways"


def _mood(x: float) -> str:
    return "positive" if x > 0.1 else "negative" if x < -0.1 else "neutral"


def explain(s: Scored) -> dict:
    """Structured reasons shown under every signal."""
    from trader.data.fundamentals import summary as fund_summary

    t = s.tech
    valid = [r for r in t.per_tf.values() if r.score is not None]
    bull = sum(1 for r in valid if r.score > 0.1)
    bear = sum(1 for r in valid if r.score < -0.1)
    chart = [f"Bullish on {bull}, bearish on {bear}, neutral on {len(valid) - bull - bear} of {len(valid)} timeframes"]
    for tf in ("1M", "1d", "4h", "1h", "30m", "5m", "1m"):
        r = t.per_tf.get(tf)
        if r and r.score is not None and r.notes:
            chart.append(f"{tf}: {', '.join(r.notes[:3])}")
    d = t.per_tf.get("1d")
    if d and d.support and d.resistance:
        chart.append(f"Support near {d.support:,.2f}, resistance near {d.resistance:,.2f} (last 20 days)")

    n = s.news
    news_lines = [f"{n.trusted_count} trusted articles from {len(n.publishers)} outlets. Overall news is {_mood(n.news_score)}."
                  if n.trusted_count else "No trusted news about this name in the last few days."]
    news_lines += [f for f in n.flags if f.startswith("confirmed")]

    risk = []
    if n.news_score < -0.1 and s.action == "BUY":
        risk.append("news is negative")
    if n.news_score > 0.1 and s.action == "SELL":
        risk.append("news is positive")
    if d and d.rsi and d.rsi > 75:
        risk.append(f"daily RSI {d.rsi:.0f} is overbought, a pullback is possible")
    if d and d.rsi and d.rsi < 25:
        risk.append(f"daily RSI {d.rsi:.0f} is oversold, a bounce is possible")
    if t.alignment < 0.6:
        risk.append("timeframes disagree")
    if s.market_news < -0.15 and s.u.category != "commodity":
        risk.append("overall market news is negative")
    risk_txt = "; ".join(risk) or "a sudden market-wide move"

    if s.action == "BUY":
        verdict = (f"BUY. Chart is {_trend_word(t.score)}, news is {_mood(n.news_score)}. "
                   f"Main risk: {risk_txt}. Always use the stop-loss.")
    elif s.action == "SELL":
        verdict = (f"SELL. Chart is {_trend_word(t.score)}, news is {_mood(n.news_score)}. "
                   f"Main risk: {risk_txt}. Always use the stop-loss.")
    else:
        verdict = (f"WAIT. Signals are not strong enough (score {s.final:+.2f}; needs +0.20 to buy or "
                   f"-0.20 to sell). Chart {_trend_word(t.score)}, news {_mood(n.news_score)}.")
    return {
        "chart": chart,
        "news": n.headlines[:5], "news_summary": news_lines,
        "fake": n.fake[:5], "fake_summary": [f for f in n.flags if f.startswith("POSSIBLE")],
        "social": n.social[:5],
        "world": (s.world or [])[:4],
        "fundamentals": fund_summary(s.fund) if s.u.category == "stock" else None,
        "verdict": verdict,
        "links": s.links,
        "flow": flow(s),
    }


def flow(s: Scored) -> dict:
    """Small diagram data: what pushes this signal up or down -> the instrument -> the action."""
    n, l = s.news, s.links or {}
    has_news = n.trusted_count > 0
    w_chart = 0.40 if has_news else 0.85
    ins = [{"label": "Chart (1m to 1 month, 14 timeframes)", "sub": f"{_trend_word(s.tech.score)} on {round(s.tech.alignment * 100)}% of timeframes",
            "effect": round(w_chart * s.tech.score, 3), "kind": "chart"}]
    top = n.headlines[0]["title"] if n.headlines else "no trusted news"
    ins.append({"label": f"Own news ({n.trusted_count})", "sub": top, "effect": round(0.45 * s.news_part if has_news else 0, 3),
                "kind": "news"})
    if n.social_count:
        ins.append({"label": f"Reddit ({n.social_count})", "sub": "discussions", "effect": round(0.15 * n.social_score, 3), "kind": "social"})
    for it in l.get("items", [])[:5]:
        h = it.get("headline") or {}
        ins.append({"label": f"{it['name']} · {it['relation']}", "sub": h.get("title") or it["note"],
                    "effect": round(LINK_W * it["effect"], 3), "kind": "link", "url": h.get("url")})
    for e in [e for e in l.get("events", []) if e.get("about")][:3]:
        ins.append({"label": f"{e['label']} · {e['about']}", "sub": f"{e['date']}: {e['title']}",
                    "effect": round(EVENT_W * e.get("effect", e["severity"]), 3), "kind": "event", "url": e.get("url")})
    fixed, rest = ins[:2], sorted(ins[2:], key=lambda x: -abs(x["effect"]))
    return {"inputs": fixed + rest[:6], "center": s.u.display, "score": s.final, "action": s.action}


def _base_row(s: Scored) -> dict:
    return {"why": explain(s), "key": s.u.key, "name": s.u.display, "category": s.u.category, "action": s.action,
            "u_token": str(s.u.token), "u_ex": s.u.exchange,
            "score": s.final, "confidence": s.confidence, "price": round(s.price, 2),
            "tech": round(s.tech.score, 2), "news": round(s.news.news_score, 2),
            "social": round(s.news.social_score, 2), "news_count": s.news.trusted_count,
            "social_count": s.news.social_count, "reasons": s.reasons, "flags": s.news.flags,
            "timeframes": _tf_strip(s.tech),
            "order": (order_info("stock" if s.u.category == "stock" else "commodity", s.u.symbol, s.u.token,
                                 s.u.exchange, s.u.lot_size, s.u.tick, "SELL" if s.action == "SELL" else "BUY")
                      if s.u.category in {"stock", "commodity"} else None),
            "stop_hint": levels(s.price, _atr30(s), s.action if s.action != "WAIT" else "BUY")["stop"],
            "target_hint": levels(s.price, _atr30(s), s.action if s.action != "WAIT" else "BUY")["target"]}


# Rough MCX initial margin as a share of contract value (exact figure comes from Angel when you place the order)
MCX_MARGIN = {"GOLD": 0.10, "GOLDM": 0.10, "SILVER": 0.12, "SILVERM": 0.12, "CRUDEOIL": 0.25, "CRUDEOILM": 0.25,
              "NATURALGAS": 0.30, "COPPER": 0.10, "ZINC": 0.10, "LEAD": 0.10, "ALUMINIUM": 0.10}


LIQUID_MCX_OPTIONS = {"CRUDEOIL", "NATURALGAS", "GOLD", "SILVER"}


def order_info(kind: str, symbol: str, token: str, exchange: str, lot: int, tick: float, side: str,
               mult: float = 1.0) -> dict:
    """Everything the order ticket needs to place this trade. mult = rupees per point per unit of quantity
    (1 everywhere except some MCX contracts, e.g. LEAD lot 5 = 5,000 kg quoted per kg)."""
    return {"kind": kind, "symbol": symbol, "token": str(token), "exchange": exchange,
            "lot": int(lot or 1), "tick": tick, "side": side, "mult": mult}


PLAIN = {
    ("stock", "BUY"): "Buy now and sell later today at the target or the stop. You profit if the price goes UP.",
    ("stock", "SELL"): "Intraday short: sell first, buy back later today. You profit if the price goes DOWN. Close by 3:15 PM.",
    ("commodity", "BUY"): "Buy the futures contract. You profit if the price goes UP.",
    ("commodity", "SELL"): "Sell the futures contract. You profit if the price goes DOWN.",
    ("future", "BUY"): "Buy 1 lot of the future. You profit if it goes UP. Loss can exceed margin if not stopped.",
    ("future", "SELL"): "Sell 1 lot of the future. You profit if it goes DOWN. Loss can exceed margin if not stopped.",
}


def build(scored: list[Scored], instruments: list[dict], today: date, quote_fn: QuoteFn | None,
          capital_per_trade: float, max_per_list: int = 6, mkt: dict | None = None,
          flows: dict | None = None) -> dict:
    mkt, flows = mkt or {}, flows or {}

    def est(row: dict, s: Scored, q: dict | None = None) -> dict:
        f = dict(flows.get(s.u.token) or {})
        if q:                                   # contract's own quote: OI and order book of that contract
            cf = flow_from_quote(q, None)
            f |= {k: v for k, v in cf.items() if v is not None and k in ("open_interest", "buy_qty", "sell_qty", "book_imbalance")}
            if row.get("type") == "PE" and cf.get("book_imbalance") is not None:
                f["book_imbalance"] = -cf["book_imbalance"]    # buying puts = bearish for the underlying
        try:
            row["est"] = estimate(row, s, mkt, f)
        except Exception:
            row["est"] = None
        row["flow"] = f
        return row

    out = {"stocks": [], "commodities": [], "futures": [], "options_buy": [], "options_sell": [],
           "index_options_buy": [], "index_options_sell": [], "commodity_options_buy": [], "commodity_options_sell": [],
           "index_status": [], "skipped_illiquid": [], "all": []}
    for s in scored:
        out["all"].append(_base_row(s))

    def ranked(cat_filter):
        items = [s for s in scored if cat_filter(s) and s.action != "WAIT"]
        buys = sorted([s for s in items if s.action == "BUY"], key=lambda s: -s.final)[:max_per_list]
        sells = sorted([s for s in items if s.action == "SELL"], key=lambda s: s.final)[:max_per_list]
        return buys + sells

    for s in ranked(lambda s: s.u.category == "stock"):
        row = _base_row(s) | levels(s.price, _atr30(s), s.action)
        row["qty"] = max(1, math.floor(capital_per_trade / s.price)) if s.price else 0
        row["capital"] = round(row["qty"] * s.price)
        row["order"] = order_info("stock", s.u.symbol, s.u.token, s.u.exchange, 1, s.u.tick, s.action)
        row["what"] = f"{s.action} {s.u.key} (cash, intraday)"
        row["plain"] = PLAIN[("stock", s.action)]
        out["stocks"].append(est(row, s))

    for s in ranked(lambda s: s.u.category == "commodity"):
        row = _base_row(s) | levels(s.price, _atr30(s), s.action)
        mult = mcx_mult(s.u.key, s.u.lot_size)
        row["lot"] = s.u.lot_size
        row["units"] = round(s.u.lot_size * mult)
        row["contract_value"] = round(s.price * row["units"])
        row["margin_approx"] = round(row["contract_value"] * MCX_MARGIN.get(s.u.key, 0.12))
        row["order"] = order_info("commodity", s.u.symbol, s.u.token, "MCX", s.u.lot_size, s.u.tick, s.action, mult)
        row["what"] = f"{s.action} {s.u.symbol} (MCX future)"
        row["plain"] = PLAIN[("commodity", s.action)]
        out["commodities"].append(est(row, s))

    # F&O: every index with a signal, plus the strongest F&O stocks
    fno = [s for s in scored if s.u.fno and s.action != "WAIT"]
    idx = [s for s in fno if s.u.category == "index"]
    stk = sorted([s for s in fno if s.u.category == "stock"], key=lambda s: -abs(s.final))[:8]
    # commodities: every BUY / SELL signal, plus the busiest MCX option markets even on WAIT (option BUYING only,
    # in the direction the score leans, marked low confidence) so the tab always has the main contracts
    com = [s for s in scored if s.u.category == "commodity" and (s.action != "WAIT" or s.u.key in LIQUID_MCX_OPTIONS)]
    lean = lambda s: s.action if s.action != "WAIT" else ("BUY" if s.final >= 0 else "SELL")
    picks = idx + stk + com

    futs: dict[str, dict] = {}
    opt_specs: list[tuple] = []          # (scored, "buy"/"sell", instrument, expiry date)
    for s in picks:
        ex = s.u.fno_ex
        is_idx = s.u.category == "index"
        if s.u.category != "commodity":              # MCX futures already have their own tab
            f = nearest_contract(instruments, ex, s.u.key, {"FUTIDX"} if is_idx else {"FUTSTK"}, today, min_days=1)
            if f:
                futs[s.u.key] = f
        exps = option_expiries(instruments, s.u.key, today, ex, include_today=is_idx)
        # index: nearest expiry (can be TODAY = expiry day) and the next one; stocks: nearest only
        use = exps[:2] if is_idx else exps[:1]
        for n, exp in enumerate(use):
            _, chain = option_chain(instruments, s.u.key, today, ex, include_today=is_idx, skip=n)
            if not chain:
                continue
            strikes = sorted({strike_of(i) for i in chain})
            atm = min(strikes, key=lambda k: abs(k - s.price))
            want = "CE" if lean(s) == "BUY" else "PE"
            o = next((i for i in chain if strike_of(i) == atm and option_type(i) == want), None)
            if o:
                opt_specs.append((s, "buy", o, exp))
            if n or s.action == "WAIT":               # sell side: nearest expiry, real signals only
                continue
            d_atr = _daily_atr(s)
            if s.action == "BUY":   # bullish -> sell put below price
                cands = [k for k in strikes if k <= s.price - d_atr]
                k, sell_type = (max(cands) if cands else None), "PE"
            else:                   # bearish -> sell call above price
                cands = [k for k in strikes if k >= s.price + d_atr]
                k, sell_type = (min(cands) if cands else None), "CE"
            if k is not None:
                o = next((i for i in chain if strike_of(i) == k and option_type(i) == sell_type), None)
                if o:
                    opt_specs.append((s, "sell", o, exp))

    by_ex: dict[str, list[str]] = {}
    for i in list(futs.values()) + [x[2] for x in opt_specs]:
        by_ex.setdefault(i.get("exch_seg") or "NFO", []).append(str(i["token"]))
    quotes: dict[str, dict] = {}
    if quote_fn:
        for ex, toks in by_ex.items():
            toks = sorted(set(toks))
            for n in range(0, len(toks), 50):
                try:
                    quotes |= quote_fn({ex: toks[n:n + 50]})
                except Exception:
                    pass

    def ltp(inst):
        q = quotes.get(str(inst["token"])) if inst else None
        return float(q["ltp"]) if q and q.get("ltp") else None

    for s in picks:
        lot_mult = 0.12 if s.u.category == "index" else 0.20
        f = futs.get(s.u.key)
        if f:
            fp = ltp(f) or s.price
            lot = int(float(f.get("lotsize") or 1))
            row = _base_row(s) | levels(fp, _atr30(s), s.action)
            row["order"] = order_info("future", f["symbol"], f["token"], f.get("exch_seg") or "NFO", lot, tick_of(f), s.action)
            row |= {"what": f"{s.action} {f['symbol']}", "lot": lot, "expiry": f.get("expiry"),
                    "contract_value": round(fp * lot), "margin_approx": round(fp * lot * lot_mult),
                    "plain": PLAIN[("future", s.action)]}
            out["futures"].append(est(row, s, quotes.get(str(f["token"]))))

    def illiquid(q: dict | None) -> str | None:
        """No trades today or a wide bid/ask spread: P&L will not move and exits are costly. Skip it."""
        if not q or "tradeVolume" not in q:
            return None                               # no depth data (offline / test): can't judge
        try:
            vol = float(q.get("tradeVolume") or 0)
        except (TypeError, ValueError):
            vol = 0.0
        d = q.get("depth") or {}
        bid = next((float(x["price"]) for x in d.get("buy") or [] if float(x.get("price") or 0) > 0), None)
        ask = next((float(x["price"]) for x in d.get("sell") or [] if float(x.get("price") or 0) > 0), None)
        if vol <= 0:
            return "no trades today"
        if not bid or not ask:
            return "no buyers or sellers in the order book"
        if (ask - bid) / ask > 0.05:
            return f"bid/ask spread {(ask - bid) / ask * 100:.0f}%"
        return None

    for s, side, o, exp in opt_specs:
        bad = illiquid(quotes.get(str(o["token"])))
        if not bad and quote_fn and ltp(o) is None:
            bad = "no live premium (price feed busy); shown again next update"
        if bad:
            out["skipped_illiquid"].append({"symbol": o["symbol"], "why": bad})
            continue
        is_idx = s.u.category == "index"
        is_com = s.u.category == "commodity"
        ex = o.get("exch_seg") or "NFO"
        prem = ltp(o)
        lot = int(float(o.get("lotsize") or 1))
        mult = mcx_mult(s.u.key, lot) if is_com else 1.0
        units = lot * mult
        lot_mult = 0.12 if is_idx else MCX_MARGIN.get(s.u.key, 0.15) if is_com else 0.20
        days = (exp - today).days
        exp_note = ("EXPIRY DAY: this contract expires today (MCX trades till 11:30 PM). Premium can go to zero fast; exit the same day. "
                    if days == 0 and is_com else
                    "EXPIRY DAY: this contract expires today at 3:30 PM. Premium can go to zero fast; exit the same day. "
                    if days == 0 else f"Expires in {days} day{'s' if days != 1 else ''}. ")
        weekly = WEEKLY_INDEX.get(s.u.key)
        extra = {"expiry_day": days == 0, "days_to_expiry": days, "underlying": s.u.key, "exchange": ex,
                 "expiry_kind": ("weekly" if weekly else "monthly") if is_idx else "monthly"}
        if is_com:
            extra |= {"units": round(units), "mult": mult}
        row = _base_row(s)
        if side == "buy":
            under = levels(s.price, _atr30(s), lean(s))
            up = "UP" if lean(s) == "BUY" else "DOWN"
            row["order"] = order_info("option_buy", o["symbol"], o["token"], ex, lot, tick_of(o), "BUY", mult)
            row |= {"what": f"BUY {o['symbol']}", "strike": strike_of(o), "type": option_type(o),
                    "expiry": o.get("expiry"), "lot": lot, "premium": prem,
                    "underlying_stop": under["stop"], "underlying_target": under["target"],
                    "plain": exp_note * (days == 0) + f"Buy this {option_type(o)}. You profit if {s.u.key} goes {up}. "
                             f"Most you can lose is the premium you pay. " + exp_note * (days != 0)} | extra
            if prem:
                move_t = abs(under["target"] - s.price) * 0.5
                move_s = abs(s.price - under["stop"]) * 0.5
                floor = 0.5 if days == 0 else 0.6               # expiry day: tighter stop, decay is brutal
                row |= {"entry": round(prem, 2), "stop": round(max(prem * floor, prem - move_s), 2),
                        "target": round(prem + move_t, 2), "capital": round(prem * units)}
            if s.action == "WAIT":
                row["lean"] = True
                row["plain"] = (f"LOW CONFIDENCE: the signal is WAIT, only leaning {up}. Shown because this is one of the "
                                f"busiest MCX option markets. Small size only. " + row["plain"])
            dest = "index_options_buy" if is_idx else "commodity_options_buy" if is_com else "options_buy"
        else:
            k = strike_of(o)
            stays = "ABOVE" if option_type(o) == "PE" else "BELOW"
            row["order"] = order_info("option_sell", o["symbol"], o["token"], ex, lot, tick_of(o), "SELL", mult)
            row |= {"what": f"SELL {o['symbol']}", "strike": k, "type": option_type(o),
                    "expiry": o.get("expiry"), "lot": lot, "premium": prem,
                    "margin_approx": round(s.price * units * lot_mult),
                    "plain": exp_note * (days == 0) + f"Sell this {option_type(o)}. You keep the premium if {s.u.key} stays {stays} "
                             f"{k:g} until expiry. Big loss possible if it doesn't. Needs large margin. " + exp_note * (days != 0)} | extra
            if prem:
                row |= {"entry": round(prem, 2), "stop": round(prem * 2, 2), "target": round(prem * 0.3, 2),
                        "max_profit": round(prem * units)}
            dest = "index_options_sell" if is_idx else "commodity_options_sell" if is_com else "options_sell"
        out[dest].append(est(row, s, quotes.get(str(o["token"]))))

    # one line per index: signal, expiries on offer, whether today is an expiry day
    for s in [x for x in scored if x.u.category == "index"]:
        exps = option_expiries(instruments, s.u.key, today, s.u.fno_ex, include_today=True)[:3]
        out["index_status"].append({
            "key": s.u.key, "name": s.u.display, "exchange": s.u.fno_ex, "action": s.action, "score": s.final,
            "u_token": str(s.u.token), "u_ex": s.u.exchange,
            "confidence": s.confidence, "price": round(s.price, 2),
            "weekly": WEEKLY_INDEX.get(s.u.key), "expiries": [e.strftime("%d %b %Y") for e in exps],
            "expiry_today": bool(exps) and exps[0] == today, "fno": s.u.fno})
    return out


def holding_advice(s: Scored, h: dict) -> dict:
    """Hold / sell / buy more / average down for a stock you already own."""
    qty = int(float(h.get("quantity") or 0))
    avg = float(h.get("averageprice") or 0)
    ltp = float(h.get("ltp") or 0) or float(s.price or 0)
    pnl_pct = (ltp / avg - 1) * 100 if avg else 0.0
    f = s.final
    rev_g = (s.fund or {}).get("revenue_growth_pct")
    d = s.tech.per_tf.get("1d")
    d_rsi = d.rsi if d and d.rsi else 50
    support = d.support if d and d.support else None
    stop = round(max(support or 0, ltp - 2 * _daily_atr(s)), 2)
    why_extra = []

    if f <= SELL_T:
        if pnl_pct > 0:
            verdict, plain = "BOOK PROFIT", "Signals turned negative while you're in profit. Selling locks in the gain."
        elif rev_g is not None and rev_g > 10 and s.news.news_score > -0.1:
            verdict = "HOLD WITH STOP"
            plain = (f"Chart and news are weak, but revenue is still growing {rev_g:+.1f}%. "
                     f"Hold only if it stays above {stop:,.2f}; sell if it closes below.")
        else:
            verdict, plain = "SELL", f"Chart and news are negative. Consider exiting to stop further loss (now {pnl_pct:+.1f}%)."
    elif f >= BUY_T:
        if pnl_pct < -5 and (rev_g is None or rev_g > 0):
            new_avg = (avg + ltp) / 2
            verdict = "AVERAGE DOWN"
            plain = (f"Signals are positive and the price is {abs(pnl_pct):.1f}% below your buy price. "
                     f"Buying {qty} more at about {ltp:,.2f} brings your average to about {new_avg:,.2f}.")
        elif pnl_pct > 25 and d_rsi > 75:
            verdict, plain = "HOLD, BOOK PARTIAL", f"Up {pnl_pct:.0f}% and overbought. Keep most, sell a part to lock profit."
        elif s.tech.alignment >= 0.6:
            verdict, plain = "BUY MORE", "Chart is strong across timeframes and news supports it. Adding is reasonable."
        else:
            verdict, plain = "HOLD", "Positive overall, but timeframes don't fully agree. Keep holding."
    else:
        if pnl_pct > 30 and f < 0:
            verdict, plain = "HOLD, BOOK PARTIAL", f"Up {pnl_pct:.0f}% and signals are fading. Consider selling a part."
        else:
            verdict, plain = "HOLD", "No strong signal either way. Keep holding and watch the stop-loss."
    why_extra.append(f"Your position: {qty} shares at avg {avg:,.2f}, now {ltp:,.2f} ({pnl_pct:+.1f}%).")
    row = _base_row(s)
    row["why"]["position"] = why_extra
    row["why"]["verdict"] = f"{verdict}. {plain}"
    row |= {"what": f"{verdict}: {s.u.key}", "plain": plain, "verdict": verdict, "qty": qty,
            "avg": round(avg, 2), "ltp": round(ltp, 2), "pnl": round((ltp - avg) * qty, 2),
            "pnl_pct": round(pnl_pct, 2), "stop": stop, "fund": s.fund,
            "order": order_info("holding", s.u.symbol, s.u.token, s.u.exchange, 1, s.u.tick,
                                "SELL" if verdict in {"SELL", "BOOK PROFIT"} else "BUY")}
    return row
