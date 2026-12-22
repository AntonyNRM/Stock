import time

from trader.data.cache import JsonCache
from trader.data.instruments import classify, find, split_segments
from trader.news.base import AllowAllFilter, Article, trusted
from trader.news.rss import parse_rss

SAMPLE = [
    {"token": "2885", "symbol": "RELIANCE-EQ", "name": "RELIANCE", "instrumenttype": "", "exch_seg": "NSE"},
    {"token": "99926000", "symbol": "Nifty 50", "name": "NIFTY", "instrumenttype": "AMXIDX", "exch_seg": "NSE"},
    {"token": "1", "symbol": "NIFTY26DECFUT", "name": "NIFTY", "instrumenttype": "FUTIDX", "exch_seg": "NFO"},
    {"token": "2", "symbol": "NIFTY26DEC24000CE", "name": "NIFTY", "instrumenttype": "OPTIDX", "exch_seg": "NFO"},
    {"token": "3", "symbol": "GOLD26DECFUT", "name": "GOLD", "instrumenttype": "FUTCOM", "exch_seg": "MCX"},
    {"token": "4", "symbol": "USDINR", "name": "USDINR", "instrumenttype": "FUTCUR", "exch_seg": "CDS"},
]
SETTINGS = {"segments": {"equity": ["NSE"], "futures_options": ["NFO"], "commodities": ["MCX"]}}


def test_cache_roundtrip_and_expiry(tmp_path):
    c = JsonCache(tmp_path)
    c.set("a/b", {"x": 1})
    assert c.get("a/b") == {"x": 1}
    assert c.get("a/b", max_age_seconds=60) == {"x": 1}
    time.sleep(0.05)
    assert c.get("a/b", max_age_seconds=0.01) is None
    assert c.get("missing") is None


def test_classify_and_split():
    assert classify(SAMPLE[0]) == "equity"
    assert classify(SAMPLE[1]) == "index"
    assert classify(SAMPLE[3]) == "option"
    seg = split_segments(SAMPLE, SETTINGS)
    assert [i["token"] for i in seg["equity"]] == ["2885"]
    assert [i["token"] for i in seg["index"]] == ["99926000"]
    assert [i["token"] for i in seg["futures_options"]] == ["1", "2"]
    assert [i["token"] for i in seg["commodities"]] == ["3"]


def test_find():
    assert find(SAMPLE, "NSE", "reliance-eq")["token"] == "2885"
    assert find(SAMPLE, "NSE", "Nifty 50")["token"] == "99926000"
    assert find(SAMPLE, "BSE", "RELIANCE-EQ") is None


def test_rss_parse_and_filter():
    xml = b"""<rss><channel>
      <item><title>Markets rally</title><link>https://x/1</link>
            <pubDate>Fri, 04 Dec 2026 10:00:00 +0530</pubDate></item>
      <item><title>Bad date</title><link>https://x/2</link><pubDate>nope</pubDate></item>
    </channel></rss>"""
    arts = parse_rss(xml, "test")
    assert [a.title for a in arts] == ["Markets rally", "Bad date"]
    assert arts[0].published.year == 2026 and arts[1].published is None

    class Strict:
        def score(self, a: Article) -> float:
            return 0.0 if "Bad" in a.title else 0.9

    assert len(trusted(arts, AllowAllFilter())) == 2
    assert [a.title for a in trusted(arts, Strict())] == ["Markets rally"]


def test_paper_mode_enforced(tmp_path):
    import pytest
    from trader.config import load_settings
    p = tmp_path / "s.yaml"
    p.write_text("mode: live\n")
    with pytest.raises(ValueError):
        load_settings(p)
