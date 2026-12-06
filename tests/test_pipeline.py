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
    payload = {"generated": "test", "data_note": "synthetic", "capital_per_trade": 20000, "warnings": [],
               "recommendations": recs,
               "news": {"trusted": [{"title": a.title, "url": a.url, "source": a.source, "trust": a.trust_score,
                                     "sentiment": a.sentiment, "symbols": a.symbols, "flags": a.flags} for a in trusted],
                        "flagged": [], "errors": []}}
    html = render(payload, tmp_path / "d.html").read_text()
    assert "Trading Signals" in html and "RELIANCE" in html and "</script><" not in html.split('type="application/json">')[1].split("</script>")[0]
