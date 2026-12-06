"""Free RSS news sources (no API key): publisher feeds and Google News search."""
from __future__ import annotations

import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus

import requests

from trader.news.base import Article

UA = {"User-Agent": "Mozilla/5.0 (Macintosh; news-reader)"}


class RssSource:
    def __init__(self, url: str, name: str | None = None, timeout: int = 15):
        self.url = url
        self.name = name or url.split("/")[2]
        self.timeout = timeout

    def fetch(self) -> list[Article]:
        resp = requests.get(self.url, timeout=self.timeout, headers=UA)
        resp.raise_for_status()
        return parse_rss(resp.content, self.name)


class GoogleNewsSource(RssSource):
    """Google News search for a query, India edition, last few days."""

    def __init__(self, query: str, timeout: int = 15, window: str = "when:3d"):
        """window: 'when:3d', or 'after:2026-01-01 before:2026-02-01' for an older month."""
        url = (f"https://news.google.com/rss/search?q={quote_plus(query + ' ' + window)}"
               f"&hl=en-IN&gl=IN&ceid=IN:en")
        super().__init__(url, "Google News", timeout)
        self.query = query


def parse_rss(xml_bytes: bytes, source: str) -> list[Article]:
    root = ET.fromstring(xml_bytes)
    items = []
    for item in root.iter("item"):
        pub = item.findtext("pubDate")
        try:
            published = parsedate_to_datetime(pub) if pub else None
        except (TypeError, ValueError):
            published = None
        title = (item.findtext("title") or "").strip()
        src_el = item.find("source")
        publisher = source
        domain = ""
        if src_el is not None:                       # Google News carries the real publisher
            publisher = (src_el.text or source).strip()
            domain = (src_el.get("url") or "").split("//")[-1].split("/")[0]
            if title.endswith(" - " + publisher):
                title = title[: -len(publisher) - 3]
        link = (item.findtext("link") or "").strip()
        if not domain and link:
            domain = link.split("//")[-1].split("/")[0]
        items.append(Article(
            title=title, url=link, source=publisher, published=published,
            summary=(item.findtext("description") or "").strip(), domain=domain.lower(),
        ))
    return items
