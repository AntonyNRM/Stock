"""The learning loop: every day the app reviews its own trades and teaches the local model what it found.

Runs by itself after the NSE close (15:45 IST) and after the MCX close (23:35 IST), and on demand from
the Ask AI tab. Each run:

1. Reviews every closed trade (trader/ai/memory.py) and slices the results: who placed it, time of entry,
   up or down bets, kind of trade, sure % band, confidence band, stock / index, how it ended, and whether
   winners gave back profit.
2. Turns clear patterns into LESSONS (only with enough trades, so one lucky day is not a lesson):
   "AVOID" for slices that lose money with a low win rate, "FAVOUR" for slices that keep making money.
3. Saves them to data/ai/lessons.json (with a dated history), and puts them into the playbook that every
   local-model question carries, so the next decision already uses them.
4. Rebuilds the trader-gemma3 model in Ollama with the new playbook (a few seconds, no extra disk).
5. Exports fresh training files (data/training/) and says when there are enough trades for a real
   fine-tune. The fine-tune itself is never started automatically (hours of work on an 8 GB Mac).

The lessons ADVISE the models; they do not change the app's trading rules (config/settings.yaml).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))
OLLAMA_BINS = ("/opt/homebrew/bin/ollama", "/usr/local/bin/ollama", "/Applications/Ollama.app/Contents/Resources/ollama")


def _band(v, edges=(50, 60, 70, 80)) -> str | None:
    if v is None:
        return None
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    lo = 0
    for e in edges:
        if v < e:
            return f"{lo}-{e - 1}%"
        lo = e
    return f"{lo}%+"


def _exit_kind(text: str) -> str:
    t = (text or "").lower()
    for k, words in (("target", ("target",)), ("profit booked", ("book", "profit floor", "break-even")),
                     ("stop / max loss", ("stop", "max loss", "loss")), ("square-off at close", ("square-off", "close")),
                     ("bad news", ("news",)), ("model said exit", ("ai", "claude", "local", "model")),
                     ("time exit", ("time", "minutes")), ("by hand", ("manual", "kill"))):
        if any(w in t for w in words):
            return k
    return "other"


SLICES = {
    "who placed it": lambda r: r["by"],
    "entry time": lambda r: r["band"],
    "bet direction": lambda r: f"betting {r['direction']}",
    "kind of trade": lambda r: r["kind"],
    "sure % at entry": lambda r: _band(r.get("win_prob")),
    "signal confidence": lambda r: _band(r.get("confidence"), (35, 45, 55, 65)),
    "stock / index": lambda r: r["key"],
    "how it ended": lambda r: _exit_kind(r.get("exit")),
    "model that advised": lambda r: r.get("ai_engine") or "no model advice",
    "weekday": lambda r: datetime.strptime(r["day"], "%Y-%m-%d").strftime("%A") if r.get("day") else None,
}


class Learner:
    def __init__(self, root: Path, settings: dict, memory, local=None, log=print, claude=None):
        self.root = Path(root)
        self.settings = settings
        self.cfg = settings.get("learn") or {}
        self.memory = memory
        self.local = local
        self.claude = claude
        self.log = log
        self.dir = self.root / "data" / "ai"
        self.file = self.dir / "lessons.json"
        self.lock = threading.Lock()
        self.state = self._load()

    def _load(self) -> dict:
        try:
            return json.loads(self.file.read_text())
        except Exception:
            return {"runs": [], "lessons": []}

    def _save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=1, default=str))
        tmp.replace(self.file)

    # ---- 1-2. review and lessons ----------------------------------------------------------
    def review(self, trades: list[dict]) -> dict:
        min_n = int(self.cfg.get("min_trades_per_lesson", 6))
        days = int(self.cfg.get("lookback_days", 30))
        since = (datetime.now(IST) - timedelta(days=days)).strftime("%Y-%m-%d")
        rows = [r for r in trades if (r.get("day") or "") >= since]
        if not rows:
            return {"trades": 0, "slices": {}, "lessons": []}
        base_win = sum(r["pnl"] > 0 for r in rows) / len(rows)
        slices: dict[str, list] = {}
        lessons = []
        for name, fn in SLICES.items():
            groups = defaultdict(list)
            for r in rows:
                try:
                    k = fn(r)
                except Exception:
                    k = None
                if k:
                    groups[k].append(r)
            table = []
            for k, g in groups.items():
                net = sum(r["pnl"] for r in g)
                win = sum(r["pnl"] > 0 for r in g) / len(g)
                avg_win = [r["pnl"] for r in g if r["pnl"] > 0]
                avg_loss = [r["pnl"] for r in g if r["pnl"] <= 0]
                item = {"value": k, "trades": len(g), "win_rate_pct": round(win * 100), "net_rs": round(net),
                        "avg_win_rs": round(sum(avg_win) / len(avg_win)) if avg_win else 0,
                        "avg_loss_rs": round(sum(avg_loss) / len(avg_loss)) if avg_loss else 0}
                table.append(item)
                if len(g) < min_n or name in ("how it ended", "weekday"):     # shown in the table, too noisy for a lesson
                    continue
                avg = net / len(g)
                if net < 0 and (win <= base_win - 0.05 or avg < -float(self.cfg.get("lesson_avg_loss_rs", 300))):
                    lessons.append({"type": "AVOID", "slice": name, "value": k, "trades": len(g),
                                    "win_rate_pct": round(win * 100), "net_rs": round(net),
                                    "text": f"AVOID / be stricter: {name} = {k}: {len(g)} trades, {round(win * 100)}% won, net ₹{round(net):,}."})
                elif net > 0 and win >= base_win - 0.05 and avg > float(self.cfg.get("lesson_avg_win_rs", 200)):
                    lessons.append({"type": "FAVOUR", "slice": name, "value": k, "trades": len(g),
                                    "win_rate_pct": round(win * 100), "net_rs": round(net),
                                    "text": f"FAVOUR: {name} = {k}: {len(g)} trades, {round(win * 100)}% won, net ₹{round(net):,}."})
            slices[name] = sorted(table, key=lambda x: x["net_rs"])
        # winners that gave back profit: peak was well above the exit
        gave_back = [r for r in rows if r.get("peak_pct") is not None and r.get("pnl_pct") is not None
                     and float(r["peak_pct"]) >= 10 and float(r["pnl_pct"]) < float(r["peak_pct"]) / 3]
        if len(gave_back) >= max(3, min_n // 2):
            lessons.append({"type": "AVOID", "slice": "giving back profit", "value": "peak ≥10% then exit below a third",
                            "trades": len(gave_back), "net_rs": round(sum(r["pnl"] for r in gave_back)),
                            "text": f"PROTECT PROFIT: {len(gave_back)} trades were up 10%+ and then gave most of it back "
                                    f"(net ₹{round(sum(r['pnl'] for r in gave_back)):,}). Favour EXIT / booking when a "
                                    f"trade is well up and momentum fades."})
        lessons.sort(key=lambda x: (x["type"] != "AVOID", x.get("net_rs", 0) if x["type"] == "AVOID" else -x.get("net_rs", 0)))
        lessons = lessons[:int(self.cfg.get("max_lessons", 12))]
        total = {"trades": len(rows), "win_rate_pct": round(base_win * 100), "net_rs": round(sum(r["pnl"] for r in rows)),
                 "since": since}
        return {"trades": len(rows), "total": total, "slices": slices, "lessons": lessons}

    def lessons_text(self) -> str:
        ls = self.state.get("lessons") or []
        if not ls:
            return ""
        at = self.state.get("at", "")
        tot = self.state.get("total") or {}
        head = (f"LEARNED FROM THE LAST {self.cfg.get('lookback_days', 30)} DAYS OF TRADES (review {at}; "
                f"{tot.get('trades')} trades, {tot.get('win_rate_pct')}% won, net ₹{tot.get('net_rs', 0):,}). "
                "Weigh these when deciding; a trade that matches an AVOID line needs extra reasons:")
        return head + " " + " ".join(f"({i}) {x['text']}" for i, x in enumerate(ls, 1))

    # ---- 3-5. one full run ----------------------------------------------------------------
    def run(self, why: str = "scheduled") -> dict:
        if not self.lock.acquire(blocking=False):
            return {"busy": True}
        try:
            t0 = time.time()
            self.memory.build()
            res = self.review(list(self.memory.trades))
            prev = {(x["slice"], x["value"]) for x in self.state.get("lessons") or []}
            now = {(x["slice"], x["value"]) for x in res["lessons"]}
            run = {"at": datetime.now(IST).strftime("%Y-%m-%d %H:%M"), "why": why, "trades": res["trades"],
                   "total": res.get("total"), "new_lessons": sorted(f"{a}={b}" for a, b in now - prev),
                   "dropped_lessons": sorted(f"{a}={b}" for a, b in prev - now)}
            self.state.update({"at": run["at"], "lessons": res["lessons"], "slices": res["slices"], "total": res.get("total")})
            self.state["runs"] = ([run] + (self.state.get("runs") or []))[:60]
            # playbook for the in-app local model
            from trader.ai import playbook
            pb = playbook.build(self.settings, self.memory, lessons=self.lessons_text())
            for eng in (self.local, self.claude):     # both engines get the same playbook and lessons
                if eng is not None:
                    eng.playbook = pb
            run["model"] = self.rebuild_model(pb) if self.cfg.get("rebuild_model", True) else "off"
            run["training"] = self.export_training() if self.cfg.get("export_training", True) else "off"
            closed = len(self.memory.trades)
            need = int(self.cfg.get("finetune_min_trades", 300))
            run["finetune"] = (f"ready: {closed} closed trades (≥{need}). Ask Claude to set up the LoRA fine-tune (it runs only when you start it)"
                               if closed >= need else f"not yet: {closed} of {need} closed trades needed for a useful fine-tune")
            run["seconds"] = round(time.time() - t0, 1)
            self._save()
            self.log(f"Learning review ({why}): {res['trades']} trades, {len(res['lessons'])} lessons, model {run['model']}")
            return run
        finally:
            self.lock.release()

    def rebuild_model(self, pb: str) -> str:
        from trader.ai import playbook
        lc = self.settings.get("local_ai") or {}
        base = self.cfg.get("base_model") or "gemma3:4b"
        name = self.cfg.get("model_name") or "trader-" + base.split(":")[0].replace(".", "")[:12]
        mf = playbook.save(self.root / "data" / "models" / "Modelfile.trader",
                           playbook.modelfile(base, pb, int(lc.get("ask_num_ctx", 8192))))
        exe = shutil.which("ollama") or next((b for b in OLLAMA_BINS if os.path.exists(b)), None)
        if not exe:
            return "Ollama not installed"
        try:
            r = subprocess.run([exe, "create", name, "-f", str(mf)], capture_output=True, text=True, timeout=180)
        except Exception as e:
            return f"rebuild failed: {str(e)[:80]}"
        return f"{name} rebuilt" if r.returncode == 0 else f"rebuild failed: {(r.stderr or r.stdout)[-120:]}"

    def export_training(self) -> str:
        try:
            import importlib.util
            p = self.root / "scripts" / "export_training.py"
            spec = importlib.util.spec_from_file_location("export_training", p)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            mod.ROOT = self.root
            out = self.root / "data" / "training"
            out.mkdir(parents=True, exist_ok=True)
            return (f"{mod.trades(out / 'trades.jsonl')} trades, {mod.news(out / 'news.jsonl')} headlines, "
                    f"{mod.options(out / 'options.jsonl')} options")
        except Exception as e:
            return f"export failed: {str(e)[:80]}"

    # ---- schedule --------------------------------------------------------------------------
    def due(self, now: datetime | None = None) -> str | None:
        now = now or datetime.now(IST)
        hhmm = now.strftime("%H:%M")
        last = str(self.state.get("at") or "")
        for t in self.cfg.get("times", ["15:45", "23:35"]):
            slot = now.strftime("%Y-%m-%d ") + t
            if hhmm >= t and last < slot:
                return f"after {t}"
        if not last:
            return "first run"
        return None

    def loop(self) -> None:
        time.sleep(float(self.cfg.get("start_delay_s", 90)))
        while True:
            try:
                why = self.due()
                if why:
                    self.run(why)
            except Exception as e:
                self.log(f"learning review failed: {e}")
            time.sleep(300)

    def snapshot(self) -> dict:
        return {"at": self.state.get("at"), "total": self.state.get("total"), "lessons": self.state.get("lessons") or [],
                "runs": (self.state.get("runs") or [])[:10], "slices": self.state.get("slices") or {}}
