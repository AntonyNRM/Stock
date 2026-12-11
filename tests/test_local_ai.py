import json

from trader.ai.local import AIRouter, LocalAnalyst


class FakeResp:
    def __init__(self, j):
        self._j = j
    def json(self):
        return self._j


def make_local(monkeypatch, answers, tags=("gemma3:4b", "llama3.2:3b")):
    calls = []
    def get(url, timeout=0):
        return FakeResp({"models": [{"name": t} for t in tags]})
    def post(url, json=None, timeout=0):
        calls.append(json["model"])
        return FakeResp({"message": {"content": __import__("json").dumps(answers[json["model"]])}, "eval_count": 10})
    monkeypatch.setattr("trader.ai.local.requests.get", get)
    monkeypatch.setattr("trader.ai.local.requests.post", post)
    la = LocalAnalyst({"local_ai": {}})
    return la, calls


TRADE = {"symbol": "CRUDEOIL16DEC267750PE", "kind": "option_buy", "side": "BUY", "entry_price": 216, "ltp": 210,
         "pnl_pct": -2.7, "exchange": "MCX", "token": "1"}


def test_four_models_vote_exit(monkeypatch):
    la, calls = make_local(monkeypatch, {
        "gemma3:4b": {"decision": "EXIT", "confidence": 70, "reason": "trend broke", "estimate_view": "risk ₹600"},
        "llama3.2:3b": {"decision": "HOLD", "confidence": 55, "reason": "shakeout", "estimate_view": ""}})
    monkeypatch.setattr(la.models, "news_sentiment", lambda titles: {"mood": 0.5, "headlines": 3, "view": "positive"})
    # the series is the option premium itself: a falling premium is against a bought option
    monkeypatch.setattr(la.models, "forecast", lambda closes: {"median_move_pct": -1.2, "horizon": "60 min", "median": 1,
                                                              "low_10": 0, "high_90": 2, "last": 1})
    monkeypatch.setattr(la, "_closes", lambda t: [1.0] * 40)
    out = la.watch(TRADE, {"news": {"latest_live": [("Crude jumps", "x", 0.5, "t")]}})
    assert calls == ["gemma3:4b", "llama3.2:3b"]
    # gemma EXIT + Chronos EXIT (premium falling) + FinBERT EXIT (crude up is bad for a PE) vs llama HOLD -> EXIT
    assert out["decision"] == "EXIT" and "Local models 3/4" in out["reason"] and "Chronos" in out["reason"]
    assert set(la.last_votes["votes"]) == {"gemma3:4b", "llama3.2:3b", "Chronos", "FinBERT"}


def test_missing_models_are_skipped_and_router_switches(monkeypatch, tmp_path):
    la, calls = make_local(monkeypatch, {"gemma3:4b": {"decision": "ENTER_NOW", "limit_price": 100, "stop_price": 95,
                                                        "target_price": 110, "max_loss_pct": 20, "confidence": 70,
                                                        "reason": "setup holds"}}, tags=("gemma3:4b",))
    monkeypatch.setattr(la, "_signals", lambda t, c: {"forecast_chronos": {"median_move_pct": -1.0, "horizon": "60 min",
                                                                            "low_10": 90, "high_90": 101}})
    out = la.entry(dict(TRADE, kind="stock", symbol="RELIANCE-EQ"), {})
    assert out["decision"] == "WAIT" and "Held back" in out["reason"]          # forecast vetoes the LLM
    assert calls == ["gemma3:4b"]                                               # llama not installed: skipped
    st = la.status()
    assert "not installed" in st["models"]["second LLM"] and st["approx_cost_usd"] == 0

    class FakeClaude:
        enabled, paused, model = True, False, "claude-opus-5-5"
        active = True
        def status(self):
            return {"enabled": True, "balance_left_usd": 1.0}
        def watch(self, *a, **k):
            return {"decision": "HOLD", "engine": "claude"}
    r = AIRouter(FakeClaude(), la, tmp_path / "e.json")
    assert r.engine == "claude" and r.watch({}, {})["engine"] == "claude"
    r.set_engine("local")
    assert r.status()["engine"] == "local" and json.loads((tmp_path / "e.json").read_text())["engine"] == "local"
    assert AIRouter(FakeClaude(), la, tmp_path / "e.json").engine == "local"     # remembered after a restart
    r.paused = True
    assert la.paused and not r.active


