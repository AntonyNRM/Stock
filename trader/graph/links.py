"""Related-company analysis: how news about suppliers, customers, parents, partners, peers and
raw materials (plus court cases and disputes) affects each stock, commodity or F&O contract.

Output per symbol (also what Claude receives, so it can explain the chain):
  {"score": -1..1   effect of related companies' news,
   "events_score": -1..1  own court cases / regulator action / orders etc. (last 30 days),
   "items":  [{other, name, relation, note, impact, news_score, effect, headline}],
   "events": [{about, label, type, severity, date, title, url, source, effect}],
   "summary": [plain-English lines]}
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone

from trader.graph.db import MarketDB
from trader.graph.events import LEGAL_QUERY, detect
from trader.graph.relations import ENTITIES, FACTOR, R, TYPE_WORDS


def clamp(x: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def _age_days(date: str) -> float:
    try:
        d = datetime.strptime(date[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        return max(0.0, (datetime.now(timezone.utc) - d).total_seconds() / 86400)
    except ValueError:
        return 30.0


class LinkAnalyzer:
    def __init__(self, db: MarketDB, analyst=None, log=print):
        self.db = db
        self.analyst = analyst
        self.log = log
        db.upsert_relations([r for r in R], "builtin")
        db.upsert_companies([(k, v[0], "global", None) for k, v in ENTITIES.items()])

    # ---- outside companies we follow ---------------------------------------
    def entities(self) -> dict[str, tuple[str, str, list[str]]]:
        ents = dict(ENTITIES)
        for c in self.db.q("SELECT symbol, name FROM companies WHERE kind='global'"):
            if c["symbol"] not in ents and c["name"]:
                ents[c["symbol"]] = (c["name"], c["name"], [c["name"]])
        return ents

    def entity_sources(self) -> list:
        from trader.news.rss import GoogleNewsSource
        out = []
        for k, (_, query, _a) in self.entities().items():
            g = GoogleNewsSource(query); g.tag = k; out.append(g)
        return out

    def legal_sources(self, universe) -> list:
        from trader.news.rss import GoogleNewsSource
        out = []
        for u in universe:
            if u.category != "stock":
                continue
            name = u.aliases[0] if u.aliases else u.key
            g = GoogleNewsSource(f'"{name}" ({LEGAL_QUERY})', window="when:30d"); g.tag = u.key
            out.append(g)
        return out

    def aliases(self) -> dict[str, list[str]]:
        return {k: v[2] for k, v in self.entities().items()}

    # ---- the analysis ----------------------------------------------------------
    def analyse(self, keys: list[str], sym_news: dict, names: dict[str, str]) -> dict[str, dict]:
        names = {k: v[0] for k, v in self.entities().items()} | names
        ev_cache: dict[str, list[dict]] = {}

        def events(sym):
            if sym not in ev_cache:
                ev_cache[sym] = self.db.events_of(sym, 30)
            return ev_cache[sym]

        def ev_score(evs):
            num = sum(e["severity"] * 0.5 ** (_age_days(e["date"]) / 10) for e in evs)
            den = sum(0.5 ** (_age_days(e["date"]) / 10) for e in evs)
            return clamp(num / (den + 1.0)) if evs else 0.0

        out = {}
        for key in keys:
            items, w, s = [], 0.0, 0.0
            for r in self.db.relations_of(key):
                fwd = r["dst"] == key
                other = r["src"] if fwd else r["dst"]
                f = FACTOR.get(r["type"], (0.5, 0.5))[0 if fwd else 1]
                if not f or other == key:
                    continue
                impact = f * r["strength"] * (r["sign"] or 1)
                n = sym_news.get(other)
                ns = n.news_score if n is not None and n.trusted_count else None
                oe = [e for e in events(other) if _age_days(e["date"]) <= 14]
                if ns is None and oe:
                    ns = 0.7 * ev_score(oe)
                effect = impact * ns if ns is not None else 0.0
                if ns is not None:
                    w += abs(impact); s += effect
                head = (n.headlines[0] if n is not None and n.headlines else
                        ({"title": oe[0]["title"], "url": oe[0]["url"], "source": oe[0]["source"],
                          "sentiment": oe[0]["severity"]} if oe else None))
                items.append({"other": other, "name": names.get(other, other),
                              "relation": TYPE_WORDS.get((r["type"], "fwd" if fwd else "back"), r["type"]),
                              "note": r["note"], "impact": round(impact, 2),
                              "news_score": None if ns is None else round(ns, 2), "effect": round(effect, 3),
                              "headline": head, "source": r["source"]})
                for e in oe:
                    if abs(e["severity"]) >= 0.6 and abs(impact) >= 0.3:
                        e2 = dict(e); e2["about"] = names.get(other, other)
                        e2["effect"] = round(impact * e["severity"], 2)
                        items[-1].setdefault("events", []).append(e2)
            items.sort(key=lambda i: (-abs(i["effect"]), -abs(i["impact"])))
            own = events(key)
            evs = [dict(e, about=names.get(key, key), effect=e["severity"]) for e in own[:6]]
            for it in items:
                evs += it.pop("events", [])[:2]
            score = clamp(s / (w + 0.5)) if w else 0.0
            es = ev_score(own)
            summary = []
            for it in items[:3]:
                if it["news_score"] is not None and abs(it["effect"]) >= 0.02:
                    good = it["effect"] > 0
                    summary.append(f"{it['name']} ({it['relation']}: {it['note']}) has {'good' if it['news_score'] > 0 else 'bad'} "
                                   f"news, which is {'good' if good else 'bad'} for {names.get(key, key)}.")
            for e in own[:3]:
                summary.append(f"{e['label']} ({e['date']}): {e['title']}")
            out[key] = {"score": round(score, 3), "events_score": round(es, 3), "items": items[:8],
                        "events": evs[:8], "summary": summary,
                        "known_links": len(items)}
        return out

    # ---- Claude fills in links for stocks we know nothing about ------------------
    def fill_missing(self, stocks: list[dict], cache, limit: int = 12) -> int:
        """stocks: [{symbol, name, sector}]. Asks Claude once per stock per 30 days."""
        a = self.analyst
        if not a or not getattr(a, "active", a.enabled) or not hasattr(a, "relations"):
            return 0
        tried = cache.get("rel_tried") or {}
        todo = [s for s in stocks if not self.db.has_relations(s["symbol"])
                and time.time() - tried.get(s["symbol"], 0) > 30 * 86400][:limit]
        if not todo:
            return 0
        self.log(f"Asking Claude for supplier / customer links of {len(todo)} stocks ...")
        res = a.relations(todo) or {}
        rows, ents = [], []
        for c in res.get("companies", []):
            sym = c.get("symbol")
            for l in c.get("links", []):
                other = l.get("other_symbol") or ""
                if l.get("is_global") or not other:
                    other = "G:" + re.sub(r"[^A-Z0-9]", "", (l.get("other_name") or "").upper())[:20]
                    ents.append((other, l.get("other_name"), "global", None))
                t, st, note = l.get("type"), float(l.get("strength") or 0.4), l.get("note", "")
                if t == "customer": rows.append((sym, other, "supplier", st, 1, note))
                elif t == "supplier": rows.append((other, sym, "supplier", st, 1, note))
                elif t == "parent": rows.append((other, sym, "parent", st, 1, note))
                elif t == "subsidiary": rows.append((sym, other, "parent", st, 1, note))
                elif t == "input_cost": rows.append((other, sym, "input_cost", st, -1, note))
                elif t == "regulator": rows.append((other, sym, "regulator", st, 1, note))
                elif t in ("peer", "partner"): rows.append((other, sym, t, st, 1, note))
        self.db.upsert_companies(ents)
        self.db.upsert_relations(rows, "claude")
        for s in todo:
            tried[s["symbol"]] = time.time()
        cache.set("rel_tried", tried)
        return len(rows)


def pack_for_claude(row: dict) -> dict:
    """Compact, consistent block about related companies and legal events for one signal."""
    l = row.get("links") or (row.get("why") or {}).get("links") or {}
    return {
        "related_effect": l.get("score"), "own_events_effect": l.get("events_score"),
        "related": [{"company": i["name"], "relation": i["relation"], "why_linked": i["note"],
                     "their_news_mood": i["news_score"], "effect_on_this": i["effect"],
                     "their_headline": (i.get("headline") or {}).get("title")} for i in l.get("items", [])[:6]],
        "events": [{"about": e["about"], "event": e["label"], "date": e["date"], "headline": e["title"]}
                   for e in l.get("events", [])[:6]],
    }


def dumps(x) -> str:
    return json.dumps(x, default=str, ensure_ascii=False)
