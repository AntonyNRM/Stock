"""Collect news + social posts, check credibility, tag symbols and score each symbol.

News is the priority input. Social posts only count a little, and are checked for
pump (fake hype to make people buy) or fear campaigns (fake panic to make people sell).
"""
from __future__ import annotations

import math
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone

from trader.news.base import Article, ScamFilter
from trader.news.sentiment import score_text

TRUST_MIN_NEWS = 0.6      # below this, a news article is ignored for scoring (and shown as flagged)
TRUST_MIN_SOCIAL = 0.3
HALF_LIFE_HOURS = 36      # older news counts less
MAX_AGE_HOURS = 24 * 7


@dataclass
class SymbolNews:
    key: str
    news_score: float = 0.0          # -1..1 from trusted outlets
    social_score: float = 0.0        # -1..1 from Reddit
    trusted_count: int = 0
    social_count: int = 0
    publishers: set = field(default_factory=set)
    flags: list[str] = field(default_factory=list)
    headlines: list[dict] = field(default_factory=list)   # trusted news used
    fake: list[dict] = field(default_factory=list)        # suspicious items, with how they were treated
    social: list[dict] = field(default_factory=list)      # Reddit discussions


def item(a: Article, age: float) -> dict:
    return {"title": a.title, "url": a.url, "source": a.source, "sentiment": round(a.sentiment, 2),
            "trust": round(a.trust_score or 0, 2), "age_h": round(age), "flags": list(a.flags),
            "engagement": a.engagement, "kind": a.kind}


def treatment(a: Article) -> str:
    """Explain what the fake/suspicious item was trying to do and what we did with it."""
    flags = " ".join(a.flags)
    if "pump" in flags or (a.sentiment > 0.15 and "fear" not in flags):
        aim = "trying to make people BUY (hype)"
    elif "fear" in flags or a.sentiment < -0.15:
        aim = "trying to make people SELL (panic)"
    else:
        aim = "unclear aim"
    return f"Looks unreliable, {aim}. Ignored: it does not affect the signal."


def compile_matchers(keys_aliases: dict[str, list[str]]) -> dict[str, list[re.Pattern]]:
    out = {}
    for key, aliases in keys_aliases.items():
        pats = []
        extra = [key.capitalize()] if key.isalpha() and len(key) >= 5 else []   # "Reliance", "Wipro"
        for term in [key, *aliases, *extra]:
            if not term or len(term) < 2:
                continue
            flags = 0 if term.isupper() else re.IGNORECASE
            pats.append(re.compile(r"(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])", flags))
        out[key] = pats
    return out


def tag_symbols(articles: list[Article], matchers: dict[str, list[re.Pattern]]) -> None:
    for a in articles:
        text = f"{a.title} {a.summary[:300]}"
        for key, pats in matchers.items():
            if key not in a.symbols and any(p.search(text) for p in pats):
                a.symbols.append(key)


def _age_hours(a: Article, now: datetime) -> float:
    if not a.published:
        return 24.0
    pub = a.published if a.published.tzinfo else a.published.replace(tzinfo=timezone.utc)
    return max(0.0, (now - pub).total_seconds() / 3600)


def fetch_all(sources: list, workers: int = 8) -> tuple[list[Article], list[str]]:
    articles, errors = [], []

    def run(src):
        try:
            got = src.fetch()
            for a in got:
                q = getattr(src, "tag", None)
                if q and q not in a.symbols:
                    a.symbols.append(q)
            return got, None
        except Exception as e:
            return [], f"{getattr(src, 'name', src)}: {type(e).__name__}"

    with ThreadPoolExecutor(max_workers=workers) as ex:
        for got, err in ex.map(run, sources):
            articles += got
            if err:
                errors.append(err)
    # de-duplicate by title
    seen, unique = set(), []
    for a in articles:
        k = re.sub(r"\W+", " ", a.title.lower()).strip()[:90]
        if k and k not in seen:
            seen.add(k)
            unique.append(a)
        elif k in seen:
            for u in unique:     # merge symbol tags into the kept copy
                if re.sub(r"\W+", " ", u.title.lower()).strip()[:90] == k:
                    u.symbols = sorted(set(u.symbols) | set(a.symbols))
                    break
    return unique, errors


def score_symbols(articles: list[Article], flt: ScamFilter, keys: list[str],
                  now: datetime | None = None) -> tuple[dict[str, SymbolNews], list[Article], list[Article]]:
    now = now or datetime.now(timezone.utc)
    result = {k: SymbolNews(k) for k in keys}
    trusted, flagged = [], []
    acc = {k: {"n": [0.0, 0.0], "s": [0.0, 0.0], "pos_pub": set(), "neg_pub": set()} for k in keys}

    for a in articles:
        age = _age_hours(a, now)
        if age > MAX_AGE_HOURS:
            continue
        a.trust_score = flt.score(a)
        a.sentiment = score_text(f"{a.title} {a.summary[:300]}")
        decay = 0.5 ** (age / HALF_LIFE_HOURS)
        is_news = a.kind == "news"
        ok = a.trust_score >= (TRUST_MIN_NEWS if is_news else TRUST_MIN_SOCIAL)
        (trusted if ok else flagged).append(a)
        if not ok:
            for k in a.symbols:
                if k in result and len(result[k].fake) < 6:
                    it = item(a, age)
                    it["treatment"] = treatment(a)
                    result[k].fake.append(it)
            continue
        for k in a.symbols:
            if k not in acc:
                continue
            if not is_news and len(result[k].social) < 6:
                result[k].social.append(item(a, age))
            if is_news:
                w = a.trust_score * decay
                acc[k]["n"][0] += w * a.sentiment
                acc[k]["n"][1] += w
                result[k].trusted_count += 1
                result[k].publishers.add(a.source)
                if a.sentiment > 0.2: acc[k]["pos_pub"].add(a.source)
                if a.sentiment < -0.2: acc[k]["neg_pub"].add(a.source)
                if len(result[k].headlines) < 6:
                    result[k].headlines.append(item(a, age))
            else:
                w = a.trust_score * decay * (1 + math.log1p(max(a.engagement, 0)) / 3)
                acc[k]["s"][0] += w * a.sentiment
                acc[k]["s"][1] += w
                result[k].social_count += 1

    for k, r in result.items():
        n_sum, n_w = acc[k]["n"]
        s_sum, s_w = acc[k]["s"]
        # a little shrinkage so one headline doesn't dominate
        r.news_score = n_sum / (n_w + 0.5) if n_w else 0.0
        r.social_score = s_sum / (s_w + 1.0) if s_w else 0.0
        if len(acc[k]["pos_pub"]) >= 2 and r.news_score > 0:
            r.news_score = min(1.0, r.news_score * 1.2); r.flags.append("confirmed by 2+ trusted outlets (positive)")
        if len(acc[k]["neg_pub"]) >= 2 and r.news_score < 0:
            r.news_score = max(-1.0, r.news_score * 1.2); r.flags.append("confirmed by 2+ trusted outlets (negative)")
        if r.social_count >= 3 and r.social_score > 0.3 and r.news_score <= 0.05:
            r.flags.append("POSSIBLE PUMP: lots of hype on social media but no trusted news behind it. "
                           "Someone may be trying to make people buy. Social ignored.")
            r.social_score = 0.0
        if r.social_count >= 3 and r.social_score < -0.3 and r.news_score >= -0.05:
            r.flags.append("POSSIBLE FEAR CAMPAIGN: lots of panic on social media but no trusted news behind it. "
                           "Someone may be trying to make people sell. Social ignored.")
            r.social_score = 0.0
    return result, trusted, flagged