def test_ollama_started_when_installed_and_fix_shown_when_not(monkeypatch):
    import trader.ai.local as L

    def down(*a, **k):
        raise ConnectionError("refused")
    monkeypatch.setattr(L.requests, "get", down)
    started = []
    monkeypatch.setattr(L, "start_ollama", lambda d=None: started.append(1) or "starting")
    monkeypatch.setattr(L, "find_ollama", lambda: ("app", "/Applications/Ollama.app"))
    la = L.LocalAnalyst({"local_ai": {}}, log=lambda m: None)
    assert la.installed() == set() and started == [1]
    assert la.last_error.startswith("Starting Ollama") and la.ollama_state == "starting"
    la._have = (0.0, set()); la.installed()
    assert started == [1]                                   # not started twice within a minute

    monkeypatch.setattr(L, "find_ollama", lambda: None)
    la2 = L.LocalAnalyst({"local_ai": {}}, log=lambda m: None)
    la2.installed()
    assert "not installed" in la2.last_error and "install_local_ai.sh" in la2.last_error

    class R:
        def json(self):
            return {"models": [{"name": "gemma3:4b"}, {"name": "llama3.2:3b"}]}
    monkeypatch.setattr(L.requests, "get", lambda *a, **k: R())
    la._have = (0.0, set())
    assert "gemma3:4b" in la.installed() and la.last_error is None and la.ollama_state == "running"


def test_chronos_forecast_works_with_new_inputs_argument(monkeypatch):
    """chronos-forecasting 2.x / 3.x renamed `context` to `inputs`: pass it by position."""
    import sys, types
    import trader.ai.local as L

    class T(list):
        ndim = property(lambda self: 1 + (self[0].ndim if self and hasattr(self[0], "ndim") else 0))
        def tolist(self):
            return list(self)
    fake_torch = types.SimpleNamespace(float32="f32", tensor=lambda x, dtype=None: list(x))
    monkeypatch.setitem(sys.modules, "torch", fake_torch)

    class Pipe:
        def predict_quantiles(self, inputs, prediction_length=None, quantile_levels=None):   # no `context` keyword
            step = T([90.0, 100.0, 110.0])
            return T([T([step] * prediction_length)]), None
    m = L.LocalModels({}, log=lambda x: None)
    monkeypatch.setattr(m, "chronos", lambda: Pipe())
    f = m.forecast([100.0] * 40)
    assert f["median"] == 100.0 and f["low_10"] == 90.0 and f["high_90"] == 110.0


def test_low_power_one_llm_and_reuses_answer(monkeypatch):
    la, calls = make_local(monkeypatch, {
        "gemma3:4b": {"decision": "HOLD", "confidence": 60, "reason": "fine", "estimate_view": ""},
        "llama3.2:3b": {"decision": "HOLD", "confidence": 55, "reason": "fine", "estimate_view": ""}})
    monkeypatch.setattr(la, "_signals", lambda t, c: {})
    out = la.watch(TRADE, {"why_asking": "PERIODIC REVIEW"})
    assert out["decision"] == "HOLD" and calls == ["gemma3:4b"]          # main said HOLD: second LLM not loaded
    assert la.watch(TRADE, {"why_asking": "PERIODIC REVIEW"}) is out and calls == ["gemma3:4b"]   # reused for 3 min
    la.watch(TRADE, {"why_asking": "BREAKING NEWS"})                       # urgent: asks again
    assert calls == ["gemma3:4b", "gemma3:4b"]
