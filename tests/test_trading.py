from datetime import datetime, timezone
"""Trade manager: paper + real flows with a fake broker (no network, no real orders)."""
import pytest

import trader.trading.manager as M
from trader.broker import lock as LOCK

OPEN = {"nse_open": True, "mcx_open": True, "any_open": True, "label": "NSE open"}


class FakeBroker:
    def __init__(self):
        self.price = 100.0
        self.orders = {}
        self.n = 0

    def quotes(self, ex_tokens, mode="FULL"):
        out = []
        for ex, toks in ex_tokens.items():
            for t in toks:
                ltp = 25000 if t == "99926000" else getattr(self, "vix", 14.0) if t == "99926017" else self.price
                q = {"symbolToken": t, "ltp": ltp, "percentChange": getattr(self, "mc", -0.1)}
                if getattr(self, "depth", None) and t not in ("99926000", "99926017"):
                    q |= {"depth": self.depth, "tradeVolume": getattr(self, "volume", 100000)}
                out.append(q)
        return out

    def funds(self):
        return {"availablecash": "50000"}

    def margin_required(self, *a):
        return None

    def place_limit_order(self, symbol, token, exchange, side, qty, price, product):
        self.n += 1
        oid = f"O{self.n}"
        self.orders[oid] = {"orderid": oid, "status": "open", "side": side, "price": price, "qty": qty}
        return oid, None

    def cancel_order(self, oid, variety="NORMAL"):
        self.orders[oid]["status"] = "cancelled"

    def place_sl_order(self, symbol, token, exchange, side, qty, trigger, price, product):
        self.n += 1
        oid = f"S{self.n}"
        self.orders[oid] = {"orderid": oid, "status": "trigger pending", "side": side, "price": price,
                            "trigger": trigger, "qty": qty}
        return oid, None

    def modify_sl_order(self, oid, symbol, token, exchange, qty, trigger, price, product):
        self.orders[oid].update(trigger=trigger, price=price)
        return None

    def order_book(self):
        return dict(self.orders)

    def fill(self, oid):
        o = self.orders[oid]
        o["status"] = "complete"; o["averageprice"] = o["price"]


ORDER = {"kind": "stock", "symbol": "RELIANCE-EQ", "token": "2885", "exchange": "NSE", "lot": 1, "tick": 0.05}


def make(tmp_path, monkeypatch, allow_live=False, payload=None):
    monkeypatch.setattr(M, "market_status", lambda *a: OPEN)
    monkeypatch.setattr(M, "now_ist", lambda: datetime(2026, 12, 7, 11, 0, tzinfo=M.IST))   # mid-session
    b = FakeBroker()
    settings = {"trading": {"allow_live": allow_live, "daily_max_loss_inr": 500, "max_open_trades": 3,
                            "data_gap_seconds": 10**9}}      # tests jump the clock by minutes: not an internet gap
    tm = M.TradeManager(settings, tmp_path, lambda: b, lambda: payload or {}, None, log=lambda m: None)
    return tm, b


def test_paper_target_and_journal(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 10, "target": 104, "stop": 98,
                  "max_loss_pct": 5, "signal": {"action": "BUY", "score": 0.4, "confidence": 60}})
    assert t["state"] == "OPEN" and t["entry_price"] <= 100.3
    b.price = 104.5
    tm.tick()
    assert t["state"] == "CLOSED" and t["exit_reason"] == "target hit" and t["pnl"] > 0
    st = tm.stats()["paper"]
    assert st["trades"] == 1 and st["win_rate"] == 100.0 and st["signal_win_rate"] == 100.0
    assert tm.stats()["real"]["trades"] == 0
    assert (tmp_path / "journal.csv").read_text().count("RELIANCE-EQ") == 1


def test_smart_stop_watches_then_exits_at_max_loss(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 10, "price": 100, "target": 110,
                  "stop": 98, "max_loss_pct": 5})
    b.price = 97          # below soft stop, loss 3% < 5% -> watch, no exit
    tm.tick()
    assert t["state"] == "OPEN" and t["watch"]["status"].startswith("WATCHING")
    assert any("No real news" in r for r in t["watch"]["reasons"])
    b.price = 94.5        # loss 5.5% -> exit
    tm.tick()
    assert t["state"] == "CLOSED" and "max loss" in t["exit_reason"]


def test_real_needs_allow_live_and_confirm(unlock_real, tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, allow_live=False)
    with pytest.raises(ValueError, match="Real trading is off"):
        tm.place({"mode": "real", "side": "BUY", "order": ORDER, "qty": 1, "confirm": True})
    tm2, b2 = make(tmp_path / "x", monkeypatch, allow_live=True)
    with pytest.raises(ValueError, match="confirmation"):
        tm2.place({"mode": "real", "side": "BUY", "order": ORDER, "qty": 1})
    with pytest.raises(ValueError, match="5%"):
        tm2.place({"mode": "real", "side": "BUY", "order": ORDER, "qty": 1, "price": 120, "confirm": True})


def test_real_flow_target_order_after_fill(unlock_real, tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, allow_live=True)
    t = tm.place({"mode": "real", "side": "BUY", "order": ORDER, "qty": 5, "target": 103, "stop": 98, "confirm": True})
    assert t["state"] == "PENDING" and t["entry_order_id"] == "O1"
    b.fill("O1"); tm.tick()
    assert t["state"] == "OPEN" and t["target_order_id"] == "O2" and b.orders["O2"]["side"] == "SELL"
    b.fill("O2"); tm.tick()
    assert t["state"] == "CLOSED" and t["exit_reason"] == "target hit"


def test_kill_switch_exits_real(unlock_real, tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, allow_live=True)
    t = tm.place({"mode": "real", "side": "BUY", "order": ORDER, "qty": 5, "target": 103, "confirm": True})
    b.fill("O1"); tm.tick()
    tm.set_kill(True)
    assert t["state"] == "EXITING" and b.orders["O2"]["status"] == "cancelled"
    with pytest.raises(ValueError, match="Kill switch"):
        tm.place({"mode": "real", "side": "BUY", "order": ORDER, "qty": 1, "confirm": True})


def test_real_bad_news_triggers_early_exit(tmp_path, monkeypatch):
    payload = {"recommendations": {"all": [{"key": "RELIANCE", "news": -0.5, "order": {"token": "2885"},
               "why": {"news": [{"title": "Reliance faces probe", "source": "Mint", "sentiment": -0.8}]}}]}}
    tm, b = make(tmp_path, monkeypatch, payload=payload)
    t = tm.place({"mode": "paper", "side": "BUY", "key": "RELIANCE", "order": ORDER, "qty": 1, "price": 100,
                  "stop": 99, "max_loss_pct": 10})
    b.price = 98
    tm.tick()
    assert t["state"] == "CLOSED" and "negative news" in t["exit_reason"]


class FakeAI:
    enabled = True
    paused = False
    has_key = True

    @property
    def active(self):
        return self.enabled and not self.paused

    def __init__(self, decision="EXIT"):
        self.decision = decision
        self.calls = 0

    def watch(self, trade, ctx):
        import time as _t
        self.calls += 1
        return {"decision": self.decision, "confidence": 80, "reason": "test", "at": _t.time()}

    def status(self):
        return {"enabled": self.active, "has_key": True, "paused": self.paused}

    entry_decision = "WAIT"
    entry_calls = 0

    def entry(self, trade, ctx):
        import time as _t
        self.entry_calls += 1
        return {"decision": self.entry_decision, "limit_price": 99.5, "stop_price": 98.0, "target_price": 104.0,
                "max_loss_pct": 2.0, "confidence": 80, "reason": "pullback done", "at": _t.time()}


def test_top_bar_switches(unlock_real, tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, allow_live=False)
    with pytest.raises(ValueError):
        tm.place({"mode": "real", "side": "BUY", "order": ORDER, "qty": 1, "confirm": True})
    tm.set_switches({"allow_live": True})
    t = tm.place({"mode": "real", "side": "BUY", "order": ORDER, "qty": 1, "confirm": True})
    assert t["state"] == "PENDING"
    tm2 = M.TradeManager({"trading": {"allow_live": False}}, tmp_path, lambda: b, lambda: {}, None, log=lambda m: None)
    assert tm2.allow_live is True                      # remembered after restart
    ai = FakeAI()
    tm.analyst = ai
    tm.set_switches({"ai_on": False})
    assert ai.paused and not tm._ai_on()


def test_hard_stop_exits_at_sl(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 5, "price": 100, "stop": 98,
                  "stop_mode": "hard", "max_loss_pct": 10})
    b.price = 97.9
    tm.tick()
    assert t["state"] == "CLOSED" and "stop-loss" in t["exit_reason"]


def test_claude_exit_reviews_open_trade(tmp_path, monkeypatch):
    import time as _t
    tm, b = make(tmp_path, monkeypatch)
    ai = FakeAI("EXIT")
    tm.analyst = ai
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 5, "price": 100, "ai_manage": True})
    b.price = 101                                     # in profit, no stop involved
    tm.tick()
    for _ in range(50):
        if t.get("ai"):
            break
        _t.sleep(0.02)
    tm.tick()
    assert ai.calls == 1 and t["state"] == "CLOSED" and "Claude exit" in t["exit_reason"]


def test_kill_switch_exits_everything_and_broker_positions(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    p = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 5, "price": 100})
    b.positions = lambda: [{"netqty": "-50", "symboltoken": "777", "tradingsymbol": "NIFTY26DECFUT", "exchange": "NFO",
                            "producttype": "CARRYFORWARD", "ltp": "25000"},
                           {"netqty": "0", "symboltoken": "888", "tradingsymbol": "X-EQ", "exchange": "NSE"}]
    rep = tm.set_kill(True)
    assert p["state"] == "CLOSED" and rep["trades"] == 1 and rep["broker_positions"] == 1
    sq = [o for o in b.orders.values() if o["side"] == "BUY" and o["qty"] == 50]
    assert sq and sq[0]["price"] > 25000


def test_live_news_breaking_triggers_claude_and_context(tmp_path, monkeypatch):
    import time as _t
    from datetime import datetime as _dt, timezone as _tz
    from trader.news.base import Article
    from trader.news.live import LiveNews
    tm, b = make(tmp_path, monkeypatch, payload={"recommendations": {"all": [
        {"key": "RELIANCE", "name": "Reliance", "action": "BUY", "why": {"news": [], "chart": ["1d: uptrend"]}}]},
        "market_news": {"score": 0.1, "world": []}})
    ai = FakeAI("HOLD")
    tm.analyst = ai
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "key": "RELIANCE", "qty": 5, "price": 100, "ai_manage": True})
    t["ai"] = {"decision": "HOLD", "at": 0}
    news = {"n": 0}

    def fetch(q):
        news["n"] += 1
        if "Reliance" in q and news["n"] > 3:
            return [Article("Reliance shares plunge after SEBI probe, fraud alleged", "u", "Mint",
                            _dt.now(_tz.utc), domain="livemint.com")]
        return [Article(f"Markets steady {news['n']}", "u", "Reuters", _dt.now(_tz.utc), domain="reuters.com")]
    live = LiveNews({}, lambda: tm.snapshot()["open"], lambda: {"RELIANCE": "Reliance"},
                    on_breaking=tm.on_breaking, fetch=fetch, log=lambda m: None)
    tm.live = live
    live.run_once(first=True)
    live.run_once()
    for _ in range(50):
        if ai.calls:
            break
        _t.sleep(0.02)
    assert ai.calls == 1 and any("Breaking news" in l["msg"] for l in t["log"])
    ctx = tm.context(t, "TEST", [])
    assert set(ctx) >= {"market_trend", "chart", "crowd_pattern", "news", "world_now", "related_companies_and_legal"}
    assert ctx["news"]["latest_live"] and ctx["world_now"]
    assert tm._diagnose(t)[0] == "REAL BAD NEWS"


