"""Local AI engine: runs on your Mac, no API credit needed. Four models work together:

1. Main LLM (Ollama, default gemma3:4b)  - reads the whole trade context and decides HOLD / EXIT or
   ENTER_NOW / WAIT / CANCEL with prices and a reason (same questions Claude answers).
2. Second-opinion LLM (Ollama, default llama3.2:3b) - answers the same question independently.
3. FinBERT (ProsusAI/finbert)            - scores every news headline positive / negative / neutral.
4. Chronos-Bolt (amazon/chronos-bolt-small) - forecasts the next hour of prices from the recent 5-minute
   candles, with a likely range (10% / 50% / 90%).

The four "vote"; the final decision, its confidence and a reason that names each model's view are
returned in exactly the shape the trade manager already uses for Claude, so Claude buy / SL / exit,
Auto Trade and the signal review all work with either engine.

Any model that is not installed is skipped (the others still vote). On an 8 GB Mac the LLMs take
turns (Ollama loads one at a time); FinBERT and Chronos are small and stay in memory.
"""
from __future__ import annotations

import json
import re
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

import requests

from trader.ai.analyst import SYSTEM, WATCH_SCHEMA, Analyst

IST = timezone(timedelta(hours=5, minutes=30))


def _limit_threads(cfg: dict) -> None:
    """Keep FinBERT / Chronos to a couple of CPU cores so the Mac stays usable."""
    try:
        import torch
        torch.set_num_threads(int(cfg.get("cpu_threads", 2)))
    except Exception:
        pass


class LocalModels:
    """FinBERT + Chronos, loaded lazily (they need torch; skipped with a clear note if it is missing)."""

    def __init__(self, cfg: dict, log=print):
        self.cfg = cfg
        self.log = log
        self.lock = threading.Lock()
        self._finbert = None
        self._chronos = None
        self.errors: dict[str, str] = {}

    # ---- FinBERT: news sentiment -------------------------------------------------------
    def finbert(self):
        if self._finbert is None and "finbert" not in self.errors:
            with self.lock:
                try:
                    _limit_threads(self.cfg)
                    from transformers import pipeline
                    self._finbert = pipeline("text-classification", model=self.cfg.get("finbert", "ProsusAI/finbert"),
                                             top_k=None, truncation=True)
                except Exception as e:                     # not installed / no download
                    self.errors["finbert"] = f"FinBERT not available: {str(e)[:120]}"
        return self._finbert

    def news_sentiment(self, titles: list[str]) -> dict | None:
        titles = [t for t in titles if t][:20]
        fb = self.finbert() if titles else None
        if not fb:
            return None
        scores = []
        for res in fb(titles):
            d = {x["label"].lower(): x["score"] for x in res}
            scores.append(round(d.get("positive", 0) - d.get("negative", 0), 3))
        avg = sum(scores) / len(scores)
        return {"model": "FinBERT", "headlines": len(scores), "mood": round(avg, 3),
                "per_headline": list(zip(titles, scores))[:8],
                "view": "positive" if avg > 0.15 else "negative" if avg < -0.15 else "neutral"}

    # ---- Chronos: price forecast ---------------------------------------------------------
    def chronos(self):
        if self._chronos is None and "chronos" not in self.errors:
            with self.lock:
                try:
                    _limit_threads(self.cfg)
                    import torch
                    from chronos import BaseChronosPipeline
                    dev = "mps" if torch.backends.mps.is_available() else "cpu"
                    self._chronos = BaseChronosPipeline.from_pretrained(
                        self.cfg.get("chronos", "amazon/chronos-bolt-small"), device_map=dev, torch_dtype=torch.float32)
                except Exception as e:
                    self.errors["chronos"] = f"Chronos not available: {str(e)[:120]}"
        return self._chronos

    def forecast(self, closes: list[float], steps: int = 12) -> dict | None:
        """Next `steps` bars (12 x 5 min = 1 hour): 10% / 50% / 90% levels at the end of the horizon."""
        if len(closes) < 30:
            return None
        pipe = self.chronos()
        if not pipe:
            return None
        try:
            return self._forecast(pipe, closes, steps)
        except Exception as e:
            self.errors["chronos_run"] = f"Chronos forecast failed: {str(e)[:120]}"
            return None

    def _forecast(self, pipe, closes: list[float], steps: int) -> dict:
        import torch
        # first argument by position: chronos-forecasting 1.x calls it `context`, 2.x / 3.x call it `inputs`
        q, _mean = pipe.predict_quantiles(torch.tensor(closes[-512:], dtype=torch.float32),
                                          prediction_length=steps, quantile_levels=[0.1, 0.5, 0.9])
        if isinstance(q, (list, tuple)):
            q = q[0]
        while getattr(q, "ndim", 2) > 2:                 # (batch, [variates,] steps, quantiles) -> (steps, quantiles)
            q = q[0]
        lo, mid, hi = (float(x) for x in q[-1].tolist())
        last = closes[-1]
        return {"model": "Chronos-Bolt", "horizon": f"{steps * 5} min", "last": last, "low_10": round(lo, 2),
                "median": round(mid, 2), "high_90": round(hi, 2), "median_move_pct": round((mid - last) / last * 100, 2)}

    def status(self) -> dict:
        return {"finbert": "loaded" if self._finbert else self.errors.get("finbert", "loads on first use"),
                "chronos": "loaded" if self._chronos else self.errors.get("chronos", "loads on first use")}



