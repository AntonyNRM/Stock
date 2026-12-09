from datetime import datetime, timedelta

from trader.data.cache import JsonCache
from trader.data.candles import CandleStore


class FakeClient:
    def __init__(self):
        self.calls = []

    def candles(self, ex, tok, interval, start, end):
        self.calls.append((interval, start))
        t = max(start, end - timedelta(days=2)).replace(second=0, microsecond=0)
        rows = []
        while t <= end:
            rows.append([t.isoformat(), 1, 2, 0.5, 1.5, 10])
            t += timedelta(hours=1)
        return rows


def test_candles_only_download_what_is_new(tmp_path):
    cache, cl = JsonCache(tmp_path), FakeClient()
    st = CandleStore(cl, cache, pause=0)
    first = st.base_candles("NSE", "1")
    assert first["5m"] and len(cl.calls) == 3
    n_old = len(cache.get("candles_NSE_1_5m"))
    import os, time
    p = tmp_path / "candles_NSE_1_5m.json"
    if not p.exists():
        p = next(x for x in tmp_path.iterdir() if "candles_NSE_1_5m" in x.name)
    os.utime(p, (time.time() - 3600, time.time() - 3600))          # 5m cache is now stale
    st.base_candles("NSE", "1")
    interval, start = cl.calls[-1]
    assert interval == "FIVE_MINUTE" and start.hour == 0 and start.date() >= (datetime.now() - timedelta(days=1)).date()
    assert len(cache.get("candles_NSE_1_5m")) >= n_old - 30          # history kept, today refreshed
    many = st.prefetch([("NSE", str(i), False) for i in range(5)])
    assert len(many) == 5
