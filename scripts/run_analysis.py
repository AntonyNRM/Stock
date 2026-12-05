"""Full pipeline: market data -> chart analysis -> news & scam check -> signals -> dashboard.

Run:   python scripts/run_analysis.py            (logs in, fetches fresh data)
       python scripts/run_analysis.py --open     (also opens the dashboard in your browser)
       python scripts/run_analysis.py --offline  (no login: uses cached candles + cached news)

Output: data/output/dashboard.html and data/output/signals_latest.json
PAPER MODE: this script never places orders.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trader.analysis.technicals import analyse_all  # noqa: E402
from trader.config import ROOT, load_credentials, load_settings  # noqa: E402
from trader.dashboard.render import render  # noqa: E402
from trader.data.cache import JsonCache  # noqa: E402
from trader.data.candles import CandleStore, build_timeframes  # noqa: E402
from trader.data.instruments import load_instruments  # noqa: E402
from trader.news.aggregate import compile_matchers, fetch_all, score_symbols, tag_symbols  # noqa: E402
from trader.news.base import Article  # noqa: E402
from trader.news.credibility import RuleBasedFilter  # noqa: E402
from trader.news.rss import GoogleNewsSource, RssSource  # noqa: E402
from trader.news.social import SUBREDDITS, RedditSource  # noqa: E402
from trader.strategy.recommend import build, score  # noqa: E402
from trader.universe import build_universe  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
COMMODITY_QUERY = {
    "GOLD": "gold price outlook", "GOLDM": "gold price outlook", "SILVER": "silver price outlook",
    "SILVERM": "silver price outlook", "CRUDEOIL": "crude oil price", "CRUDEOILM": "crude oil price",
    "NATURALGAS": "natural gas price", "COPPER": "copper price", "ZINC": "zinc price",
    "ALUMINIUM": "aluminium price", "LEAD": "lead metal price",
}


def log(msg: str) -> None:
    print(f"[{datetime.now(IST):%H:%M:%S}] {msg}", flush=True)


def news_sources(universe, settings) -> list:
    srcs = [RssSource(u) for u in settings.get("news", {}).get("rss_feeds", [])]
    seen: set[str] = set()
    for u in universe:
        if u.category == "stock":
            q = f'"{u.aliases[0]}" share' if u.aliases else f"{u.key} share price"
        elif u.category == "index":
            q = f"{u.display} market today"
        else:
            q = COMMODITY_QUERY.get(u.key, f"{u.key.lower()} price")
        if q in seen:          # e.g. GOLD and GOLDM share one search; tagging covers both
            continue
        seen.add(q)
        g = GoogleNewsSource(q)
        g.tag = u.key
        srcs.append(g)
    for q in ["global stock markets Fed", "Sensex Nifty FII outlook", "India economy RBI"]:
        g = GoogleNewsSource(q)
        g.tag = "NIFTY"
        srcs.append(g)
    if settings.get("news", {}).get("reddit", True):
        srcs += [RedditSource(s) for s in SUBREDDITS]
    return srcs


def to_jsonable(a: Article) -> dict:
    d = asdict(a)
    d["published"] = a.published.isoformat() if a.published else None
    return d


def from_jsonable(d: dict) -> Article:
    d = dict(d)
    d["published"] = datetime.fromisoformat(d["published"]) if d.get("published") else None
    return Article(**d)


def main() -> int:
    offline = "--offline" in sys.argv
    settings = load_settings()
    cache = JsonCache(ROOT / settings["cache"]["dir"])
    out_dir = ROOT / "data" / "output"
    warnings: list[str] = []
    t0 = time.time()

    client = None
    if not offline:
        from trader.broker.angel import AngelClient
        log("Logging in to Angel One ...")
        client = AngelClient(load_credentials())
        client.login()

    try:
        log("Loading instrument list ...")
        instruments = load_instruments(cache, settings["cache"]["instruments_max_age_hours"])
        today = datetime.now(IST).date()
        universe = build_universe(instruments, today)
        log(f"Universe: {sum(u.category == 'stock' for u in universe)} stocks, "
            f"{sum(u.category == 'index' for u in universe)} indices, "
            f"{sum(u.category == 'commodity' for u in universe)} commodities")

        def quote_fn(ex_tokens):
            if client is None:
                return {}
            return {str(q.get("symbolToken")): q for q in client.quotes(ex_tokens, "FULL")}

        prices: dict[str, float] = {}
        if client:
            by_ex: dict[str, list[str]] = {}
            for u in universe:
                by_ex.setdefault(u.exchange, []).append(u.token)
            for ex, toks in by_ex.items():
                for n in range(0, len(toks), 50):
                    try:
                        for tok, q in quote_fn({ex: toks[n:n + 50]}).items():
                            if q.get("ltp"):
                                prices[tok] = float(q["ltp"])
                    except Exception as e:
                        warnings.append(f"Live quotes failed for {ex}: {e}")

        log("Fetching candles and analysing 10 timeframes (first run takes 1-2 minutes) ...")
        store = CandleStore(client, cache)
        techs, last_bar = {}, None
        for i, u in enumerate(universe, 1):
            base = store.base_candles(u.exchange, u.token, offline=offline)
            tfs = build_timeframes(base)
            techs[u.key] = analyse_all(tfs)
            if base["5m"]:
                lb = base["5m"][-1][0]
                last_bar = lb if last_bar is None or lb > last_bar else last_bar
                prices.setdefault(u.token, base["5m"][-1][4])
            elif base["1d"]:
                prices.setdefault(u.token, base["1d"][-1][4])
            if i % 10 == 0:
                log(f"  {i}/{len(universe)} done")
        missing = [u.key for u in universe if not prices.get(u.token)]
        if missing:
            warnings.append(f"No price data for: {', '.join(missing)}")

        log("Reading news and Reddit, checking credibility ...")
        if offline:
            articles = [from_jsonable(d) for d in (cache.get("news_latest") or [])]
            errors = ["offline mode: using last saved news"]
        else:
            articles, errors = fetch_all(news_sources(universe, settings))
            cache.set("news_latest", [to_jsonable(a) for a in articles])
        tag_symbols(articles, compile_matchers({u.key: u.aliases for u in universe}))
        sym_news, trusted, flagged = score_symbols(articles, RuleBasedFilter(), [u.key for u in universe])
        log(f"  {len(articles)} articles: {len(trusted)} trusted, {len(flagged)} flagged")
        market_news = sym_news.get("NIFTY").news_score if "NIFTY" in sym_news else 0.0

        log("Building signals ...")
        scored = [score(u, techs[u.key], sym_news[u.key], market_news, prices.get(u.token, 0.0))
                  for u in universe if prices.get(u.token)]
        recs = build(scored, instruments, today, quote_fn if client else None,
                     settings["risk"]["max_capital_per_trade_inr"])

        def art(a):
            return {"title": a.title, "url": a.url, "source": a.source, "trust": a.trust_score or 0,
                    "sentiment": round(a.sentiment, 2), "symbols": a.symbols[:6], "flags": a.flags,
                    "kind": a.kind}

        trusted.sort(key=lambda a: (-(len(a.symbols) > 0), -abs(a.sentiment)))
        payload = {
            "generated": datetime.now(IST).strftime("%a %d %b %Y, %I:%M %p IST"),
            "data_note": (f"last candle {last_bar:%a %d %b %I:%M %p}" if last_bar else "cache"),
            "mode": "paper",
            "capital_per_trade": settings["risk"]["max_capital_per_trade_inr"],
            "warnings": warnings,
            "recommendations": recs,
            "news": {"trusted": [art(a) for a in trusted], "flagged": [art(a) for a in flagged],
                     "errors": errors},
        }
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "signals_latest.json").write_text(json.dumps(payload, default=str, indent=1))
        stamp = datetime.now(IST).strftime("%Y%m%d_%H%M")
        (out_dir / f"signals_{stamp}.json").write_text(json.dumps(payload, default=str))
        path = render(payload, out_dir / "dashboard.html")
        counts = {k: len(v) for k, v in recs.items() if k != "all"}
        log(f"Done in {time.time() - t0:.0f}s. Signals: {counts}")
        log(f"Dashboard: {path}")
        if "--open" in sys.argv and sys.platform == "darwin":
            subprocess.run(["open", str(path)], check=False)
    finally:
        if client:
            client.logout()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
