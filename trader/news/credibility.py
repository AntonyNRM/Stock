"""Credibility / scam check for news and social posts.

This is a built-in rule-based filter. It implements the ScamFilter interface, so your own
scam-filter app can replace it later (see trader/news/base.py).

What it looks for:
1. Who published it (trusted outlet, unknown site, or social media)
2. Pump language ("multibagger", "guaranteed", "10x", "telegram tips"...)
3. Fear language with no source ("going to zero", "sell everything", "insider says"...)
4. Clickbait style (ALL CAPS, many !!!)
5. Whether trusted outlets confirm the same story (done later in aggregate.py)
"""
from __future__ import annotations

import re

from trader.news.base import Article

TRUSTED = {
    "economictimes.indiatimes.com": 0.9, "economictimes.com": 0.9, "moneycontrol.com": 0.85,
    "livemint.com": 0.9, "business-standard.com": 0.9, "thehindubusinessline.com": 0.9,
    "financialexpress.com": 0.85, "reuters.com": 0.95, "bloomberg.com": 0.95, "cnbctv18.com": 0.85,
    "ndtvprofit.com": 0.85, "businesstoday.in": 0.8, "thehindu.com": 0.85, "indianexpress.com": 0.8,
    "hindustantimes.com": 0.75, "timesofindia.indiatimes.com": 0.75, "nseindia.com": 1.0,
    "bseindia.com": 1.0, "pib.gov.in": 1.0, "rbi.org.in": 1.0, "sebi.gov.in": 1.0,
    "ft.com": 0.95, "wsj.com": 0.95, "cnbc.com": 0.85, "apnews.com": 0.9, "bbc.com": 0.85,
    "zeebiz.com": 0.7, "goodreturns.in": 0.65, "marketscreener.com": 0.7, "investing.com": 0.7,
    "upstox.com": 0.68, "groww.in": 0.68, "angelone.in": 0.68, "zerodha.com": 0.7, "kotaksecurities.com": 0.68,
    "kotakneo.com": 0.68, "tradingview.com": 0.65, "5paisa.com": 0.65, "icicidirect.com": 0.68,
    "motilaloswal.com": 0.68, "trendlyne.com": 0.65, "tickertape.in": 0.65, "screener.in": 0.65,
    "news18.com": 0.7, "ndtv.com": 0.75, "indiatoday.in": 0.72, "firstpost.com": 0.7, "theprint.in": 0.72,
    "deccanherald.com": 0.72, "telegraphindia.com": 0.72, "thequint.com": 0.68, "outlookbusiness.com": 0.72,
    "fortuneindia.com": 0.75, "forbesindia.com": 0.75, "entrackr.com": 0.68, "inc42.com": 0.68,
    "yahoo.com": 0.75, "marketwatch.com": 0.8, "barrons.com": 0.85, "theguardian.com": 0.85,
    "nytimes.com": 0.85, "aljazeera.com": 0.8, "economist.com": 0.9, "kitco.com": 0.75, "oilprice.com": 0.7,
    "scanx.trade": 0.63, "univest.in": 0.63, "businessupturn.com": 0.63, "marketsmojo.com": 0.63,
    "metal.com": 0.68,
}
UNKNOWN_TRUST = 0.62   # unknown sites pass the bar but count less than known outlets
TRUSTED_NAMES = {"Economic Times": 0.9, "The Economic Times": 0.9, "Moneycontrol": 0.85, "Mint": 0.9,
                 "Business Standard": 0.9, "Reuters": 0.95, "Bloomberg": 0.95, "CNBC TV18": 0.85,
                 "NDTV Profit": 0.85, "The Hindu BusinessLine": 0.9, "Financial Express": 0.85,
                 "Business Today": 0.8, "Upstox": 0.68, "Kotak Neo": 0.68, "Kotak Securities": 0.68,
                 "Groww": 0.68, "Angel One": 0.68, "Zerodha": 0.7, "TradingView": 0.65, "Univest": 0.63,
                 "scanx.trade": 0.63, "ScanX": 0.63, "Business Upturn": 0.63, "MarketsMojo": 0.63,
                 "Shanghai Metals Market": 0.68, "Trendlyne": 0.65, "Tickertape": 0.65, "5paisa": 0.65,
                 "ICICI Direct": 0.68, "Motilal Oswal": 0.68, "Zee Business": 0.7, "Investing.com": 0.7,
                 "Moneycontrol.com": 0.85, "Livemint": 0.9, "The Financial Express": 0.85,
                 "CNBC-TV18": 0.85, "Business Insider India": 0.7, "Hindustan Times": 0.75,
                 "The Times of India": 0.75, "Times of India": 0.75, "Yahoo Finance": 0.75}

PUMP = ["multibagger", "multi-bagger", "guaranteed", "guarantee", "100% return", "double your money",
        "10x", "5x return", "jackpot", "rocket", "to the moon", "hidden gem", "next big", "don't miss",
        "dont miss", "last chance", "buy before", "telegram", "whatsapp group", "join my", "sure shot",
        "sureshot", "operator", "free tips", "upper circuit daily", "penny stock", "insider tip"]
FEAR = ["going to zero", "sell everything", "will crash", "total collapse", "insider says", "leaked",
        "rumour", "rumor", "unconfirmed", "exit now", "biggest scam", "ponzi", "they don't want you to know"]


def _caps_ratio(text: str) -> float:
    letters = [c for c in text if c.isalpha()]
    return sum(c.isupper() for c in letters) / len(letters) if letters else 0.0


class RuleBasedFilter:
    """Returns 0..1 (1 = trustworthy) and fills article.flags with reasons."""

    def score(self, a: Article) -> float:
        text = f"{a.title} {a.summary}".lower()
        flags: list[str] = []
        if a.kind == "social":
            base = 0.45
        else:
            dom = a.domain.replace("www.", "")
            base = TRUSTED.get(dom) or next((v for d, v in TRUSTED.items() if dom.endswith("." + d)), None) \
                or TRUSTED_NAMES.get(a.source)
            if base is None:
                base = UNKNOWN_TRUST
        pump = [w for w in PUMP if w in text]
        fear = [w for w in FEAR if w in text]
        if pump:
            base -= 0.25 + 0.05 * len(pump)
            flags.append("pump language: " + ", ".join(pump[:3]))
        if fear:
            base -= 0.2 + 0.05 * len(fear)
            flags.append("fear / rumour language: " + ", ".join(fear[:3]))
        if _caps_ratio(a.title) > 0.6 and len(a.title) > 15:
            base -= 0.1; flags.append("ALL CAPS title")
        if a.title.count("!") >= 2 or re.search(r"[🚀💰🔥]{2,}", a.title):
            base -= 0.1; flags.append("clickbait style")
        a.flags = flags
        return max(0.0, min(1.0, base))
