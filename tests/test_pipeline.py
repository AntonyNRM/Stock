"""Offline end-to-end test with synthetic market data (no network)."""
import math
import random
from datetime import date, datetime, timedelta, timezone

from trader.analysis.technicals import analyse_all, analyse_tf
from trader.dashboard.render import render
from trader.data.candles import build_timeframes, resample_intraday, resample_monthly
from trader.news.aggregate import compile_matchers, score_symbols, tag_symbols
from trader.news.base import Article
from trader.news.credibility import RuleBasedFilter
from trader.news.sentiment import score_text
from trader.strategy.recommend import build, score
from trader.universe import build_universe

TODAY = date(2026, 12, 5)


def series(start, step_min, n, drift, p0=1000.0, session=(9, 15, 15, 30), seed=1):
    rnd = random.Random(seed)
    out, t, p = [], start, p0
    while len(out) < n:
        open_t = t.replace(hour=session[0], minute=session[1])
        close_t = t.replace(hour=session[2], minute=session[3])
        if t.weekday() < 5 and open_t <= t < close_t:
            o = p
            p = max(1, p * (1 + drift + rnd.gauss(0, 0.002)))
            out.append((t, o, max(o, p) * 1.001, min(o, p) * 0.999, p, 1000))
        t += timedelta(minutes=step_min)
        if t.time() >= close_t.time():
            t = (t + timedelta(days=1)).replace(hour=session[0], minute=session[1])
    return out


def daily(n, drift, p0=1000.0):
    out, t, p = [], datetime(2024, 9, 2), p0
    for i in range(n):
        o = p; p = p * (1 + drift + 0.004 * math.sin(i))
        out.append((t + timedelta(days=i), o, max(o, p) * 1.005, min(o, p) * 0.995, p, 1e5))
    return out


def base(drift, p0):
    return {"5m": series(datetime(2026, 11, 20, 9, 15), 5, 700, drift, p0),
            "1h": series(datetime(2026, 9, 1, 9, 15), 60, 420, drift * 3, p0),
            "1d": daily(500, drift * 5, p0)}


INSTR = [
    {"token": "99926000", "symbol": "Nifty 50", "name": "NIFTY", "instrumenttype": "AMXIDX", "exch_seg": "NSE", "expiry": "", "strike": "0", "lotsize": "1"},
    {"token": "2885", "symbol": "RELIANCE-EQ", "name": "RELIANCE", "instrumenttype": "", "exch_seg": "NSE", "expiry": "", "strike": "-1", "lotsize": "1"},
    {"token": "11536", "symbol": "TCS-EQ", "name": "TCS", "instrumenttype": "", "exch_seg": "NSE", "expiry": "", "strike": "-1", "lotsize": "1"},
    {"token": "f1", "symbol": "NIFTY30DEC26FUT", "name": "NIFTY", "instrumenttype": "FUTIDX", "exch_seg": "NFO", "expiry": "30DEC2026", "strike": "-1", "lotsize": "75"},
    {"token": "f2", "symbol": "RELIANCE30DEC26FUT", "name": "RELIANCE", "instrumenttype": "FUTSTK", "exch_seg": "NFO", "expiry": "30DEC2026", "strike": "-1", "lotsize": "500"},
    {"token": "g1", "symbol": "GOLD05FEB27FUT", "name": "GOLD", "instrumenttype": "FUTCOM", "exch_seg": "MCX", "expiry": "05FEB2027", "strike": "-1", "lotsize": "1"},
]
for k in range(900, 1300, 20):
    for typ in ("CE", "PE"):
        INSTR.append({"token": f"r{k}{typ}", "symbol": f"RELIANCE30DEC26{k}{typ}", "name": "RELIANCE",
                      "instrumenttype": "OPTSTK", "exch_seg": "NFO", "expiry": "30DEC2026",
                      "strike": f"{k * 100}.000000", "lotsize": "500"})
for k in range(1000, 1600, 50):
    for typ in ("CE", "PE"):
        INSTR.append({"token": f"n{k}{typ}", "symbol": f"NIFTY08DEC26{k}{typ}", "name": "NIFTY",
                      "instrumenttype": "OPTIDX", "exch_seg": "NFO", "expiry": "08DEC2026",
                      "strike": f"{k * 100}.000000", "lotsize": "75"})


def test_resampling():
    m5 = series(datetime(2026, 12, 1, 9, 15), 5, 150, 0.0)
    m20 = resample_intraday(m5, 20)
    assert m20[0][0].strftime("%H:%M") == "09:15" and m20[1][0].strftime("%H:%M") == "09:35"
    assert abs(sum(c[5] for c in m20) - sum(c[5] for c in m5)) < 1e-6
    assert len(resample_monthly(daily(90, 0))) in (3, 4)


