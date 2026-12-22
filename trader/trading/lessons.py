"""Lessons from closed trades: why each trade lost (or won), and which set-ups keep losing.

Antony (22 Dec): "The local AI should be able to analyze why there is a loss ... so that it can take the correct
trades." Two layers:
1. Facts in code (this file): at every entry the app saves the set-up (time, liquidity, premium, what the index and
   the underlying did in the last 30 minutes, bounce off the day's low / drop from the high, earlier losses today,
   two entries at once, confidence). Each set-up becomes tags. When a trade closes, its tags and result go to
   data/market.db (trade_lessons). Tags that keep losing (enough trades, few wins, net loss) block new Auto picks
   with the same tag; the decision log says which lesson blocked it.
2. Words from the local AI (manager._ai_loss_review): after each losing trade the local model reads the facts and
   the trade's minute-by-minute path and writes why it lost and what to do next time. Those lessons, with the tag
   table, go into the AI's playbook, so its entry and exit checks see them.
"""
from __future__ import annotations

import time
from collections import deque


class PathBook:
    """Minute samples of prices seen today (index, underlyings) plus the day's high / low from the quotes."""

    def __init__(self, keep: int = 400):
        self.keep = keep
        self.s: dict[str, deque] = {}
        self.hl: dict[str, tuple[float, float]] = {}
        self.day = ""

    def note(self, key: str, px, hi=None, lo=None, ts: float | None = None, every: float = 55.0) -> None:
        try:
            px = float(px)
        except (TypeError, ValueError):
            return
        if px <= 0:
            return
        ts = ts or time.time()
        day = time.strftime("%Y-%m-%d", time.localtime(ts))
        if day != self.day:
            self.s, self.hl, self.day = {}, {}, day
        q = self.s.setdefault(key, deque(maxlen=self.keep))
        if not q or ts - q[-1][0] >= every:
            q.append((ts, px))
        h, l = self.hl.get(key, (px, px))
        try:
            h = max(h, px, float(hi or 0))
            l = min(l, px, float(lo) if lo and float(lo) > 0 else l)
        except (TypeError, ValueError):
            h, l = max(h, px), min(l, px)
        self.hl[key] = (h, l)

    def move(self, key: str, minutes: float, now: float | None = None) -> float | None:
        """% change over the last `minutes` (None until there is a sample that old)."""
        q = self.s.get(key)
        if not q or len(q) < 2:
            return None
        now = now or q[-1][0]
        old = None
        for ts, px in q:
            if now - ts >= minutes * 60 - 30:
                old = px
            else:
                break
        return None if old is None else 100 * (q[-1][1] - old) / old

    def off_low(self, key: str) -> float | None:
        q, hl = self.s.get(key), self.hl.get(key)
        return 100 * (q[-1][1] - hl[1]) / hl[1] if q and hl and hl[1] else None

    def off_high(self, key: str) -> float | None:
        q, hl = self.s.get(key), self.hl.get(key)
        return 100 * (hl[0] - q[-1][1]) / hl[0] if q and hl and hl[0] else None


def tags_for(c: dict) -> list[str]:
    """Set-up tags from an entry context. Only facts known at entry time (never the result)."""
    tg: list[str] = []
    d = c.get("dir")
    hh = str(c.get("hhmm") or "")[:5]
    if hh:
        tg.append("entry before 12:00" if hh < "12:00" else "entry 12:00-13:00" if hh < "13:00"
                  else "entry 13:00-14:00" if hh < "14:00" else "entry after 14:00")
    liq = c.get("liq")
    if liq is not None and liq < 80:
        tg.append("thin order book (liquidity under 80)")
    if c.get("kind") in ("option_buy", "option_sell") and c.get("premium") is not None and c["premium"] < 5:
        tg.append("cheap option (premium under ₹5)")
    if c.get("same_lost_today"):
        tg.append("same stock/index already lost today")
    if (c.get("losses_today") or 0) >= 2:
        tg.append("2+ losing trades earlier today")
    if (c.get("entries_near") or 0) >= 1:
        tg.append("another entry within 2 minutes")
    conf = c.get("conf")
    if conf is not None:
        tg.append("confidence under 50" if conf < 50 else "confidence 50-59" if conf < 60 else "confidence 60+")
    if d in ("up", "down"):
        sg = 1 if d == "up" else -1
        for name, k in (("index", "idx"), ("underlying", "und")):
            mv = c.get(f"{k}_move30")
            if mv is not None and mv * sg <= -0.15:
                tg.append(f"bet against the {name}'s last 30 minutes")
            elif mv is not None and mv * sg >= 0.15:
                tg.append(f"bet with the {name}'s last 30 minutes")
        off = c.get("und_off_low") if d == "down" else c.get("und_off_high")
        if off is None:
            off = c.get("idx_off_low") if d == "down" else c.get("idx_off_high")
        if off is not None and off >= 0.3:
            tg.append("bet on a fall after a bounce of 0.3%+ off the day's low" if d == "down"
                      else "bet on a rise after a drop of 0.3%+ from the day's high")
        if d == "down":
            tg.append("bet on a fall (put / sell)")
        else:
            tg.append("bet on a rise (call / buy)")
    return tg


def explain(t: dict, tags: list[str], bad: dict | None = None, marks: list | None = None) -> str:
    """Plain reason, in code, why a closed trade ended as it did (the AI adds its own words later)."""
    net = float(t.get("net_pnl") or 0)
    pk, pl = float(t.get("peak_pct") or 0), float(t.get("pnl_pct") or 0)
    mins = None
    try:
        if t.get("opened_ts") and t.get("closed_ts"):
            mins = (float(t["closed_ts"]) - float(t["opened_ts"])) / 60
    except (TypeError, ValueError):
        pass
    parts = []
    if net < 0:
        if pk < 2:
            parts.append(f"wrong from the start: never more than {pk:+.1f}%, closed {pl:+.1f}%"
                         + (f" after {mins:.0f} min" if mins is not None else ""))
        else:
            parts.append(f"was up {pk:+.1f}% but turned and closed {pl:+.1f}%")
        if marks:
            first = [m for m in marks[:3] if m is not None]
            if first and min(first) <= -5:
                parts.append(f"already {min(first):+.1f}% within the first minutes")
    else:
        parts.append(f"won: best {pk:+.1f}%, kept {pl:+.1f}%")
    weak = [g for g in tags if bad and g in bad]
    if weak:
        parts.append("set-ups that usually lose: " + "; ".join(f"{g} ({bad[g]})" for g in weak))
    return ". ".join(parts)
