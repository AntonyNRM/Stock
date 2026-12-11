"""Sector analysis: best and worst sectors for 2, 3, 5 and 10 years, and why ratings changed.

Workflow of one run (scripts/serve.py runs it in the background every few hours):
  1. Latest sector news (Google News, last 2 days)  -> saved to the permanent news archive
  2. Back-fill: one search per sector per month for the last 12 months (only once, then cached)
  3. Prices: monthly closes of each sector basket vs Nifty 50 (Yahoo, cached a day)
  4. Company results: revenue growth of the sector's main stocks (Yahoo, cached a day)
  5. Optional: Claude's outlook per sector and horizon (once a day, needs credits)
  6. Score = long-term themes + price trend + news trend + results (+ Claude), weighted per horizon
  7. Trend table: the same score re-built for each past month, so a change can be traced to the
     news and price moves that caused it. Daily snapshots are also kept in sector_history.jsonl.
"""
from __future__ import annotations

import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from trader.data.cache import JsonCache
from trader.sectors.archive import NewsArchive, month_windows
import re

from trader.sectors.catalog import ETFS_BROAD, H, SECTORS, STOCK_SECTOR, sector_stocks, yahoo_to_sector
from trader.sectors.catalog import NAMES as STOCK_NAMES
from trader.sectors.prices import NIFTY, basket, cagr, get_monthly, monthly_returns, ret

# How much each input counts, per horizon. Long horizons lean on structural themes,
# short horizons on recent prices, news and results.
WEIGHTS = {
    "2y": {"theme": .25, "news30": .15, "news365": .10, "mom3": .10, "mom12": .15, "fund": .15, "long": .10},
    "3y": {"theme": .35, "news30": .08, "news365": .10, "mom3": .07, "mom12": .12, "fund": .15, "long": .13},
    "5y": {"theme": .50, "news30": .05, "news365": .08, "mom3": .03, "mom12": .07, "fund": .12, "long": .15},
    "10y": {"theme": .65, "news30": .03, "news365": .05, "mom3": .00, "mom12": .04, "fund": .10, "long": .13},
}
AI_SHARE = 0.3

# Expected-return estimate (rough, shown as a range)
BASE_RETURN = 11.0          # Nifty 50's long-run average, % a year (roughly 11-12% over 20+ years)
SHRINK = {"2y": 1.0, "3y": 0.9, "5y": 0.75, "10y": 0.6}   # longer = more pull back to the market average
YEARS = {"2y": 2, "3y": 3, "5y": 5, "10y": 10}


def expected(score: float, h: str, rev: float | None, cagr3: float | None, vol: float | None) -> dict:
    """Estimated return % a year for horizon h, with a range (about 2 in 3 chance of landing inside).

    middle = 11% market average + 8% x score, blended with recent revenue growth and 3-year price growth,
             then pulled back toward 11% for longer horizons.
    range  = middle +/- yearly volatility / sqrt(years)  (volatility from 5 years of monthly prices).
    """
    parts, w = [BASE_RETURN + 8 * score], [0.6]
    if rev is not None:
        parts.append(max(-5.0, min(25.0, rev))); w.append(0.25)
    if cagr3 is not None:
        parts.append(max(-10.0, min(30.0, cagr3))); w.append(0.15)
    raw = sum(p * x for p, x in zip(parts, w)) / sum(w)
    mid = max(-15.0, min(35.0, BASE_RETURN + (raw - BASE_RETURN) * SHRINK[h]))
    n = YEARS[h]
    band = (vol or 25.0) / math.sqrt(n)
    lo, hi = mid - band, mid + band
    tot = lambda r: round(((1 + r / 100) ** n - 1) * 100)
    return {"low": round(lo, 1), "mid": round(mid, 1), "high": round(hi, 1), "years": n,
            "total_low": tot(lo), "total_mid": tot(mid), "total_high": tot(hi)}


