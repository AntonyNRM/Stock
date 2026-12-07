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
