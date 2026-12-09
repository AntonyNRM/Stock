"""One analysis cycle: market data -> charts -> news & scam check -> signals -> payload.

Used by scripts/run_analysis.py (run once) and scripts/serve.py (runs forever).
PAPER MODE: nothing here places orders.
"""
from __future__ import annotations

import time
from dataclasses import asdict
from datetime import datetime, time as dtime, timedelta, timezone

from trader.analysis.technicals import analyse_all
from trader.config import ROOT, load_credentials
from trader.data.cache import JsonCache
from trader.data.candles import CandleStore, build_timeframes
from trader.data.fundamentals import get_fundamentals
from trader.data.instruments import find, load_instruments
from trader.news.aggregate import compile_matchers, fetch_all, item, score_symbols, tag_symbols
from trader.news.base import Article
from trader.graph.db import MarketDB
from trader.graph.events import detect
from trader.graph.links import LinkAnalyzer
from trader.news.credibility import RuleBasedFilter
from trader.news.sentiment import score_text
from trader.news.rss import GoogleNewsSource, RssSource
from trader.news.social import SUBREDDITS, RedditSource
from trader.strategy.estimate import flow_from_quote, market_context
from trader.strategy.recommend import build, holding_advice, score
from trader.universe import NIFTY50_FALLBACK, build_universe, fetch_nifty50

IST = timezone(timedelta(hours=5, minutes=30))
COMMODITY_QUERY = {
    "GOLD": "gold price outlook", "GOLDM": "gold price outlook", "SILVER": "silver price outlook",
    "SILVERM": "silver price outlook", "CRUDEOIL": "crude oil price", "CRUDEOILM": "crude oil price",
    "NATURALGAS": "natural gas price", "COPPER": "copper price", "ZINC": "zinc price",
    "ALUMINIUM": "aluminium price", "LEAD": "lead metal price",
}
WORLD_QUERIES = ["global stock markets", "US Federal Reserve interest rates", "crude oil OPEC",
                 "geopolitical tensions markets", "China economy", "dollar rupee forex", "US tariffs trade"]
VIX_TOKEN = "99926017"          # India VIX on NSE (Angel One index token)
MARKET_QUERIES = ["Sensex Nifty outlook", "FII DII flows India", "RBI policy India economy"]


def now_ist() -> datetime:
    return datetime.now(IST)


def market_status(t: datetime | None = None) -> dict:
    t = t or now_ist()
    weekday = t.weekday() < 5
    nse = weekday and dtime(9, 15) <= t.time() <= dtime(15, 30)
    mcx = weekday and dtime(9, 0) <= t.time() <= dtime(23, 30)
    if not weekday:
        label = "Markets closed (weekend)"
    elif nse:
        label = "NSE open"
    elif mcx:
        label = "NSE closed, MCX open"
    else:
        label = "Markets closed"
    return {"nse_open": nse, "mcx_open": mcx, "any_open": nse or mcx, "label": label}


def to_jsonable(a: Article) -> dict:
    d = asdict(a)
    d["published"] = a.published.isoformat() if a.published else None
    return d


def from_jsonable(d: dict) -> Article:
    d = dict(d)
    d["published"] = datetime.fromisoformat(d["published"]) if d.get("published") else None
    return Article(**d)


def _attach_ai(recs: dict, cache: dict) -> None:
    for name, rows in recs.items():
        for r in rows:
            if r.get("key") in cache:
                r["ai"] = cache[r["key"]]


