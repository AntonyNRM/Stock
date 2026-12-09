"""Chart analysis per timeframe: trend, momentum, breakouts and candlestick patterns.

Each timeframe gets a score from -1 (strong sell) to +1 (strong buy) plus readable notes.
"""
from __future__ import annotations

from dataclasses import dataclass, field

MIN_BARS = 30

# Higher timeframes decide direction; lower ones refine timing.
TF_WEIGHTS = {"1m": 0.25, "2m": 0.3, "3m": 0.35, "4m": 0.4, "5m": 0.5, "10m": 0.6, "20m": 0.7, "30m": 0.8, "1h": 1.0, "2h": 1.0,
              "3h": 1.0, "4h": 1.0, "1d": 1.3, "1M": 0.8}


def ema(values: list[float], period: int) -> list[float]:
    if not values:
        return []
    k = 2 / (period + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def rsi(closes: list[float], period: int = 14) -> float:
    if len(closes) <= period:
        return 50.0
    gains, losses = 0.0, 0.0
    for i in range(1, period + 1):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0)
        losses += max(-d, 0)
    avg_g, avg_l = gains / period, losses / period
    for i in range(period + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        avg_g = (avg_g * (period - 1) + max(d, 0)) / period
        avg_l = (avg_l * (period - 1) + max(-d, 0)) / period
    if avg_l == 0:
        return 100.0
    return 100 - 100 / (1 + avg_g / avg_l)


def atr(candles: list[tuple], period: int = 14) -> float:
    if len(candles) < 2:
        return 0.0
    trs = []
    for i in range(1, len(candles)):
        h, l, pc = candles[i][2], candles[i][3], candles[i - 1][4]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    a = sum(trs[:period]) / min(period, len(trs))
    for tr in trs[period:]:
        a = (a * (period - 1) + tr) / period
    return a


def supertrend_dir(candles: list[tuple], period: int = 10, mult: float = 3.0) -> int:
    """+1 if price is above Supertrend (uptrend), -1 if below."""
    if len(candles) <= period:
        return 0
    trend, final_up, final_dn = 1, None, None
    a = None
    for i in range(1, len(candles)):
        h, l, c, pc = candles[i][2], candles[i][3], candles[i][4], candles[i - 1][4]
        tr = max(h - l, abs(h - pc), abs(l - pc))
        a = tr if a is None else (a * (period - 1) + tr) / period
        mid = (h + l) / 2
        up, dn = mid + mult * a, mid - mult * a
        final_up = up if final_up is None or up < final_up or pc > final_up else final_up
        final_dn = dn if final_dn is None or dn > final_dn or pc < final_dn else final_dn
        if c > final_up:
            trend = 1
        elif c < final_dn:
            trend = -1
    return trend


def candle_pattern(candles: list[tuple]) -> tuple[float, str | None]:
    if len(candles) < 3:
        return 0.0, None
    _, o1, h1, l1, c1, _ = candles[-2]
    _, o, h, l, c, _ = candles[-1]
    body, rng = abs(c - o), max(h - l, 1e-9)
    upper, lower = h - max(o, c), min(o, c) - l
    if c > o and c1 < o1 and c >= o1 and o <= c1 and body > abs(c1 - o1):
        return 0.6, "Bullish engulfing"
    if c < o and c1 > o1 and c <= o1 and o >= c1 and body > abs(c1 - o1):
        return -0.6, "Bearish engulfing"
    if lower > 2 * body and upper < body and body / rng < 0.35:
        return 0.4, "Hammer"
    if upper > 2 * body and lower < body and body / rng < 0.35:
        return -0.4, "Shooting star"
    if body / rng < 0.1:
        return 0.0, "Doji (indecision)"
    return 0.0, None


@dataclass
class TFResult:
    tf: str
    score: float | None          # None when not enough data
    notes: list[str] = field(default_factory=list)
    rsi: float | None = None
    last: float | None = None
    atr: float | None = None
    support: float | None = None
    resistance: float | None = None


def analyse_tf(tf: str, candles: list[tuple]) -> TFResult:
    if len(candles) < MIN_BARS and not (tf == "1M" and len(candles) >= 12):
        return TFResult(tf, None, ["not enough data"])
    closes = [c[4] for c in candles]
    last = closes[-1]
    notes: list[str] = []
    parts: list[tuple[float, float]] = []   # (value, weight)

    e9, e21 = ema(closes, 9)[-1], ema(closes, 21)[-1]
    if last > e21 and e9 > e21:
        parts.append((1, 1.5)); notes.append("uptrend (above EMA 9/21)")
    elif last < e21 and e9 < e21:
        parts.append((-1, 1.5)); notes.append("downtrend (below EMA 9/21)")
    else:
        parts.append((0, 1.5))

    r = rsi(closes)
    if r > 80:
        parts.append((-0.3, 1)); notes.append(f"RSI {r:.0f} overbought")
    elif r < 20:
        parts.append((0.3, 1)); notes.append(f"RSI {r:.0f} oversold")
    else:
        parts.append(((r - 50) / 20, 1))
        if r >= 60: notes.append(f"RSI {r:.0f} strong")
        elif r <= 40: notes.append(f"RSI {r:.0f} weak")

    m = [a - b for a, b in zip(ema(closes, 12), ema(closes, 26))]
    sig = ema(m, 9)
    hist, prev_hist = m[-1] - sig[-1], m[-2] - sig[-2]
    if hist > 0 and hist >= prev_hist:
        parts.append((1, 1)); notes.append("MACD rising")
    elif hist < 0 and hist <= prev_hist:
        parts.append((-1, 1)); notes.append("MACD falling")
    else:
        parts.append((0.3 if hist > 0 else -0.3, 1))

    st = supertrend_dir(candles)
    parts.append((st, 1))

    look = candles[-21:-1]
    hi, lo = max(c[2] for c in look), min(c[3] for c in look)
    if last > hi:
        parts.append((1, 1.2)); notes.append("breakout above 20-bar high")
    elif last < lo:
        parts.append((-1, 1.2)); notes.append("breakdown below 20-bar low")

    if len(candles) >= 20:
        a, b = candles[-10:], candles[-20:-10]
        hh, hl = max(c[2] for c in a) > max(c[2] for c in b), min(c[3] for c in a) > min(c[3] for c in b)
        if hh and hl:
            parts.append((1, 0.8)); notes.append("higher highs & higher lows")
        elif not hh and not hl:
            parts.append((-1, 0.8)); notes.append("lower highs & lower lows")

    # Buyers vs sellers: volume on up-bars against volume on down-bars over the last 20 bars, and volume surges
    vols = [c[5] for c in candles[-20:]]
    if sum(vols) > 0:
        up = sum(c[5] for c in candles[-20:] if c[4] > c[1])
        dn = sum(c[5] for c in candles[-20:] if c[4] < c[1])
        press = (up - dn) / max(1.0, up + dn)
        parts.append((press, 1.0))
        if press >= 0.3: notes.append(f"buyers stronger ({press:+.0%} volume on up-bars)")
        elif press <= -0.3: notes.append(f"sellers stronger ({press:+.0%} volume on down-bars)")
        avg = sum(vols) / len(vols)
        last3 = sum(c[5] for c in candles[-3:]) / 3
        if avg and last3 >= 1.8 * avg:
            moving_up = candles[-1][4] >= candles[-3][1]
            parts.append((1 if moving_up else -1, 0.6))
            notes.append(f"volume surge {last3 / avg:.1f}x {'with buying' if moving_up else 'with selling'}")

    pv, pname = candle_pattern(candles)
    if pname:
        notes.append(pname)
        if pv:
            parts.append((pv, 0.8))

    score = sum(v * w for v, w in parts) / sum(w for _, w in parts)
    return TFResult(tf, max(-1.0, min(1.0, score)), notes, round(r, 1), last,
                    atr(candles), support=lo, resistance=hi)


@dataclass
class TechSummary:
    score: float                       # weighted across timeframes, -1..1
    alignment: float                   # share of timeframes agreeing with the overall direction
    per_tf: dict[str, TFResult]
    key_notes: list[str]


def analyse_all(timeframes: dict[str, list[tuple]]) -> TechSummary:
    per_tf = {tf: analyse_tf(tf, c) for tf, c in timeframes.items()}
    valid = [(TF_WEIGHTS.get(tf, 1), r.score) for tf, r in per_tf.items() if r.score is not None]
    if not valid:
        return TechSummary(0.0, 0.0, per_tf, ["no chart data"])
    score = sum(w * s for w, s in valid) / sum(w for w, _ in valid)
    direction = 1 if score >= 0 else -1
    agree = sum(1 for _, s in valid if s * direction > 0.1)
    alignment = agree / len(valid)
    notes = []
    for tf in ("1d", "1h", "30m", "1M"):
        r = per_tf.get(tf)
        if r and r.score is not None and r.notes:
            notes.append(f"{tf}: {', '.join(r.notes[:2])}")
    return TechSummary(score, alignment, per_tf, notes)
