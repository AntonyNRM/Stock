"""Offline test of the full live cycle (pipeline + holdings + page), using cached synthetic data."""
import json
from datetime import datetime, timedelta, timezone

from tests.test_pipeline import INSTR, base
from trader.data.cache import JsonCache
from trader.dashboard.render import page
from trader.news.base import Article
from trader.pipeline import Pipeline, market_status, to_jsonable


def rows(candles):
    return [[c[0].isoformat(), c[1], c[2], c[3], c[4], c[5]] for c in candles]


def setup_cache(d):
    c = JsonCache(d)
    c.set("instruments_all", INSTR)
    c.set("nifty50", ["RELIANCE", "TCS"])
    tokens = {"99926000": (0.0006, 1200), "2885": (0.0008, 1100), "11536": (-0.0008, 1000), "g1": (0.0005, 1300)}
    ex = {"99926000": "NSE", "2885": "NSE", "11536": "NSE", "g1": "MCX"}
    for tok, (drift, p0) in tokens.items():
        for tf, cs in base(drift, p0).items():
            c.set(f"candles_{ex[tok]}_{tok}_{tf}", rows(cs))
    now = datetime.now(timezone.utc)
    arts = [
        Article("Reliance Industries profit jumps, wins order", "a", "Mint", now - timedelta(hours=5), domain="livemint.com"),
        Article("TCS shares slump after downgrade", "c", "Economic Times", now - timedelta(hours=3), domain="economictimes.indiatimes.com"),
        Article("TCS to the moon, guaranteed multibagger!!", "d", "r/IndianStreetBets", now, domain="reddit.com", kind="social", engagement=40),
        Article("Global stocks rally as Fed signals rate cut", "w", "Reuters", now - timedelta(hours=2), domain="reuters.com", symbols=["WORLD"]),
        Article("Reliance discussion: results look strong, growth ahead", "r", "r/IndianStockMarket", now, domain="reddit.com", kind="social", engagement=12),
    ]
    c.set("news_latest", [to_jsonable(a) for a in arts])
    c.set("holdings_latest", [
        {"tradingsymbol": "TCS-EQ", "exchange": "NSE", "quantity": "10", "averageprice": "1100", "ltp": "0"},
        {"tradingsymbol": "RELIANCE-EQ", "exchange": "NSE", "quantity": "5", "averageprice": "2200", "ltp": "0"},
    ])
    c.set("fund_RELIANCE", {"symbol": "RELIANCE", "years": [{"year": "2026", "revenue": 1e12, "net_income": 8e10},
                                                           {"year": "2025", "revenue": 9e11, "net_income": 7e10}],
                            "revenue_growth_pct": 11.1, "profit_growth_pct": 14.3})
    c.set("fund_TCS", {"symbol": "TCS", "years": [], "error": "x"})
    return c


def test_offline_cycle(tmp_path):
    setup_cache(tmp_path / "cache")
    settings = {"mode": "paper", "cache": {"dir": str(tmp_path / "cache"), "instruments_max_age_hours": 99999},
                "risk": {"max_capital_per_trade_inr": 20000}, "news": {}}
    p = Pipeline(settings, offline=True, log=lambda m: None)
    out = p.run_cycle()
    recs = out["recommendations"]
    json.dumps(out, default=str)
    rel = next(r for r in recs["stocks"] if r["key"] == "RELIANCE")
    w = rel["why"]
    assert w["chart"] and w["news"] and w["world"] and w["social"] and "BUY" in w["verdict"]
    assert "revenue" in w["fundamentals"]
    tcs = next(r for r in recs["all"] if r["key"] == "TCS")
    assert tcs["why"]["fake"] and "BUY (hype)" in tcs["why"]["fake"][0]["treatment"]
    hold = {h["key"]: h for h in recs["holdings"]}
    assert hold["TCS"]["verdict"] in {"SELL", "BOOK PROFIT", "HOLD WITH STOP"}
    assert hold["RELIANCE"]["verdict"] == "AVERAGE DOWN"   # bullish and far below the 2200 avg
    assert "<script" in page() and "null" in page()


def test_market_status():
    sat = datetime(2026, 12, 5, 11, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    mon = datetime(2026, 12, 7, 10, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    assert market_status(sat)["any_open"] is False and market_status(mon)["nse_open"] is True
