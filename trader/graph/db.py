"""Market database (SQLite file: data/market.db). Plain tables, easy to move to PostgreSQL later.

Tables
  companies  symbol, name, kind (stock/index/commodity/global), sector
  relations  src -> dst, type, strength, sign, note, source (builtin/claude), updated
  news       one row per article: title, url, source, published, sentiment, trust, flagged
  news_links which companies an article is about
  events     court cases, regulator action, disputes, orders, results ... per company, from news
  signals    every recommendation the dashboard made (to check accuracy later)
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (symbol TEXT PRIMARY KEY, name TEXT, kind TEXT, sector TEXT, updated REAL);
CREATE TABLE IF NOT EXISTS relations (src TEXT, dst TEXT, type TEXT, strength REAL, sign INTEGER, note TEXT,
    source TEXT, updated REAL, PRIMARY KEY (src, dst, type));
CREATE TABLE IF NOT EXISTS news (id TEXT PRIMARY KEY, title TEXT, url TEXT, source TEXT, domain TEXT, kind TEXT,
    published TEXT, seen TEXT, sentiment REAL, trust REAL, flagged INTEGER, flags TEXT);
CREATE TABLE IF NOT EXISTS news_links (news_id TEXT, symbol TEXT, PRIMARY KEY (news_id, symbol));
CREATE TABLE IF NOT EXISTS events (news_id TEXT, symbol TEXT, type TEXT, label TEXT, severity REAL, date TEXT,
    title TEXT, url TEXT, source TEXT, PRIMARY KEY (news_id, symbol, type));
CREATE TABLE IF NOT EXISTS signals (ts REAL, date TEXT, key TEXT, category TEXT, what TEXT, action TEXT,
    score REAL, confidence INTEGER, price REAL, links_score REAL, events_score REAL);
CREATE INDEX IF NOT EXISTS ix_links_symbol ON news_links(symbol);
CREATE INDEX IF NOT EXISTS ix_events_symbol ON events(symbol, date);
CREATE INDEX IF NOT EXISTS ix_news_pub ON news(published);
CREATE INDEX IF NOT EXISTS ix_rel_dst ON relations(dst);
"""


def news_id(title: str) -> str:
    return hashlib.sha1(re.sub(r"\W+", " ", title.lower()).strip()[:120].encode()).hexdigest()[:16]


class MarketDB:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.con = sqlite3.connect(self.path, check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.executescript(SCHEMA)

    def _many(self, sql: str, rows: list) -> None:
        if rows:
            with self.lock, self.con:
                self.con.executemany(sql, rows)

    def q(self, sql: str, args=()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.con.execute(sql, args).fetchall()]

    # ---- writes -------------------------------------------------------------
    def upsert_companies(self, rows: list[tuple]) -> None:
        """rows: (symbol, name, kind, sector)"""
        now = time.time()
        self._many("INSERT INTO companies VALUES (?,?,?,?,?) ON CONFLICT(symbol) DO UPDATE SET "
                   "name=excluded.name, kind=excluded.kind, sector=COALESCE(excluded.sector, companies.sector), "
                   "updated=excluded.updated", [(*r, now) for r in rows])

    def upsert_relations(self, rows: list[tuple], source: str) -> None:
        """rows: (src, dst, type, strength, sign, note)"""
        now = time.time()
        self._many("INSERT OR REPLACE INTO relations VALUES (?,?,?,?,?,?,?,?)", [(*r, source, now) for r in rows])

    def add_news(self, articles, events_fn=None) -> int:
        """Save articles + which companies they mention + detected events. Returns new article count."""
        now = datetime.now(timezone.utc).isoformat()
        news, links, events = [], [], []
        for a in articles:
            if not a.title:
                continue
            i = news_id(a.title)
            pub = (a.published or datetime.now(timezone.utc))
            pub = (pub if pub.tzinfo else pub.replace(tzinfo=timezone.utc)).isoformat()
            trust = a.trust_score if a.trust_score is not None else 0.0
            news.append((i, a.title, a.url, a.source, a.domain, a.kind, pub, now, round(a.sentiment, 3),
                         round(trust, 3), int(trust < 0.6), json.dumps(a.flags)))
            for s in a.symbols:
                links.append((i, s))
            if events_fn and trust >= 0.6 and a.kind == "news":
                for e in events_fn(a.title):
                    for s in a.symbols:
                        events.append((i, s, e["type"], e["label"], e["severity"], pub[:10], a.title, a.url, a.source))
        with self.lock:
            before = self.con.total_changes
            with self.con:
                self.con.executemany("INSERT OR IGNORE INTO news VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", news)
                new = self.con.total_changes - before
                self.con.executemany("INSERT OR IGNORE INTO news_links VALUES (?,?)", links)
                self.con.executemany("INSERT OR IGNORE INTO events VALUES (?,?,?,?,?,?,?,?,?)", events)
        return new

    def add_signals(self, rows: list[dict]) -> None:
        now = time.time()
        d = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self._many("INSERT INTO signals VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   [(now, d, r.get("key"), r.get("category"), r.get("what"), r.get("action") or r.get("verdict"),
                     r.get("score"), r.get("confidence"), r.get("price") or r.get("ltp"),
                     ((r.get("why") or {}).get("links") or {}).get("score"),
                     ((r.get("why") or {}).get("links") or {}).get("events_score")) for r in rows])

    # ---- reads ----------------------------------------------------------------
    def relations_of(self, symbol: str) -> list[dict]:
        return self.q("SELECT * FROM relations WHERE src=? OR dst=?", (symbol, symbol))

    def has_relations(self, symbol: str) -> bool:
        return bool(self.q("SELECT 1 FROM relations WHERE src=? OR dst=? LIMIT 1", (symbol, symbol)))

    def events_of(self, symbol: str, days: int = 30) -> list[dict]:
        since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
        return self.q("SELECT * FROM events WHERE symbol=? AND date>=? ORDER BY date DESC", (symbol, since))

    def stats(self) -> dict:
        return {t: self.q(f"SELECT COUNT(*) n FROM {t}")[0]["n"]
                for t in ("companies", "relations", "news", "news_links", "events", "signals")}

    def export_json(self, folder: str | Path) -> Path:
        """Dump every table to JSON files (for moving to another database)."""
        folder = Path(folder); folder.mkdir(parents=True, exist_ok=True)
        for t in ("companies", "relations", "news", "news_links", "events", "signals"):
            (folder / f"{t}.json").write_text(json.dumps(self.q(f"SELECT * FROM {t}"), default=str))
        return folder
