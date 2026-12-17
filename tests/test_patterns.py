from datetime import datetime, timedelta

from trader.strategy.patterns import analyse


def _rows(closes):
    t0 = datetime(2026, 12, 11, 10, 0)
    out, prev = [], closes[0]
    for i, c in enumerate(closes):
        o = prev
        out.append([(t0 + timedelta(minutes=i)).isoformat(), o, max(o, c) + 0.1, min(o, c) - 0.1, c, 0])
        prev = c
    return out


def test_pullback_in_an_uptrend_is_found():
    cl = [100 + i * 0.5 for i in range(110)]
    cl += [cl[-1] - 0.4, cl[-1] - 0.8, cl[-1] - 1.1]          # 3-candle dip
    cl += [cl[-1] + 1.5]                                     # bought back above the last high
    r = analyse(_rows(cl))
    names = {p["name"] for p in r["patterns"] if p["dir"] == "up"}
    assert r["trend"] == 1 and "pullback_in_trend" in names


def test_breakdown_in_a_downtrend_points_down():
    cl = [200 - i * 0.4 for i in range(119)] + [200 - 119 * 0.4 - 3]
    r = analyse(_rows(cl))
    assert r["trend"] == -1 and any(p["dir"] == "down" for p in r["patterns"])


def test_too_few_bars_gives_no_patterns():
    assert analyse(_rows([100, 101, 102]))["patterns"] == []
