"""Short-term chart patterns for scalping, from the last ~2 hours of 1-minute candles of the underlying.

The 5-minute chart gives the trend; the 1-minute chart times the entry. Each pattern says which way it points
("up" / "down") and how strong it is. Every scalp records the patterns that fired, so the app can rank them by
what actually won after charges and stop using the ones that don't.
"""
from __future__ import annotations

from trader.data.candles import parse_rows, resample_intraday

TFS = (1, 2, 3, 4, 5, 10, 15)


def _ema(v: list[float], n: int) -> list[float]:
    if not v:
        return []
    k, out = 2 / (n + 1), [v[0]]
    for x in v[1:]:
        out.append(x * k + out[-1] * (1 - k))
    return out


def _tf_dir(c: list[tuple]) -> int:
    """+1 / -1 / 0 for one timeframe: price vs EMA 9/21 and the EMA 9 slope."""
    if len(c) < 6:
        return 0
    cl = [x[4] for x in c]
    e9, e21 = _ema(cl, 9), _ema(cl, 21)
    up = cl[-1] > e21[-1] and e9[-1] > e21[-1] and e9[-1] >= e9[-2]
    dn = cl[-1] < e21[-1] and e9[-1] < e21[-1] and e9[-1] <= e9[-2]
    return 1 if up else -1 if dn else 0


def analyse(rows_1m: list, bars: int = 120) -> dict:
    """rows_1m: Angel 1-minute rows or candles (oldest first). Returns trend, per-timeframe direction,
    agreement and the list of patterns that fire now: [{"name", "dir", "strength"}]."""
    c1 = list(rows_1m or [])
    if c1 and isinstance(c1[0][0], str):
        c1 = parse_rows(c1)
    c1 = c1[-bars:]
    out = {"bars": len(c1), "patterns": [], "tf": {}, "trend": 0, "agree_up": 0, "agree_down": 0}
    if len(c1) < 20:
        return out
    tfs = {m: (c1 if m == 1 else resample_intraday(c1, m)) for m in TFS}
    for m, c in tfs.items():
        out["tf"][f"{m}m"] = _tf_dir(c)
    trend = out["tf"].get("5m") or out["tf"].get("10m") or 0
    out["trend"] = trend
    out["agree_up"] = sum(1 for v in out["tf"].values() if v > 0)
    out["agree_down"] = sum(1 for v in out["tf"].values() if v < 0)
    pats = out["patterns"]
    col = [1 if x[4] > x[1] else -1 if x[4] < x[1] else 0 for x in c1]
    last, prev = c1[-1], c1[-2]

    def run(sign: int, end: int) -> int:
        n = 0
        for v in reversed(col[:end]):
            if v != sign:
                break
            n += 1
        return n

    for d in (1, -1):
        word = "up" if d > 0 else "down"
        # 1) pullback in a trend: trend one way, 2-4 candles against it, then a candle back with the trend that
        #    closes past the previous candle's high (low) -> the dip is being bought (rally sold)
        if trend == d and col[-1] == d and 2 <= run(-d, len(col) - 1) <= 4 and \
                ((last[4] > prev[2]) if d > 0 else (last[4] < prev[3])):
            pats.append({"name": "pullback_in_trend", "dir": word, "strength": 0.8})
        # 2) momentum run: 3+ candles the same way with each close further, and the 3m chart agrees
        r = run(d, len(col))
        if r >= 3 and all((c1[-i][4] - c1[-i - 1][4]) * d > 0 for i in range(1, r)) and out["tf"].get("3m") == d:
            pats.append({"name": "momentum_run", "dir": word, "strength": min(1.0, 0.5 + 0.1 * r)})
        # 3) breakout of the last 15 minutes' range, with the trend
        rng = c1[-16:-1]
        if trend == d and ((last[4] > max(x[2] for x in rng)) if d > 0 else (last[4] < min(x[3] for x in rng))):
            pats.append({"name": "breakout_15m", "dir": word, "strength": 0.7})
        # 4) exhaustion reversal: 4+ candles one way, then a strong candle the other way that engulfs the last one
        body = abs(last[4] - last[1])
        if run(-d, len(col) - 1) >= 4 and col[-1] == d and body >= abs(prev[4] - prev[1]) and \
                ((last[4] > prev[1]) if d > 0 else (last[4] < prev[1])):
            pats.append({"name": "reversal_after_run", "dir": word, "strength": 0.5})
        # 5) bounce off the 2-hour low (high) while the 5m trend is flat
        lo, hi = min(x[3] for x in c1), max(x[2] for x in c1)
        span = hi - lo
        if span and trend == 0 and col[-1] == d and \
                (((last[4] - lo) / span < 0.15) if d > 0 else ((hi - last[4]) / span < 0.15)):
            pats.append({"name": "range_bounce", "dir": word, "strength": 0.4})
    # all timeframes from 1m to 15m pointing the same way
    for d, word in ((1, "up"), (-1, "down")):
        if sum(1 for v in out["tf"].values() if v == d) >= len(TFS) - 1:
            pats.append({"name": "all_tf_aligned", "dir": word, "strength": 0.9})
    return out
