"""Spot company events in headlines: court cases, regulator action, fraud, disputes, orders, deals.

Each rule: (type, label, regex, severity -1..+1). Positive = good for the company.
"""
from __future__ import annotations

import re

RULES = [
    ("fraud", "Fraud / accounting issue", r"\b(fraud|scam|forensic audit|whistle-?blower|accounting (lapse|irregularit)|siphon)", -0.9),
    ("insolvency", "Insolvency / default", r"\b(insolvency|bankruptcy|default(s|ed)? on|IBC proceedings)", -0.8),
    ("regulator", "Regulator action", r"\b(SEBI (order|notice|bars|bans|penal)|show[- ]cause|penalty|fined|CCI (probe|order|penalty)|probe|investigation|raid(s|ed)?|\bED\b|CBI|tax demand|GST (notice|demand)|income tax (notice|search)|warning letter|import alert|banned)", -0.6),
    ("court_win", "Court / legal win", r"\b(wins? (the )?(case|lawsuit|arbitration|appeal)|court (relief|quashes|dismisses|sets aside)|relief from (court|tribunal)|in (its|their) favou?r|acquitted)", 0.4),
    ("court", "Court case / lawsuit", r"\b(lawsuit|sued|sues|class action|litigation|high court|supreme court|tribunal|NCLT|NCLAT|arbitration|injunction|petition|plea|legal battle|court)\b", -0.4),
    ("dispute", "Dispute between companies", r"\b(dispute|terminat(es|ed) (the )?(contract|agreement|deal)|cancel(s|led) (the )?(order|contract)|stops? supply|supply disruption|walks? out of|breach of contract)", -0.5),
    ("operations", "Plant / operations problem", r"\b(plant (shut|closure|fire)|fire (at|breaks out)|strike at|lockout|recall(s|ed)?|outage|cyber ?attack|data breach|production halt)", -0.5),
    ("management", "Management exit", r"\b(resigns?|steps? down|quits|auditor resign|CEO exit|CFO exit)", -0.4),
    ("order_win", "Order / tender win", r"\b(wins?|bags?|secures?|receives?|bagged|won|secured) .{0,30}(order|contract|tender|deal)|order (worth|inflow)|L1 bidder|letter of (award|intent)|lowest bidder", 0.6),
    ("deal", "Deal / partnership", r"\b(acquires?|acquisition|merger|partnership|ties? up|tie-up|MoU|joint venture|stake (buy|purchase))", 0.3),
    ("results_up", "Strong results", r"\b(profit (rises|jumps|surges|soars|up)|beats? estimates|record (profit|revenue)|strong (results|quarter))", 0.4),
    ("results_down", "Weak results", r"\b(profit (falls|drops|slumps|declines|down)|net loss|misses? estimates|weak (results|quarter)|revenue (falls|declines))", -0.4),
    ("rating_up", "Upgrade", r"\b(upgrades?|upgraded|raises? target|outperform rating|buy rating)", 0.4),
    ("rating_down", "Downgrade", r"\b(downgrades?|downgraded|cuts? target|underperform rating|sell rating)", -0.4),
]
_C = [(t, l, re.compile(p, re.I), s) for t, l, p, s in RULES]


def detect(text: str) -> list[dict]:
    """All events found in a headline (a court win suppresses the generic court rule)."""
    out, seen = [], set()
    for t, l, rx, s in _C:
        if rx.search(text):
            if t == "court" and "court_win" in seen:
                continue
            seen.add(t)
            out.append({"type": t, "label": l, "severity": s})
    return out


LEGAL_QUERY = "court OR lawsuit OR SEBI OR NCLT OR penalty OR probe OR dispute OR order OR tender"