def test_day_rules_max_trades_and_profit_target(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    tm.cfg["paper_day_limits"] = True                       # the day caps, as used for real trading
    tm.set_switches({"rules": {"max_trades_per_day": 2, "daily_profit_target_inr": 4500, "exit_on_target": True}})
    a = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 1000, "price": 100})
    c = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 1000, "price": 100})
    with pytest.raises(ValueError, match="Daily limit"):
        tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 1, "price": 100})
    tm.set_switches({"rules": {"max_trades_per_day": 5}})
    b.price = 103                                   # gross about +5,700 but after charges and 31.2% tax under 4,500
    tm.tick()
    acc = tm.account()
    assert acc["today_paper"] > 4500 and acc["today_after_tax"]["paper"] < 4500
    assert a["state"] == "OPEN" and a["charges"]["total"] > 0 and a["net_pnl"] < a["pnl"]
    b.price = 104                                   # now the take-home crosses 4,500
    tm.tick()
    assert a["state"] == "CLOSED" and c["state"] == "CLOSED" and "target" in a["exit_reason"]
    with pytest.raises(ValueError, match="profit target"):
        tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 1, "price": 104})
    assert tm.account()["target_hit"]["paper"] and not tm.account()["target_hit"]["real"]
    day = tm.daily()[0]
    p = day["paper"]
    assert day["real"] is None and p["trades"] == 2 and p["charges"] > 0
    assert p["net"] == round(p["gross"] - p["charges"], 2) and p["take_home"] < p["net"] and p["income_tax"] > 0
    assert p["parts"]["stt"] > 0 and p["parts"]["gst"] > 0


def test_charges_match_published_rates():
    from trader.trading.charges import compute, income_tax
    # intraday equity: buy 100 @ 1000, sell @ 1010
    c = compute("stock", "INTRADAY", "NSE", "BUY", 100, 1000, 1010)
    assert c["brokerage"] == 40 and c["stt"] == round(101000 * 0.00025, 2) and c["stamp"] == round(100000 * 0.00003, 2)
    # option buy: 75 qty premium 100 -> 120; STT 0.15% on sell premium (Budget 2026, from 1 Apr 2026)
    o = compute("option_buy", "CARRYFORWARD", "NFO", "BUY", 75, 100, 120)
    assert o["segment"] == "options" and o["stt"] == round(9000 * 0.0015, 2) and o["brokerage"] == 40
    assert o["gst"] == round((40 + o["exchange"] + o["sebi"]) * 0.18, 2)
    f = compute("future", "CARRYFORWARD", "NFO", "SELL", 50, 2000, 1990)
    assert f["stt"] == round(100000 * 0.0005, 2)        # futures STT 0.05% on the sell side
    m = compute("commodity", "CARRYFORWARD", "MCX", "BUY", 10, 7000, 7050)
    assert m["segment"] == "mcx_futures" and m["stt"] == round(70500 * 0.0001, 2)
    assert income_tax(10000) == 3120 and income_tax(-500) == 0


def test_claude_budget_modes(tmp_path):
    from trader.ai.analyst import Analyst
    an = Analyst({"ai": {"daily_budget_usd": 0.05}}, log=lambda m: None, usage_file=tmp_path / "u.json")
    an.enabled = an.has_key = True
    assert an.budget_mode() == "normal"
    an._record(10000, 1000)                         # 0.04 + 0.02 = $0.06 > budget
    assert round(an.today_usage()["cost_usd"], 2) == 0.06 and an.budget_mode() == "saver"
    an.set_balance(10.0, daily_budget=5)
    assert an.balance_left() == 10.0 and an.budget_mode() == "normal"
    an._record(2_000_000, 0)                         # $8 spent
    assert an.balance_left() == 2.0
    an._record(0, 95_000)                            # $1.9 -> $0.10 left
    assert an.budget_mode() == "stopped"
    assert an._ask("x", {}) is None and "credit" in an.last_error
    st = Analyst({"ai": {}}, log=lambda m: None, usage_file=tmp_path / "u.json").status()
    assert st["daily_budget_usd"] == 5 and st["today"]["calls"] == 3      # saved to disk


def test_claude_exit_beats_typed_target_and_falls_back(tmp_path, monkeypatch):
    import time as _t
    tm, b = make(tmp_path, monkeypatch)
    ai = FakeAI("HOLD")
    tm.analyst = ai
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 5, "price": 100, "target": 103,
                  "ai_manage": True, "stop": 98, "stop_mode": "claude", "typed_stop": True, "max_loss_pct": 10})
    t["ai_review_at"] = _t.time()                    # skip the 15-min review for this test
    b.price = 104                                    # past the typed target
    tm.tick()
    for _ in range(50):
        if ai.calls and t.get("ai"):
            break
        _t.sleep(0.02)
    tm.tick()
    assert ai.calls == 1 and t["state"] == "OPEN"    # Claude said HOLD, typed target ignored
    b.price = 97.5                                   # below typed SL, Claude SL decides (HOLD)
    t["px"] = []                                     # slow drift, not a sudden spike
    t["ai"]["at"] = _t.time()
    tm.tick()
    assert t["state"] == "OPEN"
    tm.set_switches({"ai_on": False})                # Claude off -> your values apply
    tm.analyst.paused = True
    tm.tick()
    assert t["state"] == "CLOSED" and "Claude unavailable" in t["exit_reason"]


def test_max_loss_always_exits_even_with_claude(tmp_path, monkeypatch):
    import time as _t
    tm, b = make(tmp_path, monkeypatch)
    tm.analyst = FakeAI("HOLD")
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 5, "price": 100, "stop": 98,
                  "stop_mode": "claude", "ai_manage": True, "max_loss_pct": 5})
    t["ai"] = {"decision": "HOLD", "confidence": 90, "at": _t.time()}
    t["ai_review_at"] = _t.time()
    b.price = 94.5
    tm.tick()
    assert t["state"] == "CLOSED" and "max loss" in t["exit_reason"]


def test_estimate_on_open_trade_and_claude_check(tmp_path, monkeypatch):
    import time as _t
    tm, b = make(tmp_path, monkeypatch)
    tm.live = type("L", (), {"snapshot": lambda self, k: {"symbol": [], "world": []}})()
    ai = FakeAI("EXIT")
    tm.analyst = ai
    sig = {"action": "BUY", "est": {"base_prob": 55, "per": "10 shares", "profit_at_target": 40, "loss_at_stop": 20,
                                    "win_prob": 55, "expected": 10, "range_today": 30, "drivers": []}}
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 10, "price": 100, "target": 104, "stop": 98,
                  "ai_manage": True, "stop_mode": "claude", "max_loss_pct": 10, "signal": sig})
    t["ai_review_at"] = _t.time()
    tm.tick()
    assert t["est"]["to_target"] > 0 and t["est"]["to_stop"] > 0
    ctx = tm.context(t, "TEST", [])
    assert ctx["estimate"]["at_entry_per_lot"]["profit_at_target"] == 40 and ctx["estimate"]["from_here_whole_position"]
    # price slides toward the stop and the market turns: estimate goes negative, Claude is asked right away
    b.price = 99.0
    b.mc, b.vix = -1.5, 24
    tm.live.snapshot = lambda k: {"symbol": [{"trust": 0.9, "sentiment": -0.7, "title": "x", "source": "y",
                                              "published": datetime.now(timezone.utc).isoformat()}], "world": []}
    tm.tick()
    assert t["est"]["win_prob"] <= 40 and t["est"]["adj_pts"] <= -6
    for _ in range(50):
        if t.get("ai"):
            break
        _t.sleep(0.02)
    assert ai.calls == 1 and any("News turned against this fresh entry" in l["msg"] for l in t["log"])
    tm.tick()
    assert t["state"] == "CLOSED" and "Claude exit" in t["exit_reason"]
    assert t["exit_estimate"] and any("Estimate at exit" in l["msg"] for l in t["log"])


def test_live_estimates_endpoint(tmp_path, monkeypatch):
    payload = {"recommendations": {"stocks": [{"key": "RELIANCE", "what": "BUY RELIANCE", "action": "BUY",
                                               "category": "stock",
                                               "est": {"base_prob": 60, "win_prob": 60, "profit_at_target": 100,
                                                       "loss_at_stop": 50, "charges": 10, "expected": 30,
                                                       "basis": {"vix": 14}, "kind": "stock"}}]}}
    tm, b = make(tmp_path, monkeypatch, payload=payload)
    tm.vix, tm.market_change = 20, -1.0
    out = tm.live_estimates()
    r = out["rows"]["stocks:RELIANCE:BUY RELIANCE"]
    assert r["win_prob"] < 60 and r["expected"] < 30 and len(r["live_notes"]) == 2


def test_auto_buy_waits_for_price_then_enters(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    a = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 10, "price": 98, "entry_mode": "auto",
                  "target": 104, "stop": 96, "max_loss_pct": 5})
    assert a["state"] == "ARMED" and a["want_price"] == 98 and tm.trades_today("paper") == 0
    tm.tick()                                               # price 100: not yet
    assert a["state"] == "ARMED" and "98" in a["watch"]["status"]
    b.price = 97.9
    tm.tick()
    assert a["state"] == "FIRED"
    new = next(t for t in tm.state["trades"] if t["id"] == a["fired_id"])
    assert new["state"] == "OPEN" and new["target"] == 104 and new["qty"] == 10 and tm.trades_today("paper") == 1
    tm.place({"mode": "paper", "side": "SELL", "order": ORDER, "qty": 1, "entry_mode": "auto"})
    with pytest.raises(ValueError, match="already"):
        tm.place({"mode": "paper", "side": "SELL", "order": ORDER, "qty": 1, "entry_mode": "auto"})


def test_auto_buy_holds_off_on_bad_news_and_kill_switch_cancels(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    tm.live = type("L", (), {"snapshot": lambda self, k: {"symbol": [{"trust": 0.9, "sentiment": -0.8, "title": "x", "source": "y",
                                                                     "published": datetime.now(timezone.utc).isoformat()}], "world": []}})()
    a = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 10, "price": 101, "entry_mode": "auto"})
    tm.tick()
    assert a["state"] == "ARMED" and "news" in a["watch"]["status"]
    tm.set_kill(True)
    assert a["state"] == "CANCELLED"


def test_auto_without_price_follows_signal(tmp_path, monkeypatch):
    row = {"key": "RELIANCE", "action": "BUY", "entry": 100.1, "est": {"win_prob": 58},
           "order": {"token": ORDER["token"], "side": "BUY"}}
    tm, b = make(tmp_path, monkeypatch, payload={"recommendations": {"stocks": [row], "all": [row]}})
    a = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 5, "entry_mode": "auto"})
    b.price = 101
    tm.tick()
    assert a["state"] == "ARMED"                            # price above the signal entry: wait for a pullback
    b.price = 100
    tm.tick()
    assert a["state"] == "FIRED"


def test_claude_buy_enters_when_claude_says_so(tmp_path, monkeypatch):
    import time as _t
    tm, b = make(tmp_path, monkeypatch)
    ai = FakeAI("HOLD"); tm.analyst = ai
    a = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 5, "entry_mode": "claude"})
    tm.tick()
    for _ in range(50):
        if a.get("ai"):
            break
        _t.sleep(0.02)
    assert ai.entry_calls == 1 and a["state"] == "ARMED"     # WAIT
    ai.entry_decision = "ENTER_NOW"
    a["ai"]["at"] = 0
    tm.tick()
    for _ in range(50):
        if a.get("ai", {}).get("decision") == "ENTER_NOW":
            break
        _t.sleep(0.02)
    tm.tick()
    assert a["state"] == "FIRED" and any("Claude" in l["msg"] for l in a["log"])


def test_armed_order_expires_at_close(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    a = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 5, "price": 90, "entry_mode": "auto"})
    monkeypatch.setattr(M, "now_ist", lambda: datetime(2026, 12, 7, 15, 12, tzinfo=M.IST))
    tm.tick()
    assert a["state"] == "EXPIRED"


def test_news_against_fresh_entry_exits_when_claude_off(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    tm.live = type("L", (), {"snapshot": lambda self, k: {"symbol": [], "world": []}})()
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 10, "price": 100, "target": 105, "stop": 97,
                  "ai_manage": True, "stop_mode": "claude", "max_loss_pct": 10})
    assert t["state"] == "OPEN"
    tm.live = type("L", (), {"snapshot": lambda self, k: {"symbol": [{"trust": 0.9, "sentiment": -0.6, "title": "x", "source": "y",
                                                                     "published": datetime.now(timezone.utc).isoformat()}], "world": []}})()
    tm.tick()
    assert t["state"] == "CLOSED" and "right after entry" in t["exit_reason"]


