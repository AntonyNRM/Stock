from datetime import datetime
"""Trade manager: paper + real flows with a fake broker (no network, no real orders)."""
import pytest

import trader.trading.manager as M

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
                out.append({"symbolToken": t, "ltp": self.price if t != "99926000" else 25000, "percentChange": -0.1})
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

    def cancel_order(self, oid):
        self.orders[oid]["status"] = "cancelled"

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
    settings = {"trading": {"allow_live": allow_live, "daily_max_loss_inr": 500, "max_open_trades": 3}}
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


def test_real_needs_allow_live_and_confirm(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, allow_live=False)
    with pytest.raises(ValueError, match="Real trading is off"):
        tm.place({"mode": "real", "side": "BUY", "order": ORDER, "qty": 1, "confirm": True})
    tm2, b2 = make(tmp_path / "x", monkeypatch, allow_live=True)
    with pytest.raises(ValueError, match="confirmation"):
        tm2.place({"mode": "real", "side": "BUY", "order": ORDER, "qty": 1})
    with pytest.raises(ValueError, match="5%"):
        tm2.place({"mode": "real", "side": "BUY", "order": ORDER, "qty": 1, "price": 120, "confirm": True})


def test_real_flow_target_order_after_fill(tmp_path, monkeypatch):
    tm, b = make(tmp_path, monkeypatch, allow_live=True)
    t = tm.place({"mode": "real", "side": "BUY", "order": ORDER, "qty": 5, "target": 103, "stop": 98, "confirm": True})
    assert t["state"] == "PENDING" and t["entry_order_id"] == "O1"
    b.fill("O1"); tm.tick()
    assert t["state"] == "OPEN" and t["target_order_id"] == "O2" and b.orders["O2"]["side"] == "SELL"
    b.fill("O2"); tm.tick()
    assert t["state"] == "CLOSED" and t["exit_reason"] == "target hit"


def test_kill_switch_exits_real(tmp_path, monkeypatch):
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
