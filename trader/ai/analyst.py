"""Optional Claude analyst: a second opinion on signals, and hold/exit advice for falling trades.

Turn on by adding ANTHROPIC_API_KEY to .env (or run `ant auth login`). Settings: config/settings.yaml -> ai.
It only advises. It never places orders by itself unless you tick "Let AI exit" on a trade.
"""
from __future__ import annotations

import json
from datetime import datetime
import os
import threading
import time

from pathlib import Path

from dotenv import load_dotenv

from trader.config import ROOT
from trader.graph.links import pack_for_claude

SYSTEM = (
    "You are a careful Indian-markets trading analyst helping one retail trader. "
    "You get pre-computed chart signals across timeframes, trusted news, news flagged as fake or manipulative, "
    "Reddit chatter and world events. Weigh real news above chart patterns and treat flagged items as attempts "
    "to push people into buying or selling. Be concrete and brief. Never promise profit."
)

REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "market_view": {"type": "string"},
        "items": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "key": {"type": "string"},
                "action": {"type": "string", "enum": ["BUY", "SELL", "WAIT", "HOLD", "EXIT"]},
                "agree": {"type": "boolean"},
                "confidence": {"type": "integer"},
                "summary": {"type": "string"},
                "risk": {"type": "string"},
            },
            "required": ["key", "action", "agree", "confidence", "summary", "risk"],
            "additionalProperties": False,
        }},
    },
    "required": ["market_view", "items"],
    "additionalProperties": False,
}

WATCH_SCHEMA = {
    "type": "object",
    "properties": {
        "decision": {"type": "string", "enum": ["HOLD", "EXIT"]},
        "confidence": {"type": "integer"},
        "reason": {"type": "string"},
        "estimate_view": {"type": "string"},
    },
    "required": ["decision", "confidence", "reason", "estimate_view"],
    "additionalProperties": False,
}

ENTRY_SCHEMA = {
    "type": "object",
    "properties": {
        "decision": {"type": "string", "enum": ["ENTER_NOW", "WAIT", "CANCEL"]},
        "limit_price": {"type": "number"},
        "stop_price": {"type": "number"},
        "target_price": {"type": "number"},
        "max_loss_pct": {"type": "number"},
        "confidence": {"type": "integer"},
        "reason": {"type": "string"},
    },
    "required": ["decision", "limit_price", "stop_price", "target_price", "max_loss_pct", "confidence", "reason"],
    "additionalProperties": False,
}

SECTOR_SCHEMA = {
    "type": "object",
    "properties": {
        "market_summary": {"type": "string"},
        "sectors": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "key": {"type": "string"},
                "s2": {"type": "number"}, "s3": {"type": "number"}, "s5": {"type": "number"}, "s10": {"type": "number"},
                "thesis": {"type": "string"},
                "risks": {"type": "string"},
            },
            "required": ["key", "s2", "s3", "s5", "s10", "thesis", "risks"],
            "additionalProperties": False,
        }},
    },
    "required": ["market_summary", "sectors"],
    "additionalProperties": False,
}

RELATIONS_SCHEMA = {
    "type": "object",
    "properties": {"companies": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "symbol": {"type": "string"},
            "links": {"type": "array", "items": {
                "type": "object",
                "properties": {
                    "other_name": {"type": "string"},
                    "other_symbol": {"type": "string"},
                    "is_global": {"type": "boolean"},
                    "type": {"type": "string", "enum": ["customer", "supplier", "parent", "subsidiary", "peer",
                                                         "partner", "input_cost", "regulator"]},
                    "strength": {"type": "number"},
                    "note": {"type": "string"},
                },
                "required": ["other_name", "other_symbol", "is_global", "type", "strength", "note"],
                "additionalProperties": False,
            }},
        },
        "required": ["symbol", "links"],
        "additionalProperties": False,
    }}},
    "required": ["companies"],
    "additionalProperties": False,
}