def test_one_click_claude_buy_sets_its_own_plan(tmp_path, monkeypatch):
    import time as _t
    tm, b = make(tmp_path, monkeypatch)
    ai = FakeAI("HOLD"); ai.entry_decision = "ENTER_NOW"; tm.analyst = ai
    a = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 5, "entry_mode": "claude", "claude_full": True,
                  "ai_manage": True, "stop_mode": "claude"})
    tm.tick()                                            # first Claude check starts at once
    for _ in range(50):
        if a.get("ai"):
            break
        _t.sleep(0.02)
    tm.tick()
    assert a["state"] == "FIRED"
    t = next(x for x in tm.state["trades"] if x["id"] == a["fired_id"])
    assert t["soft_stop"] == 98.0 and t["target"] == 104.0 and t["max_loss_pct"] == 2.0
    assert t["stop_mode"] == "hard" and t["ai_manage"] and t["claude_full"]
    b.price = 99.5                                       # Claude's limit 99.6 fills
    tm.tick()
    assert t["state"] == "OPEN"
    b.price = 97.9                                       # Claude's own SL: exits at once, no second thoughts
    t["px"] = []
    tm.tick()
    assert t["state"] == "CLOSED" and ("stop-loss" in t["exit_reason"] or "protective stop" in t["exit_reason"])  # 22 Dec: Claude-managed trades get the protective stop too


def test_instant_exit_on_abnormal_spike(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 5, "price": 100, "stop": 90,
                  "ai_manage": True, "stop_mode": "claude", "max_loss_pct": 10})
    tm.tick()
    b.price = 98.5                                       # -1.5% inside 2 minutes
    tm.tick()
    assert t["state"] == "CLOSED" and "abnormal" in t["exit_reason"]


def test_instant_exit_on_pump_flag_while_losing(tmp_path, monkeypatch):
    row = {"key": "RELIANCE", "order": {"token": ORDER["token"]}, "flags": ["POSSIBLE PUMP: lots of hype ..."]}
    tm, b = make(tmp_path, monkeypatch, payload={"recommendations": {"all": [row]}})
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 5, "price": 100, "stop": 90,
                  "ai_manage": True, "max_loss_pct": 10})
    b.price = 99.6
    tm.tick()
    assert t["state"] == "CLOSED" and "manipulation" in t["exit_reason"]


def test_instant_exit_when_big_loss_is_coming(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 5, "price": 100, "stop": 96.5, "target": 110,
                  "ai_manage": True, "max_loss_pct": 5, "signal": {"est": {"base_prob": 40}}})
    for p in (99.5, 99.0, 98.5, 98.0, 97.5, 97.0):        # slow slide, no spike
        b.price = p
        t["px"] = []
        tm.tick()
    assert t["state"] == "CLOSED" and "max loss" in t["exit_reason"] and "win chance" in t["exit_reason"]


def test_claude_tick_boxes_split_capital(tmp_path, monkeypatch):
    import time as _t
    tm, b = make(tmp_path, monkeypatch)
    ai = FakeAI("HOLD"); ai.entry_decision = "ENTER_NOW"; tm.analyst = ai
    tm.set_switches({"claude": {"capital": 100000, "mode": "paper"}})
    o2 = dict(ORDER, token="2", symbol="TCS-EQ")
    a = tm.place({"side": "BUY", "order": ORDER, "entry_mode": "claude", "claude_full": True})
    c = tm.place({"side": "BUY", "order": o2, "entry_mode": "claude", "claude_full": True})
    assert a["mode"] == "paper" and a["claude_full"] and a["arm_req"]["ai_manage"]
    tm.tick()
    for _ in range(100):
        if a.get("ai") and c.get("ai"):
            break
        _t.sleep(0.02)
    tm.tick()
    assert a["state"] == "FIRED" and c["state"] == "FIRED"
    t1 = next(x for x in tm.state["trades"] if x["id"] == a["fired_id"])
    t2 = next(x for x in tm.state["trades"] if x["id"] == c["fired_id"])
    v1, v2 = t1["entry_limit"] * t1["qty"], t2["entry_limit"] * t2["qty"]
    assert 45000 <= v1 <= 50000 and 45000 <= v2 <= 50000 and v1 + v2 <= 100000
    cc = tm.account()["claude"]
    assert cc["capital"] == 100000.0 and cc["mode"] == "paper" and cc["start"] == 100000.0
    with pytest.raises(ValueError):
        tm.set_switches({"claude": {"mode": "real"}})          # real switch is off


def test_illiquid_contract_valued_at_bid_ask_mid():
    import time as _t
    from trader.trading.manager import book_of, mark_price
    old = datetime.fromtimestamp(_t.time() - 3600, M.IST).strftime("%d-%b-%Y %H:%M:%S")
    q = {"ltp": 1738.55, "tradeVolume": 50, "exchTradeTime": old,
         "depth": {"buy": [{"price": 1700.0, "quantity": 25}], "sell": [{"price": 1760.0, "quantity": 25}]}}
    bk = book_of(q)
    assert bk["bid"] == 1700 and bk["ask"] == 1760 and bk["last_trade_ts"]
    assert mark_price(1738.55, bk) == 1730.0                 # last trade an hour old -> mid of bid/ask
    fresh = dict(bk, last_trade_ts=_t.time() - 5)
    assert mark_price(1738.55, fresh) == 1738.55             # fresh trade inside the spread -> LTP


def test_paper_buy_fills_at_ask_and_moves_with_book(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    tm.book[ORDER["token"]] = {"bid": 99.0, "ask": 101.0, "last_trade_ts": None, "volume": 10}
    orig = b.quotes
    def quotes(ex, mode="FULL"):
        out = orig(ex, mode)
        for q in out:
            if q["symbolToken"] == ORDER["token"]:
                q["depth"] = {"buy": [{"price": b.bid}], "sell": [{"price": b.ask}]}
        return out
    b.quotes, b.bid, b.ask = quotes, 99.0, 101.0
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 10, "price": 102, "max_loss_pct": 20})
    assert t["state"] == "OPEN" and t["entry_price"] == 101.0          # filled at the ask, not a stale LTP
    b.bid, b.ask = 103.0, 105.0                                          # book moves up, LTP (100) does not
    tm.tick()
    assert t["ltp"] == 104.0 and t["pnl"] == 30.0 and t["last_traded"] == 100


OPT = {"kind": "option", "symbol": "NIFTYNXT5029DEC2673400CE", "token": "55555", "exchange": "NSE", "lot": 25, "tick": 0.05}


def test_option_with_one_sided_book_moves_with_index(tmp_path, monkeypatch):
    payload = {"recommendations": {"index_options_buy": [
        {"key": "NIFTYNXT50", "order": OPT, "u_token": "77777", "u_ex": "NSE"}]}}
    tm, b = make(tmp_path, monkeypatch, payload=payload)
    spot = {"v": 73433.6}
    orig = b.quotes
    def quotes(ex, mode="FULL"):
        out = orig(ex, mode)
        for q in out:
            if q["symbolToken"] == OPT["token"]:
                q["ltp"] = 1738.55
                q["depth"] = {"buy": [], "sell": [{"price": 2390.0}]}       # bid empty, ask far away, no trades
            if q["symbolToken"] == "77777":
                q["ltp"] = spot["v"]
        return out
    b.quotes = quotes
    b.price = 1738.55
    t = tm.place({"mode": "paper", "side": "BUY", "order": OPT, "lots": 1, "price": 1740, "max_loss_pct": 30})
    t["state"], t["entry_price"] = "OPEN", 1738.55                          # filled earlier, as in the screenshot
    tm.tick()
    assert t["u_token"] == "77777" and abs(t["ltp"] - 1738.55) < 1 and abs(t["pnl"]) < 25
    spot["v"] = 73650.0                                                     # index up ~216 points
    tm.tick()
    assert t["mark_src"] == "model" and t["ltp"] > 1800 and t["pnl"] > 1500
    spot["v"] = 73200.0
    tm.tick()
    assert t["ltp"] < 1738.55 and t["pnl"] < 0


def test_market_order_uses_best_ask_and_blocks_wide_book(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    orig = b.quotes
    def quotes(ex, mode="FULL"):
        out = orig(ex, mode)
        for q in out:
            if q["symbolToken"] == ORDER["token"]:
                q["depth"] = {"buy": [{"price": b.bid}], "sell": [{"price": b.ask}]}
        return out
    b.quotes, b.bid, b.ask = quotes, 99.9, 100.1
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 5, "order_type": "MARKET", "max_loss_pct": 20})
    assert t["order_type"] == "MARKET" and t["state"] == "OPEN" and t["entry_price"] == 100.1
    b.bid, b.ask = None, 130.0
    import pytest
    with pytest.raises(ValueError, match="Market buy blocked|No seller"):
        tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 5, "order_type": "MARKET"})


def test_paper_exit_uses_fresh_bid_not_stale_last_trade(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    orig = b.quotes
    def quotes(ex, mode="FULL"):
        out = orig(ex, mode)
        for q in out:
            if q["symbolToken"] == ORDER["token"]:
                q["depth"] = {"buy": [{"price": b.bid}], "sell": [{"price": b.ask}]}
        return out
    b.quotes, b.bid, b.ask = quotes, 99.9, 100.1
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 10, "price": 101, "max_loss_pct": 50})
    tm.tick()
    b.bid, b.ask = 103.4, 103.6                 # market moved; the last trade (b.price=100) is stale
    tm.exit(t["id"], "intraday square-off before close")
    assert t["exit_price"] == 103.4 and any("bid" in n for n in map(str, t["log"]))


def test_weekly_symbol_parse():
    from trader.strategy import optmodel
    o = optmodel.parse("SENSEX26D1083900CE")
    assert o["strike"] == 83900 and o["call"] and o["expiry"].day == 10 and o["expiry"].month == 12
    assert optmodel.parse("NIFTY2611325000PE")["expiry"].month == 1


def test_fills_are_stamped_with_angel_quote(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    orig = b.quotes
    def quotes(ex, mode="FULL"):
        out = orig(ex, mode)
        for q in out:
            if q["symbolToken"] == ORDER["token"]:
                q["depth"] = {"buy": [{"price": b.bid}], "sell": [{"price": b.ask}]}
                q["exchTradeTime"] = "07-Dec-2026 11:00:05"
        return out
    b.quotes, b.bid, b.ask = quotes, 99.9, 100.1
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 10, "price": 101, "max_loss_pct": 50})
    assert t["entry_price"] == 100.1 and t["entry_quote"]["source"] == "Angel ask" and t["entry_quote"]["last_trade"] == "11:00:05"
    b.bid, b.ask = 102.0, 102.2
    tm.exit(t["id"], "manual")
    assert t["exit_quote"]["source"] == "Angel bid" and t["exit_price"] == 102.0
    item = tm.daily()[0]["paper"]["items"][0]
    assert item["exit_src"] == "Angel bid" and item["entry_src"] == "Angel ask"


def test_old_paper_exit_repriced_from_angel_candles(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 20, "price": 101, "max_loss_pct": 50})
    b.price = 110; tm.tick(); tm.exit(t["id"], "intraday square-off before close")
    t.pop("exit_quote", None); t["closed"] = "2026-12-07 10:55:01"; t["exit_price"] = 110.0
    b.candles = lambda ex, tok, iv, a, z: [["2026-12-07T10:53:00+05:30", 0, 0, 0, 107.0, 5],
                                            ["2026-12-07T10:54:00+05:30", 0, 0, 0, 105.5, 5],
                                            ["2026-12-07T10:55:00+05:30", 0, 0, 0, 120.0, 5]]
    monkeypatch.setattr(M.time, "sleep", lambda s: None)
    assert tm.verify_paper_prices() == 1
    assert t["exit_price"] == 105.5 and t["exit_quote"]["corrected"] == "was 110.0"
    assert round(t["pnl"], 2) == round((105.5 - t["entry_price"]) * 20, 2)
    assert list(tmp_path.glob("trades.before-angel-check-*.json"))
    assert tm.verify_paper_prices() == 0                       # only once


class Clock:
    def __init__(self, t=1_796_700_000.0):
        self.t = t
    def __call__(self):
        return self.t


def _armed(tmp_path, monkeypatch, row_extra=None, req_extra=None):
    row = {"key": "RELIANCE", "action": "BUY", "entry": 100.0, "target": 110.0, "stop": 96.0, "est": {"win_prob": 60},
           "order": {"token": ORDER["token"], "side": "BUY"}} | (row_extra or {})
    payload = {"recommendations": {"stocks": [row], "all": [row]}}
    tm, b = make(tmp_path, monkeypatch, payload=payload)
    clk = Clock(); monkeypatch.setattr(M.time, "time", clk)
    b.price = 100.5
    a = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 500, "entry_mode": "auto"} | (req_extra or {}))
    return tm, b, a, clk, payload