def test_trend_detection():
    up = analyse_tf("1h", series(datetime(2026, 9, 1, 9, 15), 60, 200, 0.003, seed=2))
    dn = analyse_tf("1h", series(datetime(2026, 9, 1, 9, 15), 60, 200, -0.003, seed=3))
    assert up.score > 0.3 and dn.score < -0.3


def test_credibility_and_sentiment():
    f = RuleBasedFilter()
    good = Article("Reliance profit jumps 20%, beats estimates", "u", "Mint", domain="livemint.com")
    bad = Article("MULTIBAGGER ALERT!! join telegram for sure shot 10x", "u", "x", domain="randomblog.xyz")
    assert f.score(good) >= 0.85 and f.score(bad) < 0.2 and bad.flags
    assert score_text(good.title) > 0.5 and score_text("TCS shares slump after downgrade") < -0.5


def test_full_pipeline(tmp_path):
    uni = build_universe(INSTR, TODAY, stock_symbols=["RELIANCE", "TCS"])
    assert [u.key for u in uni] == ["NIFTY", "RELIANCE", "TCS", "GOLD"]
    drifts = {"NIFTY": (0.0006, 1200), "RELIANCE": (0.0008, 1100), "TCS": (-0.0008, 1000), "GOLD": (0.0005, 1300)}
    techs, prices = {}, {}
    for u in uni:
        b = base(*drifts[u.key]); techs[u.key] = analyse_all(build_timeframes(b)); prices[u.key] = b["5m"][-1][4]
    now = datetime(2026, 12, 5, 6, 0, tzinfo=timezone.utc)
    arts = [
        Article("Reliance Industries profit jumps, wins order", "a", "Mint", now - timedelta(hours=5), domain="livemint.com"),
        Article("Reliance shares rally to record high", "b", "Reuters", now - timedelta(hours=8), domain="reuters.com"),
        Article("TCS shares slump after downgrade", "c", "Economic Times", now - timedelta(hours=3), domain="economictimes.indiatimes.com"),
        Article("TCS multibagger rocket guaranteed!!", "d", "r/IndianStreetBets", now, domain="reddit.com", kind="social", engagement=50),
    ]
    tag_symbols(arts, compile_matchers({u.key: u.aliases for u in uni}))
    news, trusted, flagged = score_symbols(arts, RuleBasedFilter(), [u.key for u in uni], now=now)
    assert news["RELIANCE"].news_score > 0.3 and news["TCS"].news_score < -0.3
    assert len(flagged) == 1
    scored = [score(u, techs[u.key], news[u.key], 0.0, prices[u.key]) for u in uni]
    by = {s.u.key: s for s in scored}
    assert by["RELIANCE"].action == "BUY" and by["TCS"].action == "SELL"

    def quotes(ex):
        return {t: {"ltp": 25.0} for t in ex["NFO"]}
    recs = build(scored, INSTR, TODAY, quotes, 20000)
    assert recs["stocks"][0]["key"] == "RELIANCE" and recs["stocks"][0]["stop"] < recs["stocks"][0]["entry"]
    assert any(r["key"] == "TCS" and r["stop"] > r["entry"] for r in recs["stocks"])
    rel_opt = next(r for r in recs["options_buy"] if r["key"] == "RELIANCE")
    assert rel_opt["type"] == "CE" and rel_opt["capital"] == 25 * 500
    rel_sell = next(r for r in recs["options_sell"] if r["key"] == "RELIANCE")
    assert rel_sell["type"] == "PE" and rel_sell["strike"] < prices["RELIANCE"]
    assert any(r["key"] == "RELIANCE" for r in recs["futures"])
    # every tradeable row carries a per-lot estimate
    for cat in ("stocks", "futures", "options_buy", "options_sell"):
        for r in recs[cat]:
            e = r["est"]
            assert e and 20 <= e["win_prob"] <= 75 and e["profit_at_target"] > 0 and e["loss_at_stop"] > 0
            assert e["expected"] == round(e["win_prob"] / 100 * e["profit_at_target"] - (1 - e["win_prob"] / 100) * e["loss_at_stop"] - e["charges"]) or abs(e["expected"] - (e["win_prob"] / 100 * e["profit_at_target"] - (1 - e["win_prob"] / 100) * e["loss_at_stop"] - e["charges"])) < 0.01 * e["profit_at_target"] + 2
    assert rel_opt["est"]["per"] == "1 lot" and rel_opt["est"]["units"] == 500
    # VIX, depth and market context move the estimate
    from trader.strategy.estimate import market_context, refresh
    rel = next(s for s in scored if s.u.key == "RELIANCE")
    row = recs["stocks"][0]
    calm = build(scored, INSTR, TODAY, quotes, 20000, mkt=market_context(11, 0.5, 0.8, 0.3, 0.8),
                 flows={rel.u.token: {"book_imbalance": 0.5, "buy_qty": 3e5, "sell_qty": 1e5}})["stocks"][0]["est"]
    fear = build(scored, INSTR, TODAY, quotes, 20000, mkt=market_context(28, -0.5, -1.5, -0.3, 0.2),
                 flows={rel.u.token: {"book_imbalance": -0.5}})["stocks"][0]["est"]
    assert calm["win_prob"] > row["est"]["win_prob"] > fear["win_prob"] and calm["expected"] > fear["expected"]
    assert fear["range_today"] > calm["range_today"]
    assert any(d["label"] == "India VIX" for d in fear["drivers"])
    live = refresh(calm, {"vix": 18, "nifty_change": -1.0, "news_score": -0.6, "direction": 1})
    assert live["win_prob"] < calm["win_prob"] and live["live_notes"]
    payload = {"generated": "test", "data_note": "synthetic", "capital_per_trade": 20000, "warnings": [],
               "recommendations": recs,
               "news": {"trusted": [{"title": a.title, "url": a.url, "source": a.source, "trust": a.trust_score,
                                     "sentiment": a.sentiment, "symbols": a.symbols, "flags": a.flags} for a in trusted],
                        "flagged": [], "errors": []}}
    html = render(payload, tmp_path / "d.html").read_text()
    assert "Trading Signals" in html and "RELIANCE" in html and "</script><" not in html.split('type="application/json">')[1].split("</script>")[0]