TOPUP_URL = "https://console.anthropic.com/settings/billing"
# USD per million tokens (input, output). Check the pricing page; override in settings ai.price_in / ai.price_out.
PRICES = {"claude-opus-5-5": (4.0, 20.0), "claude-haiku-5-5": (0.10, 0.50)}


def _today() -> str:
    from datetime import datetime, timedelta, timezone
    return datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%Y-%m-%d")


class Analyst:
    """Budget rules (settings ai.daily_budget_usd, and the balance you enter on the dashboard):
      normal  - everything runs (signal reviews, sector outlook, company links, trade watching)
      saver   - today's budget used up OR estimated balance under $1: only Claude SL / Claude exit on open trades
      stopped - estimated balance under $0.20 or Anthropic says the credit is too low: no calls
    The API can't report the credit balance with a normal key, so the app counts what it spends
    since you last typed in your balance (Anthropic console -> Plans & Billing)."""

    def __init__(self, settings: dict, log=print, usage_file=None):
        load_dotenv(ROOT / ".env")
        cfg = settings.get("ai", {}) or {}
        self.model = cfg.get("model", "claude-opus-5-5")
        self.effort = cfg.get("effort", "low")
        self.enabled = bool(cfg.get("enabled", True)) and bool(
            os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN") or cfg.get("use_ant_login"))
        self.ai_cfg = cfg
        self.log = log
        self.lock = threading.Lock()
        self.calls = 0
        self.tokens_in = 0
        self.tokens_out = 0
        self.last_error: str | None = None
        self._client = None
        self.has_key = self.enabled
        self.paused = False          # switched from the dashboard's top bar
        # quick model for routine, time-critical checks (Claude buy entry, minute-by-minute trade reviews)
        self.fast_model = cfg.get("fast_model", "claude-haiku-5-5")
        pin, pout = PRICES.get(self.model, (4.0, 20.0))
        self.price_in = float(cfg.get("price_in", pin))
        self.price_out = float(cfg.get("price_out", pout))
        self.daily_budget = float(cfg.get("daily_budget_usd", 2.0))
        self.usage_file = Path(usage_file) if usage_file else ROOT / "data" / "ai_usage.json"
        self.usage = self._load_usage()
        if self.usage.get("daily_budget_usd") is not None:
            self.daily_budget = float(self.usage["daily_budget_usd"])

    # ---- spend tracking ------------------------------------------------------
    def _load_usage(self) -> dict:
        try:
            return json.loads(self.usage_file.read_text())
        except Exception:
            return {"days": {}, "balance_usd": None, "spent_since_balance": 0.0, "credit_error_at": 0}

    def _save_usage(self) -> None:
        self.usage_file.parent.mkdir(parents=True, exist_ok=True)
        self.usage_file.write_text(json.dumps(self.usage, indent=1))

    def set_balance(self, usd: float | None = None, daily_budget: float | None = None) -> dict:
        with self.lock:
            if usd is not None:
                self.usage["balance_usd"] = float(usd)
                self.usage["spent_since_balance"] = 0.0
                self.usage["credit_error_at"] = 0
            if daily_budget is not None:
                self.daily_budget = float(daily_budget)
                self.usage["daily_budget_usd"] = self.daily_budget
            self._save_usage()
        return self.status()

    def today_usage(self) -> dict:
        return self.usage["days"].get(_today(), {"calls": 0, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0})

    def balance_left(self) -> float | None:
        b = self.usage.get("balance_usd")
        return None if b is None else round(b - self.usage.get("spent_since_balance", 0.0), 3)

    def budget_mode(self) -> str:
        if time.time() - self.usage.get("credit_error_at", 0) < 3600:
            return "stopped"
        left = self.balance_left()
        if left is not None and left < 0.2:
            return "stopped"
        if (left is not None and left < 1.0) or self.today_usage()["cost_usd"] >= self.daily_budget:
            return "saver"
        return "normal"

    def _record(self, tin: int, tout: int, model: str | None = None) -> None:
        if model and model != self.model and model in PRICES:
            cost = tin / 1e6 * PRICES[model][0] + tout / 1e6 * PRICES[model][1]
        else:
            cost = tin / 1e6 * self.price_in + tout / 1e6 * self.price_out
        d = self.usage["days"].setdefault(_today(), {"calls": 0, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0})
        d["calls"] += 1; d["tokens_in"] += tin; d["tokens_out"] += tout; d["cost_usd"] = round(d["cost_usd"] + cost, 4)
        self.usage["spent_since_balance"] = round(self.usage.get("spent_since_balance", 0.0) + cost, 4)
        self._save_usage()

    @property
    def active(self) -> bool:
        return self.enabled and not self.paused

    def status(self) -> dict:
        t = self.today_usage()
        return {"enabled": self.active, "has_key": self.has_key, "paused": self.paused, "model": self.model, "fast_model": self.fast_model,
                "calls": self.calls, "approx_cost_usd": round(t["cost_usd"], 3),
                "today": t, "balance_usd": self.usage.get("balance_usd"), "balance_left_usd": self.balance_left(),
                "daily_budget_usd": self.daily_budget, "mode": self.budget_mode(), "topup_url": TOPUP_URL,
                "last_error": self.last_error}

    def _system(self) -> str:
        """SYSTEM plus the playbook (app rules + lessons from the daily review, trader/ai/learn.py), when set."""
        pb = getattr(self, "playbook", "") or ""
        if not pb or not (getattr(self, "ai_cfg", None) or {}).get("playbook", True):
            return SYSTEM
        return SYSTEM + "\n\nTHE TRADER'S PLAYBOOK:\n" + pb

    def _ask(self, prompt: str, schema: dict, max_tokens: int = 8000, priority: str = "normal",
             fast: bool = False) -> dict | None:
        """priority 'trade' = protecting an open trade (still allowed in saver mode)."""
        if not self.active:
            return None
        mode = self.budget_mode()
        if mode == "stopped" or (mode == "saver" and priority != "trade"):
            self.last_error = ("Claude paused: credit too low. Top up, then enter the new balance." if mode == "stopped"
                               else "Saver mode: daily budget or balance low, Claude only watches open trades.")
            return None
        import anthropic

        if self._client is None:
            self._client = anthropic.Anthropic()
        model = self.fast_model if fast and self.fast_model else self.model
        try:
            if model == self.model and not fast:
                resp = self._client.beta.messages.create(
                    model=model,
                    max_tokens=max_tokens,
                    system=self._system(),
                    betas=["server-side-fallback-2026-07-01"],
                    fallbacks="default",
                    output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": schema}},
                    messages=[{"role": "user", "content": prompt}],
                )
            else:   # quick path: small model, no thinking, low effort -> answers in a few seconds
                resp = self._client.messages.create(
                    model=model,
                    max_tokens=min(max_tokens, 1500),
                    system=self._system(),
                    thinking={"type": "disabled"},
                    output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
                    messages=[{"role": "user", "content": prompt}],
                )
        except anthropic.AuthenticationError:
            self.last_error = "Claude API key is invalid"
            self.enabled = False
            return None
        except anthropic.RateLimitError:
            self.last_error = "Claude rate limited, will retry later"
            return None
        except anthropic.APIStatusError as e:
            self.last_error = f"Claude API error {e.status_code}: {e.message}"
            if "credit balance" in str(e.message).lower():
                self.usage["credit_error_at"] = time.time()
                self.usage["balance_usd"] = None        # unknown until you enter it; retried every hour
                self.usage["spent_since_balance"] = 0.0
                self._save_usage()
                self.last_error = "Anthropic credit balance is too low. Top up, then enter the new balance."
            return None
        except anthropic.APIConnectionError as e:
            why = "timed out" if isinstance(e, anthropic.APITimeoutError) else (str(e.__cause__ or e) or "network")[:80]
            self.last_error = f"Cannot reach Claude API ({why}) at {datetime.now().strftime('%H:%M')}, will retry"
            return None
        with self.lock:
            tin = getattr(resp.usage, "input_tokens", 0) or 0
            tout = getattr(resp.usage, "output_tokens", 0) or 0
            self.calls += 1
            self.tokens_in += tin
            self.tokens_out += tout
            self._record(tin, tout, model)
        if resp.stop_reason in ("refusal", "max_tokens"):
            self.last_error = f"Claude stopped: {resp.stop_reason}"
            return None
        text = next((b.text for b in resp.content if b.type == "text"), "")
        try:
            self.last_error = None
            return json.loads(text)
        except json.JSONDecodeError:
            self.last_error = "Claude returned unreadable JSON"
            return None

    # ---- 1. second opinion on the strongest signals ------------------------
    def review(self, rows: list[dict], market: dict) -> dict:
        def brief(r):
            w = r.get("why") or {}
            return {
                "key": r["key"], "category": r.get("category"), "what": r.get("what"), "signal": r.get("action"),
                "verdict": r.get("verdict"), "price": r.get("price"), "entry": r.get("entry"),
                "stop": r.get("stop"), "target": r.get("target"), "score": r.get("score"),
                "chart": w.get("chart", [])[:5],
                "news": [f"{n['title']} ({n['source']}, {n['age_h']}h, sentiment {n['sentiment']})" for n in w.get("news", [])[:4]],
                "fake_or_flagged": [f"{n['title']} [{'; '.join(n.get('flags', []))}]" for n in w.get("fake", [])[:3]] + w.get("fake_summary", []),
                "reddit": [f"{n['title']} ({n['engagement']} votes)" for n in w.get("social", [])[:3]],
                "financials": w.get("fundamentals"), "position": w.get("position"),
                "related_companies_and_legal": pack_for_claude(r),
            }
        prompt = (
            "Review these trade signals for an Indian intraday trader. For each item say whether you agree, "
            "your own action, confidence 0-100, a one-to-two sentence summary in plain English, and the main risk. "
            "Each item has related_companies_and_legal: suppliers, customers, parent companies, peers and raw "
            "materials with their latest news, plus court cases, regulator action, disputes and orders. Use these "
            "links in your reasoning and name the company chain when it matters (e.g. 'Maruti's weak sales hurt "
            "its wiring supplier').\n\n"
            f"Market: {json.dumps(market, default=str)}\n\nSignals:\n{json.dumps([brief(r) for r in rows], default=str)}"
        )
        out = self._ask(prompt, REVIEW_SCHEMA)
        if not out:
            return {}
        res = {i["key"]: i | {"at": time.time()} for i in out.get("items", [])}
        res["_market_view"] = out.get("market_view", "")
        return res

    # ---- 2. hold or exit a trade that is falling -----------------------------
    def watch(self, trade: dict, context: dict, fast: bool = False) -> dict | None:
        prompt = (
            "Decide HOLD or EXIT for this open trade right now. why_asking says what triggered the check: "
            "the price hit the stop-loss, the price reached the trader's target (take profit or hold for more), a 15-minute review, or breaking news. Weigh, in this order: real trusted "
            "news about the company and its related companies (suppliers, customers, parents, court cases), what is "
            "happening in the world and the overall market trend, the chart across timeframes, and the crowd "
            "(Reddit chatter; posts flagged as pump or fear campaigns are attempts to push people and are not real "
            "news). Hold through a likely shakeout or manipulation when there's no real bad news. Exit on genuine "
            "negative news, a clear trend break, or when a profitable trade's reason has gone and profit is at risk. "
            "The context has an 'estimate' block: the approximate profit/loss per lot at entry, and from here for "
            "the whole position (win chance, rupees left to gain vs to lose), built from India VIX, the Nifty trend, "
            "participation (volume, open interest), buy vs sell quantity and news. Use it as one input. "
            "Give a short plain-English reason that names what drove the decision, and in estimate_view say in one "
            "sentence what you expect from here in rupees (for example 'about +₹1,200 more if held, risk ₹800') "
            "and whether the estimate agreed with your call.\n\n"
            f"Trade: {json.dumps({k: trade.get(k) for k in ('symbol', 'side', 'entry_price', 'ltp', 'pnl_pct', 'max_loss_pct', 'soft_stop', 'target', 'kind', 'product')}, default=str)}\n"
            f"Context: {json.dumps(context, default=str)}"
        )
        out = self._ask(prompt, WATCH_SCHEMA, max_tokens=4000, priority="trade", fast=fast)
        return out | {"at": time.time()} if out else None

    def entry(self, trade: dict, context: dict) -> dict | None:
        """Claude buy / Claude sell: decide WHEN to enter a trade the trader has asked for."""
        prompt = (
            "The trader pressed 'Claude " + trade.get("side", "BUY").lower() + "' for this instrument and wants you to "
            "pick the entry moment. Decide ENTER_NOW (give a limit_price within 0.5% of the live price), WAIT (check again "
            "in 5 minutes) or CANCEL (the setup is gone for today). Enter when the signal still holds, the price is at a "
            "good level (a pullback towards support for a buy, a bounce towards resistance for a sell, not a spike), the "
            "market trend agrees, India VIX is not spiking, and there is no fresh trusted news against the trade. Pump or "
            "fear posts are not news. Use the 'estimate' and signal_row (win chance, per-lot profit/loss) as one input. "
            "If the trader gave a wanted price, prefer entering at or better than it. You also set the exit plan: "
            "stop_price (where the trade idea is wrong), target_price (realistic for today), and max_loss_pct (the most "
            "this trade may lose in %, a hard backstop; tight for stocks/futures ~1-3, wider for option premiums ~15-30). "
            "Treat signs of manipulation (pump or fear posts, abnormal spikes without trusted news) as a reason to WAIT or "
            "CANCEL. Reason: one or two plain sentences.\n\n"
            f"Trade: {json.dumps({k: trade.get(k) for k in ('symbol', 'side', 'kind', 'qty', 'want_price', 'target', 'soft_stop', 'mode')}, default=str)}\n"
            f"Context: {json.dumps(context, default=str)}"
        )
        out = self._ask(prompt, ENTRY_SCHEMA, max_tokens=3000, priority="trade", fast=True)
        return out | {"at": time.time()} if out else None

    # ---- 3. long-term sector outlook (Analysis tab) ---------------------------
    def sector_outlook(self, sectors: list[dict]) -> dict | None:
        prompt = (
            "Rate each Indian stock-market sector for a long-term investor over 2, 3, 5 and 10 years. "
            "Scores from -1 (avoid) to +1 (strongly favour); keep them comparable across sectors. "
            "You get each sector's built-in theme scores, price trend vs Nifty, news mood, revenue growth and "
            "recent headlines from a cached news archive. Correct the theme scores where current news or data "
            "disagree, and say why in one or two plain-English sentences (thesis) plus the main risks. "
            "Also write a 3-4 sentence market_summary of what is going on in the Indian market now.\n\n"
            f"Sectors:\n{json.dumps(sectors, default=str)}"
        )
        return self._ask(prompt, SECTOR_SCHEMA, max_tokens=12000)

    # ---- 4. supplier / customer / parent links for stocks with none on file -------
    def relations(self, stocks: list[dict]) -> dict | None:
        prompt = (
            "For each Indian listed company below, list its most important business links (3 to 6): major "
            "customers, key suppliers, parent or subsidiary companies, partners, close peers, the raw material "
            "that drives its costs, and its main regulator if relevant. Use NSE symbols for Indian listed "
            "companies (other_symbol, is_global false) and plain names for foreign or unlisted ones "
            "(other_symbol empty, is_global true). strength 0.1-1 = how much the other side's news moves this "
            "company. type is from this company's point of view (customer = the other buys from this company). "
            "Only include links you are confident are real; note = one short reason.\n\n"
            f"Companies: {json.dumps(stocks)}"
        )
        return self._ask(prompt, RELATIONS_SCHEMA, max_tokens=12000)