def test_auto_order_chases_a_jump_with_room_left(tmp_path, monkeypatch):
    tm, b, a, clk, _ = _armed(tmp_path, monkeypatch)
    for px in (100.5, 101.0, 101.6, 102.2):            # jumps past the 100 entry and keeps rising
        b.price = px; tm.tick(); clk.t += 70
    assert a["state"] == "FIRED" and "market price" in " ".join(map(str, a["log"]))


def test_auto_order_cancels_when_the_jump_fades(tmp_path, monkeypatch):
    tm, b, a, clk, _ = _armed(tmp_path, monkeypatch)
    for px in (100.5, 108.0, 107.5):                    # jumped almost to the target: too little left to chase
        b.price = px; tm.tick(); clk.t += 70
        if a["state"] != "ARMED":
            break
    assert a["state"] == "CANCELLED" and "Not chasing" in str(a["log"][-1])


def test_auto_order_cancels_below_stop_and_when_signal_goes(tmp_path, monkeypatch):
    tm, b, a, clk, payload = _armed(tmp_path, monkeypatch)
    b.price = 95.5; tm.tick()
    assert a["state"] == "CANCELLED" and "through the stop" in str(a["log"][-1])
    tm2, b2, a2, clk2, p2 = _armed(tmp_path / "x", monkeypatch)
    p2["recommendations"]["stocks"][0]["action"] = "SELL"; p2["recommendations"]["stocks"][0]["order"]["side"] = "SELL"
    tm2.tick(); assert a2["state"] == "ARMED"
    clk2.t += 61; tm2.tick()
    assert a2["state"] == "CANCELLED" and "no longer supports" in str(a2["log"][-1])


def test_open_trade_exits_when_outlook_only_falls(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    clk = Clock(); monkeypatch.setattr(M.time, "time", clk)
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 10, "price": 101, "max_loss_pct": 10,
                  "target": 110, "stop": 95})
    assert t["state"] == "OPEN"
    monkeypatch.setattr(M.estimate, "open_trade", lambda tr, base, live: {"win_prob": 30, "expected": -40, "to_target": 50,
                                                                          "to_stop": 60, "adj_pts": 0, "notes": []})
    for px in (100, 100, 99.8, 99.5, 99.2):
        b.price = px; tm.tick(); clk.t += 70
        if t["state"] != "OPEN":
            break
    assert t["state"] == "CLOSED" and "outlook turned down" in t["exit_reason"]


def _bot_payload():
    rows = [{"key": "RELIANCE", "action": "BUY", "entry": 100.0, "target": 106.0, "stop": 97.0, "qty": 100, "confidence": 60,
             "est": {"win_prob": 60, "expected": 150},
             "order": dict(ORDER, side="BUY")},
            {"key": "TCS", "action": "BUY", "entry": 100.0, "target": 104.0, "stop": 98.0, "qty": 100, "confidence": 40,
             "est": {"win_prob": 45, "expected": -10},                       # not good enough: never picked
             "order": dict(ORDER, symbol="TCS-EQ", token="11536", side="BUY")}]
    return {"recommendations": {"stocks": rows, "all": rows}}


def test_auto_trade_picks_enters_and_stops_at_profit_target(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, payload=_bot_payload())
    tm.cfg["min_stock_net_profit_inr"] = 300
    with pytest.raises(ValueError):
        tm.autotrade({"cat": "stocks", "on": True, "max_trades": 0, "max_loss": 100, "profit_target": 100})
    bot = tm.autotrade({"cat": "stocks", "on": True, "max_trades": 2, "max_loss": 1000, "profit_target": 300})
    assert bot["on"] and bot["mode"] == "paper"
    tm.tick()                                                   # picks RELIANCE (TCS has a bad estimate), arms it
    armed = [t for t in tm.state["trades"] if t["state"] == "ARMED"]
    assert len(armed) == 1 and armed[0]["symbol"] == "RELIANCE-EQ" and armed[0]["bot"].startswith("stocks:")
    tm.tick()                                                   # price 100 = entry: fires and fills
    opened = [t for t in tm.state["trades"] if t["state"] == "OPEN"]
    assert len(opened) == 1 and opened[0]["bot"] == armed[0]["bot"] and opened[0]["qty"] == 100
    b.price = 104.5
    tm.tick()                                                   # +₹450 gross, above the ₹300 run target
    bot = tm.snapshot()["bots"]["stocks"]
    assert not bot["on"] and "profit target" in bot["status"] and opened[0]["state"] == "CLOSED"


def test_auto_trade_stops_at_max_loss_and_kill_switch(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, payload=_bot_payload())
    tm.cfg["min_stock_net_profit_inr"] = 0
    tm.autotrade({"cat": "stocks", "on": True, "max_trades": 3, "max_loss": 1000, "profit_target": 5000})
    tm.tick(); tm.tick()
    t = next(x for x in tm.state["trades"] if x["state"] == "OPEN")
    b.price = 89.9
    tm.tick()
    assert tm.snapshot()["bots"]["stocks"]["on"]          # 22 Dec (Antony): paper keeps trading and learning after a loss
    tm.cfg["paper_day_loss_stop"] = True
    tm.cfg["paper_day_limits"] = True                       # (paper has no day caps by default since 22 Dec)
    tm.tick()
    bot = tm.snapshot()["bots"]["stocks"]
    assert not bot["on"] and "max loss" in bot["status"] and t["state"] == "CLOSED"
    tm.autotrade({"cat": "futures", "on": True, "max_trades": 1, "max_loss": 100, "profit_target": 100})
    tm.set_kill(True); tm.tick()
    assert not tm.snapshot()["bots"]["futures"]["on"]
    with pytest.raises(ValueError, match="Real trading is off"):
        tm.autotrade({"cat": "stocks", "on": True, "max_trades": 1, "max_loss": 100, "profit_target": 100, "mode": "real"})


def _est(p):
    return lambda tr, base, live: {"win_prob": p, "expected": 100, "to_target": 5000, "to_stop": 3000, "adj_pts": 0, "notes": []}


def _auto_trade(tm):
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 500, "price": 100, "max_loss_pct": 10,
                  "target": 120, "stop": 95})
    t["auto_from"] = "auto"
    return t


def test_profit_booked_at_4000_when_chance_is_low(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    t = _auto_trade(tm)
    monkeypatch.setattr(M.estimate, "open_trade", _est(55))
    b.price = 105; tm.tick()                                     # net about ₹2,400: keep going
    assert t["state"] == "OPEN" and "to go" in t["watch"]["reasons"][-1]
    b.price = 109; tm.tick()                                     # net above ₹4,000, chance 55% < 60%: book it
    assert t["state"] == "CLOSED" and t["exit_reason"].startswith("profit booked") and t["net_pnl"] >= 4000


def test_profit_held_when_chance_high_then_protected(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    tm.cfg["profit_ladder"] = False                        # tests the older rule on its own
    t = _auto_trade(tm)
    monkeypatch.setattr(M.estimate, "open_trade", _est(75))
    b.price = 109; tm.tick()
    assert t["state"] == "OPEN" and "Holding past" in t["watch"]["reasons"][-1]
    b.price = 116; tm.tick()                                     # best net about ₹7,900, floor 75% of it
    assert t["state"] == "OPEN"
    b.price = 114.5; tm.tick()                                   # small dip, still above the floor
    assert t["state"] == "OPEN"
    b.price = 111; tm.tick()                                     # gave back more than 25%: book it
    assert t["state"] == "CLOSED" and t["exit_reason"].startswith("profit protected")


def test_borderline_chance_exits_when_back_at_4000(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    t = _auto_trade(tm)
    monkeypatch.setattr(M.estimate, "open_trade", _est(65))
    b.price = 109.5; tm.tick()
    assert t["state"] == "OPEN" and "borderline" in t["watch"]["reasons"][-1]
    b.price = 108.4; tm.tick()                                   # below 90% of the best net
    assert t["state"] == "CLOSED" and t["exit_reason"].startswith("profit protected")


def test_manual_trade_not_booked_unless_scope_all(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 500, "price": 100, "max_loss_pct": 10,
                  "target": 120, "stop": 95})
    monkeypatch.setattr(M.estimate, "open_trade", _est(40))
    b.price = 109; tm.tick()
    assert t["state"] == "OPEN"
    tm.set_switches({"rules": {"book_scope": "all"}})
    tm.tick()
    assert t["state"] == "CLOSED" and t["exit_reason"].startswith("profit booked")


def _best_payload():
    stock = {"key": "RELIANCE", "action": "BUY", "entry": 100.0, "target": 106.0, "stop": 97.0, "qty": 100, "confidence": 60,
             "est": {"win_prob": 60, "expected": 150}, "order": dict(ORDER, side="BUY")}
    opt = {"key": "NIFTY", "action": "BUY", "entry": 100.0, "target": 130.0, "stop": 85.0, "confidence": 72, "units": 25,
           "est": {"win_prob": 70, "expected": 300},
           "order": {"kind": "option_buy", "symbol": "NIFTY09DEC2625000CE", "token": "n1", "exchange": "NFO", "lot": 25,
                     "tick": 0.05, "side": "BUY"}}
    weak = dict(opt, key="BANKNIFTY", confidence=40, est={"win_prob": 45, "expected": 50},
                order=dict(opt["order"], symbol="BANKNIFTY30DEC2650000CE", token="b1"))
    return {"recommendations": {"stocks": [stock], "index_options_buy": [opt, weak], "all": [stock, opt, weak]}}


def test_auto_buy_best_ranks_by_sureness_and_splits_half_the_budget(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, payload=_best_payload())
    rank = tm.best_picks(["stocks", "indexopt"])
    assert [p["symbol"] for p in rank] == ["NIFTY09DEC2625000CE", "RELIANCE-EQ"]      # BANKNIFTY: not sure enough
    assert rank[0]["sure"] == 71 and rank[0]["need"] == 2500 and rank[0]["return_pct"] == 12.0
    with pytest.raises(ValueError):
        tm.best_buy({"on": True, "cats": [], "budget": 100000})
    tm.best_buy({"on": True, "cats": ["stocks", "indexopt"], "budget": 100000, "use_pct": 50, "picks": 2})
    tm.tick()                                       # pick 1: the option, ₹25,000 = 10 lots of 25
    tm.tick()                                       # pick 1 fires; pick 2: the stock, 250 shares
    mine = [t for t in tm.state["trades"] if (t.get("bot") or "").startswith("best:") and t["state"] != "FIRED"]
    by = {t["symbol"]: t for t in mine}
    # stock: ₹25,000 margin at 5x = 1,250 shares, capped so the stop loses at most half the ₹5,000 run loss = 833
    assert by["NIFTY09DEC2625000CE"]["qty"] == 250 and by["RELIANCE-EQ"]["qty"] == 833
    snap = tm.snapshot()["best"]
    assert snap["on"] and snap["money"] == 50000 and snap["ranking"][0]["symbol"] == "NIFTY09DEC2625000CE"
    tm.best_buy({"on": False, "exit_open": True})
    assert not tm.snapshot()["best"]["on"]



def _depth(bid, bq, ask, aq):
    return {"buy": [{"price": bid, "quantity": bq}] if bid else [], "sell": [{"price": ask, "quantity": aq}] if ask else []}


def test_liquidity_check_reads_the_order_book():
    bk = M.book_of({"ltp": 100, "tradeVolume": 5000, "depth": _depth(99.9, 400, 100.1, 0)})
    assert not M.liquidity_of(bk, "BUY", 100)["ok"] and "no sellers" in M.liquidity_of(bk, "BUY", 100)["why"]
    bk = M.book_of({"ltp": 100, "tradeVolume": 5000, "depth": _depth(99.9, 400, 100.1, 60)})
    l = M.liquidity_of(bk, "BUY", 100)
    assert l["ok"] and l["fill_qty"] == 60 and "only 60 of 100" in l["why"]
    wide = M.book_of({"ltp": 100, "tradeVolume": 5000, "depth": _depth(90, 400, 100, 400)})
    assert not M.liquidity_of(wide, "BUY", 10, "option_buy")["ok"]            # 10% spread
    assert M.liquidity_of(None, "BUY", 10)["ok"]                               # no book data: not blocked


def test_auto_order_waits_for_sellers_and_sizes_to_the_book(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, payload=_bot_payload())
    b.depth = _depth(99.95, 500, None, 0)                                        # nobody selling
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 100, "entry_mode": "auto", "price": 100,
                  "target": 106, "stop": 97, "max_loss_pct": 5})
    tm.tick(); tm.tick()
    assert t["state"] == "ARMED" and "waiting for liquidity" in t["watch"]["status"] and "no sellers" in t["watch"]["status"]
    b.depth = _depth(99.95, 500, 100.0, 40)                                      # only 40 shares offered
    tm.tick()
    assert t["state"] == "FIRED"
    new = next(x for x in tm.state["trades"] if x["id"] == t["fired_id"])
    assert new["qty"] == 40 and "thin" in " ".join(x["msg"] for x in t["log"])