# ---- Ollama: find it and start it when the dashboard needs it -----------------------------
OLLAMA_APP = "/Applications/Ollama.app"
OLLAMA_BINS = ("/opt/homebrew/bin/ollama", "/usr/local/bin/ollama", "/Applications/Ollama.app/Contents/Resources/ollama")
FIX_INSTALL = "In Terminal run ./scripts/install_local_ai.sh once (installs Ollama + the models), then pick Engine: Local again."


def loose_json(text: str):
    """Parse a small model's JSON answer, repairing the usual faults (22 Dec: llama3.2 'Unterminated string'):
    text around the object, an answer cut off mid-string by the token limit, missing closing brackets,
    trailing commas."""
    try:
        return json.loads(text)
    except Exception:
        pass
    s = str(text or "")
    i = s.find("{")
    if i < 0:
        raise ValueError("no JSON object in the answer")
    s = s[i:]
    try:
        return json.loads(s[:s.rfind("}") + 1])
    except Exception:
        pass
    stack, out, inq, esc = [], [], False, False
    for ch in s:
        out.append(ch)
        if inq:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                inq = False
            continue
        if ch == '"':
            inq = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]" and stack:
            stack.pop()
            if not stack:
                break
    fixed = "".join(out)
    if esc:
        fixed = fixed[:-1]
    if inq:
        fixed += '"'
    fixed = re.sub(r",\s*$", "", fixed.rstrip())
    if fixed.endswith(":"):
        fixed += " null"
    fixed += "".join(reversed(stack))
    fixed = re.sub(r",\s*([}\]])", r"\1", fixed)
    return json.loads(fixed)


def find_ollama() -> tuple[str, str] | None:
    """('app', path) for the Mac app, ('cli', path) for the command line server, or None if not installed."""
    if sys.platform == "darwin" and os.path.isdir(OLLAMA_APP):
        return "app", OLLAMA_APP
    p = shutil.which("ollama") or next((b for b in OLLAMA_BINS if os.path.exists(b)), None)
    return ("cli", p) if p else None