def test_index_options_nse_bse_and_expiry_day():
    """Sensex (BSE / BFO) with a contract expiring TODAY and next week; Nifty on NFO."""
    instr = list(INSTR) + [
        {"token": "99919000", "symbol": "SENSEX", "name": "SENSEX", "instrumenttype": "AMXIDX", "exch_seg": "BSE",
         "expiry": "", "strike": "0", "lotsize": "1"},
        {"token": "sf", "symbol": "SENSEX24DEC26FUT", "name": "SENSEX", "instrumenttype": "FUTIDX", "exch_seg": "BFO",
         "expiry": "24DEC2026", "strike": "-1", "lotsize": "20"}]
    for exp, tag in (("05DEC2026", "S0"), ("10DEC2026", "S1")):
        for k in range(1000, 1600, 50):
            for typ in ("CE", "PE"):
                instr.append({"token": f"{tag}{k}{typ}", "symbol": f"SENSEX{exp[:5]}{exp[7:]}{k}{typ}", "name": "SENSEX",
                              "instrumenttype": "OPTIDX", "exch_seg": "BFO", "expiry": exp,
                              "strike": f"{k * 100}.000000", "lotsize": "20"})
    uni = build_universe(instr, TODAY, stock_symbols=["RELIANCE"])
    sx = next(u for u in uni if u.key == "SENSEX")
    assert sx.category == "index" and sx.exchange == "BSE" and sx.fno_ex == "BFO" and sx.fno
    techs, prices = {}, {}
    for u in uni:
        b = base(0.0008, 1250 if u.category == "index" else 1100)
        techs[u.key] = analyse_all(build_timeframes(b)); prices[u.key] = b["5m"][-1][4]
    from trader.news.aggregate import SymbolNews
    scored = [score(u, techs[u.key], SymbolNews(u.key), 0.0, prices[u.key]) for u in uni]
    seen_ex = set()

    def quotes(ex):
        seen_ex.update(ex)
        return {t: {"ltp": 30.0} for toks in ex.values() for t in toks}
    recs = build(scored, instr, TODAY, quotes, 20000)
    assert "BFO" in seen_ex and "NFO" in seen_ex
    ib = recs["index_options_buy"]
    sensex = [r for r in ib if r["underlying"] == "SENSEX"]
    assert {r["days_to_expiry"] for r in sensex} == {0, 5}           # expiry-day contract and next week
    zero = next(r for r in sensex if r["expiry_day"])
    assert "EXPIRY DAY" in zero["plain"] and zero["order"]["exchange"] == "BFO" and zero["est"]
    assert any(r["underlying"] == "NIFTY" for r in ib)
    assert not any(r.get("underlying") in ("NIFTY", "SENSEX") for r in recs["options_buy"])   # stock options only there
    assert any(r["order"]["exchange"] == "BFO" for r in recs["futures"])
    st = {r["key"]: r for r in recs["index_status"]}
    assert st["SENSEX"]["expiry_today"] and st["SENSEX"]["weekly"] == "Thursday" and st["NIFTY"]["weekly"] == "Tuesday"
    from trader.trading.charges import compute
    assert compute("option_buy", "INTRADAY", "BFO", "BUY", 20, 30, 40)["segment"] == "bse_options"
    # illiquid contracts are left out (no trades today / wide spread)
    def thin(ex):
        return {t: {"ltp": 30.0, "tradeVolume": 0 if t.startswith("S0") else 900,
                    "depth": {"buy": [{"price": 29.8}], "sell": [{"price": 30.2 if not t.startswith("S1") else 40.0}]}}
                for toks in ex.values() for t in toks}
    r2 = build(scored, instr, TODAY, thin, 20000)
    assert not any(r["underlying"] == "SENSEX" for r in r2["index_options_buy"])
    assert any("no trades" in x["why"] for x in r2["skipped_illiquid"]) and any("spread" in x["why"] for x in r2["skipped_illiquid"])
    assert any(r["underlying"] == "NIFTY" for r in r2["index_options_buy"])