def test_best_picks_skip_contracts_without_sellers(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, payload=_best_payload())
    tm.book["NFO:n1"] = M.book_of({"ltp": 100, "tradeVolume": 900, "depth": _depth(98, 500, None, 0)})
    assert [p["symbol"] for p in tm.best_picks(["stocks", "indexopt"])] == ["RELIANCE-EQ"]
    tm.book["NFO:n1"] = M.book_of({"ltp": 100, "tradeVolume": 90000, "depth": _depth(99.5, 5000, 100, 5000)})
    p = tm.best_picks(["indexopt"])[0]
    assert p["liquidity"] > 80 and "5,000 available from sellers" in p["liq_why"]


def test_auto_trade_takes_profit_when_buyers_dry_up(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    b.depth = _depth(99.95, 5000, 100.0, 5000)
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 100, "price": 100, "max_loss_pct": 10,
                  "target": 120, "stop": 95})
    t["auto_from"] = "auto"
    b.price = 102; b.depth = _depth(101.9, 30, 102.0, 5000)                       # only 30 shares wanted by buyers
    for _ in range(9):
        tm.tick()
    assert t["state"] == "OPEN" and "Exit liquidity is thin" in " ".join(t["watch"]["reasons"])
    tm.tick()
    assert t["state"] == "CLOSED" and t["exit_reason"].startswith("liquidity drying up")



def test_stock_auto_trades_buy_enough_shares_to_beat_charges(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, payload=_bot_payload())
    row = _bot_payload()["recommendations"]["stocks"][0]                  # entry 100, target 106, stop 97
    n, why = tm._stock_size(row, "BUY", 20000, fill_all=False)
    assert n >= 170 and "net at the target" in why                       # 100 shares would make only ~₹570 net
    assert tm._stock_size(row, "BUY", 2000)[0] == 0                      # 100 shares max: can't clear ₹1,000
    assert "not worth it" in tm._stock_size(row, "BUY", 2000)[1]
    tm.autotrade({"cat": "stocks", "on": True, "max_trades": 2, "max_loss": 3000, "profit_target": 5000})
    tm.tick()
    armed = next(t for t in tm.state["trades"] if t["state"] == "ARMED")
    assert armed["qty"] == n


def test_decision_log_keeps_every_step_in_order(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, payload=_bot_payload())
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 100, "entry_mode": "auto", "price": 100,
                  "target": 104, "stop": 97, "max_loss_pct": 5, "auto_target": True})
    tm.tick(); tm.tick()
    new = next(x for x in tm.state["trades"] if x["id"] == t["fired_id"])
    tm.exit(new["id"], "manual exit")
    rows = tm.dlog.read()
    kinds = [r["kind"] for r in rows]
    for k in ("ARM", "FIRE", "BUY", "EXIT", "CLOSE"):
        assert k in kinds
    assert kinds.index("ARM") < kinds.index("FIRE") < kinds.index("BUY") < kinds.index("CLOSE")
    ex = next(r for r in rows if r["kind"] == "EXIT")
    assert "bid" in ex["data"] and "quote_age_s" in ex["data"]
    assert [r["n"] for r in rows] == sorted(r["n"] for r in rows)
    assert tm.dlog.read(trade=new["id"]) and all(r["trade"] == new["id"] for r in tm.dlog.read(trade=new["id"]))



def test_no_buy_right_after_a_data_gap_or_into_a_fall(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, payload=_bot_payload())
    tm.cfg["data_gap_seconds"] = 30
    clk = Clock(); monkeypatch.setattr(M.time, "time", clk)
    tm.tick(); clk.t += 400                                                    # 400 s without prices (Mac asleep)
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 100, "entry_mode": "auto",
                  "target": 106, "stop": 97, "max_loss_pct": 5})
    tm.tick()
    assert t["state"] == "ARMED" and "came back after a gap" in t["watch"]["status"]
    assert any("No live prices for 400s" in r["msg"] for r in tm.dlog.read())
    for px in (100, 98, 97.5, 97.2, 97.1):                                    # falling 2.9% in 3 min
        clk.t += 30; b.price = px; tm.tick()
    assert t["state"] == "ARMED" and "not entering: price falling" in t["watch"]["status"]


def test_bot_pauses_after_a_loss_and_blocks_same_direction(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, payload=_best_payload())
    tm.best_buy({"on": True, "cats": ["indexopt"], "budget": 100000, "use_pct": 50, "picks": 1})
    bb = tm.state["best"]
    lost = {"id": "x1", "bot": f"best:{bb['run']}", "state": "CLOSED", "net_pnl": -4000, "pnl": -3900, "kind": "option_buy",
            "symbol": "NIFTY09DEC2625100CE", "side": "BUY", "key": "NIFTY", "token": "zz", "mode": "paper",
            "closed": datetime.fromtimestamp(M.time.time(), M.IST).strftime("%Y-%m-%d %H:%M:%S"),
            "created": M.now_ist().strftime("%Y-%m-%d %H:%M:%S")}
    tm.state["trades"].append(lost)
    tm.tick()
    assert "cooling down after a loss" in tm.state["best"]["status"]
    until, blocked = tm._loss_guard(bb)
    assert ("NIFTY", "up") in blocked
    assert tm._direction_of("option_buy", "NIFTY09DEC2625000PE", "BUY") == "down"


def test_claude_out_of_credit_counts_as_off(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    class A:
        enabled, active, paused = True, True, False
        def budget_mode(self):
            return "stopped"
    tm.analyst = A()
    assert tm._ai_on() is False
    A.budget_mode = lambda self: "normal"
    assert tm._ai_on() is True



def test_protective_stop_trails_up_and_exits_paper(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    b.depth = _depth(99.95, 5000, 100.0, 5000)
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 500, "price": 100, "max_loss_pct": 5,
                  "target": 120, "stop": 97})
    assert t.get("sl_state") is None                                  # manual trade: not protected by default
    t2 = tm.place({"mode": "paper", "side": "BUY", "order": dict(ORDER, symbol="TCS-EQ", token="11536"), "qty": 500,
                   "price": 100, "max_loss_pct": 5, "target": 120, "stop": 97})
    t2["auto_from"] = "auto"; t2.pop("sl_state", None); tm._protect_start(t2)
    assert t2["sl_state"] == "open" and t2["sl_trigger"] == 97.0
    b.price = 105; b.depth = _depth(104.95, 5000, 105.0, 5000)
    tm.cfg["min_stock_net_profit_inr"] = 0
    monkeypatch.setattr(M.estimate, "open_trade", lambda tr, base, live: {"win_prob": 80, "expected": 900, "to_target": 9000,
                                                                          "to_stop": 1000, "adj_pts": 0, "notes": []})
    tm.tick(); tm.tick()
    assert t2["sl_trigger"] > 100                                     # trailed above the entry: profit locked
    locked = t2["sl_trigger"]
    b.price = locked - 0.5; b.depth = _depth(locked - 0.05, 5000, locked, 5000)
    tm.tick()
    assert t2["state"] == "CLOSED" and t2["exit_reason"].startswith("protective stop hit") and t2["net_pnl"] > 0


def test_protective_stop_order_rests_at_angel_for_real_auto_trades(unlock_real, tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, allow_live=True)
    t = tm.place({"mode": "real", "confirm": True, "side": "BUY", "order": ORDER, "qty": 10, "price": 100,
                  "max_loss_pct": 5, "target": 120, "stop": 97, "auto_target": True})
    t["auto_from"] = "auto"
    b.fill(t["entry_order_id"]); tm.tick()
    assert t["state"] == "OPEN" and t["sl_order_id"].startswith("S") and b.orders[t["sl_order_id"]]["trigger"] == 97.0
    assert not t.get("target_order_id")                               # no second resting sell order
    o = b.orders[t["sl_order_id"]]; o["status"] = "complete"; o["averageprice"] = 96.9
    tm.tick()
    assert t["state"] == "CLOSED" and t["exit_price"] == 96.9 and "protective stop at Angel" in t["exit_reason"]


def test_auto_picks_need_quality_and_never_chase(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, payload=_best_payload())
    row = _best_payload()["recommendations"]["index_options_buy"][0]
    o = row["order"]
    assert tm._bot_quality(row, o, 71) is None
    assert "confidence" in tm._bot_quality(dict(row, confidence=25), o, 71)
    assert "sure" in tm._bot_quality(row, o, 42)
    tm.market_change = -0.8
    assert "Nifty is down" in tm._bot_quality(row, o, 71)                 # a call on a falling market
    tm.market_change = 0.1
    monkeypatch.setattr(M, "now_ist", lambda: datetime(2026, 12, 7, 14, 41, tzinfo=M.IST))
    assert "too late" in tm._bot_quality(row, o, 71)
    monkeypatch.setattr(M, "now_ist", lambda: datetime(2026, 12, 7, 11, 0, tzinfo=M.IST))


def test_bot_orders_do_not_chase_a_jump(tmp_path, monkeypatch):
    tm, b, a, clk, _ = _armed(tmp_path, monkeypatch, req_extra={"bot": "stocks:x"})
    for px in (100.5, 101.0, 101.6, 102.2):
        b.price = px; tm.tick(); clk.t += 70
    assert a["state"] == "ARMED" and "does not chase" in a["watch"]["status"]


