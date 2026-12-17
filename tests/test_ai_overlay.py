import json
from datetime import datetime

from trader.ai import playbook
from trader.ai.memory import Memory
from trader.strategy import optcalc, optmodel
from trader.strategy.optmodel import IST


def test_optcalc_numbers_are_consistent():
    now = datetime(2026, 12, 17, 10, 0, tzinfo=IST)
    # NIFTY 25650 PE expiring 22 Dec, spot 25666, premium 151
    m = optcalc.analyse("NIFTY22DEC2625650PE", 151.45, 25666.7, normal_vol=0.147, lot=65, now=now)
    assert m["type"] == "PUT" and m["strike"] == 25650 and 5 < m["days_left"] < 6
    assert -0.6 < m["delta"] < -0.4                    # near the money put
    assert m["theta_per_day"] < 0 and m["vega_per_1pct_iv"] > 0
    assert m["break_even_at_expiry"] == round(25650 - 151.45, 2)
    assert m["what_if_underlying_moves"]["-1.0%"] > 151.45 > m["what_if_underlying_moves"]["+1.0%"]
    assert m["premium_tomorrow_if_nothing_moves"] < 151.45
    # IV recovered from the premium reprices the premium
    iv = m["implied_vol_pct"] / 100
    t = optmodel.years_left(optmodel.parse("NIFTY22DEC2625650PE")["expiry"], now)
    assert abs(optmodel.price(25666.7, 25650, t, iv, False) - 151.45) < 0.5
    assert m["theta_per_lot_per_day_rs"] == round(m["theta_per_day"] * 65, 0)


def test_optcalc_flags_overpriced():
    now = datetime(2026, 12, 17, 10, 0, tzinfo=IST)
    m = optcalc.analyse("NIFTY22DEC2625650PE", 400, 25666.7, normal_vol=0.12, now=now)
    assert m["price_verdict"].startswith("OVERPRICED") and m["iv_vs_normal"] > 1.5
    assert optcalc.analyse("NOTANOPTION", 10, 100) is None


def _write_history(root):
    (root / "data" / "trades").mkdir(parents=True)
    (root / "data" / "news_archive").mkdir(parents=True)
    trades = [
        {"id": "a", "created": "2026-12-08 10:05:00", "state": "CLOSED", "key": "SENSEX", "symbol": "SENSEX26D1883900CE",
         "kind": "option_buy", "side": "BUY", "mode": "paper", "bot": "best:1", "pnl": -2000, "pnl_pct": -20,
         "log": [{"msg": "Exit: stop hit"}]},
        {"id": "b", "created": "2026-12-16 13:05:00", "state": "CLOSED", "key": "SENSEX", "symbol": "SENSEX26D1884000PE",
         "kind": "option_buy", "side": "BUY", "mode": "paper", "pnl": 3000, "pnl_pct": 25, "log": [{"msg": "Exit: target"}]},
        {"id": "c", "created": "2026-12-16 13:30:00", "state": "OPEN", "key": "INFY", "symbol": "INFY", "kind": "stock"},
    ]
    (root / "data" / "trades" / "trades.json").write_text(json.dumps({"trades": trades}))
    news = [{"id": "1", "title": "Sensex slips as IT stocks fall", "source": "ET", "published": "2026-12-16T10:00",
             "sentiment": -0.4, "trust": 0.9, "flags": [], "symbols": ["SENSEX"]},
            {"id": "2", "title": "Multibagger penny stock to rocket 500% says telegram tip", "source": "x",
             "published": "2026-12-15T10:00", "sentiment": 0.8, "trust": 0.1, "flags": ["pump"], "symbols": []}]
    (root / "data" / "news_archive" / "2026-12.jsonl").write_text("\n".join(map(json.dumps, news)))


def test_memory_track_record_and_search(tmp_path):
    _write_history(tmp_path)
    m = Memory(tmp_path)
    rec = m.track_record("SENSEX", "option_buy", "10:30")
    assert rec["all_trades"] == {"trades": 2, "win_rate_pct": 50, "net_rs": 1000, "avg_rs": 500}
    assert rec["entries_9:30-12:00"]["net_rs"] == -2000
    assert set(rec["by_who_placed"]) == {"Auto buy best", "armed or placed by hand"}
    assert m.search_news("sensex IT")[0]["title"].startswith("Sensex slips")
    assert m.search_news("penny stock rocket")[0]["flags"] == ["pump"]
    ctx = m.for_trade({"id": "x", "key": "SENSEX", "symbol": "SENSEX26D1884100CE", "kind": "option_buy",
                       "side": "BUY", "created": "2026-12-17 13:00:00"})
    assert ctx["similar_past_trades"] and ctx["archived_news"]


