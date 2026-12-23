import threading
from datetime import datetime
from types import SimpleNamespace

import pytest

from trader.broker.angel import AngelClient
from trader.data import oi_recorder as M
from trader.data.oi_recorder import IST, OIRecorder, name_of, near_futures, parse_oi

INST = [
    {"exch_seg": "NFO", "instrumenttype": "FUTIDX", "name": "NIFTY", "symbol": "NIFTY29DEC26FUT", "token": "11", "expiry": "29DEC2026"},
    {"exch_seg": "NFO", "instrumenttype": "FUTIDX", "name": "NIFTY", "symbol": "NIFTY25NOV26FUT", "token": "10", "expiry": "25NOV2026"},
    {"exch_seg": "NFO", "instrumenttype": "FUTIDX", "name": "NIFTY", "symbol": "NIFTY28JAN27FUT", "token": "12", "expiry": "28JAN2027"},
    {"exch_seg": "NFO", "instrumenttype": "FUTIDX", "name": "NIFTYNXT50", "symbol": "NIFTYNXT5029DEC26FUT", "token": "13", "expiry": "29DEC2026"},
    {"exch_seg": "NFO", "instrumenttype": "FUTSTK", "name": "TMPV", "symbol": "TMPV29DEC26FUT", "token": "20", "expiry": "29DEC2026"},
    {"exch_seg": "NFO", "instrumenttype": "OPTSTK", "name": "TMPV", "symbol": "TMPV29DEC26245PE", "token": "21", "expiry": "29DEC2026"},
]
NOON = datetime(2026, 12, 23, 12, 0, tzinfo=IST)


class Client:
    def __init__(self):
        self.oi, self.pcr, self.error = [], 0, None

    def oi_history(self, ex, tok, interval, start, end):
        self.oi.append((ex, tok))
        if self.error:
            raise RuntimeError(self.error)
        return [{"time": "2026-12-23T11:55:00+05:30", "oi": 1000}, {"time": "2026-12-23T12:00:00+05:30", "oi": 1100}]

    def put_call_ratio(self):
        self.pcr += 1
        return [{"pcr": 0.9, "tradingSymbol": "NIFTY29DEC26FUT"}, {"pcr": 5, "tradingSymbol": "NIFTY28JAN27FUT"},
                {"pcr": 1.2, "tradingSymbol": "TMPV29DEC26FUT"}, {"bad": 1}]


def trade(id="a", state="OPEN", **k):
    return {"id": id, "state": state, "created": "2026-12-23 11:58:00", "symbol": "TMPV29DEC26245PE", "exchange": "NFO",
            "token": "21", **k}


@pytest.fixture
def make(tmp_path, monkeypatch):
    monkeypatch.setattr(M, "_rate_wait", lambda gap: None)

    def f(trades, **k):
        c = Client()
        k = {"ex_open": lambda ex: True, **k}
        return c, OIRecorder(tmp_path / "market.db", lambda: c, lambda: trades, lambda: INST, gap=0, log=lambda m: None, **k)
    return f


def test_names_futures_and_rows():
    f = near_futures(INST, NOON.date())
    assert f["NIFTY"]["token"] == "11"                                   # expired November and far January are not used
    assert name_of("NIFTY24DEC2626000PE", f) == "NIFTY" and name_of("NIFTYNXT5029DEC2670000CE", f) == "NIFTYNXT50"
    assert name_of("TMPV-EQ", f) == "TMPV" and name_of("UNKNOWN-EQ", f) is None
    a = parse_oi([{"time": "2026-12-23T12:00:00+05:30", "oi": 5}, ["2026-12-23 12:00:00", "6"], {"oi": 1}, None])
    assert a == [(NOON.timestamp(), 5.0), (NOON.timestamp(), 6.0)]


def test_records_contract_future_and_pcr_every_five_minutes(make):
    c, r = make([trade(), trade("s", symbol="TMPV-EQ", exchange="NSE", token="99")])
    assert r.run_once(NOON) == 3                                         # PCR, the option, the future (shared by both trades)
    assert c.oi == [("NFO", "21"), ("NFO", "20")] and c.pcr == 1
    assert r.con.execute("SELECT COUNT(*) FROM oi_bars").fetchone()[0] == 4
    assert dict(r.con.execute("SELECT trade_id, fut_token FROM trade_oi")) == {"a": "20", "s": "20"}
    # near-month rows only. The index is always kept; TMPV because it was traded (linked in the same pass)
    assert dict(r.con.execute("SELECT name, pcr FROM pcr_marks")) == {"NIFTY": 0.9, "TMPV": 1.2}
    assert r.run_once(NOON.replace(minute=2)) == 0
    assert r.run_once(NOON.replace(minute=6)) == 3
    assert r.con.execute("SELECT COUNT(*) FROM oi_bars").fetchone()[0] == 4   # same bars again: no duplicates


