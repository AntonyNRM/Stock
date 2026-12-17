"""Fetch news from the RSS feeds in settings.yaml and pass it through the scam filter.

Run:  python scripts/check_news.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trader.config import load_settings  # noqa: E402
from trader.news.base import AllowAllFilter, trusted  # noqa: E402
from trader.news.rss import RssSource  # noqa: E402


def main() -> int:
    settings = load_settings()
    articles = []
    for url in settings.get("news", {}).get("rss_feeds", []):
        src = RssSource(url)
        try:
            got = src.fetch()
            print(f"{src.name:<35} {len(got)} articles")
            articles += got
        except Exception as e:  # one bad feed shouldn't stop the rest
            print(f"{src.name:<35} failed: {e}")
    ok = trusted(articles, AllowAllFilter())
    print(f"\n{len(ok)} of {len(articles)} passed the filter (placeholder filter trusts all).\n")
    for a in ok[:10]:
        print(f"- {a.title}  [{a.source}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
