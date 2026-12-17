"""The AI's memory of this app: past trades, the news archive and the decision log, searchable in a fraction
of a second, with no extra installs.

Instead of re-training a model (slow, needs a big GPU), every question to the AI gets the most relevant
pieces of your own history pasted in ("retrieval"):

1. track_record   - how trades like this one went before (same stock/index, same kind, same time of day).
2. similar_trades - the closest past trades with their result and why they were exited.
3. archived_news  - the most relevant headlines from data/news_archive (credibility and pump/fear flags kept).

The index is rebuilt in the background at most every `refresh_minutes` (default 10).
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path

_WORD = re.compile(r"[A-Za-z][A-Za-z0-9&]+")
_STOP = set("the a an and or of to in on for with at by from is are was be as it its this that after over into up "
            "down new says said will may has have had not but than more less stock stocks share shares market "
            "markets india indian nse bse".split())


def tokens(text: str) -> list[str]:
    return [w for w in (x.lower() for x in _WORD.findall(text or "")) if w not in _STOP and len(w) > 1]


def _time_band(hhmm: str) -> str:
    if hhmm < "09:30":
        return "before 9:30"
    if hhmm < "12:00":
        return "9:30-12:00"
    if hhmm < "14:30":
        return "12:00-14:30"
    return "after 14:30"


def _who(t: dict) -> str:
    b = str(t.get("bot") or "").split(":")[0]
    if b == "best":
        return "Auto buy best"
    if b == "scalp":
        return "Scalp"
    if b:
        return f"Auto Trade ({b} tab)"
    if t.get("auto_from") == "claude":
        return "Claude buy/sell"
    return "armed or placed by hand"


class BM25:
    """Plain keyword search (the same scoring search engines use), small and fast."""

    def __init__(self, docs: list[list[str]], k1: float = 1.4, b: float = 0.75):
        self.docs = docs
        self.n = len(docs)
        self.avg = sum(map(len, docs)) / self.n if self.n else 0
        self.tf = [Counter(d) for d in docs]
        df = Counter(w for d in docs for w in set(d))
        self.idf = {w: math.log(1 + (self.n - c + 0.5) / (c + 0.5)) for w, c in df.items()}
        self.k1, self.b = k1, b
        self.post: dict[str, list[int]] = defaultdict(list)
        for i, d in enumerate(docs):
            for w in set(d):
                self.post[w].append(i)

    def search(self, query: list[str], top: int = 10) -> list[tuple[int, float]]:
        scores: dict[int, float] = defaultdict(float)
        for w in set(query):
            idf = self.idf.get(w)
            if not idf:
                continue
            for i in self.post[w]:
                f = self.tf[i][w]
                scores[i] += idf * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * len(self.docs[i]) / (self.avg or 1)))
        return sorted(scores.items(), key=lambda x: -x[1])[:top]


class Memory:
    def __init__(self, root: Path, cfg: dict | None = None, log=print):
        self.root = Path(root)
        self.cfg = cfg or {}
        self.log = log
        self.lock = threading.Lock()
        self.built_at = 0.0
        self.trades: list[dict] = []
        self.news: list[dict] = []
        self._news_idx: BM25 | None = None
        self._trade_idx: BM25 | None = None
        self._building = False

    # ---- loading -------------------------------------------------------------------------
    def _load_trades(self) -> list[dict]:
        f = self.root / "data" / "trades" / "trades.json"
        try:
            raw = json.loads(f.read_text()).get("trades") or []
        except Exception:
            return []
        out = []
        for t in raw:
            if t.get("state") != "CLOSED" or t.get("pnl") is None:
                continue
            created = str(t.get("created") or "")
            exit_msg = next((x.get("msg", "") for x in reversed(t.get("log") or []) if "xit" in x.get("msg", "")), "")
            sig = t.get("signal") or {}
            out.append({
                "id": t.get("id"), "day": created[:10], "time": created[11:16], "band": _time_band(created[11:16]),
                "key": t.get("key"), "symbol": t.get("symbol"), "kind": t.get("kind"), "side": t.get("side"),
                "mode": t.get("mode"), "by": _who(t),
                "pnl": round(float(t.get("net_pnl") if t.get("net_pnl") is not None else t.get("pnl") or 0)),
                "pnl_pct": t.get("pnl_pct"), "peak_pct": t.get("peak_pct"),
                "direction": ("up" if (t.get("side") == "BUY") != str(t.get("symbol", "")).endswith("PE") else "down")
                if str(t.get("kind", "")).startswith("option") else ("up" if t.get("side") == "BUY" else "down"),
                "signal": sig.get("action"), "confidence": sig.get("confidence"),
                "win_prob": (sig.get("est") or {}).get("win_prob"),
                "exit": (t.get("exit_reason") or exit_msg)[:160], "ai_engine": (t.get("ai") or {}).get("engine") if isinstance(t.get("ai"), dict) else None,
            })
        return out

    def _load_news(self) -> list[dict]:
        d = self.root / "data" / "news_archive"
        files = sorted(d.glob("*.jsonl"))[-int(self.cfg.get("news_months", 3)):] if d.exists() else []
        seen, out = set(), []
        for f in files:
            try:
                for line in f.read_text().splitlines():
                    try:
                        n = json.loads(line)
                    except Exception:
                        continue
                    if n.get("id") in seen or not n.get("title"):
                        continue
                    seen.add(n.get("id"))
                    out.append({"title": n["title"], "source": n.get("source"), "published": str(n.get("published") or "")[:16],
                                "sentiment": n.get("sentiment"), "trust": n.get("trust"), "flags": n.get("flags") or [],
                                "symbols": n.get("symbols") or []})
            except Exception:
                continue
        return out[-int(self.cfg.get("max_news", 60000)):]

    def build(self) -> None:
        trades, news = self._load_trades(), self._load_news()
        t_idx = BM25([tokens(" ".join(str(x.get(k) or "") for k in ("key", "symbol", "kind", "side", "band", "exit")))
                      for x in trades]) if trades else None
        n_idx = BM25([tokens(n["title"]) + [s.lower() for s in n["symbols"]] for n in news]) if news else None
        with self.lock:
            self.trades, self.news, self._trade_idx, self._news_idx = trades, news, t_idx, n_idx
            self.built_at = time.time()

    def _fresh(self) -> None:
        if time.time() - self.built_at < float(self.cfg.get("refresh_minutes", 10)) * 60:
            return
        if not self.built_at:
            self.build()                       # first use: build now
        elif not self._building:
            self._building = True

            def run():
                try:
                    self.build()
                finally:
                    self._building = False
            threading.Thread(target=run, daemon=True).start()

    # ---- questions -----------------------------------------------------------------------
    @staticmethod
    def _summary(rows: list[dict]) -> dict | None:
        if not rows:
            return None
        wins = [r for r in rows if r["pnl"] > 0]
        return {"trades": len(rows), "win_rate_pct": round(len(wins) / len(rows) * 100),
                "net_rs": sum(r["pnl"] for r in rows), "avg_rs": round(sum(r["pnl"] for r in rows) / len(rows))}

    def track_record(self, key: str | None, kind: str | None = None, hhmm: str | None = None) -> dict:
        self._fresh()
        with self.lock:
            tr = list(self.trades)
        out = {"all_trades": self._summary(tr)}
        if key:
            out["this_stock_or_index"] = self._summary([r for r in tr if r["key"] == key])
        if kind:
            out["this_kind"] = self._summary([r for r in tr if r["kind"] == kind])
        if hhmm:
            band = _time_band(hhmm)
            out[f"entries_{band}"] = self._summary([r for r in tr if r["band"] == band])
        by = defaultdict(list)
        for r in tr:
            by[r["by"]].append(r)
        out["by_who_placed"] = {k: self._summary(v) for k, v in by.items()}
        return {k: v for k, v in out.items() if v}

    def similar_trades(self, query: str, top: int = 5) -> list[dict]:
        self._fresh()
        with self.lock:
            if not self._trade_idx:
                return []
            return [self.trades[i] for i, _ in self._trade_idx.search(tokens(query), top)]

    def search_news(self, query: str, top: int = 8, symbol: str | None = None) -> list[dict]:
        self._fresh()
        q = tokens(query) + ([symbol.lower()] * 3 if symbol else [])
        with self.lock:
            if not self._news_idx:
                return []
            hits = self._news_idx.search(q, top * 3)
            rows = [self.news[i] for i, _ in hits]
        rows.sort(key=lambda n: n["published"], reverse=True)     # most relevant few, newest first
        return [{k: n[k] for k in ("title", "source", "published", "sentiment", "trust", "flags")} for n in rows[:top]]

    def for_trade(self, t: dict) -> dict:
        """The memory block added to every AI question about one trade."""
        key, sym = t.get("key"), t.get("symbol") or ""
        hhmm = str(t.get("created") or "")[11:16] or None
        q = f"{key} {sym} {t.get('kind')} {t.get('side')}"
        return {"note": "From this trader's own history in this app. Weigh what worked and what lost money before.",
                "track_record": self.track_record(key, t.get("kind"), hhmm),
                "similar_past_trades": [x for x in self.similar_trades(q) if x["id"] != t.get("id")][:4],
                "archived_news": self.search_news(f"{key} {sym}", int(self.cfg.get("news_items", 5)), symbol=key)}

    def stats(self) -> dict:
        return {"trades": len(self.trades), "news": len(self.news),
                "built": time.strftime("%H:%M:%S", time.localtime(self.built_at)) if self.built_at else None}
