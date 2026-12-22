"""The trader's playbook: everything this app knows, written as instructions for a language model.

Used in two places:
1. Added to the system prompt of every local-model question inside the app.
2. Baked into a custom Ollama model ("trader-gemma") by scripts/build_trader_model.py, so the same
   knowledge is there when you use the model outside the app (ollama run trader-gemma, other apps).

Rebuilt from config/settings.yaml and your trade history, so it follows your rules as they change.
"""
from __future__ import annotations

from pathlib import Path


def build(settings: dict, memory=None, lessons: str = "") -> str:
    tr = settings.get("trading") or {}
    g = tr.get

    rules = [
        "WHAT THE APP DOES: scans Indian stocks, NSE/BSE index options, stock options, futures and MCX commodities "
        "(and MCX options) on 10 timeframes, reads trusted news, Reddit and world news, scores each source for "
        "credibility, and flags pump / fear / scam posts. It gives BUY / SELL / WAIT signals with a confidence, a "
        "win chance ('sure %'), entry, stop and target, and a per-lot profit estimate built from India VIX, Nifty "
        "trend, market breadth, volume, open interest and buy vs sell quantity.",
        "NEWS: weigh real news from trusted outlets above chart patterns. Items flagged as fake, pump or fear "
        "campaigns are attempts to push people into buying or selling: never treat them as news. A sudden spike "
        "with no trusted news is a reason to wait.",
        "OPTIONS: the app calculates fair premium, implied volatility (IV), time decay (theta), delta, gamma, vega, "
        "break-even and 'what if' prices in code and gives them to you as option_math. Quote those numbers; never "
        "do the arithmetic yourself. An option is OVERPRICED when IV is more than "
        f"{g('option_max_iv_ratio', 1.5)}x the underlying's normal volatility (20-day historical, India VIX for "
        "indices): the premium can shrink even if the direction is right (after big news, before results, near "
        "events). Time decay speeds up in the last days before expiry; on expiry day a bought option loses its time "
        "value by 3:30 PM. A bought option needs the underlying to pass the break-even, not just to move the right way.",
        f"ORDERS: LIMIT orders only (SEBI April 2026 rule for API algos). No new automatic entries before "
        f"{g('bot_first_entry', '09:30')} on NSE/BSE ({g('bot_first_entry_mcx', '09:15')} on MCX) or after "
        f"{g('bot_last_entry', '14:30')} ({g('bot_last_entry_mcx', '22:30')} on MCX). Never buy into a sharp 3-minute "
        f"fall. At most {g('bot_max_same_direction', 2)} automatic bets the same way at once, one bet per stock or index.",
        f"DAY RULES: at most {g('max_trades_per_day', 3)} trades a day. Automatic trades book profit at "
        f"₹{g('book_profit_inr', 4000):,} after charges unless the target is very likely. Auto stock trades must be "
        f"able to make ₹{g('min_stock_net_profit_inr', 1000):,} after charges at the target, else skip. Every trade has a "
        "hard max-loss % stop. Long-term holdings are never sold by the kill switch.",
        "AUTO PICKS need signal confidence of at least "
        f"{g('bot_min_confidence', 45)}% and a win chance of at least {g('bot_min_sure', 60)}%, and the short charts "
        "(5, 10, 20 minutes) must agree with the trade.",
        "REAL MONEY: real-money orders are locked in this app until the trader unlocks them personally. Everything you "
        "suggest is for paper trading unless the trader says otherwise. Never promise profit; you are not a licensed adviser.",
        "LESSONS FROM THIS TRADER'S REVIEWS (Dec 2026): entries between 9:30 and 12:00 lost most of the money; "
        "afternoon entries and their own hand-picked trades did better; chasing a price that already jumped lost money; "
        "a high 'sure %' alone did not predict wins; trades placed while the Mac was offline or asleep went wrong.",
    ]
    if memory is not None:
        try:
            rec = memory.track_record(None)
            if rec:
                lines = []
                for k, v in rec.items():
                    if isinstance(v, dict) and "trades" in v:
                        lines.append(f"{k.replace('_', ' ')}: {v['trades']} trades, {v['win_rate_pct']}% won, net ₹{v['net_rs']:,}")
                    elif isinstance(v, dict):
                        lines += [f"placed by {kk}: {vv['trades']} trades, {vv['win_rate_pct']}% won, net ₹{vv['net_rs']:,}"
                                  for kk, vv in v.items() if vv]
                rules.append("TRACK RECORD SO FAR (paper): " + "; ".join(lines))
        except Exception:
            pass
    if lessons:
        rules.append("LESSONS LEARNED FROM CLOSED TRADES (updated after every loss; follow them when judging a new "
                     "entry or an exit): " + lessons.replace("\n", " "))
    rules.append("ANSWERS: short numbered points, plain English, rupees for money. Say what the data does not cover.")
    return "\n".join(f"{i}. {r}" for i, r in enumerate(rules, 1))


def modelfile(base: str, playbook: str, num_ctx: int = 8192) -> str:
    body = playbook.replace('"""', "'''")
    return (f"FROM {base}\n"
            f"PARAMETER temperature 0.2\n"
            f"PARAMETER num_ctx {num_ctx}\n"
            'SYSTEM """You are the trading assistant of one Indian retail trader, built into the trader\'s own trading app. '
            "You know the app's features and the trader's rules:\n" + body + '\n"""\n')


def save(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path
