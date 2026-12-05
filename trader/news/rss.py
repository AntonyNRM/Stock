"""Free RSS news source (no API key). Uses only the standard library XML parser."""
from __future__ import annotations

import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

import requests

from trader.news.base import Article


class RssSource:
    def __init__(self, url: str, name: str | None = None, timeout: int = 15):
        self.url = url
        self.name = name or url.split("/")[2]
        self.timeout = timeout

    def fetch(self) -> list[Article]:
        resp = requests.get(self.url, timeout=self.timeout, headers={"User-Agent": "news-reader/0.1"})
        resp.raise_for_status()
        return parse_rss(resp.content, self.name)


def parse_rss(xml_bytes: bytes, source: str) -> list[Article]:
    root = ET.fromstring(xml_bytes)
    items = []
    for item in root.iter("item"):
        pub = item.findtext("pubDate")
        try:
            published = parsedate_to_datetime(pub) if pub else None
        except (TypeError, ValueError):
            published = None
        items.append(Article(
            title=(item.findtext("title") or "").strip(),
            url=(item.findtext("link") or "").strip(),
            source=source,
            published=published,
            summary=(item.findtext("description") or "").strip(),
        ))
    return items
