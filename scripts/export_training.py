"""Export your own history as training data for fine-tuning a local model (optional, heavy).

    .venv/bin/python scripts/export_training.py

Writes three files to data/training/ (chat format, one example per line, works with mlx-lm LoRA,
Unsloth, LLaMA-Factory and most fine-tuning tools):

1. trades.jsonl  - every closed trade: what the app saw at entry -> what actually happened and the lesson.
2. news.jsonl    - archived headlines -> the app's verdict (mood, trust, pump / fear / fake flags).
3. options.jsonl - option contracts -> the option maths calculated by the app (teaches the vocabulary;
                   the app still does the arithmetic in code).

Nothing is trained by this script. Fine-tuning a 4B model on an 8 GB M1 takes hours and needs a few
thousand good examples to beat what the app already does with memory (trader/ai/memory.py) and the playbook.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trader.config import ROOT  # noqa: E402

SYS = "You are the trading assistant of one Indian retail trader's app. Answer in short numbered points."


def ex(user: str, assistant: str) -> str:
    return json.dumps({"messages": [{"role": "system", "content": SYS}, {"role": "user", "content": user},
                                    {"role": "assistant", "content": assistant}]}, ensure_ascii=False)


def trades(out: Path) -> int:
    try:
        raw = json.loads((ROOT / "data" / "trades" / "trades.json").read_text()).get("trades") or []
    except Exception:
        return 0
    n = 0
    with out.open("w") as f:
        for t in raw:
            if t.get("state") != "CLOSED" or t.get("pnl") is None:
                continue
            sig = t.get("signal") or {}
            est = sig.get("est") or {}
            seen = {"symbol": t.get("symbol"), "kind": t.get("kind"), "side": t.get("side"), "time": str(t.get("created"))[:16],
                    "signal": sig.get("action"), "confidence": sig.get("confidence"), "win_chance": est.get("win_prob"),
                    "profit_at_target_1lot": est.get("profit_at_target"), "loss_at_stop_1lot": est.get("loss_at_stop"),
                    "drivers": [(d.get("label"), d.get("note")) for d in est.get("drivers") or []],
                    "entry": t.get("entry_price"), "target": t.get("target"), "stop": t.get("soft_stop")}
            log = [x.get("msg", "") for x in t.get("log") or []]
            exit_msg = next((m for m in reversed(log) if "xit" in m), "")
            pnl = float(t.get("pnl") or 0)
            verdict = "TAKE IT" if pnl > 0 else "SKIP IT"
            ans = (f"1. Verdict in hindsight: {verdict}.\n2. Result: {'+' if pnl >= 0 else '-'}₹{abs(pnl):,.0f} "
                   f"({t.get('pnl_pct')}%).\n3. How it ended: {exit_msg[:200] or 'closed'}.")
            f.write(ex("Should I take this trade? What the app saw at entry:\n" + json.dumps(seen, default=str), ans) + "\n")
            n += 1
    return n


def news(out: Path, months: int = 6, max_items: int = 8000) -> int:
    d = ROOT / "data" / "news_archive"
    n = 0
    with out.open("w") as f:
        for p in reversed(sorted(d.glob("*.jsonl"))[-months:] if d.exists() else []):   # newest month first
            for line in p.read_text().splitlines():
                try:
                    a = json.loads(line)
                except Exception:
                    continue
                if not a.get("title"):
                    continue
                s = float(a.get("sentiment") or 0)
                mood = "positive" if s > 0.15 else "negative" if s < -0.15 else "neutral"
                flags = a.get("flags") or []
                ans = (f"1. Mood: {mood} ({s:+.2f}).\n2. Source trust: {a.get('trust')} ({a.get('source')}).\n"
                       f"3. Flags: {', '.join(map(str, flags)) or 'none'}.\n4. Stocks: {', '.join(a.get('symbols') or []) or 'market-wide'}.")
                if n >= max_items:
                    return n
                f.write(ex(f"Read this headline. Is it real news, and is it good or bad for the stocks named?\n"
                           f"Headline: {a['title']}\nSource: {a.get('source')}", ans) + "\n")
                n += 1
    return n


def options(out: Path) -> int:
    from trader.strategy import optcalc
    p = ROOT / "data" / "output" / "signals_latest.json"
    try:
        recs = json.loads(p.read_text()).get("recommendations") or {}
    except Exception:
        return 0
    n = 0
    with out.open("w") as f:
        for cat in ("index_options_buy", "index_options_sell", "options_buy", "options_sell",
                    "commodity_options_buy", "commodity_options_sell"):
            for r in recs.get(cat) or []:
                od = r.get("order") or {}
                spot, prem = r.get("price"), r.get("premium") or r.get("entry")
                m = optcalc.analyse(od.get("symbol", ""), prem, spot, None, lot=od.get("lot"))
                if not m:
                    continue
                q = f"Explain the option {od.get('symbol')} at premium {prem} with the underlying at {spot}."
                a = "\n".join(f"{i}. {k.replace('_', ' ')}: {v}" for i, (k, v) in enumerate(m.items(), 1) if k != "note")
                f.write(ex(q, a) + "\n")
                n += 1
    return n


def main() -> int:
    out = ROOT / "data" / "training"
    out.mkdir(parents=True, exist_ok=True)
    print(f"1. trades.jsonl : {trades(out / 'trades.jsonl')} examples")
    print(f"2. news.jsonl   : {news(out / 'news.jsonl')} examples")
    print(f"3. options.jsonl: {options(out / 'options.jsonl')} examples")
    print(f"Saved in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
