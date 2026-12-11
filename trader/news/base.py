"""News layer interfaces. Plug in your existing scam / false-news filter here.

Flow:  NewsSource(s) -> fetch -> ScamFilter.is_trustworthy -> trusted articles -> strategy
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterable, Protocol


@dataclass
class Article:
    title: str
    url: str
    source: str
    published: datetime | None = None
    summary: str = ""
    domain: str = ""                                   # publisher website, e.g. livemint.com
    kind: str = "news"                                 # news | social
    engagement: int = 0                                # upvotes/comments for social posts
    symbols: list[str] = field(default_factory=list)   # filled later by matching
    trust_score: float | None = None                  # set by the scam filter (0..1)
    flags: list[str] = field(default_factory=list)    # why it looks suspicious
    sentiment: float = 0.0                            # -1 bearish .. +1 bullish


class NewsSource(Protocol):
    name: str

    def fetch(self) -> list[Article]: ...


class ScamFilter(Protocol):
    def score(self, article: Article) -> float:
        """Return 0.0 (scam/false) .. 1.0 (trustworthy)."""
        ...


class AllowAllFilter:
    """Placeholder until your scam-filter app is wired in. Trusts everything."""

    def score(self, article: Article) -> float:
        return 1.0


def trusted(articles: Iterable[Article], flt: ScamFilter, threshold: float = 0.6) -> list[Article]:
    out = []
    for a in articles:
        a.trust_score = flt.score(a)
        if a.trust_score >= threshold:
            out.append(a)
    return out
