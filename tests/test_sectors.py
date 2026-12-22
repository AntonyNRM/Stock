"""Sector analysis with fake prices and news (no network)."""
import json
import random
from datetime import datetime, timedelta, timezone

from trader.data.cache import JsonCache
from trader.news.base import Article
from trader.sectors.archive import NewsArchive, month_windows
from trader.sectors.catalog import SECTORS, tag_sectors, yahoo_to_sector
from trader.sectors.engine import SectorEngine, combine, correlation, label
from trader.sectors.prices import basket, cagr, ret


def fake_prices(sym):
    rnd = random.Random(sym)
    drift = 0.02 if sym in SECTORS["POWER"]["reps"] else -0.015 if sym in SECTORS["MEDIA"]["reps"] else 0.008
    out, p = {}, 100.0
    t = datetime.now(timezone.utc).replace(day=1)
    months = [w[0] for w in month_windows(70, t)]
    for m in months:
        p *= 1 + drift + rnd.gauss(0, 0.03)
        out[m.strftime("%Y-%m")] = round(p, 2)
    return out


def fake_news(query, window):
    if "after:" in window:
        start = datetime.strptime(window.split("after:")[1][:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    else:
        start = datetime.now(timezone.utc) - timedelta(days=1)
    good = "power" in query or "defence" in query
    bad = "media" in query
    word = "surges to record high on strong order win" if good else "slumps as profit falls, downgrade" if bad else "update"
    return [Article(title=f"{query} {word} #{i} {window}", url=f"https://economictimes.com/{i}", source="Economic Times",
                    published=start + timedelta(days=2 + i), domain="economictimes.com") for i in range(4)]


def engine(tmp_path, **kw):
    return SectorEngine({"analysis": {"backfill_months": 4, "backfill_pause_seconds": 0}}, tmp_path, JsonCache(tmp_path / "cache"),
                        price_fetch=fake_prices, news_fetch=fake_news,
                        fund_fetch=lambda syms: {s: {"revenue_growth_pct": 15.0} for s in syms},
                        sector_lookup=lambda s: "CHEMICALS", log=lambda *_: None, **kw)


def test_catalog_helpers():
    assert "BANKS" in tag_sectors("Private bank credit growth slows")
    assert "POWER" in tag_sectors("Record power demand this summer", [])
    assert tag_sectors("x", ["TCS"]) == ["IT"]
    assert yahoo_to_sector("Financial Services", "Banks - Regional") == "BANKS"
    assert yahoo_to_sector("Technology", "Information Technology Services") == "IT"
    assert label(0.4) == "Strong" and label(-0.4) == "Avoid"


def test_price_maths():
    idx = basket([{"2025-01": 100, "2025-02": 110}, {"2025-01": 50, "2025-02": 50}])
    assert round(idx["2025-02"], 2) == 105.0
    s = {f"20{20 + i // 12}-{i % 12 + 1:02d}": 100 * 1.01 ** i for i in range(40)}
    assert round(ret(s, 12), 1) == round((1.01 ** 12 - 1) * 100, 1)
    assert cagr(s, 3) is not None


def test_combine_weights_and_ai():
    s, c = combine({"mom3": 1.0}, 0.0, "2y")
    assert 0 < s < 1 and "theme" in c
    s2, c2 = combine({}, 0.5, "10y", ai=-1.0)
    assert round(s2, 3) == round(0.7 * 0.5 - 0.3, 3) and "ai" in c2


def test_archive_dedup_and_persist(tmp_path):
    a = NewsArchive(tmp_path)
    arts = [Article(title="Power demand hits record high", url="u", source="Mint", domain="livemint.com",
                    published=datetime.now(timezone.utc))]
    assert a.add(arts) == 1 and a.add(arts) == 0
    b = NewsArchive(tmp_path)          # reload from disk
    assert len(b) == 1 and "POWER" in b.items[0]["sectors"]
    assert b.query("POWER")[0]["sentiment"] > 0


def test_full_run(tmp_path):
    e = engine(tmp_path)
    res = e.run(holdings=["TCS", "NIFTYBEES", "PRIVISCL", "SOMETHING"])
    assert set(res["sectors"]) == set(SECTORS)
    assert res["archive"]["articles"] > 50 and res["archive"]["backfill_left"] == 0
    best2, worst2 = res["best"]["2y"], res["worst"]["2y"]
    assert "POWER" in best2[:3] and "MEDIA" in worst2[:3]
    p = res["sectors"]["POWER"]
    assert p["scores"]["10y"] > 0.3 and p["reasons"]["2y"] and p["monthly"]
    assert res["holdings_sector"] == {"TCS": "IT", "NIFTYBEES": "BROAD", "PRIVISCL": "CHEMICALS", "SOMETHING": "CHEMICALS"}
    assert res["trend"]["series"]["POWER"][-1]["rank"] >= 1
    st = res["sectors"]["POWER"]["stocks"]
    assert len(st) >= 5 and all(set(x["scores"]) == {"2y", "3y", "5y", "10y"} for x in st)
    assert sorted(x["rank"]["5y"] for x in st) == list(range(1, len(st) + 1))
    assert any(x["name"] == "NTPC" for x in st) and any(x["name"] == "Power Grid" for x in st)
    ex = st[0]["expected"]["5y"]
    assert ex["low"] < ex["mid"] < ex["high"] and ex["total_mid"] > 0 and ex["years"] == 5
    assert res["sectors"]["POWER"]["expected"]["10y"]["mid"] > res["sectors"]["MEDIA"]["expected"]["10y"]["mid"]
    assert st[0]["reasons"]["2y"] and res["top_stocks"]["10y"][0]["sector"]
    assert isinstance(res["trend"]["changes"], list)
    # saved to disk: latest + one snapshot per day
    assert json.loads((tmp_path / "data/analysis/sectors_latest.json").read_text())["sectors"]
    e.run(fetch=False)
    assert len((tmp_path / "data/analysis/sector_history.jsonl").read_text().splitlines()) == 1


def test_backfill_runs_once(tmp_path):
    calls = []
    e = engine(tmp_path)
    e.news_fetch = lambda q, w: calls.append(w) or []
    e.backfill(limit=1000, pause=0)
    n = len(calls)
    assert n == 3 * len(SECTORS)
    e.backfill(limit=1000, pause=0)
    assert len(calls) == n


def test_correlation_note():
    rows = [{"month": f"m{i}", "articles": 5, "mood": m, "return": r, "nifty": 0}
            for i, (m, r) in enumerate([(.1, 2), (-.1, -3), (.2, 4), (-.2, -1), (.05, 1), (-.05, -2)])]
    c = correlation(rows)
    assert c["same_month"] > 0.4


def test_expected_ranges():
    from trader.sectors.engine import expected
    a, b = expected(0.5, "2y", 20, 25, 30), expected(0.5, "10y", 20, 25, 30)
    assert a["mid"] > b["mid"] > 11            # longer horizon pulled back toward the market average
    assert (a["high"] - a["low"]) > (b["high"] - b["low"])   # range narrows over more years
    assert expected(-0.6, "5y", -5, -8, 35)["mid"] < 11
