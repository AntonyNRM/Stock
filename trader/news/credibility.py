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
    "zeebiz.com": 0.7, "goodreturns.in": 0.6, "marketscreener.com": 0.7, "investing.com": 0.7,
}
TRUSTED_NAMES = {"Economic Times": 0.9, "The Economic Times": 0.9, "Moneycontrol": 0.85, "Mint": 0.9,
                 "Business Standard": 0.9, "Reuters": 0.95, "Bloomberg": 0.95, "CNBC TV18": 0.85,
                 "NDTV Profit": 0.85, "The Hindu BusinessLine": 0.9, "Financial Express": 0.85,
                 "Business Today": 0.8}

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
            base = TRUSTED.get(a.domain.replace("www.", ""), TRUSTED_NAMES.get(a.source, 0.5))
            if base == 0.5:
                flags.append("unknown publisher")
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