def test_no_stalled_warning_or_gap_when_nothing_to_price(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    monkeypatch.setattr(M, "market_status", lambda *a: {"nse_open": False, "mcx_open": True, "any_open": True, "label": "MCX"})
    tm.cfg["data_gap_seconds"] = 30
    clk = Clock(); monkeypatch.setattr(M.time, "time", clk)
    tm.tick(); clk.t += 600; tm.tick()
    assert tm.account()["pricing_needed"] is False and tm.account()["last_price_ts"] is None
    assert not any(r["kind"] == "FEED" and "No live prices" in r["msg"] for r in tm.dlog.read())


def test_auto_buy_only_considers_open_markets(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, payload=_best_payload())
    monkeypatch.setattr(M, "market_status", lambda *a: {"nse_open": False, "mcx_open": True, "any_open": True, "label": "MCX"})
    tm.best_buy({"on": True, "cats": ["stocks", "indexopt", "comopt"], "budget": 100000, "use_pct": 50, "picks": 1})
    tm.tick()
    st = tm.state["best"]["status"]
    assert "open market (MCX)" in st and "9:15" in st
    rank = tm.snapshot()["best"]["ranking"]
    assert rank and all(p["open"] is False for p in rank)          # NSE picks are shown, marked closed


def test_scheduled_auto_buy_starts_and_stops_on_time(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, payload=_best_payload())
    clock = {"t": datetime(2026, 12, 7, 9, 0, tzinfo=M.IST)}            # Monday, before the start time
    monkeypatch.setattr(M, "now_ist", lambda: clock["t"])
    with pytest.raises(ValueError):
        tm.best_schedule({"on": True, "cats": ["stocks"], "start": "15:00", "stop": "09:15"})
    with pytest.raises(ValueError):                                     # real needs the switch + confirmation
        tm.best_schedule({"on": True, "cats": ["stocks"], "start": "09:20", "stop": "15:00", "mode": "real"})
    tm.best_schedule({"on": True, "cats": ["stocks", "indexopt"], "start": "09:20", "stop": "15:00",
                      "budget": 100000, "use_pct": 50, "picks": 1})
    tm._schedule_tick()
    assert not (tm.state.get("best") or {}).get("on")
    clock["t"] = datetime(2026, 12, 7, 9, 21, tzinfo=M.IST)
    tm._schedule_tick()
    assert tm.state["best"]["on"] and tm.state["best_schedule"]["note"].startswith("started")
    tm.best_buy({"on": False})                                          # switched off by hand: not restarted today
    tm._schedule_tick()
    assert not tm.state["best"]["on"]
    clock["t"] = datetime(2026, 12, 8, 9, 30, tzinfo=M.IST)             # next day: starts again
    tm._schedule_tick()
    assert tm.state["best"]["on"]
    clock["t"] = datetime(2026, 12, 8, 15, 0, tzinfo=M.IST)             # stop time
    tm._schedule_tick()
    assert not tm.state["best"]["on"]
    assert tm.snapshot()["best"]["schedule"]["on"]


def test_scheduled_auto_buy_skips_weekends_holidays_and_closed_markets(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, payload=_best_payload())
    clock = {"t": datetime(2026, 12, 12, 10, 0, tzinfo=M.IST)}           # Saturday
    monkeypatch.setattr(M, "now_ist", lambda: clock["t"])
    tm.best_schedule({"on": True, "cats": ["stocks"], "start": "09:20", "stop": "15:00", "budget": 100000})
    tm._schedule_tick()
    assert not (tm.state.get("best") or {}).get("on") and tm.state["best_schedule"]["note"] == "not a trading day"
    tm.cfg["market_holidays"] = ["2026-12-14"]
    clock["t"] = datetime(2026, 12, 14, 10, 0, tzinfo=M.IST)             # holiday Monday
    tm._schedule_tick()
    assert not (tm.state.get("best") or {}).get("on")
    clock["t"] = datetime(2026, 12, 15, 10, 0, tzinfo=M.IST)
    monkeypatch.setattr(M, "market_status", lambda *a: {"nse_open": False, "mcx_open": True, "any_open": True})
    tm._schedule_tick()
    assert not (tm.state.get("best") or {}).get("on") and "waiting" in tm.state["best_schedule"]["note"]
    tm.best_schedule({"on": False})
    assert not tm.state["best_schedule"]["on"]


def test_schedule_restarts_a_run_left_on_overnight(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, payload=_best_payload())
    clock = {"t": datetime(2026, 12, 8, 23, 44, tzinfo=M.IST)}           # started late at night, after the stop time
    monkeypatch.setattr(M, "now_ist", lambda: clock["t"])
    tm.best_schedule({"on": True, "cats": ["stocks"], "start": "09:15", "stop": "23:00", "budget": 100000})
    tm.best_buy({"on": True, "cats": ["stocks"], "budget": 100000, "use_pct": 50, "picks": 1})
    tm._schedule_tick()
    assert tm.state["best"]["on"]                                       # started by hand after 23:00: not stopped
    clock["t"] = datetime(2026, 12, 9, 8, 0, tzinfo=M.IST)             # Mac slept through midnight: still "on"
    tm._schedule_tick()
    assert not tm.state["best"]["on"] and "next start today at 09:15" in tm.state["best_schedule"]["note"]
    clock["t"] = datetime(2026, 12, 9, 9, 15, tzinfo=M.IST)
    tm._schedule_tick(); tm._best_tick()
    assert tm.state["best"]["on"] and str(tm.state["best"]["started"]).startswith("2026-12-09")



def _closed(tm, mode="paper", net=-5000.0, closed="2026-12-05 11:00:00", **kw):
    t = {"id": f"x{len(tm.state['trades'])}", "mode": mode, "state": "CLOSED", "symbol": "X", "token": "1",
         "exchange": "NSE", "kind": "stock", "qty": 1, "pnl": net + 100, "net_pnl": net, "closed": closed, "log": [],
         "created": closed}
    t.update(kw)
    tm.state["trades"].append(t)
    return t


def test_paper_money_carries_over_after_charges(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    start = tm.paper_account()["start"]
    _closed(tm, net=-5000.0)
    assert tm.paper_balance() == start - 5000                       # net after charges, not the gross pnl
    _closed(tm, net=1200.0, closed="2026-12-06 10:00:00")
    assert tm.paper_account()["balance"] == start - 3800             # next day starts from the lower amount
    tm.set_switches({"paper_reset": 50000})
    assert tm.paper_balance() == 50000                               # reset counts only trades closed after it


def test_claude_money_and_scheduled_budget_follow_results(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, payload=_best_payload())
    tm.set_switches({"claude": {"capital": 100000, "mode": "paper"}})
    _closed(tm, net=-4000.0, claude_full=True, closed="2026-12-07 12:00:00")
    _closed(tm, net=-9999.0, closed="2026-12-07 12:00:00")           # not a Claude trade: not counted for Claude money
    assert tm.claude_cfg()["capital"] == 96000.0 and tm.claude_cfg()["pnl"] == -4000.0
    tm.set_switches({"claude": {"capital": 96000, "mode": "paper"}})  # same amount re-saved: keeps counting
    assert tm.claude_cfg()["capital"] == 96000.0
    tm.best_schedule({"on": True, "cats": ["stocks"], "start": "09:15", "stop": "23:00", "budget": 80000})
    _closed(tm, net=-3000.0, bot="best:abc", closed="2026-12-07 13:00:00")
    assert tm.snapshot()["best"]["schedule"]["budget_now"] == 77000.0
    tm.best_schedule({"on": True, "cats": ["stocks"], "start": "09:15", "stop": "23:00", "budget": 77000})
    assert tm.state["best_schedule"]["budget"] == 80000.0           # re-saving the shown amount does not reset it


def test_auto_entries_need_short_charts_to_agree(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    o = {"kind": "option_buy", "symbol": "SENSEX11DEC2685200CE", "exchange": "BFO", "side": "BUY"}
    row = {"confidence": 60, "action": "BUY", "timeframes": {"5m": -0.3, "10m": 0.2, "20m": 0.4, "1d": 0.6}}
    why = tm._bot_quality(row, o, 70)
    assert why and "5m -0.30" in why                        # call while the 5-minute chart falls: skipped
    row["timeframes"]["5m"] = 0.25
    assert tm._bot_quality(row, o, 70) is None
    put = dict(o, symbol="SENSEX11DEC2685200PE")             # a put needs the short charts falling
    assert "fall" in tm._bot_quality(row, put, 70)


def test_auto_entries_need_minute_charts_to_agree(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    o = {"kind": "stock", "symbol": "INFY-EQ", "exchange": "NSE", "side": "BUY"}
    tf = {"1m": -0.2, "2m": -0.1, "3m": 0.2, "4m": 0.3, "5m": 0.3, "10m": 0.3, "20m": 0.3}
    why = tm._bot_quality({"confidence": 60, "action": "BUY", "timeframes": tf}, o, 70)
    assert why and "only 2 of 4" in why
    tf["2m"] = 0.05
    assert tm._bot_quality({"confidence": 60, "action": "BUY", "timeframes": tf}, o, 70) is None


def test_min_sure_per_mode(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    o = {"kind": "stock", "symbol": "INFY-EQ", "exchange": "NSE", "side": "BUY"}
    row = {"confidence": 60, "action": "BUY"}
    assert "needs 60%" in tm._bot_quality(row, o, 57, "paper")
    tm.set_min_sure("paper", 55)
    assert tm._bot_quality(row, o, 57, "paper") is None
    assert "needs 60%" in tm._bot_quality(row, o, 57, "real")
    with pytest.raises(ValueError):
        tm.set_min_sure("paper", 20)
    assert tm.snapshot()["best"]["min_sure"] == {"paper": 55.0, "real": 60.0}


def test_min_confidence_per_mode(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    o = {"kind": "stock", "symbol": "INFY-EQ", "exchange": "NSE", "side": "BUY"}
    row = {"confidence": 40, "action": "BUY"}
    assert "below 45%" in tm._bot_quality(row, o, 70, "paper")
    tm.set_min_conf("paper", 35)
    assert tm._bot_quality(row, o, 70, "paper") is None
    assert "below 45%" in tm._bot_quality(row, o, 70, "real")


def test_rest_order_on_thin_book_fills_only_when_sellers_come(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, payload=_bot_payload())
    b.depth = _depth(99.95, 500, 100.0, 40)                                      # only 40 of 100 offered
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 100, "entry_mode": "auto", "price": 100,
                  "target": 106, "stop": 97, "max_loss_pct": 5, "rest": True})
    tm.tick(); tm.tick()
    assert t["state"] == "FIRED"
    new = next(x for x in tm.state["trades"] if x["id"] == t["fired_id"])
    assert new["qty"] == 100 and new["rest"] and new["state"] == "PENDING"       # full size, resting
    tm.tick()
    assert new["state"] == "PENDING" and "resting" in new["watch"]["status"]
    b.depth = _depth(99.95, 500, 100.0, 150)                                     # sellers arrived
    tm.tick()
    assert new["state"] == "OPEN" and new["entry_price"] == 100.0
    tm.set_thin_rest("paper", True)
    assert tm.thin_rest("paper") and not tm.thin_rest("real")


def test_missed_picks_record_reason_and_what_happened(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, payload=_best_payload())
    tm.set_min_sure("paper", 95)                                   # nothing passes: everything is "missed"
    tm.best_buy({"on": True, "cats": ["stocks", "indexopt"], "budget": 100000, "use_pct": 50, "picks": 1})
    tm.book["NFO:n1"] = M.book_of({"ltp": 100, "tradeVolume": 9000, "depth": _depth(99.5, 5000, 100, 5000)})
    tm.tick()
    ms = {m["symbol"]: m for m in tm.missed()}
    m = ms["NIFTY09DEC2625000CE"]
    assert "needs 95%" in m["reasons"][0]["why"] and m["price"] == 100
    tm.book["NFO:n1"] = M.book_of({"ltp": 110, "tradeVolume": 9000, "depth": _depth(110, 5000, 110.5, 5000)})
    tm._missed_tick()
    assert m["now"] == 110 and m["pnl_now"] == 10 * 25 and m["pnl_best"] == 250
    assert tm.snapshot()["best"]["missed"]


def test_ranking_rows_carry_a_status_comment(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, payload=_best_payload())
    tm.set_min_sure("paper", 95)
    tm.best_buy({"on": True, "cats": ["stocks", "indexopt"], "budget": 100000, "use_pct": 50, "picks": 1})
    rk = tm.snapshot()["best"]["ranking"]
    assert rk and all(r["comment"]["kind"] == "skip" and "needs 95%" in r["comment"]["text"] for r in rk)
    tm.set_min_sure("paper", 50)
    tm.tick()
    rk = tm.snapshot()["best"]["ranking"]
    assert rk[0]["comment"]["kind"] in ("waiting", "bought") and rk[1]["comment"]["text"].startswith("Passes the checks")


def test_auto_buy_sizes_to_the_day_target_on_the_chosen_basis(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, payload=_best_payload())
    row = {"entry": 100.0, "target": 112.0, "units": 25}
    o = {"kind": "option_buy", "exchange": "NFO", "side": "BUY", "lot": 25}
    g = tm._net_at_target(row, o, 2, "gross")
    c = tm._net_at_target(row, o, 2, "after_charges")
    t = tm._net_at_target(row, o, 2, "after_tax")
    assert g == 600 and g > c > t > 0
    tm.set_switches({"rules": {"daily_profit_target_inr": 2000, "target_basis": "after_charges"}})
    tm.best_buy({"on": True, "cats": ["indexopt"], "budget": 100000, "use_pct": 50, "picks": 1})
    tm.tick()
    mine = [x for x in tm.state["trades"] if (x.get("bot") or "").startswith("best:")]
    assert mine and mine[0]["qty"] < 250                       # not all 10 affordable lots: just enough for ₹2,000
    assert tm._net_at_target(_best_payload()["recommendations"]["index_options_buy"][0],
                             _best_payload()["recommendations"]["index_options_buy"][0]["order"], mine[0]["qty"] // 25) >= 2000


def test_same_direction_limit_and_first_entry_time(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    bb = {"run": "r1", "on": True, "cat": "best"}
    for i in range(2):
        tm.state["trades"].append({"id": f"p{i}", "bot": "best:r1", "state": "OPEN", "kind": "option_buy",
                                   "symbol": f"X{i}26100PE", "side": "BUY", "token": str(i), "created": "2026-12-07 10:00:00"})
    put = {"kind": "option_buy", "symbol": "Y26100PE"}
    call = {"kind": "option_buy", "symbol": "Y26100CE"}
    assert "max 2 the same way" in tm._same_way_full(bb, put, "BUY")
    assert tm._same_way_full(bb, call, "BUY") is None
    monkeypatch.setattr(M, "now_ist", lambda: datetime(2026, 12, 7, 9, 20, tzinfo=M.IST))
    o = {"kind": "stock", "symbol": "INFY-EQ", "exchange": "NSE", "side": "BUY"}
    assert "too early" in tm._bot_quality({"confidence": 60, "action": "BUY"}, o, 70)


def test_scalp_paper_quarter_target_and_band_stats(tmp_path, monkeypatch):
    import time as _t
    tm, b = make(tmp_path, monkeypatch, payload=_best_payload())
    b.depth = _depth(99.9, 5000, 100.0, 5000)
    tm.book["NFO:n1"] = M.book_of({"ltp": 100, "tradeVolume": 90000, "depth": _depth(99.9, 5000, 100.0, 5000)})
    from datetime import timedelta as _td
    def candles(ex, tok, interval, start, end):              # Nifty rising steadily for 2 hours
        t0 = datetime(2026, 12, 7, 9, 0)
        return [[(t0 + _td(minutes=i)).isoformat(), 25000 + i * 2, 25000 + i * 2 + 3, 25000 + i * 2 - 1,
                 25000 + i * 2 + 2, 0] for i in range(120)]
    b.candles = candles
    pay = _best_payload()
    pay["recommendations"]["index_options_buy"][0] |= {"u_token": "99926000", "u_ex": "NSE"}
    tm.get_payload = lambda: pay
    tm.scalp_set({"on": True, "lots": 4, "cats": ["indexopt"]})
    tm.tick()
    t = next(x for x in tm.state["trades"] if x.get("scalp"))
    assert t["mode"] == "paper" and t["qty"] == 100 and t["scalp_info"]["sure_band"] == "70-75"
    assert "all_tf_aligned" in t["scalp_info"]["patterns"]
    tm.tick()
    # normal move 30 pts -> 25% = 7.5 target; normal stop 15 -> 25% = 3.75 stop (both above the 2.5 Nifty floor)
    assert t["target"] == 107.5 and t["soft_stop"] == 96.25 and "Normal target 30.0" in t["scalp_info"]["how"]
    b.price = 107.6
    b.depth = _depth(107.6, 5000, 107.7, 5000)
    tm.tick()
    assert t["state"] == "CLOSED" and "target" in t["exit_reason"]
    st = tm.scalp_stats()
    assert st["by_pattern"] and st["by_pattern"][0]["wins"] == 1
    assert st["total"]["trades"] == 1 and st["by_sure"][0]["band"] == "70-75" and st["by_sure"][0]["wins"] == 1
    tm.scalp_set({"on": False})
    assert not tm.snapshot()["best"]["scalp"]["on"]


def test_pattern_chart_view(tmp_path, monkeypatch):
    from datetime import timedelta as _td
    tm, b = make(tmp_path, monkeypatch, payload=_best_payload())
    def candles(ex, tok, interval, start, end):
        t0 = datetime(2026, 12, 7, 9, 15)
        return [[(t0 + _td(minutes=i)).isoformat(), 100 + i * 0.5, 100 + i * 0.5 + 0.8, 100 + i * 0.5 - 0.2,
                 100 + i * 0.5 + 0.6, 10] for i in range(120)]
    b.candles = candles
    v = tm.chart_view("NSE", "99926000")
    assert len(v["candles"]) == 120 and v["candles"][0][0] == "09:15" and v["trend"] == 1
    assert any(m["dir"] == "up" for m in v["marks"]) and v["tf"]["5m"] == 1
    assert tm.chart_list()[0]["key"] == "NIFTY"


def test_money_in_use_counts_intraday_stock_margin_not_full_value(tmp_path, monkeypatch):
    # 14 Dec: one ₹18.8k-margin PIDILITIND buy (57 × 1646.5 = ₹93.9k value) used up the whole ₹94k budget,
    # so every later stock pick got 1-2 shares and was skipped as "not worth it"
    tm, b = make(tmp_path, monkeypatch, payload=_best_payload())
    stock = {"kind": "stock", "product": "INTRADAY", "entry_price": 1646.5, "qty": 57}
    assert round(tm._money_in_use(stock)) == round(57 * 1646.5 / 5)
    assert tm._money_in_use(dict(stock, product="DELIVERY")) == 57 * 1646.5
    opt = {"kind": "option_buy", "product": "INTRADAY", "entry_price": 100.0, "qty": 75, "mult": 1}
    assert tm._money_in_use(opt) == 7500


@pytest.fixture
def unlock_real(monkeypatch):
    """Real-order tests run with the code lock lifted (fake broker only; nothing is sent anywhere)."""
    monkeypatch.setattr(LOCK, "REAL_ORDERS_LOCKED", False)


def test_real_money_locked_in_code(tmp_path, monkeypatch):
    # 14 Dec: Antony wants no real money used until he says so: the switch cannot turn on, config can't either
    tm, b = make(tmp_path, monkeypatch, payload=_best_payload())
    tm.cfg["allow_live"] = True
    tm.set_switches({"allow_live": True})
    assert tm.allow_live is False and tm.account()["real_locked"] is True
    assert tm.state["allow_live"] is False


def test_auto_buy_one_bet_per_underlying(tmp_path, monkeypatch):
    # 15 Dec: TIINDIA put + TIINDIA short taken together; both stopped out
    tm, b = make(tmp_path, monkeypatch, payload=_best_payload())
    run = {"cat": "best", "mode": "paper"}
    tm.state["trades"].append({"bot": "best:x", "state": "OPEN", "kind": "option_buy", "symbol": "TIINDIA30DEC262100PE",
                               "side": "BUY", "key": "TIINDIA", "mode": "paper"})
    monkeypatch.setattr(tm, "_bot_trades", lambda b: [t for t in tm.state["trades"] if t.get("bot") == "best:x"])
    why = tm._same_way_full(run, {"kind": "stock", "symbol": "TIINDIA-EQ", "key": "TIINDIA"}, "SELL")
    assert why and "TIINDIA" in why
    assert tm._same_way_full(run, {"kind": "stock", "symbol": "SBIN-EQ", "key": "SBIN"}, "BUY") is None


def test_scalp_paused_in_settings(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, payload=_best_payload())
    tm.state["scalp"] = {"on": True}
    tm.cfg["scalp_paused"] = True
    tm._scalp_tick()
    assert "paused" in tm.state["scalp"]["status"]


def test_option_overpriced_check(tmp_path, monkeypatch):
    # 17 Dec (Antony): don't buy an option whose premium is far above the underlying's normal volatility
    import math
    from datetime import timedelta
    from trader.data.cache import JsonCache
    from trader.strategy import optmodel
    tm, b = make(tmp_path, monkeypatch, payload=_best_payload())
    cache = JsonCache(tmp_path / "cache")
    tm._candle_cache = cache
    base = datetime(2026, 11, 1)
    px, rows = 1000.0, []
    for i in range(30):                                     # ~20% annual volatility: ±1.26% alternating days
        px *= math.exp(0.0126 if i % 2 else -0.0126)
        rows.append([(base + timedelta(days=i)).isoformat(), px, px, px, px, 1000])
    cache.set("candles_NSE_99_1d", rows)
    hv = tm._underlying_hv("NSE", "99")
    assert 0.17 < hv < 0.23
    exp = (M.now_ist() + timedelta(days=20)).strftime("%d%b%y").upper()
    sym = f"ABC{exp}1000CE"
    row = {"u_ex": "NSE", "u_token": "99", "price": 1000.0, "key": "ABC", "category": "stock"}
    monkeypatch.setattr(tm, "_ltp", lambda ex, tok: None)
    t = optmodel.years_left(optmodel.parse(sym)["expiry"])
    fair = optmodel.price(1000.0, 1000.0, t, 0.20, True)
    rich = optmodel.price(1000.0, 1000.0, t, 0.45, True)
    assert tm._option_overpriced(sym, fair, row)[0] is None
    why, info = tm._option_overpriced(sym, rich, row)
    assert why and "overpriced" in why and info["ratio"] > 1.5
    mid = optmodel.price(1000.0, 1000.0, t, 0.28, True)          # 1.4x: too rich for NSE (1.3), fine for MCX (1.5)
    assert tm._option_overpriced(sym, mid, row)[0]
    cache.set("candles_MCX_99_1d", rows)
    assert tm._option_overpriced(sym, mid, dict(row, u_ex="MCX"))[0] is None
    tm.cfg["option_iv_check"] = False
    assert tm._option_overpriced(sym, rich, row)[0] is None


def test_ask_box_sends_option_maths_and_memory(tmp_path, monkeypatch):
    payload = {"recommendations": {"all": [{"key": "NIFTY", "name": "NIFTY 50", "action": "SELL", "confidence": 50,
                                            "price": 25666.7, "category": "index"}],
                                   "index_options_buy": [{"key": "NIFTY", "premium": 151.45, "price": 25666.7,
                                                          "u_token": "99926000", "u_ex": "NSE", "category": "index",
                                                          "order": {"symbol": "NIFTY22DEC2625650PE", "token": "58630",
                                                                    "lot": 65, "kind": "option_buy"}}]}}
    tm, b = make(tmp_path, monkeypatch, payload=payload)
    b.price = 25666.7
    tm.vix = 14.7

    class Local:
        def chat(self, q, ctx, hist):
            self.ctx = ctx
            return {"answer": "1. Fair.", "model": "gemma3:4b"}
    loc = Local()
    tm.analyst = type("R", (), {"local": loc})()
    from trader.ai.memory import Memory
    tm.memory = Memory(tmp_path)
    res = tm.ask("Is the NIFTY put overpriced?")
    assert res["answer"] == "1. Fair."
    item = loc.ctx["asked_about"][0]
    om = item["option_math"][0]
    assert om["symbol"] == "NIFTY22DEC2625650PE" and om["normal_vol_pct"] >= 14.7 and "theta_per_day" in om
    assert "memory" in item and "top_signals_now" in loc.ctx


def test_option_iv_check_makes_no_angel_calls(tmp_path, monkeypatch):
    # 21 Dec: _ltp inside the IV check ran under the trade lock for every pick and page poll (/api/trades ~60 s)
    tm, b = make(tmp_path, monkeypatch, payload=_best_payload())
    def boom(*a, **k):
        raise AssertionError("Angel quote call from the IV check")
    monkeypatch.setattr(tm, "_ltp", boom)
    row = {"u_ex": "NSE", "u_token": "99", "price": 1000.0, "key": "ABC", "category": "stock"}
    tm._option_overpriced("ABC29DEC261000CE", 20.0, row)
    tm.snapshot()


def test_missed_square_off_closes_overnight_paper_trade(tmp_path, monkeypatch):
    # 21 Dec: the Mac slept through 3:15 PM; three intraday paper trades stayed open overnight
    tm, b = make(tmp_path, monkeypatch)
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 10, "target": 150, "stop": 50,
                  "max_loss_pct": 50, "signal": {"action": "BUY", "score": 0.4, "confidence": 60}})
    assert t["state"] == "OPEN"
    b.price = 101.0
    tm.tick()                                          # app still sees prices on the 7th
    monkeypatch.setattr(M, "now_ist", lambda: datetime(2026, 12, 8, 9, 10, tzinfo=M.IST))
    monkeypatch.setattr(tm, "_exchange_open", lambda ex: False)
    tm.tick()
    assert t["state"] == "CLOSED" and "missed" in t["exit_reason"], t["log"][-3:]
    assert t["closed"] == "2026-12-07 15:15:00" and t["exit_price"] == 101.0


def test_claude_managed_trade_gets_trailing_protective_stop(tmp_path, monkeypatch):
    # 22 Dec: BANKNIFTY PE (Claude exit on) was +₹2,185 at its peak but never got a break-even stop
    tm, b = make(tmp_path, monkeypatch)
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 1000, "target": 120, "stop": 90,
                  "max_loss_pct": 30, "stop_mode": "claude", "ai_exit": True, "ai_manage": True, "bot": "best:x",
                  "signal": {"action": "BUY", "score": 0.4, "confidence": 60}})
    assert t["state"] == "OPEN" and t.get("sl_state") == "open"
    b.price = 103.0
    tm.tick()
    assert t["sl_trigger"] > t["entry_price"]          # moved to break-even (+ charges) or better


def test_unfilled_bot_entry_cancels_after_10_min(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    b.price = 105.0                                     # limit 100 is below the market: no fill
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 10, "price": 100, "target": 110,
                  "stop": 95, "bot": "best:x", "signal": {"action": "BUY", "score": 0.4, "confidence": 60}})
    assert t["state"] == "PENDING"
    monkeypatch.setattr(M, "now_ist", lambda: datetime(2026, 12, 7, 11, 11, tzinfo=M.IST))
    tm.tick()
    assert t["state"] == "CANCELLED"


def test_profit_lock_keeps_most_of_a_good_option_run(tmp_path, monkeypatch):
    # 22 Dec (Antony): take a decent profit by %, not a fixed ₹4,000; DRREDDY ran to +28% and closed at +10%
    tm, b = make(tmp_path, monkeypatch)
    tm.cfg["profit_ladder"] = False                        # tests the older rule on its own
    o = dict(ORDER, kind="option_buy", symbol="DRREDDY29DEC261320PE", lot=625)
    tm.state.setdefault("rules", {})["book_profit_inr"] = 1_000_000      # Antony's ₹10 lakh booking level
    t = tm.place({"mode": "paper", "side": "BUY", "order": o, "qty": 1, "target": 150, "stop": 60,
                  "max_loss_pct": 40, "bot": "best:x", "signal": {"action": "BUY", "score": 0.4, "confidence": 60}})
    for px in (101, 110, 128):                         # runs to +28%
        b.price = px
        tm.tick()
    assert t["state"] == "OPEN" and "Profit locked" in t.get("lock_why", ""), (t.get("exit_reason"), t["qty"], t["log"][-2:])
    b.price = 116                                       # back to +16%: below 60% of the best (+16.8%)
    tm.tick()
    assert t["state"] == "CLOSED" and "profit locked" in t["exit_reason"] and t["net_pnl"] > 0


def test_trade_db_records_closed_trades_and_learns_runs(tmp_path):
    from trader.trading.tradedb import TradeDB
    db = TradeDB(tmp_path / "m.db")
    for i, pk in enumerate([28, 31, 16, 16, 9, 15, 15, 32, 2, 1]):
        db.closed({"id": f"t{i}", "state": "CLOSED", "entry_price": 10, "exit_price": 11, "symbol": "X", "kind": "option_buy",
                   "peak_pct": pk, "pnl_pct": pk / 2, "net_pnl": 100, "bot": "best:x", "created": "2026-12-22 12:00:00"})
    st = db.run_stats(max_age=0)["option_buy"]
    assert st["n"] == 10 and st["runners"] == 8 and st["runner_med"] == 16


def test_profit_lock_moves_protective_stop_to_floor(tmp_path, monkeypatch):
    # 22 Dec: TMPV lock said "keeps +7.3%" but the protective stop stayed at break-even (+3.3%)
    tm, b = make(tmp_path, monkeypatch)
    t = {"entry_price": 100.0, "qty": 1000, "side": "BUY", "kind": "option_buy", "max_loss_pct": 30,
         "charges": {"total": 50}, "peak_net": 2000, "lock_floor_pct": 7.3}
    assert abs(tm._protect_levels(t) - 107.3) < 1e-6


def test_lesson_tags_and_path():
    from trader.trading.lessons import PathBook, tags_for
    pb = PathBook()
    t0 = 1_700_000_000.0
    for i, px in enumerate([100, 99.5, 99.0, 99.2, 99.4, 99.6]):      # fell, then bounced off the low
        pb.note("NSE:1", px, ts=t0 + i * 600)
    assert round(pb.move("NSE:1", 30), 2) == round(100 * (99.6 - 99.0) / 99.0, 2)
    assert pb.off_low("NSE:1") > 0.5
    c = {"kind": "option_buy", "dir": "down", "hhmm": "13:32", "liq": 60, "premium": 2.5, "conf": 59,
         "losses_today": 2, "same_lost_today": True, "entries_near": 1,
         "idx_move30": pb.move("NSE:1", 30), "idx_off_low": pb.off_low("NSE:1")}
    tg = tags_for(c)
    for want in ("thin order book (liquidity under 80)", "cheap option (premium under ₹5)", "2+ losing trades earlier today",
                 "same stock/index already lost today", "another entry within 2 minutes", "bet against the index's last 30 minutes",
                 "bet on a fall after a bounce of 0.3%+ off the day's low", "entry 13:00-14:00"):
        assert want in tg, want


def test_lessons_block_a_setup_that_keeps_losing(tmp_path, monkeypatch):
    # 22 Dec (Antony): learn from losses so the next picks are better
    tm, b = make(tmp_path, monkeypatch)
    for i in range(6):
        t = {"id": f"L{i}", "state": "CLOSED", "symbol": "X26DEC2PE", "kind": "option_buy", "side": "BUY", "bot": "best:x",
             "entry_price": 2.5, "net_pnl": -500, "created": "2026-12-22 13:00:00", "mode": "paper"}
        tm.tdb.lesson(t, ["cheap option (premium under ₹5)", "entry 13:00-14:00"], "lost")
    tm.tdb.lesson({"id": "W", "net_pnl": 900, "bot": "best:x", "created": "2026-12-22"}, ["entry 13:00-14:00"], "won")
    bad = tm._bad_tags()
    assert "cheap option (premium under ₹5)" in bad and "entry 13:00-14:00" not in bad   # time of day has its own setting
    why = tm._lesson_block({"entry": 2.4, "confidence": 60}, {"kind": "option_buy", "symbol": "X26DEC2PE", "side": "BUY"})
    assert why and "cheap option" in why
    dear = tm._lesson_block({"entry": 120, "confidence": 60}, {"kind": "option_buy", "symbol": "X26DEC2PE", "side": "BUY"})
    assert "cheap option" not in (dear or "")            # a ₹120 option is not the losing set-up
    assert "SET-UPS THAT LOST MOST" in tm.lessons_text()


def test_closed_trade_gets_a_lesson_and_ai_review(tmp_path, monkeypatch):
    import time
    tm, b = make(tmp_path, monkeypatch)
    t = tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 10, "price": 100, "max_loss_pct": 5,
                  "target": 120, "stop": 96})
    t["bot"] = "best:x"
    tm.tick()
    b.price = 94
    tm.tick()
    assert t["state"] == "CLOSED" and t.get("lesson_tags") and "wrong from the start" in t["lesson_why"]
    got = {}

    class L:
        active = True
        def loss_review(self, facts):
            got.update(facts); return {"why": "bought into a falling market", "lesson": "wait for the 5-minute chart to turn"}
    tm.analyst = type("R", (), {"local": L()})()
    tm._ai_loss_tick()
    for _ in range(50):
        if not tm._ai_review_busy:
            break
        time.sleep(0.02)
    assert got["symbol"] == t["symbol"] and tm.tdb.ai_lessons()[0]["lesson"].startswith("wait for")
    assert "YOUR OWN LESSONS" in tm.lessons_text()