class Pipeline:
    def __init__(self, settings: dict, offline: bool = False, log=print, analyst=None):
        self.settings = settings
        self.analyst = analyst
        self.ai_cache: dict = {}
        self.ai_at = 0.0
        self.offline = offline
        self.log = log
        self.cache = JsonCache(ROOT / settings["cache"]["dir"])
        self.client = None
        self.login_date = None
        self.need_login = True
        self.last_news_at = 0.0
        self.archive = None          # NewsArchive, set by serve.py: keeps every article read
        db_path = (settings.get("database") or {}).get("path", "data/market.db")
        self.db = MarketDB(db_path if str(db_path).startswith("/") else ROOT / db_path)
        self.links = LinkAnalyzer(self.db, analyst, log)
        self.last_legal_at = 0.0

    # ---- session ------------------------------------------------------------
    def ensure_login(self) -> None:
        if self.offline:
            return
        today = now_ist().date()
        if self.client is None or self.need_login or self.login_date != today:
            from trader.broker.angel import AngelClient
            if self.client:
                self.client.logout()
            self.log("Logging in to Angel One ...")
            self.client = AngelClient(load_credentials())
            self.client.login()
            self.login_date, self.need_login = today, False

    def close(self) -> None:
        if self.client:
            self.client.logout()
            self.client = None

    def quote_fn(self, ex_tokens: dict) -> dict:
        if self.client is None:
            return {}
        return {str(q.get("symbolToken")): q for q in self.client.quotes(ex_tokens, "FULL")}

    # ---- news -----------------------------------------------------------------
    def news_sources(self, universe) -> list:
        ns = self.settings.get("news", {})
        srcs = [RssSource(u) for u in ns.get("rss_feeds", [])]
        seen: set[str] = set()
        for u in universe:
            if u.category == "stock":
                q = f'"{u.aliases[0]}" share' if u.aliases else f"{u.key} share price"
            elif u.category == "index":
                q = f"{u.display} market today"
            else:
                q = COMMODITY_QUERY.get(u.key, f"{u.key.lower()} price")
            if q in seen:
                continue
            seen.add(q)
            g = GoogleNewsSource(q); g.tag = u.key; srcs.append(g)
        for q in MARKET_QUERIES:
            g = GoogleNewsSource(q); g.tag = "NIFTY"; srcs.append(g)
        for q in WORLD_QUERIES:
            g = GoogleNewsSource(q); g.tag = "WORLD"; srcs.append(g)
        if ns.get("reddit", True):
            srcs += [RedditSource(s) for s in SUBREDDITS]
        srcs += self.links.entity_sources()          # suppliers, customers, parents abroad, drivers
        # court cases, regulator action, disputes and orders for each stock: once a day, last 30 days
        if time.time() - self.last_legal_at > 20 * 3600:
            srcs += self.links.legal_sources(universe)
            self.last_legal_at = time.time()
        return srcs

    def get_news(self, universe) -> tuple[list[Article], list[str]]:
        every = 60 * float(self.settings.get("news", {}).get("refresh_minutes", 15))
        cached = self.cache.get("news_latest")
        if self.offline or (cached is not None and time.time() - self.last_news_at < every):
            return [from_jsonable(d) for d in cached or []], []
        self.log("Reading news, world events and Reddit ...")
        articles, errors = fetch_all(self.news_sources(universe))
        if articles:
            self.cache.set("news_latest", [to_jsonable(a) for a in articles])
            self.last_news_at = time.time()
        return articles, errors

    # ---- Claude second opinion (optional) -------------------------------------------
    def ai_review(self, recs: dict, status: dict, market_news: float, world: list) -> dict:
        a = self.analyst
        if not a or not getattr(a, "active", a.enabled):
            note = ("Claude is switched off (top bar)." if a and a.enabled
                    else "Add ANTHROPIC_API_KEY to .env to turn on the Claude analyst.")
            return (a.status() if a else {"enabled": False}) | {"note": note}
        ai_cfg = self.settings.get("ai", {}) or {}
        every = 60 * float(ai_cfg.get("review_minutes_open", 15) if status["any_open"] else ai_cfg.get("review_minutes_closed", 120))
        if time.time() - self.ai_at >= every:
            picks = recs["stocks"][:4] + recs["commodities"][:2] + recs["futures"][:2] + recs["options_buy"][:2] + recs["index_options_buy"][:2]
            picks += [h for h in recs.get("holdings", []) if h.get("verdict") != "HOLD"][:6]
            if picks:
                self.log(f"Asking Claude to review {len(picks)} signals ...")
                res = a.review(picks, {"market_news_score": round(market_news, 2), "status": status["label"],
                                       "world": [w["title"] for w in world[:5]]})
                if res:
                    self.ai_cache = res
                    self.ai_at = time.time()
        _attach_ai(recs, self.ai_cache)
        return a.status() | {"market_view": self.ai_cache.get("_market_view", ""),
                             "reviewed_at": self.ai_at or None}

    # ---- one full cycle -----------------------------------------------------------
    def _phase(self, name: str) -> None:
        now = time.time()
        self._phases.append((name, now - self._t0))
        self._t0 = now

    def run_cycle(self) -> dict:
        t0 = time.time()
        warnings: list[str] = []
        status = market_status()
        try:
            self.ensure_login()
        except Exception as e:
            self.need_login = True
            raise RuntimeError(f"Angel One login failed: {e}") from e

        try:
            instruments = load_instruments(self.cache, self.settings["cache"]["instruments_max_age_hours"])
            today = now_ist().date()

            holdings = []
            if self.client:
                try:
                    holdings = self.client.holdings()
                    self.cache.set("holdings_latest", holdings)
                except Exception as e:
                    warnings.append(f"Could not read holdings: {e}")
            else:
                holdings = self.cache.get("holdings_latest") or []

            syms = self.cache.get("nifty50", 7 * 86400)
            if syms is None:
                syms = NIFTY50_FALLBACK if self.offline else fetch_nifty50()
                if not self.offline:
                    self.cache.set("nifty50", syms)
            universe = build_universe(instruments, today, stock_symbols=syms, holdings=holdings)
            prices: dict[str, float] = {}
            fullq: dict[str, dict] = {}
            vix = None
            vi = find(instruments, "NSE", "India VIX") or find(instruments, "NSE", "INDIA VIX") or {}
            vix_tok = str(vi.get("token") or VIX_TOKEN)
            if self.client:
                by_ex: dict[str, list[str]] = {"NSE": [vix_tok]}
                for u in universe:
                    by_ex.setdefault(u.exchange, []).append(u.token)
                for ex, toks in by_ex.items():
                    for n in range(0, len(toks), 50):
                        try:
                            for tok, q in self.quote_fn({ex: toks[n:n + 50]}).items():
                                fullq[tok] = q
                                if q.get("ltp"):
                                    prices[tok] = float(q["ltp"])
                        except Exception as e:
                            warnings.append(f"Live quotes failed for {ex}: {e}")

            if fullq.get(vix_tok, {}).get("ltp"):
                vix = float(fullq[vix_tok]["ltp"])
                self.cache.set("india_vix", vix)
            else:
                vix = self.cache.get("india_vix")
            self.log(f"Analysing {len(universe)} instruments on 10 timeframes ...")
            avg_vol: dict[str, float] = {}
            store = CandleStore(self.client, self.cache)
            techs, last_bar = {}, None
            self._phases, self._t0 = [], time.time()
            opened = {u.token: self.offline or not (status["nse_open"] if u.exchange != "MCX" else status["mcx_open"])
                      for u in universe}
            pre = store.prefetch([(u.exchange, u.token, opened[u.token]) for u in universe],
                                 progress=lambda d, n: setattr(self, "progress", f"charts {d}/{n}"))
            for u in universe:
                use_cache = opened[u.token]
                base = pre.get(f"{u.exchange}:{u.token}") or store.base_candles(u.exchange, u.token, offline=use_cache)
                techs[u.key] = analyse_all(build_timeframes(base))
                vols = [b[5] for b in (base.get("1d") or [])[-21:-1] if len(b) > 5 and b[5]]
                if vols:
                    avg_vol[u.token] = sum(vols) / len(vols)
                bars = base["5m"] or base["1d"]
                if bars:
                    if base["5m"] and (last_bar is None or base["5m"][-1][0] > last_bar):
                        last_bar = base["5m"][-1][0]
                    prices.setdefault(u.token, bars[-1][4])
            self._phase("charts")
            self.progress = "news"
            missing = [u.key for u in universe if not prices.get(u.token)]
            if missing:
                warnings.append(f"No price data for: {', '.join(missing)}")

            articles, errors = self.get_news(universe)
            self._phase("news")
            self.progress = "signals and option prices"
            ent_alias = self.links.aliases()
            keys = [u.key for u in universe] + ["WORLD"] + list(ent_alias)
            tag_symbols(articles, compile_matchers({u.key: u.aliases for u in universe} | ent_alias))
            flt = RuleBasedFilter()
            sym_news, trusted, flagged = score_symbols(articles, flt, keys)
            for a in articles:                        # older items skipped by scoring still go to the DB
                if a.trust_score is None:
                    a.trust_score = flt.score(a)
                    a.sentiment = score_text(f"{a.title} {a.summary[:300]}")
            try:
                self.db.upsert_companies([(u.key, u.display, u.category, None) for u in universe])
                self.db.add_news(articles, detect)
            except Exception as e:
                warnings.append(f"Database: {e}")
            links = self.links.analyse([u.key for u in universe], sym_news, {u.key: u.display for u in universe})
            if self.archive is not None:
                try:
                    self.archive.add(articles)
                except Exception as e:
                    warnings.append(f"News archive: {e}")
            world_score = sym_news["WORLD"].news_score
            nifty_score = sym_news["NIFTY"].news_score if "NIFTY" in sym_news else 0.0
            market_news = 0.6 * nifty_score + 0.4 * world_score
            now_utc = datetime.now(timezone.utc)
            world_items = sorted(
                [a for a in trusted if "WORLD" in a.symbols],
                key=lambda a: -abs(a.sentiment))[:8]
            world = [item(a, (now_utc - (a.published or now_utc)).total_seconds() / 3600) for a in world_items]

            stock_keys = [u.key for u in universe if u.category == "stock"]
            funds = {} if self.offline and not self.cache.get("fund_RELIANCE") else \
                get_fundamentals(stock_keys, self.cache)

            scored = [score(u, techs[u.key], sym_news[u.key], market_news, prices[u.token],
                            world=world, fund=funds.get(u.key), links=links.get(u.key))
                      for u in universe if prices.get(u.token)]
            stocks_q = [fullq[u.token] for u in universe if u.category == "stock" and u.token in fullq
                        and fullq[u.token].get("percentChange") is not None]
            breadth = (sum(float(q["percentChange"]) > 0 for q in stocks_q) / len(stocks_q)) if stocks_q else None
            nq = next((fullq[u.token] for u in universe if u.key == "NIFTY" and u.token in fullq), {})
            mkt = market_context(vix, techs["NIFTY"].score if "NIFTY" in techs else None,
                                 float(nq["percentChange"]) if nq.get("percentChange") is not None else None,
                                 market_news, breadth)
            flows = {u.token: flow_from_quote(fullq.get(u.token), avg_vol.get(u.token)) for u in universe}
            self._phase("scoring and links")
            recs = build(scored, instruments, today, self.quote_fn if self.client else None,
                         self.settings["risk"]["max_capital_per_trade_inr"], mkt=mkt, flows=flows)
            self._phase("signals and option prices")
            self.progress = "AI review"

            by_key = {s.u.key: s for s in scored}
            hold_rows = []
            for h in holdings:
                sym = str(h.get("tradingsymbol", "")).replace("-EQ", "").replace("-BE", "").strip()
                if sym in by_key:
                    hold_rows.append(holding_advice(by_key[sym], h))
            recs["holdings"] = hold_rows

            try:
                self.db.add_signals(recs["all"] + recs["holdings"])
            except Exception as e:
                warnings.append(f"Database: {e}")
            if self.analyst and getattr(self.analyst, "active", self.analyst.enabled):
                try:
                    picks = recs["stocks"][:6] + recs["holdings"]
                    self.links.fill_missing([{"symbol": r["key"], "name": r.get("name"), "sector": None}
                                             for r in picks], self.cache)
                except Exception as e:
                    warnings.append(f"Claude links: {e}")
            ai_info = self.ai_review(recs, status, market_news, world)
            self._phase("AI review")
            self.log("Scan phases: " + ", ".join(f"{k} {v:.0f}s" for k, v in self._phases))

            def art(a):
                return {"title": a.title, "url": a.url, "source": a.source, "trust": a.trust_score or 0,
                        "sentiment": round(a.sentiment, 2), "symbols": a.symbols[:6], "flags": a.flags,
                        "kind": a.kind}

            trusted.sort(key=lambda a: (-(len(a.symbols) > 0), -abs(a.sentiment)))
            payload = {
                "generated": now_ist().strftime("%a %d %b %Y, %I:%M %p IST"),
                "generated_ts": time.time(),
                "data_note": (f"last candle {last_bar:%a %d %b %I:%M %p}" if last_bar else "cache"),
                "market": status,
                "mode": "paper",
                "capital_per_trade": self.settings["risk"]["max_capital_per_trade_inr"],
                "warnings": warnings,
                "market_news": {"score": round(market_news, 2), "world": world},
                "market_ctx": mkt,
                "recommendations": recs,
                "news": {"trusted": [art(a) for a in trusted], "flagged": [art(a) for a in flagged],
                         "errors": errors},
                "cycle_seconds": round(time.time() - t0),
                "database": self.db.stats(),
                "ai": ai_info,
            }
            counts = {k: len(v) for k, v in recs.items() if k != "all"}
            self.log(f"Cycle done in {payload['cycle_seconds']}s. Signals: {counts}")
            return payload
        except Exception:
            self.need_login = True
            raise