def yearly_vol(m: dict) -> float | None:
    r = list(monthly_returns(m).values())[-60:]
    if len(r) < 12:
        return None
    mu = sum(r) / len(r)
    return math.sqrt(sum((x - mu) ** 2 for x in r) / (len(r) - 1)) * math.sqrt(12)


# Ranking stocks inside a sector, per horizon
STOCK_W = {
    "2y": {"sector": .20, "mom12": .15, "mom3": .05, "long": .10, "rev": .15, "prof": .10, "news": .12, "events": .08, "size": .05},
    "3y": {"sector": .22, "mom12": .12, "mom3": .03, "long": .12, "rev": .15, "prof": .10, "news": .10, "events": .08, "size": .08},
    "5y": {"sector": .25, "mom12": .08, "mom3": .00, "long": .15, "rev": .17, "prof": .10, "news": .07, "events": .08, "size": .10},
    "10y": {"sector": .28, "mom12": .05, "mom3": .00, "long": .15, "rev": .17, "prof": .10, "news": .05, "events": .08, "size": .12},
}


def clamp(x: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def label(s: float) -> str:
    if s >= 0.35: return "Strong"
    if s >= 0.15: return "Good"
    if s > -0.15: return "Neutral"
    if s > -0.3: return "Weak"
    return "Avoid"


def mstr(d: datetime) -> str:
    return d.strftime("%Y-%m")


def components(key: str, at: datetime, idx: dict, nifty: dict, archive: NewsArchive,
               fund_growth: float | None) -> tuple[dict, dict]:
    """Inputs (-1..1) for one sector as of time `at`, plus the raw numbers behind them."""
    m = mstr(at - timedelta(seconds=1))
    raw, c = {}, {}
    for n, k, scale in ((3, "mom3", 10), (12, "mom12", 20)):
        a, b = ret(idx, n, m), ret(nifty, n, m)
        if a is not None and b is not None:
            raw[k] = round(a - b, 1); raw[k + "_abs"] = round(a, 1)
            c[k] = math.tanh(raw[k] / scale)
    a, b = cagr(idx, 3, m), cagr(nifty, 3, m)
    if a is not None and b is not None:
        raw["long"] = round(a - b, 1); raw["long_abs"] = round(a, 1)
        c["long"] = math.tanh(raw["long"] / 8)
    for k, days, mult in (("news30", 30, 2.5), ("news365", 365, 3.0)):
        mood, n = archive.mood(archive.query(key, at - timedelta(days=days), at))
        raw[k] = round(mood, 3); raw[k + "_n"] = n
        if n >= 3:
            c[k] = clamp(mood * mult)
    if fund_growth is not None:
        raw["fund"] = round(fund_growth, 1)
        c["fund"] = math.tanh((fund_growth - 10) / 15)
    return c, raw


def combine(c: dict, theme: float, horizon: str, ai: float | None = None) -> tuple[float, dict]:
    w = WEIGHTS[horizon]
    parts = {"theme": theme} | c
    tot = sum(w[k] for k in parts if k in w and w[k] > 0)
    contrib = {k: w[k] * v / tot for k, v in parts.items() if w.get(k, 0) > 0}
    s = sum(contrib.values())
    if ai is not None:
        s = (1 - AI_SHARE) * s + AI_SHARE * ai
        contrib = {k: v * (1 - AI_SHARE) for k, v in contrib.items()} | {"ai": AI_SHARE * ai}
    return round(clamp(s), 3), contrib


def words(k: str, raw: dict, sec: dict, horizon: str, ai: dict | None) -> str:
    if k == "theme":
        t = sec["themes"][horizon]
        return f"Long-term themes ({'+' if t >= 0 else ''}{t:.2f}): {sec['thesis'] if t >= 0 else sec['risks']}"
    if k == "mom3":
        return f"Price over 3 months: {raw['mom3_abs']:+.1f}% ({raw['mom3']:+.1f}% vs Nifty)"
    if k == "mom12":
        return f"Price over 1 year: {raw['mom12_abs']:+.1f}% ({raw['mom12']:+.1f}% vs Nifty)"
    if k == "long":
        return f"3-year growth: {raw['long_abs']:+.1f}% a year ({raw['long']:+.1f}% a year vs Nifty)"
    if k == "news30":
        return f"News last 30 days: {_mood_word(raw['news30'])} ({raw['news30_n']} trusted articles, mood {raw['news30']:+.2f})"
    if k == "news365":
        return f"News last 12 months: {_mood_word(raw['news365'])} ({raw['news365_n']} articles, mood {raw['news365']:+.2f})"
    if k == "fund":
        return f"Company results: main stocks' revenue grew {raw['fund']:+.1f}% (median, latest year)"
    if k == "ai" and ai:
        return f"Claude: {ai.get('thesis', '')}"
    return k


def _mood_word(m: float) -> str:
    return "mostly positive" if m > 0.05 else "mostly negative" if m < -0.05 else "mixed"


NAMES = {"theme": "long-term themes", "mom3": "3-month price trend", "mom12": "1-year price trend",
         "long": "3-year growth", "news30": "news mood (30 days)", "news365": "news mood (12 months)",
         "fund": "company results", "ai": "Claude's view"}


class SectorEngine:
    def __init__(self, settings: dict, root: Path, cache: JsonCache, analyst=None, log=print,
                 price_fetch=None, news_fetch=None, fund_fetch=None, sector_lookup=None):
        cfg = settings.get("analysis", {}) or {}
        self.cfg = cfg
        self.root = Path(root)
        self.out_dir = self.root / "data" / "analysis"
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.archive = NewsArchive(self.root / "data" / "news_archive")
        self.cache = cache
        self.analyst = analyst
        self.log = log
        self.price_fetch = price_fetch
        self.news_fetch = news_fetch or self._google
        self.fund_fetch = fund_fetch
        self.sector_lookup = sector_lookup or self._yahoo_sector
        self.backfill_file = self.archive.dir / "_backfill.json"

    # ---- news ---------------------------------------------------------------
    @staticmethod
    def _google(query: str, window: str):
        from trader.news.rss import GoogleNewsSource
        return GoogleNewsSource(query, window=window).fetch()

    def fetch_latest(self) -> int:
        def one(k):
            try:
                return k, self.news_fetch(SECTORS[k]["query"], "when:2d")
            except Exception:
                return k, []
        added = 0
        with ThreadPoolExecutor(max_workers=4) as ex:
            for k, arts in ex.map(one, list(SECTORS)):
                added += self.archive.add(arts, sector_hint=k)
        return added

    def backfill_todo(self) -> list[tuple[str, str]]:
        done = set(json.loads(self.backfill_file.read_text())) if self.backfill_file.exists() else set()
        months = month_windows(int(self.cfg.get("backfill_months", 12)))[:-1]   # current month = live news
        return [(k, mstr(a)) for a, _ in months for k in SECTORS if f"{k}:{mstr(a)}" not in done]

    def backfill(self, limit: int = 80, pause: float = 1.0) -> tuple[int, int]:
        """Fetch up to `limit` (sector, month) searches not done yet. Returns (searches, new articles)."""
        todo = self.backfill_todo()[:limit]
        done = set(json.loads(self.backfill_file.read_text())) if self.backfill_file.exists() else set()
        added = 0
        for k, m in todo:
            a = datetime.strptime(m, "%Y-%m")
            b = (a + timedelta(days=32)).replace(day=1)
            try:
                arts = self.news_fetch(SECTORS[k]["query"], f"after:{a:%Y-%m-%d} before:{b:%Y-%m-%d}")
            except Exception:
                continue        # retried next run
            added += self.archive.add(arts, sector_hint=k)
            done.add(f"{k}:{m}")
            self.backfill_file.write_text(json.dumps(sorted(done)))
            if pause:
                time.sleep(pause)
        return len(todo), added

    # ---- sector of a stock you hold --------------------------------------------
    def _yahoo_sector(self, sym: str) -> str | None:
        import yfinance as yf
        info = yf.Ticker(f"{sym}.NS").info or {}
        return yahoo_to_sector(info.get("sector"), info.get("industry"))

    def sector_of(self, sym: str) -> str | None:
        if sym in STOCK_SECTOR:
            return STOCK_SECTOR[sym]
        if sym in ETFS_BROAD:
            return "BROAD"
        c = self.cache.get(f"sector_{sym}", 30 * 86400)
        if c is not None:
            return c.get("sector")
        try:
            sec = self.sector_lookup(sym)
        except Exception:
            return None
        self.cache.set(f"sector_{sym}", {"sector": sec})
        return sec

    # ---- Claude's outlook (optional, once a day) ---------------------------------
    def ai_outlook(self, brief: list[dict]) -> dict:
        cached = self.cache.get("sector_ai") or {}
        every = 3600 * float(self.cfg.get("ai_hours", 24))
        a = self.analyst
        if a and getattr(a, "active", a.enabled) and time.time() - cached.get("at", 0) >= every and hasattr(a, "sector_outlook"):
            self.log("Asking Claude for the sector outlook ...")
            res = a.sector_outlook(brief)
            if res:
                cached = {"at": time.time(), "summary": res.get("market_summary", ""),
                          "sectors": {s["key"]: s for s in res.get("sectors", [])}}
                self.cache.set("sector_ai", cached)
        return cached

    # ---- the full run ---------------------------------------------------------------
    def run(self, holdings: list[str] | None = None, fetch: bool = True) -> dict:
        t0 = time.time()
        now = datetime.now(timezone.utc)
        if fetch:
            n = self.fetch_latest()
            self.log(f"Sector news: {n} new articles saved (archive: {len(self.archive)})")
            s, n = self.backfill(limit=int(self.cfg.get("backfill_per_run", 80)),
                                 pause=float(self.cfg.get("backfill_pause_seconds", 1.0)))
            if s:
                self.log(f"News back-fill: {s} month searches, {n} new articles")

        reps = sorted({s for v in SECTORS.values() for s in v["reps"]})
        allst = sorted({s for k in SECTORS for s in sector_stocks(k)})
        kw = {"fetch": self.price_fetch} if self.price_fetch else {}
        px = get_monthly(allst + [NIFTY], self.cache, **kw)
        nifty = px.get(NIFTY) or {}
        idx = {k: basket([px[s] for s in v["reps"] if px.get(s)]) for k, v in SECTORS.items()}

        growth, funds = {}, {}
        try:
            if self.fund_fetch:
                funds = self.fund_fetch(allst)
            else:
                from trader.data.fundamentals import get_fundamentals
                funds = get_fundamentals(allst, self.cache)
            for k, v in SECTORS.items():
                g = sorted(f["revenue_growth_pct"] for s in v["reps"]
                           if (f := funds.get(s)) and f.get("revenue_growth_pct") is not None)
                growth[k] = g[len(g) // 2] if g else None
        except Exception as e:
            self.log(f"Sector results unavailable: {e}")

        comps = {k: components(k, now, idx[k], nifty, self.archive, growth.get(k)) for k in SECTORS}
        brief = [{"key": k, "name": v["name"], "inputs": comps[k][1], "themes": v["themes"],
                  "headlines": [f"{d['published'][:10]} {d['title']} ({d['source']}, {d['sentiment']:+.2f})"
                                for d in sorted(self.archive.query(k, now - timedelta(days=120), now),
                                                key=lambda d: -abs(d["sentiment"]) * d["trust"])[:8]]}
                 for k, v in SECTORS.items()]
        ai = self.ai_outlook(brief)
        ai_s = ai.get("sectors", {})

        sectors = {}
        for k, v in SECTORS.items():
            c, raw = comps[k]
            a = ai_s.get(k)
            row = {"key": k, "name": v["name"], "thesis": v["thesis"], "risks": v["risks"], "raw": raw,
                   "reps": v["reps"], "scores": {}, "labels": {}, "reasons": {}, "ai": a}
            for h in H:
                ai_h = float(a[f"s{h[:-1]}"]) if a and a.get(f"s{h[:-1]}") is not None else None
                s, contrib = combine(c, v["themes"][h], h, ai_h)
                row["scores"][h], row["labels"][h] = s, label(s)
                order = sorted(contrib, key=lambda x: -abs(contrib[x]))
                row["reasons"][h] = [{"text": words(x, raw, v, h, a), "effect": round(contrib[x], 3)}
                                     for x in order if abs(contrib[x]) >= 0.005]
            sv = yearly_vol(idx[k])
            row["expected"] = {h: expected(row["scores"][h], h, growth.get(k), raw.get("long_abs"), sv) for h in H}
            row["news"] = [{"title": d["title"], "url": d["url"], "source": d["source"],
                            "date": d["published"][:10], "sentiment": d["sentiment"]}
                           for d in sorted(self.archive.query(k, now - timedelta(days=30), now),
                                           key=lambda d: -abs(d["sentiment"]) * d["trust"])[:6]]
            row["monthly"] = self.monthly_table(k, idx[k], nifty, now)
            row["correlation"] = correlation(row["monthly"])
            sectors[k] = row
        self.rank_stocks(sectors, px, nifty, funds, now)

        trend = self.trend(idx, nifty, now, growth)
        ranking = {h: sorted(sectors, key=lambda k: -sectors[k]["scores"][h]) for h in H}
        hold = {s: self.sector_of(s) for s in (holdings or [])}
        top = {h: sorted((dict(st, sector=k, sector_name=sectors[k]["name"]) for k in sectors for st in sectors[k]["stocks"]),
                         key=lambda x: -x["scores"][h])[:12] for h in H}
        result = {
            "top_stocks": top,
            "generated": datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%a %d %b %Y, %I:%M %p IST"),
            "generated_ts": time.time(), "seconds": round(time.time() - t0),
            "sectors": sectors, "ranking": ranking,
            "best": {h: ranking[h][:5] for h in H}, "worst": {h: ranking[h][::-1][:5] for h in H},
            "trend": trend, "holdings_sector": hold,
            "archive": self.archive.stats() | {"backfill_left": len(self.backfill_todo())},
            "ai": {"summary": ai.get("summary", ""), "at": ai.get("at"),
                   "enabled": bool(self.analyst and getattr(self.analyst, "active", self.analyst.enabled)),
                   "error": getattr(self.analyst, "last_error", None) if self.analyst else None},
            "weights": WEIGHTS,
        }
        self.save(result)
        return result

    # ---- best stocks inside each sector ---------------------------------------------
    def _db(self):
        if not hasattr(self, "_mdb"):
            self._mdb = None
            p = self.root / "data" / "market.db"
            if p.exists():
                try:
                    from trader.graph.db import MarketDB
                    self._mdb = MarketDB(p)
                except Exception:
                    pass
        return self._mdb

    def _orders(self) -> dict:
        inst = self.cache.get("instruments_all") or []
        out = {}
        for i in inst:
            if i.get("exch_seg") == "NSE" and str(i.get("symbol", "")).endswith("-EQ"):
                t = float(i.get("tick_size") or 5) / 100
                out[i["symbol"][:-3]] = {"kind": "holding", "symbol": i["symbol"], "token": str(i["token"]),
                                         "exchange": "NSE", "lot": 1, "tick": t if t > 0 else 0.05, "side": "BUY"}
        return out

    def rank_stocks(self, sectors: dict, px: dict, nifty: dict, funds: dict, now: datetime) -> None:
        orders, db = self._orders(), self._db()
        since = now - timedelta(days=180)
        for k, sec in sectors.items():
            arts = self.archive.query(k, since, now)
            rows = []
            for sym in sector_stocks(k):
                m = px.get(sym) or {}
                f = funds.get(sym) or {}
                raw, c = {"symbol": sym}, {}
                if len(m) >= 2:
                    raw["price"] = m[sorted(m)[-1]]
                v = yearly_vol(m)
                if v is not None:
                    raw["vol"] = round(v, 1)
                for n, key, scale in ((12, "mom12", 25), (3, "mom3", 12)):
                    a, b = ret(m, n), ret(nifty, n)
                    if a is not None and b is not None:
                        raw[key] = round(a, 1); c[key] = math.tanh((a - b) / scale)
                a, b = cagr(m, 3), cagr(nifty, 3)
                if a is not None and b is not None:
                    raw["cagr3"] = round(a, 1); c["long"] = math.tanh((a - b) / 12)
                if f.get("revenue_growth_pct") is not None:
                    raw["rev"] = f["revenue_growth_pct"]; c["rev"] = math.tanh((raw["rev"] - 10) / 20)
                if f.get("profit_growth_pct") is not None:
                    raw["prof"] = f["profit_growth_pct"]; c["prof"] = math.tanh((raw["prof"] - 10) / 30)
                if f.get("market_cap"):
                    raw["mcap_cr"] = round(f["market_cap"] / 1e7)
                    c["size"] = math.tanh(math.log10(f["market_cap"] / 1e11))
                name = STOCK_NAMES.get(sym, sym)
                rx = re.compile(r"(?<![A-Za-z])" + re.escape(name) + r"(?![A-Za-z])", re.I if not name.isupper() else 0)
                mine = [d for d in arts if rx.search(d["title"]) or sym in d.get("symbols", [])]
                evs = []
                if db is not None:
                    try:
                        evs = db.events_of(sym, 90)
                    except Exception:
                        evs = []
                mood, n = NewsArchive.mood(mine)
                raw["news"], raw["news_n"] = round(mood, 3), n
                if n >= 2:
                    c["news"] = clamp(mood * 3)
                if evs:
                    es = sum(e["severity"] for e in evs) / (len(evs) + 1)
                    raw["events"] = [{"label": e["label"], "date": e["date"], "title": e["title"], "url": e["url"],
                                      "severity": e["severity"]} for e in evs[:4]]
                    c["events"] = clamp(es)
                st = {"symbol": sym, "name": name, "raw": raw, "scores": {}, "labels": {}, "reasons": {},
                      "order": orders.get(sym), "news": [{"title": d["title"], "url": d["url"], "source": d["source"],
                                                          "date": d["published"][:10], "sentiment": d["sentiment"]}
                                                         for d in sorted(mine, key=lambda d: d["published"], reverse=True)[:3]]}
                for h in H:
                    w = STOCK_W[h]
                    parts = {"sector": sec["scores"][h]} | c
                    tot = sum(w[x] for x in parts if w.get(x, 0) > 0)
                    contrib = {x: w[x] * v / tot for x, v in parts.items() if w.get(x, 0) > 0}
                    sc = round(clamp(sum(contrib.values())), 3)
                    st["scores"][h], st["labels"][h] = sc, label(sc)
                    st["reasons"][h] = [stock_words(x, raw, sec, h) for x in sorted(contrib, key=lambda x: -abs(contrib[x]))[:4]]
                    st.setdefault("expected", {})[h] = expected(sc, h, raw.get("rev"), raw.get("cagr3"), raw.get("vol"))
                rows.append(st)
            for h in H:
                for i, st in enumerate(sorted(rows, key=lambda r: -r["scores"][h]), 1):
                    st.setdefault("rank", {})[h] = i
            sec["stocks"] = rows

    # ---- month-by-month table for one sector --------------------------------------
    def monthly_table(self, key: str, idx: dict, nifty: dict, now: datetime) -> list[dict]:
        sr, nr = monthly_returns(idx), monthly_returns(nifty)
        rows = []
        for a, b in month_windows(12, now):
            mood, n = self.archive.mood(self.archive.query(key, a, b))
            m = mstr(a)
            rows.append({"month": m, "articles": n, "mood": round(mood, 3),
                         "return": round(sr[m], 1) if m in sr else None,
                         "nifty": round(nr[m], 1) if m in nr else None})
        return rows

    # ---- trend table: re-build the 2y and 5y score for every past month --------------
    def trend(self, idx: dict, nifty: dict, now: datetime, growth: dict) -> dict:
        months = month_windows(13, now)
        series: dict[str, list] = {}
        for k, v in SECTORS.items():
            pts = []
            for _, end in months:
                at = min(end, now)
                c, raw = components(k, at, idx[k], nifty, self.archive, growth.get(k))
                s2, c2 = combine(c, v["themes"]["2y"], "2y")
                s5, _ = combine(c, v["themes"]["5y"], "5y")
                pts.append({"month": mstr(at - timedelta(seconds=1)), "s2": s2, "s5": s5, "c": c2, "raw": raw})
            series[k] = pts
        # rank per month (2-year view)
        for i in range(len(months)):
            order = sorted(series, key=lambda k: -series[k][i]["s2"])
            for r, k in enumerate(order, 1):
                series[k][i]["rank"] = r
        changes = []
        for k, pts in series.items():
            for i in range(1, len(pts)):
                p, q = pts[i - 1], pts[i]
                d = q["s2"] - p["s2"]
                if abs(d) < 0.08 and abs(q["rank"] - p["rank"]) < 4:
                    continue
                deltas = {x: q["c"].get(x, 0) - p["c"].get(x, 0) for x in set(p["c"]) | set(q["c"]) if x != "theme"}
                drivers = sorted(deltas, key=lambda x: -abs(deltas[x]))[:2]
                a = datetime.strptime(q["month"], "%Y-%m").replace(tzinfo=timezone.utc)
                b = (a + timedelta(days=32)).replace(day=1)
                news = [d_ for d_ in self.archive.query(k, a, b) if (d_["sentiment"] > 0.1 if d > 0 else d_["sentiment"] < -0.1)]
                news.sort(key=lambda d_: -abs(d_["sentiment"]) * d_["trust"])
                changes.append({
                    "sector": k, "name": SECTORS[k]["name"], "month": q["month"],
                    "from": p["s2"], "to": q["s2"], "from_label": label(p["s2"]), "to_label": label(q["s2"]),
                    "rank_from": p["rank"], "rank_to": q["rank"], "direction": "up" if d > 0 else "down",
                    "drivers": [driver_text(x, p["raw"], q["raw"]) for x in drivers if abs(deltas[x]) > 0.01],
                    "news": [{"title": n["title"], "url": n["url"], "source": n["source"],
                              "date": n["published"][:10], "sentiment": n["sentiment"]} for n in news[:3]],
                })
        changes.sort(key=lambda c: (c["month"], abs(c["to"] - c["from"])), reverse=True)
        table = {k: [{"month": p["month"], "s2": p["s2"], "s5": p["s5"], "rank": p["rank"]} for p in pts]
                 for k, pts in series.items()}
        return {"months": [p["month"] for p in next(iter(series.values()))], "series": table,
                "changes": changes[:25], "snapshots": self.snapshots_compare()}

    # ---- daily snapshots (real history, grows over time) -------------------------------
    def save(self, result: dict) -> None:
        (self.out_dir / "sectors_latest.json").write_text(json.dumps(result, default=str))
        hist = self.out_dir / "sector_history.jsonl"
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        snap = {"date": today, "scores": {k: v["scores"] for k, v in result["sectors"].items()},
                "raw": {k: v["raw"] for k, v in result["sectors"].items()}}
        lines = hist.read_text().splitlines() if hist.exists() else []
        if lines and json.loads(lines[-1]).get("date") == today:
            lines[-1] = json.dumps(snap)
        else:
            lines.append(json.dumps(snap))
        hist.write_text("\n".join(lines) + "\n")

    def snapshots_compare(self) -> list[dict]:
        """Compare today's saved rating with 7 and 30 days ago (once enough days are saved)."""
        hist = self.out_dir / "sector_history.jsonl"
        if not hist.exists():
            return []
        snaps = [json.loads(x) for x in hist.read_text().splitlines() if x.strip()]
        if len(snaps) < 2:
            return []
        last = snaps[-1]
        out = []
        for days in (7, 30):
            cut = (datetime.strptime(last["date"], "%Y-%m-%d") - timedelta(days=days)).strftime("%Y-%m-%d")
            old = [s for s in snaps if s["date"] <= cut]
            if not old:
                continue
            o = old[-1]
            for k, sc in last["scores"].items():
                if k in o["scores"]:
                    d = sc["2y"] - o["scores"][k]["2y"]
                    if abs(d) >= 0.05:
                        out.append({"sector": k, "name": SECTORS.get(k, {}).get("name", k), "since": o["date"],
                                    "days": days, "from": o["scores"][k]["2y"], "to": sc["2y"],
                                    "drivers": [driver_text(x, o["raw"].get(k, {}), last["raw"].get(k, {}))
                                                for x in ("news30", "mom3", "mom12", "fund")
                                                if x in last["raw"].get(k, {}) and x in o["raw"].get(k, {})
                                                and abs((last["raw"][k][x] or 0) - (o["raw"][k][x] or 0)) > 0]})
        return out


def stock_words(x: str, raw: dict, sec: dict, h: str) -> str:
    if x == "sector":
        return f"Sector outlook ({h}): {sec['labels'][h]} ({sec['scores'][h]:+.2f})"
    if x == "mom12":
        return f"Price 1 year: {raw['mom12']:+.1f}%"
    if x == "mom3":
        return f"Price 3 months: {raw['mom3']:+.1f}%"
    if x == "long":
        return f"3-year growth: {raw['cagr3']:+.1f}% a year"
    if x == "rev":
        return f"Revenue growth: {raw['rev']:+.1f}%"
    if x == "prof":
        return f"Profit growth: {raw['prof']:+.1f}%"
    if x == "news":
        return f"News (6 months): {_mood_word(raw['news'])}, {raw['news_n']} articles"
    if x == "events":
        e = raw["events"][0]
        return f"{e['label']} ({e['date']}): {e['title']}"
    if x == "size":
        return f"Company size: ₹{raw['mcap_cr']:,} Cr market value"
    return x


def driver_text(k: str, a: dict, b: dict) -> str:
    def g(d, key):
        v = d.get(key)
        return "n/a" if v is None else v
    if k in ("news30", "news365"):
        return f"{NAMES[k]} went from {g(a, k)} to {g(b, k)} ({g(b, k + '_n')} articles)"
    if k in ("mom3", "mom12", "long"):
        return f"{NAMES[k]} vs Nifty went from {g(a, k)}% to {g(b, k)}%"
    if k == "fund":
        return f"revenue growth went from {g(a, k)}% to {g(b, k)}%"
    return NAMES.get(k, k)


def correlation(rows: list[dict]) -> dict:
    """Does this sector's news mood move with its price (same month) or ahead of it (next month)?"""
    pts = [(r["mood"], r["return"] - (r["nifty"] or 0)) for r in rows if r["return"] is not None and r["articles"] >= 3]
    lead = [(rows[i]["mood"], rows[i + 1]["return"] - (rows[i + 1]["nifty"] or 0)) for i in range(len(rows) - 1)
            if rows[i]["articles"] >= 3 and rows[i + 1]["return"] is not None]

    def pearson(p):
        if len(p) < 4:
            return None
        xs, ys = zip(*p)
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        sx = math.sqrt(sum((x - mx) ** 2 for x in xs)); sy = math.sqrt(sum((y - my) ** 2 for y in ys))
        return round(sum((x - mx) * (y - my) for x, y in p) / (sx * sy), 2) if sx and sy else None
    same, ahead = pearson(pts), pearson(lead)
    if ahead is not None and ahead >= 0.4:
        note = "News has been a good early warning for this sector: price followed the news mood the next month."
    elif same is not None and same >= 0.4:
        note = "News and price move together here (news confirms moves rather than predicting them)."
    elif same is None:
        note = "Not enough months of news yet to judge."
    else:
        note = "News mood and price haven't lined up much here; price trend and results matter more."
    return {"same_month": same, "next_month": ahead, "note": note}