def test_loose_json_repairs_cut_off_answers():
    from trader.ai.local import loose_json
    assert loose_json('{"decision": "EXIT", "reason": "price fell') == {"decision": "EXIT", "reason": "price fell"}
    assert loose_json('Sure: {"a": [1, 2,], "b": {"c": 3') == {"a": [1, 2], "b": {"c": 3}}
    assert loose_json('{"a": 1}') == {"a": 1}


def test_day22_rules(tmp_path, monkeypatch):
    import time
    tm, b = make(tmp_path, monkeypatch)
    o = {"kind": "option_buy", "symbol": "TMPV29DEC26245PE", "side": "BUY", "exchange": "NFO", "token": "9"}
    assert tm._day22_rules({"entry": 2.5}, o, "paper") is None          # off by default
    tm.cfg.update(bot_min_option_premium=5, bot_bounce_block_pct=0.3, bot_entry_gap_min=10)
    assert "under ₹5" in tm._day22_rules({"entry": 2.5}, o, "paper")
    t0 = time.time() - 1800
    for i, px in enumerate([25300, 25250, 25260, 25290, 25330]):
        tm.paths.note("NSE:99926000", px, ts=t0 + i * 450)
    assert "bounced" in tm._day22_rules({"entry": 20}, o, "paper")
    call = dict(o, symbol="TMPV29DEC26245CE")
    assert tm._day22_rules({"entry": 20}, call, "paper") is None
    tm.state["trades"].append({"mode": "paper", "bot": "best:x", "opened_ts": time.time() - 120})
    assert "one new entry per 10" in tm._day22_rules({"entry": 20}, call, "paper")


