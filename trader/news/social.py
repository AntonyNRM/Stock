"""Social chatter from Reddit's public JSON (no login). Quora has no public API, so it's not used."""
from __future__ import annotations

from datetime import datetime, timezone

import requests

from trader.news.base import Article

SUBREDDITS = ["IndianStreetBets", "IndianStockMarket", "IndiaInvestments", "StockMarketIndia"]
UA = {"User-Agent": "python:stock-signals:0.1 (personal research)"}


class RedditSource:
    def __init__(self, subreddit: str, limit: int = 100, timeout: int = 15):
        self.subreddit = subreddit
        self.name = f"r/{subreddit}"
        self.url = f"https://www.reddit.com/r/{subreddit}/new.json?limit={limit}"
        self.timeout = timeout

    def fetch(self) -> list[Article]:
        r = requests.get(self.url, headers=UA, timeout=self.timeout)
        r.raise_for_status()
        return parse_reddit(r.json(), self.name)


def parse_reddit(payload: dict, name: str) -> list[Article]:
    out = []
    for child in (payload.get("data") or {}).get("children", []):
        d = child.get("data") or {}
        created = d.get("created_utc")
        out.append(Article(
            title=(d.get("title") or "").strip(),
            url="https://www.reddit.com" + (d.get("permalink") or ""),
            source=name,
            published=datetime.fromtimestamp(created, tz=timezone.utc) if created else None,
            summary=(d.get("selftext") or "")[:600],
            domain="reddit.com",
            kind="social",
            engagement=int(d.get("score") or 0) + int(d.get("num_comments") or 0),
        ))
    return out
