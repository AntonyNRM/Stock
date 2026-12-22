"""Related companies, court/regulator events and the market database (no network)."""
from datetime import datetime, timedelta, timezone

from trader.graph.db import MarketDB
from trader.graph.events import detect
from trader.graph.links import LinkAnalyzer, pack_for_claude
from trader.news.aggregate import SymbolNews
from trader.news.base import Article

NOW = datetime.now(timezone.utc)


def art(title, syms, trust=0.9, sent=0.0, days=1):
    a = Article(title=title, url="https://livemint.com/x", source="Mint", published=NOW - timedelta(days=days),
                domain="livemint.com", symbols=list(syms))
    a.trust_score, a.sentiment = trust, sent
    return a


def news(score, n=3, head="headline"):
    s = SymbolNews("X"); s.news_score = score; s.trusted_count = n
    s.headlines = [{"title": head, "url": "u", "source": "Mint", "sentiment": score, "age_h": 3}]
    return s


def test_detect_events():
    t = {e["type"] for e in detect("SEBI show-cause notice to XYZ over disclosure lapses")}
    assert "regulator" in t
    assert {e["type"] for e in detect("HAL bags order worth Rs 5,000 crore")} >= {"order_win"}
    t = {e["type"] for e in detect("Company wins arbitration case against contractor in High Court")}
    assert "court_win" in t and "court" not in t
    assert detect("Shares trade flat") == []


def test_db_roundtrip(tmp_path):
    db = MarketDB(tmp_path / "m.db")
    n = db.add_news([art("NCLT admits insolvency plea against ABC Ltd", ["ABC"]),
                     art("NCLT admits insolvency plea against ABC Ltd", ["ABC"])], detect)
    assert n == 1
    ev = db.events_of("ABC")
    assert {e["type"] for e in ev} >= {"insolvency", "court"}
    db.add_signals([{"key": "ABC", "action": "SELL", "score": -0.3, "why": {"links": {"score": -0.1}}}])
    st = db.stats()
    assert st["news"] == 1 and st["signals"] == 1
    out = db.export_json(tmp_path / "export")
    assert (out / "events.json").exists()


def test_supplier_hit_by_customer_news(tmp_path):
    db = MarketDB(tmp_path / "m.db")
    la = LinkAnalyzer(db)
    res = la.analyse(["MSUMI", "MARUTI", "TCS"], {"MARUTI": news(-0.6, head="Maruti sales slump"),
                                                  "G:SUZUKI": news(-0.4), "G:MSFT": news(0.5)},
                     {"MSUMI": "Motherson Sumi Wiring", "MARUTI": "Maruti Suzuki", "TCS": "TCS"})
    m = res["MSUMI"]
    assert m["score"] < 0
    top = m["items"][0]
    assert top["other"] == "MARUTI" and top["relation"] == "customer" and top["effect"] < 0
    assert res["MARUTI"]["score"] < 0          # parent Suzuki's bad news
    assert res["TCS"]["score"] > 0             # Microsoft partner news
    assert "Maruti" in " ".join(m["summary"])
    p = pack_for_claude({"why": {"links": m}})
    assert p["related"][0]["company"] == "Maruti Suzuki"


def test_court_case_on_related_company_and_own_events(tmp_path):
    db = MarketDB(tmp_path / "m.db")
    la = LinkAnalyzer(db)
    db.add_news([art("Maruti Suzuki faces CCI probe and penalty over discounts", ["MARUTI"]),
                 art("Motherson Sumi Wiring bags order worth Rs 900 crore", ["MSUMI"])], detect)
    res = la.analyse(["MSUMI"], {}, {"MSUMI": "Motherson Sumi Wiring", "MARUTI": "Maruti Suzuki"})["MSUMI"]
    assert res["events_score"] > 0                         # own order win
    abouts = {e["about"] for e in res["events"]}
    assert "Maruti Suzuki" in abouts                       # customer's regulator trouble shows up
    assert any(i["other"] == "MARUTI" and i["effect"] < 0 for i in res["items"])


class FakeCache(dict):
    def get(self, k, *a):
        return dict.get(self, k)

    def set(self, k, v):
        self[k] = v


def test_claude_fills_missing_links(tmp_path):
    db = MarketDB(tmp_path / "m.db")

    class A:
        enabled = True

        def relations(self, stocks):
            return {"companies": [{"symbol": "NEWCO", "links": [
                {"other_name": "Apple", "other_symbol": "", "is_global": True, "type": "customer", "strength": 0.6, "note": "assembles iPhones"},
                {"other_name": "Dixon", "other_symbol": "DIXON", "is_global": False, "type": "peer", "strength": 0.3, "note": "EMS"}]}]}
    la = LinkAnalyzer(db, analyst=A())
    c = FakeCache()
    assert la.fill_missing([{"symbol": "NEWCO", "name": "NewCo", "sector": None}], c) == 2
    rel = db.relations_of("NEWCO")
    assert any(r["dst"] == "G:APPLE" and r["type"] == "supplier" for r in rel)
    assert "G:APPLE" in la.entities()
    assert la.fill_missing([{"symbol": "NEWCO", "name": "NewCo", "sector": None}], c) == 0   # not asked again
