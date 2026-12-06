"""Optional Claude analyst: a second opinion on signals, and hold/exit advice for falling trades.

Turn on by adding ANTHROPIC_API_KEY to .env (or run `ant auth login`). Settings: config/settings.yaml -> ai.
It only advises. It never places orders by itself unless you tick "Let AI exit" on a trade.
"""
from __future__ import annotations

import json
import os
import threading
import time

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
    },
    "required": ["decision", "confidence", "reason"],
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


class Analyst:
    def __init__(self, settings: dict, log=print):
        load_dotenv(ROOT / ".env")
        cfg = settings.get("ai", {}) or {}
        self.model = cfg.get("model", "claude-opus-5-5")
        self.effort = cfg.get("effort", "low")
        self.enabled = bool(cfg.get("enabled", True)) and bool(
            os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN") or cfg.get("use_ant_login"))
        self.log = log
        self.lock = threading.Lock()
        self.calls = 0
        self.tokens_in = 0
        self.tokens_out = 0
        self.last_error: str | None = None
        self._client = None
        self.has_key = self.enabled
        self.paused = False          # switched from the dashboard's top bar

    @property
    def active(self) -> bool:
        return self.enabled and not self.paused

    def status(self) -> dict:
        cost = self.tokens_in / 1e6 * 4 + self.tokens_out / 1e6 * 20   # Opus 5.5 list price, USD
        return {"enabled": self.active, "has_key": self.has_key, "paused": self.paused, "model": self.model, "calls": self.calls,
                "approx_cost_usd": round(cost, 3), "last_error": self.last_error}

    def _ask(self, prompt: str, schema: dict, max_tokens: int = 8000) -> dict | None:
        if not self.active:
            return None
        import anthropic

        if self._client is None:
            self._client = anthropic.Anthropic()
        try:
            resp = self._client.beta.messages.create(
                model=self.model,
                max_tokens=max_tokens,
                system=SYSTEM,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": schema}},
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
            return None
        except anthropic.APIConnectionError:
            self.last_error = "Cannot reach Claude API (network)"
            return None
        with self.lock:
            self.calls += 1
            self.tokens_in += getattr(resp.usage, "input_tokens", 0) or 0
            self.tokens_out += getattr(resp.usage, "output_tokens", 0) or 0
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
    def watch(self, trade: dict, context: dict) -> dict | None:
        prompt = (
            "Decide HOLD or EXIT for this open trade right now. why_asking says what triggered the check: "
            "the price hit the stop-loss, a 15-minute review, or breaking news. Weigh, in this order: real trusted "
            "news about the company and its related companies (suppliers, customers, parents, court cases), what is "
            "happening in the world and the overall market trend, the chart across timeframes, and the crowd "
            "(Reddit chatter; posts flagged as pump or fear campaigns are attempts to push people and are not real "
            "news). Hold through a likely shakeout or manipulation when there's no real bad news. Exit on genuine "
            "negative news, a clear trend break, or when a profitable trade's reason has gone and profit is at risk. "
            "Give a short plain-English reason that names what drove the decision.\n\n"
            f"Trade: {json.dumps({k: trade.get(k) for k in ('symbol', 'side', 'entry_price', 'ltp', 'pnl_pct', 'max_loss_pct', 'soft_stop', 'target', 'kind', 'product')}, default=str)}\n"
            f"Context: {json.dumps(context, default=str)}"
        )
        out = self._ask(prompt, WATCH_SCHEMA, max_tokens=4000)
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
