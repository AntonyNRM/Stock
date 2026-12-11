from trader.data.livequotes import LiveQuotes, tokens_from_payload


class FakeClient:
    def __init__(self):
        self.calls, self.px = [], 100.0

    def quotes(self, ex_tokens, mode="FULL"):
        self.calls.append(ex_tokens)
        return [{"symbolToken": t, "ltp": self.px, "percentChange": 0.5, "netChange": 0.5,
                 "depth": {"buy": [{"price": self.px - 0.1}], "sell": [{"price": self.px + 0.1}]}}
                for toks in ex_tokens.values() for t in toks]


def test_tokens_from_payload_and_batches():
    rows = [{"order": {"token": str(i), "exchange": "NSE"}, "u_token": "99926000", "u_ex": "NSE"} for i in range(120)]
    rows.append({"order": {"token": "o1", "exchange": "NFO"}, "u_token": "99919000", "u_ex": "BSE"})
    toks = tokens_from_payload({"recommendations": {"stocks": rows, "index_status": []}}, [("MCX", "g1")])
    assert len(toks["NSE"]) == 121 and toks["NFO"] == ["o1"] and toks["BSE"] == ["99919000"] and toks["MCX"] == ["g1"]
    c = FakeClient()
    lq = LiveQuotes(lambda: c, lambda: toks, lambda ex: True)
    assert lq.run_once() == 124
    assert max(len(v) for call in c.calls for v in call.values()) <= 50      # Angel: max 50 tokens per request
    snap = lq.snapshot()
    q = snap["quotes"]["NSE:5"]
    assert q["ltp"] == 100 and q["pct"] == 0.5 and q["bid"] == 99.9 and snap["ts"]
    c.px = 101
    assert lq.run_once() == 0                       # not due yet: nothing re-requested within `seconds`
    lq.seconds = 0
    lq.run_once()
    assert lq.snapshot()["quotes"]["NSE:5"]["prev"] == 100


def test_one_exchange_failing_keeps_the_rest():
    class Flaky(FakeClient):
        def quotes(self, ex_tokens, mode="FULL"):
            if "BFO" in ex_tokens:
                raise RuntimeError("bad token")
            return super().quotes(ex_tokens, mode)
    lq = LiveQuotes(lambda: Flaky(), lambda: {"NSE": ["1"], "BFO": ["2"]}, lambda ex: True)
    assert lq.run_once() == 1 and "BFO" in lq.error


def test_rate_limit_pauses_and_stream_quotes_skip_rest():
    class Limited(FakeClient):
        def quotes(self, ex_tokens, mode="FULL"):
            self.calls.append(ex_tokens)
            raise RuntimeError("Access denied because of exceeding access rate")
    c = Limited()
    lq = LiveQuotes(lambda: c, lambda: {"NSE": ["1"], "MCX": ["2"]}, lambda ex: True)
    lq.run_once()
    assert "rate limit" in lq.error and len(c.calls) == 1        # one combined request, then stop
    lq.run_once()
    assert len(c.calls) == 1                                   # paused, no hammering
    ok = FakeClient()
    lq2 = LiveQuotes(lambda: ok, lambda: {"MCX": ["2"]}, lambda ex: True, seconds=0)
    lq2.ingest("MCX", {"symbolToken": "2", "ltp": 216.0, "depth": {"buy": [{"price": 215.5}], "sell": [{"price": 216}]}},
               src="stream")
    lq2.run_once()
    assert ok.calls == [] and lq2.fresh("MCX", "2")["ltp"] == 216.0


def test_closed_exchange_polled_rarely():
    c = FakeClient()
    lq = LiveQuotes(lambda: c, lambda: {"NSE": ["1"], "MCX": ["2"]}, lambda ex: ex == "MCX", seconds=0)
    lq.run_once(); lq.run_once()
    assert [set(x) for x in c.calls] == [{"NSE", "MCX"}, {"MCX"}]


def test_stream_tick_to_quote():
    from trader.data.stream import tick_to_quote
    d = {"subscription_mode": 3, "exchange_type": 5, "token": "448012", "last_traded_price": 21600,
         "closed_price": 20000, "volume_trade_for_the_day": 58008, "open_interest": 1200,
         "last_traded_timestamp": 1796656477,
         "best_5_buy_data": [{"flag": 1, "quantity": 100, "price": 21650}],     # swapped by the library
         "best_5_sell_data": [{"flag": 0, "quantity": 100, "price": 21550}]}
    ex, q = tick_to_quote(d)
    assert ex == "MCX" and q["ltp"] == 216.0 and q["percentChange"] == 8.0
    assert q["depth"]["buy"][0]["price"] == 215.5 and q["depth"]["sell"][0]["price"] == 216.5
    from trader.trading.manager import book_of
    bk = book_of(q)
    assert bk["bid"] == 215.5 and bk["ask"] == 216.5 and bk["last_trade_ts"]
    lq = LiveQuotes(lambda: None, lambda: {}, lambda ex: True)
    assert lq.ingest(ex, q, src="stream") and lq.snapshot()["quotes"]["MCX:448012"]["src"] == "stream"
