"""Simple finance word-list sentiment. Swap for an AI model later via the same function."""
from __future__ import annotations

import re

POSITIVE = {
    "surge": 1, "surges": 1, "soar": 1, "soars": 1, "jump": 0.8, "jumps": 0.8, "rally": 0.8, "rallies": 0.8,
    "gain": 0.5, "gains": 0.5, "rise": 0.5, "rises": 0.5, "climbs": 0.6, "record high": 1, "all-time high": 1,
    "beats": 0.8, "beat estimates": 1, "upgrade": 1, "upgrades": 1, "outperform": 0.8, "buy rating": 1,
    "profit rises": 1, "profit jumps": 1, "net profit up": 1, "strong results": 1, "order win": 1,
    "bags order": 1, "wins order": 1, "contract": 0.3, "expansion": 0.5, "approval": 0.6, "approves": 0.4,
    "dividend": 0.4, "buyback": 0.8, "bullish": 0.8, "positive": 0.4, "recovers": 0.5, "rebound": 0.6,
    "rate cut": 0.6, "inflows": 0.5, "stake buy": 0.6, "acquires": 0.4, "partnership": 0.4, "growth": 0.4,
    "raises guidance": 1, "raises outlook": 1, "beats": 0.8, "order inflow": 0.6,
}
NEGATIVE = {
    "fall": 0.5, "falls": 0.5, "drop": 0.5, "drops": 0.5, "slump": 1, "slumps": 1, "plunge": 1, "plunges": 1,
    "crash": 1, "tumble": 0.9, "tumbles": 0.9, "slides": 0.6, "decline": 0.5, "declines": 0.5, "loss": 0.7,
    "losses": 0.7, "net loss": 1, "profit falls": 1, "misses": 0.8, "miss estimates": 1, "downgrade": 1,
    "downgrades": 1, "underperform": 0.8, "sell rating": 1, "probe": 0.9, "fraud": 1, "penalty": 0.8,
    "fine": 0.4, "raid": 1, "ban": 0.8, "lawsuit": 0.7, "default": 1, "resigns": 0.6, "bearish": 0.8,
    "weak": 0.5, "outflows": 0.5, "rate hike": 0.6, "war": 0.6, "tariff": 0.5, "sanctions": 0.6,
    "recession": 0.8, "selloff": 0.9, "sell-off": 0.9, "pledge": 0.5, "stake sale": 0.5, "block deal": 0.2,
    "sebi notice": 1, "show cause": 0.8, "insolvency": 1,
    "cuts outlook": 1, "cuts guidance": 1, "lowers guidance": 1, "weak guidance": 0.8, "slash": 0.6,
    "lawsuit": 0.7, "sued": 0.7, "court": 0.2, "warning letter": 1, "import alert": 1, "recall": 0.6,
}


def score_text(text: str) -> float:
    t = " " + re.sub(r"\s+", " ", text.lower()) + " "
    pos = sum(w for k, w in POSITIVE.items() if f" {k}" in t)
    neg = sum(w for k, w in NEGATIVE.items() if f" {k}" in t)
    if pos == neg == 0:
        return 0.0
    return max(-1.0, min(1.0, (pos - neg) / max(pos + neg, 1.5)))