def test_stays_out_of_the_way(make):
    c, r = make([trade()], busy=lambda: True)
    assert r.run_once(NOON) == 0 and not c.oi and not c.pcr               # a scan is running
    scan = [False]
    c, r = make([trade()], busy=lambda: scan[0])
    pcr = c.put_call_ratio
    c.put_call_ratio = lambda: (scan.__setitem__(0, True), pcr())[1]      # a scan starts in the middle of a pass
    assert r.run_once(NOON) == 1 and not c.oi
    c, r = make([trade()])
    c.error = "Access denied because of exceeding access rate"
    assert r.run_once(NOON) == 2                                         # stops at the first refusal
    assert r.run_once(NOON.replace(minute=10)) == 0                      # and stays quiet for 15 minutes


def test_failures_back_off(make):
    c, r = make([trade(symbol="X", token="1")])
    c.error = "Something Went Wrong AB1004"
    asked = [bool(r.run_once(NOON.replace(minute=m)) and len(c.oi)) and len(c.oi) for m in range(0, 60, 5)]
    assert len(c.oi) == 3, asked                                         # 12:00, 12:10, 12:30


def test_closed_trades_and_closed_market(make):
    is_open = [True]
    done = trade(state="CLOSED", closed="2026-12-23 12:00:00")
    c, r = make([done, trade("old", state="CLOSED", closed="2026-12-22 12:00:00", token="77"),
                 trade("never", state="CANCELLED", token="78")], ex_open=lambda ex: is_open[0])
    r.run_once(NOON)
    assert {t for _, t in c.oi} == {"21", "20"}
    r.run_once(NOON.replace(minute=40))                                  # one last look, more than 30 min after the exit
    r.run_once(NOON.replace(minute=50))
    assert len(c.oi) == 4
    c, r = make([trade()], ex_open=lambda ex: is_open[0])
    r.run_once(NOON.replace(hour=15, minute=29))
    is_open[0] = False
    for m in (35, 45, 55):
        r.run_once(NOON.replace(hour=15, minute=m))
    assert len(c.oi) == 4                                                # one full set after the close, then nothing


def test_angel_errors_are_raised():
    c = AngelClient.__new__(AngelClient)
    c.api = SimpleNamespace(putCallRatio=lambda: {"status": True, "data": [{"pcr": 1}]},
                            getOIData=lambda p: {"status": False, "message": "Something Went Wrong", "errorcode": "AB1004"})
    assert c.put_call_ratio() == [{"pcr": 1}]
    with pytest.raises(RuntimeError, match="AB1004"):
        c.oi_history("NFO", "1", "FIVE_MINUTE", NOON, NOON)


def test_wired_into_the_dashboard(tmp_path, monkeypatch):
    from scripts import serve
    monkeypatch.setattr(M, "_rate_wait", lambda gap: None)
    c, state = Client(), SimpleNamespace(status={"state": "updating"})
    pipe = SimpleNamespace(client=c, cache=SimpleNamespace(get=lambda *a, **k: INST))
    tm = SimpleNamespace(lock=threading.RLock(), state={"trades": [trade()]})
    st = {"database": {"path": str(tmp_path / "m.db")}, "cache": {"instruments_max_age_hours": 20}}
    r = serve.oi_recorder(state, st, pipe, tm, lambda ex: True, print)
    r.gap = 0
    assert r.run_once(NOON) == 0
    state.status["state"] = "live"
    assert r.run_once(NOON) == 3


def test_nothing_that_trades_reads_the_recorder():
    from trader.config import ROOT
    for d in ("strategy", "trading", "ai", "analysis"):
        for f in (ROOT / "trader" / d).glob("*.py"):
            src = f.read_text()
            assert not any(w in src for w in ("oi_recorder", "oi_bars", "pcr_marks", "trade_oi")), f