def start_ollama(log_dir=None) -> str:
    """Start Ollama in the background. Returns what happened, in words."""
    found = find_ollama()
    if not found:
        return "not installed"
    kind, path = found
    try:
        if kind == "app":
            subprocess.Popen(["open", "-g", "-a", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            out = open(os.path.join(log_dir, "ollama.log"), "ab") if log_dir else subprocess.DEVNULL
            subprocess.Popen([path, "serve"], stdout=out, stderr=out, stdin=subprocess.DEVNULL, start_new_session=True)
        return "starting"
    except Exception as e:
        return f"could not start ({str(e)[:60]})"


class LocalAnalyst(Analyst):
    """Same questions as the Claude analyst, answered by local models (Ollama + FinBERT + Chronos)."""

    def __init__(self, settings: dict, get_client=None, log=print):
        cfg = (settings.get("local_ai") or {})
        self.cfg = cfg
        self.host = cfg.get("ollama_url", "http://localhost:11434").rstrip("/")
        self.log = log
        self.lock = threading.Lock()
        self.model = cfg.get("model", "gemma3:4b")
        self.fast_model = cfg.get("second_model", "llama3.2:3b")
        self.enabled = bool(cfg.get("enabled", True))
        self.has_key = True
        self.paused = False
        self.calls = 0
        self.tokens_in = self.tokens_out = 0
        self.last_error: str | None = None
        self.models = LocalModels(cfg, log)
        self.get_client = get_client
        self._series: dict[str, tuple[float, list[float]]] = {}
        self._have: tuple[float, set] = (0.0, set())
        self.today = {"calls": 0, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0}
        self.last_votes: dict | None = None
        self.auto_start = bool(cfg.get("auto_start_ollama", True))
        self.log_dir = cfg.get("log_dir")
        self._start_at = 0.0
        self.ollama_state = "unknown"
        self.low_power = bool(cfg.get("low_power", True))
        self._llm_lock = threading.Lock()                 # one LLM answer at a time
        self._recent: dict[str, dict] = {}                # symbol -> last watch answer (low-power reuse)

    # ---- what is installed ---------------------------------------------------------------
    def installed(self) -> set:
        if time.time() - self._have[0] < 60:
            return self._have[1]
        try:
            r = requests.get(f"{self.host}/api/tags", timeout=3)
            names = {m["name"] for m in r.json().get("models", [])}
            names |= {n.split(":")[0] + ":latest" for n in names if ":" not in n}
        except Exception:
            names = None
        if names is None:
            names = set()
            self.last_error = self._wake_ollama()
            self._have = (time.time() - 50, names)        # look again in ~10 s while it starts
            return names
        self.ollama_state = "running"
        missing = [m for m in (self.model, self.fast_model) if not (m in names or f"{m}:latest" in names)]
        if self.last_error and self.last_error.startswith(("Ollama", "Starting Ollama", "Model ")):
            self.last_error = None
        if missing and not self.last_error:
            self.last_error = (f"Model {', '.join(missing)} not downloaded yet. {FIX_INSTALL}"
                               if len(missing) == 2 else None)
        self._have = (time.time(), names)
        return names

    def _wake_ollama(self) -> str:
        """Ollama did not answer: start it if it is installed, else say how to install it."""
        if not find_ollama():
            self.ollama_state = "not installed"
            return f"Ollama is not installed on this Mac. {FIX_INSTALL}"
        if not self.auto_start:
            self.ollama_state = "stopped"
            return "Ollama is installed but not running. Open the Ollama app (auto start is off in settings)."
        if time.time() - self._start_at > 60:
            self._start_at = time.time()
            what = start_ollama(self.log_dir)
            self.log(f"Local AI: Ollama was not running, {what}")
            if what.startswith("could not"):
                self.ollama_state = "error"
                return f"Ollama {what}. Open the Ollama app yourself."
        self.ollama_state = "starting"
        return "Starting Ollama on this Mac... (takes a few seconds)"

    def warm_up(self) -> None:
        """Called once at dashboard start when the Local engine is picked: start Ollama early."""
        self._have = (0.0, set())
        threading.Thread(target=self.installed, daemon=True).start()

    def _has(self, model: str) -> bool:
        have = self.installed()
        return model in have or (":" not in model and f"{model}:latest" in have)

    def status(self) -> dict:
        have = self.installed()
        return {"engine": "local", "enabled": self.active, "has_key": True, "paused": self.paused, "model": self.model,
                "fast_model": self.fast_model, "calls": self.calls, "approx_cost_usd": 0.0, "today": self.today,
                "balance_usd": None, "balance_left_usd": None, "daily_budget_usd": 0, "mode": "normal",
                "topup_url": "", "last_error": self.last_error,
                "models": {"main LLM": f"{self.model} ({'ready' if self._has(self.model) else 'not installed'})",
                           "second LLM": f"{self.fast_model} ({'ready' if self._has(self.fast_model) else 'not installed'})",
                           "ollama": self.ollama_state, **self.models.status()},
                "last_votes": self.last_votes}

    def set_balance(self, usd=None, daily_budget=None) -> dict:
        return self.status()

    def budget_mode(self) -> str:
        return "normal"

    # ---- one LLM call through Ollama -------------------------------------------------------
    def _llm(self, model: str, prompt: str, schema: dict, max_tokens: int = 1200) -> dict | None:
        if not self._has(model):
            return None
        # low power: the second LLM is unloaded right after its answer, so only one model sits in memory
        keep = 0 if (self.low_power and model == self.fast_model and model != self.model) else self.cfg.get("keep_alive", "3m")
        try:
            with self._llm_lock:
                r = requests.post(f"{self.host}/api/chat", timeout=float(self.cfg.get("timeout_s", 120)), json={
                    "model": model, "stream": False, "format": schema, "keep_alive": keep,
                    "options": {"temperature": 0.2, "num_ctx": int(self.cfg.get("num_ctx", 4096)), "num_predict": max_tokens},
                    "messages": [{"role": "system", "content": SYSTEM + self._playbook(trade=True) + " Answer only with the JSON asked for."},
                                 {"role": "user", "content": prompt}]})
                j = r.json()
                if "error" in j:
                    self.last_error = f"{model}: {j['error'][:120]}"
                    return None
                self.calls += 1
                self.today["calls"] += 1
                self.today["tokens_in"] += j.get("prompt_eval_count", 0)
                self.today["tokens_out"] += j.get("eval_count", 0)
                self.last_error = None
                return loose_json(j["message"]["content"])
        except Exception as e:
            self.last_error = f"{model}: {str(e)[:120]}"
            return None

    def _ask(self, prompt: str, schema: dict, max_tokens: int = 8000, priority: str = "normal",
             fast: bool = False) -> dict | None:
        if not self.active:
            return None
        return self._llm(self.model, prompt, schema, min(max_tokens, 2500)) or \
            (self._llm(self.fast_model, prompt, schema, min(max_tokens, 1500)) if self.fast_model != self.model else None)

    # ---- inputs from FinBERT and Chronos ----------------------------------------------------
    def _closes(self, trade: dict) -> list[float]:
        key = f"{trade.get('exchange')}:{trade.get('token')}"
        hit = self._series.get(key)
        if hit and time.time() - hit[0] < 300:
            return hit[1]
        closes: list[float] = []
        c = self.get_client() if self.get_client else None
        if c and trade.get("token"):
            try:
                now = datetime.now(IST)
                rows = c.candles(trade.get("exchange") or "NSE", str(trade["token"]), "FIVE_MINUTE", now - timedelta(days=4), now)
                closes = [float(r[4]) for r in rows or [] if r and r[4]]
            except Exception as e:
                self.last_error = f"candles: {str(e)[:80]}"
        self._series[key] = (time.time(), closes)
        return closes

    def _signals(self, trade: dict, context: dict) -> dict:
        news = context.get("news") or {}
        titles = [n[0] for n in (news.get("latest_live") or []) + (news.get("trusted_recent") or []) if n]
        out = {}
        try:
            s = self.models.news_sentiment(titles)
            if s:
                out["news_finbert"] = s
        except Exception as e:
            self.models.errors["finbert"] = str(e)[:120]
        try:
            f = self.models.forecast(self._closes(trade))
            if f:
                out["forecast_chronos"] = f
        except Exception as e:
            self.models.errors["chronos"] = str(e)[:120]
        return out

    @staticmethod
    def _direction(trade: dict) -> int:
        """Which way the UNDERLYING must move for this trade to win (news is about the underlying)."""
        sym, kind = str(trade.get("symbol", "")), trade.get("kind", "")
        if kind == "option_buy":
            return -1 if sym.endswith("PE") else 1
        if kind == "option_sell":
            return 1 if sym.endswith("PE") else -1
        return 1 if trade.get("side") == "BUY" else -1

    # ---- HOLD / EXIT: four votes --------------------------------------------------------------
    def watch(self, trade: dict, context: dict, fast: bool = False) -> dict | None:
        if not self.active:
            return None
        # low power: reuse the last answer for this trade for a few minutes (urgent checks still run)
        key = str(trade.get("id") or trade.get("symbol"))
        last = self._recent.get(key)
        urgent = str(context.get("why_asking", "")).upper() in ("TARGET REACHED", "NEWS AGAINST A FRESH ENTRY", "BREAKING NEWS",
                                                                 "ESTIMATE TURNED AGAINST THE TRADE")
        if self.low_power and last and not urgent and time.time() - last["at"] < float(self.cfg.get("min_watch_seconds", 180)):
            return last
        sig = self._signals(trade, context)
        ctx = dict(context, local_models=sig)
        main = super().watch(trade, ctx, fast=False)          # main LLM (Analyst.watch -> self._ask)
        second = None
        # low power: the second LLM is asked only to confirm an EXIT (saves loading a second model each time)
        want_second = not self.low_power or (main or {}).get("decision") == "EXIT"
        if not fast and self.fast_model != self.model and want_second:
            second = self._llm(self.fast_model, "Second opinion. " + self._watch_prompt(trade, ctx), WATCH_SCHEMA, 800)
        d = self._direction(trade)
        votes = {}
        if main:
            votes[f"{self.model}"] = (main["decision"], main.get("confidence", 50), main.get("reason", ""))
        if second:
            votes[f"{self.fast_model}"] = (second["decision"], second.get("confidence", 50), second.get("reason", ""))
        f = sig.get("forecast_chronos")
        if f:
            pd_ = 1 if trade.get("side") == "BUY" else -1      # the forecast is of the traded contract itself
            against = f["median_move_pct"] * pd_ < -0.3        # the likely path is against the position
            votes["Chronos"] = ("EXIT" if against else "HOLD", 65,
                                f"next {f['horizon']}: median {f['median']} ({f['median_move_pct']:+.2f}%), range {f['low_10']}–{f['high_90']}")
        s = sig.get("news_finbert")
        if s:
            votes["FinBERT"] = ("EXIT" if s["mood"] * (1 if d > 0 else -1) <= -0.3 else "HOLD", 60,
                                f"news mood {s['mood']:+.2f} over {s['headlines']} headlines ({s['view']})")
        if not votes:
            return None
        exits = [k for k, v in votes.items() if v[0] == "EXIT"]
        llm_exit = any(k in exits for k in (self.model, self.fast_model))
        decision = "EXIT" if (len(exits) * 2 > len(votes)) or (llm_exit and len(exits) >= 2) else "HOLD"
        agree = sum(1 for v in votes.values() if v[0] == decision)
        conf = round(agree / len(votes) * 100 * 0.7 + (main or {}).get("confidence", 50) * 0.3)
        reason = f"Local models {agree}/{len(votes)} say {decision}. " + " | ".join(f"{k}: {v[0]} ({v[2][:140]})" for k, v in votes.items())
        self.last_votes = {"at": time.time(), "symbol": trade.get("symbol"), "decision": decision, "votes": votes}
        out = {"decision": decision, "confidence": conf, "reason": reason,
               "estimate_view": (main or {}).get("estimate_view", ""), "engine": "local", "at": time.time()}
        self._recent[key] = out
        return out

    def _watch_prompt(self, trade: dict, ctx: dict) -> str:
        return ("Decide HOLD or EXIT for this open trade now. Use the news, the chart, the market, the estimate and the "
                "local_models block (FinBERT news mood, Chronos price forecast). Reason in one or two sentences.\n"
                f"Trade: {json.dumps({k: trade.get(k) for k in ('symbol', 'side', 'entry_price', 'ltp', 'pnl_pct', 'max_loss_pct', 'soft_stop', 'target', 'kind')}, default=str)}\n"
                f"Context: {json.dumps(ctx, default=str)[:12000]}")

    # ---- ENTER_NOW / WAIT / CANCEL ----------------------------------------------------------------
    def entry(self, trade: dict, context: dict) -> dict | None:
        if not self.active:
            return None
        sig = self._signals(trade, context)
        main = super().entry(trade, dict(context, local_models=sig))
        if not main:
            return None
        d = self._direction(trade)
        notes, veto = [], False
        f = sig.get("forecast_chronos")
        if f:
            notes.append(f"Chronos next {f['horizon']}: {f['median_move_pct']:+.2f}% (range {f['low_10']}–{f['high_90']})")
            veto |= f["median_move_pct"] * (1 if trade.get("side") == "BUY" else -1) < -0.4
        s = sig.get("news_finbert")
        if s:
            notes.append(f"FinBERT news mood {s['mood']:+.2f}")
            veto |= s["mood"] * (1 if d > 0 else -1) <= -0.4
        if veto and main.get("decision") == "ENTER_NOW":
            main = dict(main, decision="WAIT", confidence=min(main.get("confidence", 50), 55),
                        reason=main.get("reason", "") + " Held back: the forecast or news model disagrees.")
        main["reason"] = (main.get("reason", "") + (" | " + "; ".join(notes) if notes else ""))[:600]
        self.last_votes = {"at": time.time(), "symbol": trade.get("symbol"), "decision": main.get("decision"), "notes": notes}
        return main | {"engine": "local", "at": time.time()}

    def loss_review(self, facts: dict) -> dict | None:
        """22 Dec (Antony): the local AI studies each losing trade and writes why it lost and what to do next time.
        The lesson is saved in data/market.db and added to the playbook for future entry and exit checks."""
        if not self.active:
            return None
        schema = {"type": "object", "properties": {"why": {"type": "string"}, "lesson": {"type": "string"}},
                  "required": ["why", "lesson"]}
        prompt = ("A paper trade lost money. Facts measured by the app (trust them, do not invent numbers):\n"
                  + json.dumps(facts, default=str)[:3500]
                  + "\n\nsetup: idx = Nifty 50, und = the stock/index behind the option; move30 = % change in the last 30 "
                  "minutes; off_low / off_high = % away from today's low / high; dir = 'down' means the trade wins if it falls. "
                  "pnl_pct_each_minute is the trade's own P&L % once a minute.\n"
                  "Answer in JSON: why = 1-2 short sentences on the main reason it lost (direction, timing, chasing, a "
                  "reversal, thin book, cheap option, re-entry after a loss...). lesson = ONE rule to follow next time, "
                  "under 25 words, concrete (e.g. 'do not buy puts once Nifty has bounced 0.3% off its low').")
        r = self._ask(prompt, schema, max_tokens=500)
        if not r or not r.get("lesson"):
            return None
        return {"why": str(r.get("why", ""))[:500], "lesson": str(r["lesson"])[:300]}

    def _playbook(self, trade: bool = False) -> str:
        """The app's rules and lessons (trader/ai/playbook.py), set by the dashboard at start-up."""
        pb = getattr(self, "playbook", "") or ""
        if not pb or (trade and not self.cfg.get("playbook_in_trades", True)):
            return ""
        return "\n\nTHE TRADER'S PLAYBOOK:\n" + pb

    # ---- Ask box: plain-English questions about your data ----------------------------------------
    def chat(self, question: str, context: dict, history: list | None = None) -> dict:
        """Free-text answer from the main local LLM, with the app's data (and memory) pasted in.
        Works whichever engine the top bar uses, so the Claude engine can stay for trades."""
        if not self._has(self.model):
            self._wake_ollama()
            if not self._has(self.model):
                fix = FIX_INSTALL if self.ollama_state in ("not installed", "error") else "Ollama is starting: ask again in 20 seconds."
                return {"answer": "", "error": f"Local model {self.model} is not ready ({self.ollama_state}). {fix}"}
        sysmsg = (SYSTEM + " You are the built-in assistant of this trader's dashboard and you run on the trader's own Mac. "
                  "Answer from the DATA block (live signals, open trades, the trader's own past trades, archived news with "
                  "credibility and pump/fear flags, and option maths calculated by the app). Never recalculate option "
                  "numbers yourself: quote option_math. Treat flagged items as manipulation, not news. If the data does "
                  "not cover the question, say so. Answer in short numbered points.")
        msgs = [{"role": "system", "content": sysmsg + self._playbook()}]
        for h in (history or [])[-6:]:
            if h.get("role") in ("user", "assistant") and h.get("content"):
                msgs.append({"role": h["role"], "content": str(h["content"])[:2000]})
        msgs.append({"role": "user", "content": f"DATA: {json.dumps(context, default=str)[:int(self.cfg.get('ask_context_chars', 14000))]}\n\n"
                                                f"QUESTION: {question}"})
        t0 = time.time()
        try:
            with self._llm_lock:
                r = requests.post(f"{self.host}/api/chat", timeout=float(self.cfg.get("ask_timeout_s", 240)), json={
                    "model": self.model, "stream": False, "keep_alive": self.cfg.get("keep_alive", "3m"),
                    "options": {"temperature": 0.3, "num_ctx": int(self.cfg.get("ask_num_ctx", 8192)), "num_predict": 900},
                    "messages": msgs})
                j = r.json()
        except Exception as e:
            return {"answer": "", "error": f"{self.model}: {str(e)[:160]}"}
        if "error" in j:
            return {"answer": "", "error": f"{self.model}: {j['error'][:160]}"}
        self.calls += 1
        self.today["calls"] += 1
        self.today["tokens_in"] += j.get("prompt_eval_count", 0)
        self.today["tokens_out"] += j.get("eval_count", 0)
        return {"answer": (j.get("message") or {}).get("content", "").strip(), "model": self.model,
                "seconds": round(time.time() - t0, 1)}

    # big, slow jobs: keep them on Claude unless you turn them on for the local engine
    def sector_outlook(self, sectors):
        return super().sector_outlook(sectors) if self.cfg.get("sector_outlook") else None

    def relations(self, stocks):
        return super().relations(stocks) if self.cfg.get("relations") else None

    def review(self, rows, market):
        return super().review(rows[:int(self.cfg.get("review_max", 2))], market) if self.cfg.get("review", False) else {}



class AIRouter:
    """The dashboard's AI switch: every call goes to Claude or to the local engine."""

    def __init__(self, claude: Analyst | None, local: LocalAnalyst | None, state_file, log=print):
        self.claude, self.local, self.log = claude, local, log
        self.state_file = state_file
        try:
            self.engine = json.loads(state_file.read_text()).get("engine", "claude")
        except Exception:
            self.engine = "local" if (claude is None or not claude.enabled) and local else "claude"
        if self.engine == "local" and not local:
            self.engine = "claude"
        if self.engine == "local":
            local.warm_up()

    @property
    def current(self):
        return self.local if self.engine == "local" else self.claude

    def set_engine(self, engine: str) -> str:
        if engine not in ("claude", "local") or (engine == "local" and not self.local):
            raise ValueError("Unknown AI engine")
        if engine == "local" and self.claude is not None:
            self.local.paused = self.claude.paused
        elif self.local is not None and self.claude is not None:
            self.claude.paused = self.local.paused
        self.engine = engine
        if engine == "local":
            self.local.warm_up()
        try:
            self.state_file.write_text(json.dumps({"engine": engine}))
        except OSError:
            pass
        self.log(f"AI engine: {engine}")
        return engine

    # pass everything else to the selected engine
    def __getattr__(self, name):
        cur = self.__dict__.get("claude") if self.__dict__.get("engine") != "local" else self.__dict__.get("local")
        if cur is None:
            raise AttributeError(name)
        return getattr(cur, name)

    @property
    def paused(self):
        return self.current.paused if self.current else True

    @paused.setter
    def paused(self, v):
        for a in (self.claude, self.local):
            if a is not None:
                a.paused = v

    @property
    def enabled(self):
        return bool(self.current and self.current.enabled)

    @property
    def active(self):
        return bool(self.current and self.current.active)

    def set_balance(self, usd=None, daily_budget=None):
        if not self.claude:
            raise ValueError("Claude analyst not available")
        return self.claude.set_balance(usd, daily_budget)

    def status(self) -> dict:
        cur = self.current.status() if self.current else {"enabled": False}
        cur["engine"] = self.engine
        cur["engines"] = {"claude": bool(self.claude and self.claude.enabled), "local": bool(self.local)}
        if self.engine == "local" and self.claude:
            c = self.claude.status()
            cur["claude_balance_left_usd"] = c.get("balance_left_usd")
        return cur