def test_quick_profit_and_option_loss_cap(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch)
    assert tm._bot_max_loss_pct("option_buy", 30) == 30
    tm.cfg.update(bot_option_max_loss_pct=8, bot_option_take_profit_inr=2500)
    assert tm._bot_max_loss_pct("option_buy", 30) == 8 and tm._bot_max_loss_pct("stock", 5) == 5
    t = {"kind": "option_buy", "bot": "best:x", "net_pnl": 2600}
    assert "quick profit" in tm._quick_profit(t)
    assert tm._quick_profit(dict(t, net_pnl=1900)) is None


def test_stepping_stop_in_rupees(tmp_path, monkeypatch):
    # Antony 22 Dec: best ₹2,000 keeps ₹1,500; ₹4,000 keeps ₹3,000; ₹5,000 keeps ₹4,000; then ₹1,000 behind
    tm, b = make(tmp_path, monkeypatch)
    t = {"bot": "best:x", "kind": "option_buy"}
    assert tm._ladder_keep(t, 1200) is None
    assert tm._ladder_keep(t, 1600) == 1000 and tm._ladder_keep(t, 2000) == 1500 and tm._ladder_keep(t, 3500) == 2250
    assert tm._ladder_keep(t, 4200) == 3000 and tm._ladder_keep(t, 5000) == 4000 and tm._ladder_keep(t, 7300) == 6300
    assert tm._ladder_keep({"kind": "option_buy"}, 5000) is None             # hand trades: your own exits
    t.update(peak_net=4200, net_pnl=2900)
    assert "stepping stop" in tm._ladder_exit(t)
    q = {"entry_price": 100.0, "qty": 100, "side": "BUY", "kind": "option_buy", "max_loss_pct": 8, "bot": "best:x",
         "charges": {"total": 100}, "peak_net": 3500}
    assert abs(tm._protect_levels(q) - (100 + (2250 + 100) / 100)) < 1e-6


def test_dynamic_stepping_stop_gives_room_when_strong(tmp_path, monkeypatch):
    # Antony 22 Dec: the step follows live buyers/sellers, volume, price direction and odds; never moves down
    import time
    tm, b = make(tmp_path, monkeypatch)
    now = time.time()
    path = [[now - 300 + 10 * i, 100 + i * 0.4] for i in range(31)]        # rising steadily, small swings
    def trade(bid_qty, ask_qty, hist):
        return {"bot": "best:x", "kind": "option_buy", "side": "BUY", "qty": 100, "mult": 1, "px_hist": [list(x) for x in hist],
                "book": {"bid_qty": bid_qty, "ask_qty": ask_qty, "bid": 112, "ask": 112.1, "volume": 0},
                "est": {"win_prob": 70}, "signal": {"confidence": 55}}
    strong = trade(9000, 1000, path)
    weak = trade(1000, 9000, [[ts, 112 - (p - 100)] for ts, p in path])     # sellers heavy, price falling
    ks, kw = tm._ladder_keep(strong, 6000), tm._ladder_keep(weak, 6000)
    assert ks is not None and kw is not None and ks < kw                     # strong = more room, weak = tighter
    assert "buyers 90%" in strong["ladder_how"]
    strong["book"]["bid_qty"], strong["book"]["ask_qty"] = 1000, 9000
    assert tm._ladder_keep(strong, 6000) >= ks                               # never moves down
    assert tm._ladder_keep(trade(9000, 1000, path), 300) is None             # too small to start


def test_paper_has_no_daily_trade_cap(tmp_path, monkeypatch):
    # Antony 22 Dec: no limit on the number of trades or losses per day in paper
    tm, b = make(tmp_path, monkeypatch)
    tm.state.setdefault("rules", {})["max_trades_per_day"] = 1
    for _ in range(3):
        tm.place({"mode": "paper", "side": "BUY", "order": ORDER, "qty": 1, "price": 100, "max_loss_pct": 5})
    assert tm.trades_today("paper") == 3
    assert tm._risk_per_trade({"mode": "paper", "max_loss": 9000, "max_trades": 3}, {"net": -20000, "entered": 9}) == 3000