def test_commodity_options_and_money_per_lot():
    instr = list(INSTR) + [
        {"token": "cr", "symbol": "CRUDEOIL18DEC26FUT", "name": "CRUDEOIL", "instrumenttype": "FUTCOM", "exch_seg": "MCX",
         "expiry": "18DEC2026", "strike": "-1", "lotsize": "100"},
        {"token": "ld", "symbol": "LEAD31DEC26FUT", "name": "LEAD", "instrumenttype": "FUTCOM", "exch_seg": "MCX",
         "expiry": "31DEC2026", "strike": "-1", "lotsize": "5"}]
    for k in range(1000, 1300, 50):
        for typ in ("CE", "PE"):
            instr.append({"token": f"co{k}{typ}", "symbol": f"CRUDEOIL15DEC26{k}{typ}", "name": "CRUDEOIL",
                          "instrumenttype": "OPTFUT", "exch_seg": "MCX", "expiry": "15DEC2026",
                          "strike": f"{k * 100}.000000", "lotsize": "100"})
    uni = build_universe(instr, TODAY, stock_symbols=["RELIANCE"])
    techs, prices = {}, {}
    for u in uni:
        b = base(0.0008, 1100); techs[u.key] = analyse_all(build_timeframes(b)); prices[u.key] = b["5m"][-1][4]
    from trader.news.aggregate import SymbolNews
    scored = [score(u, techs[u.key], SymbolNews(u.key), 0.0, prices[u.key]) for u in uni]
    recs = build(scored, instr, TODAY, lambda ex: {t: {"ltp": 30.0} for toks in ex.values() for t in toks}, 20000)
    cb = recs["commodity_options_buy"]
    assert cb and all(r["order"]["exchange"] == "MCX" and r["underlying"] == "CRUDEOIL" for r in cb)
    assert cb[0]["capital"] == 3000                                   # premium 30 x 100 barrels
    lead = next(r for r in recs["commodities"] if r["key"] == "LEAD")
    assert lead["units"] == 5000 and lead["order"]["mult"] == 1000
    assert abs(lead["contract_value"] - lead["price"] * 5000) < 100 and lead["margin_approx"] > 0
    crude = next(r for r in recs["commodities"] if r["key"] == "CRUDEOIL")
    assert crude["units"] == 100 and crude["order"]["mult"] == 1


def test_busy_commodity_options_shown_on_wait():
    from trader.strategy import recommend as R
    instr = list(INSTR) + [
        {"token": "cr", "symbol": "CRUDEOIL18DEC26FUT", "name": "CRUDEOIL", "instrumenttype": "FUTCOM", "exch_seg": "MCX",
         "expiry": "18DEC2026", "strike": "-1", "lotsize": "100"}]
    for k in range(1000, 1300, 50):
        for typ in ("CE", "PE"):
            instr.append({"token": f"co{k}{typ}", "symbol": f"CRUDEOIL15DEC26{k}{typ}", "name": "CRUDEOIL",
                          "instrumenttype": "OPTFUT", "exch_seg": "MCX", "expiry": "15DEC2026",
                          "strike": f"{k * 100}.000000", "lotsize": "100"})
    uni = build_universe(instr, TODAY, stock_symbols=["RELIANCE"])
    techs, prices = {}, {}
    for u in uni:
        b = base(0.0, 1100); techs[u.key] = analyse_all(build_timeframes(b)); prices[u.key] = b["5m"][-1][4]
    from trader.news.aggregate import SymbolNews
    scored = [score(u, techs[u.key], SymbolNews(u.key), 0.0, prices[u.key]) for u in uni]
    for s in scored:
        if s.u.key == "CRUDEOIL":
            s.action, s.final = "WAIT", -0.1
    recs = build(scored, instr, TODAY, lambda ex: {t: {"ltp": 30.0} for toks in ex.values() for t in toks}, 20000)
    cb = [r for r in recs["commodity_options_buy"] if r["underlying"] == "CRUDEOIL"]
    assert cb and cb[0]["type"] == "PE" and cb[0].get("lean") and "LOW CONFIDENCE" in cb[0]["plain"]
    assert not [r for r in recs["commodity_options_sell"] if r["underlying"] == "CRUDEOIL"]