def test_playbook_has_rules_and_record(tmp_path):
    _write_history(tmp_path)
    m = Memory(tmp_path)
    pb = playbook.build({"trading": {"option_max_iv_ratio": 1.5, "bot_first_entry": "12:00"}}, m)
    assert "1.5x" in pb and "12:00" in pb and "TRACK RECORD" in pb and "LIMIT orders only" in pb
    mf = playbook.modelfile("gemma3:4b", pb)
    assert mf.startswith("FROM gemma3:4b") and 'SYSTEM """' in mf


def test_local_chat_sends_data_and_playbook(monkeypatch):
    from trader.ai.local import LocalAnalyst
    sent = {}

    class R:
        def __init__(self, j):
            self._j = j
        def json(self):
            return self._j
    monkeypatch.setattr("trader.ai.local.requests.get", lambda url, timeout=0: R({"models": [{"name": "gemma3:4b"}]}))

    def post(url, json=None, timeout=0):
        sent.update(json)
        return R({"message": {"content": "1. Overpriced."}, "eval_count": 5})
    monkeypatch.setattr("trader.ai.local.requests.post", post)
    la = LocalAnalyst({"local_ai": {}})
    la.playbook = "1. LIMIT orders only."
    out = la.chat("Is the NIFTY put overpriced?", {"option_math": {"implied_vol_pct": 30}},
                  [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}])
    assert out["answer"] == "1. Overpriced."
    assert "PLAYBOOK" in sent["messages"][0]["content"]
    assert "implied_vol_pct" in sent["messages"][-1]["content"] and len(sent["messages"]) == 4
    assert "format" not in sent                          # free text, not JSON


def _many_trades(root):
    (root / "data" / "trades").mkdir(parents=True)
    tr = []
    for i in range(8):     # mornings: auto buy puts that lose
        tr.append({"id": f"m{i}", "created": f"2026-12-1{i % 8}T10:1{i}:00".replace("T", " "), "state": "CLOSED",
                   "key": "NIFTY", "symbol": "NIFTY22DEC2625650PE", "kind": "option_buy", "side": "BUY", "bot": "best:1",
                   "pnl": -900, "net_pnl": -1000, "signal": {"confidence": 40, "est": {"win_prob": 75}},
                   "exit_reason": "smart stop: max loss"})
    for i in range(7):     # afternoons by hand that win
        tr.append({"id": f"a{i}", "created": f"2026-12-1{i}T13:0{i}:00".replace("T", " "), "state": "CLOSED",
                   "key": "SENSEX", "symbol": "SENSEX26D1883900CE", "kind": "option_buy", "side": "BUY",
                   "pnl": 1600, "net_pnl": 1500, "signal": {"confidence": 60, "est": {"win_prob": 62}},
                   "exit_reason": "target hit"})
    (root / "data" / "trades" / "trades.json").write_text(json.dumps({"trades": tr}))


def test_learner_finds_lessons_and_feeds_both_engines(tmp_path, monkeypatch):
    from trader.ai import learn
    from trader.ai.learn import Learner
    _many_trades(tmp_path)
    monkeypatch.setattr(learn.Learner, "rebuild_model", lambda self, pb: "skipped in test")

    class Eng:
        playbook = ""
    local, claude = Eng(), Eng()
    lr = Learner(tmp_path, {"learn": {"lookback_days": 3650, "export_training": False}}, Memory(tmp_path),
                 local=local, claude=claude, log=lambda m: None)
    run = lr.run("test")
    texts = " ".join(x["text"] for x in lr.state["lessons"])
    assert "AVOID" in texts and "9:30-12:00" in texts and "Auto buy best" in texts
    assert "FAVOUR" in texts and "12:00-14:30" in texts
    assert run["trades"] == 15 and "not yet" in run["finetune"]
    assert "LEARNED FROM" in local.playbook and local.playbook == claude.playbook
    assert (tmp_path / "data" / "ai" / "lessons.json").exists()
    # net after charges is used, not gross
    assert lr.state["total"]["net_rs"] == 8 * -1000 + 7 * 1500


def test_learner_schedule():
    from trader.ai.learn import IST, Learner
    lr = Learner.__new__(Learner)
    lr.cfg = {"times": ["15:45", "23:35"]}
    lr.state = {"at": "2026-12-17 09:00"}
    assert lr.due(datetime(2026, 12, 17, 15, 0, tzinfo=IST)) is None
    assert lr.due(datetime(2026, 12, 17, 15, 50, tzinfo=IST)) == "after 15:45"
    lr.state = {"at": "2026-12-17 15:50"}
    assert lr.due(datetime(2026, 12, 17, 16, 0, tzinfo=IST)) is None
    assert lr.due(datetime(2026, 12, 17, 23, 40, tzinfo=IST)) == "after 23:35"


def test_claude_gets_playbook():
    from trader.ai.analyst import SYSTEM, Analyst
    a = Analyst.__new__(Analyst)
    a.ai_cfg = {}
    assert a._system() == SYSTEM
    a.playbook = "1. LIMIT orders only."
    assert "PLAYBOOK" in a._system() and a._system().startswith(SYSTEM)
    a.ai_cfg = {"playbook": False}
    assert a._system() == SYSTEM
