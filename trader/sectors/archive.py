"""Permanent news archive: every article the app reads is saved once and kept.

Files: data/news_archive/YYYY-MM.jsonl (one JSON line per article, by publish month).
Nothing is fetched again if it is already here, so analysis can look back a year or more
without asking the internet each time.
"""
from __future__ import annotations

import bisect
import hashlib
import json
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from trader.news.credibility import RuleBasedFilter
from trader.news.sentiment import score_text
from trader.sectors.catalog import tag_sectors

TRUST_MIN = 0.6


def _key(title: str) -> str:
    return hashlib.sha1(re.sub(r"\W+", " ", title.lower()).strip()[:120].encode()).hexdigest()[:16]


def _dt(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


class NewsArchive:
    def __init__(self, folder: str | Path):
        self.dir = Path(folder)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.items: list[dict] = []
        self.ids: set[str] = set()
        self.flt = RuleBasedFilter()
        self._idx: dict[str, list[tuple[datetime, int]]] = {}     # sector -> sorted (published, item no.)
        for f in sorted(self.dir.glob("*.jsonl")):
            for line in f.read_text(encoding="utf-8").splitlines():
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if d.get("id") not in self.ids:
                    self.ids.add(d["id"]); self._store(d)

    def _store(self, d: dict) -> None:
        self.items.append(d)
        p = _dt(d.get("published"))
        if p is None:
            return
        for k in [*d.get("sectors", []), "*"]:
            bisect.insort(self._idx.setdefault(k, []), (p, len(self.items) - 1))

    def __len__(self) -> int:
        return len(self.items)

    def add(self, articles, sector_hint: str | None = None) -> int:
        """Save new articles (skips ones already saved). Returns how many were new."""
        now = datetime.now(timezone.utc)
        by_file: dict[str, list[str]] = {}
        added = 0
        with self.lock:
            for a in articles:
                if not a.title:
                    continue
                k = _key(a.title)
                if k in self.ids:
                    continue
                pub = a.published or now
                if pub.tzinfo is None:
                    pub = pub.replace(tzinfo=timezone.utc)
                trust = a.trust_score if a.trust_score is not None else self.flt.score(a)
                text = f"{a.title} {a.summary[:300]}"
                secs = tag_sectors(a.title, a.symbols)
                if sector_hint and sector_hint not in secs:
                    secs.append(sector_hint)
                d = {"id": k, "title": a.title, "url": a.url, "source": a.source, "domain": a.domain,
                     "kind": a.kind, "published": pub.isoformat(), "seen": now.isoformat(),
                     "sentiment": round(score_text(text), 3), "trust": round(trust, 3),
                     "flags": a.flags, "symbols": a.symbols[:8], "sectors": secs}
                self.ids.add(k); self._store(d); added += 1
                by_file.setdefault(pub.strftime("%Y-%m"), []).append(json.dumps(d, ensure_ascii=False))
            for month, lines in by_file.items():
                with open(self.dir / f"{month}.jsonl", "a", encoding="utf-8") as fh:
                    fh.write("\n".join(lines) + "\n")
        return added

    def query(self, sector: str | None = None, since: datetime | None = None, until: datetime | None = None,
              trusted_only: bool = True) -> list[dict]:
        lst = self._idx.get(sector or "*", [])
        lo = bisect.bisect_left(lst, (since,)) if since else 0
        hi = bisect.bisect_left(lst, (until,)) if until else len(lst)
        out = []
        for _, i in lst[lo:hi]:
            d = self.items[i]
            if trusted_only and (d.get("trust", 0) < TRUST_MIN or d.get("kind") == "social"):
                continue
            out.append(d)
        return out

    @staticmethod
    def mood(items: list[dict]) -> tuple[float, int]:
        """Trust-weighted average sentiment with shrinkage (few articles -> closer to 0)."""
        w = sum(d["trust"] for d in items)
        s = sum(d["trust"] * d["sentiment"] for d in items)
        return (s / (w + 3.0) if w else 0.0), len(items)

    def stats(self) -> dict:
        if not self.items:
            return {"articles": 0}
        pubs = sorted(d["published"] for d in self.items)
        return {"articles": len(self.items), "oldest": pubs[0][:10], "newest": pubs[-1][:10],
                "trusted": sum(1 for d in self.items if d.get("trust", 0) >= TRUST_MIN),
                "files": len(list(self.dir.glob("*.jsonl")))}


def month_windows(months: int, today: datetime | None = None) -> list[tuple[datetime, datetime]]:
    """(start, end) of each of the last N calendar months, oldest first, current month last."""
    t = (today or datetime.now(timezone.utc)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    out = []
    for i in range(months - 1, -1, -1):
        y, m = t.year, t.month - i
        while m <= 0:
            m += 12; y -= 1
        start = t.replace(year=y, month=m)
        end = (start + timedelta(days=32)).replace(day=1)
        out.append((start, end))
    return out
