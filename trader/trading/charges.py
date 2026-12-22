"""Trading charges and taxes in India (Angel One), per trade and per day.

Rates (checked Dec 2026; STT on F&O raised from 1 Apr 2026 in Budget 2026). All editable in
config/settings.yaml under `charges:` if Angel One or the government changes them.

  segment          brokerage / order        STT / CTT                exchange txn       stamp (buy)
  equity_intraday  Rs 20 or 0.1% (lower)    0.025% sell              0.00297%           0.003%
  equity_delivery  Rs 20 or 0.1% (lower)    0.1% buy + sell          0.00297%           0.015%  + DP Rs 20 on sell
  futures          Rs 20                    0.05% sell               0.00173%           0.002%
  options          Rs 20                    0.15% of premium, sell   0.03503% premium   0.003%
  bse_futures      Rs 20                    0.05% sell               0                  0.002%   (Sensex, Bankex on BFO)
  bse_options      Rs 20                    0.15% of premium, sell   0.0325% premium    0.003%
  mcx_futures      Rs 20                    0.01% sell (CTT)         0.0021%            0.002%
  mcx_options      Rs 20                    0.05% sell (CTT)         0.0418%            0.003%
  SEBI fee 0.0001% (Rs 10 / crore) on all.  GST 18% on brokerage + exchange txn + SEBI fee (+ DP).

Income tax: intraday equity is speculative business income, F&O and MCX are non-speculative business income.
Both are taxed at your slab rate (set `tax.income_tax_pct`, default 30% + 4% cess). Real income tax is worked
out for the whole year (losses offset profits), so the daily figure is an ESTIMATE to keep aside.
"""
from __future__ import annotations

PCT = 0.01

RATES = {
    "equity_intraday": {"brok_pct": 0.1, "brok_cap": 20, "stt_buy": 0, "stt_sell": 0.025, "txn": 0.00297, "stamp": 0.003, "dp": 0},
    "equity_delivery": {"brok_pct": 0.1, "brok_cap": 20, "stt_buy": 0.1, "stt_sell": 0.1, "txn": 0.00297, "stamp": 0.015, "dp": 20},
    "futures": {"brok_pct": None, "brok_cap": 20, "stt_buy": 0, "stt_sell": 0.05, "txn": 0.00173, "stamp": 0.002, "dp": 0},
    "options": {"brok_pct": None, "brok_cap": 20, "stt_buy": 0, "stt_sell": 0.15, "txn": 0.03503, "stamp": 0.003, "dp": 0},
    "bse_futures": {"brok_pct": None, "brok_cap": 20, "stt_buy": 0, "stt_sell": 0.05, "txn": 0.0, "stamp": 0.002, "dp": 0},
    "bse_options": {"brok_pct": None, "brok_cap": 20, "stt_buy": 0, "stt_sell": 0.15, "txn": 0.0325, "stamp": 0.003, "dp": 0},
    "mcx_futures": {"brok_pct": None, "brok_cap": 20, "stt_buy": 0, "stt_sell": 0.01, "txn": 0.0021, "stamp": 0.002, "dp": 0},
    "mcx_options": {"brok_pct": None, "brok_cap": 20, "stt_buy": 0, "stt_sell": 0.05, "txn": 0.0418, "stamp": 0.003, "dp": 0},
}
SEBI_PCT, GST_PCT = 0.0001, 18.0
NAMES = {"brokerage": "Brokerage", "stt": "STT / CTT", "exchange": "Exchange charges", "sebi": "SEBI fee",
         "stamp": "Stamp duty", "gst": "GST (18%)", "dp": "DP charge"}


def segment(kind: str, product: str | None, exchange: str | None) -> str:
    if exchange == "MCX":
        return "mcx_options" if kind.startswith("option") else "mcx_futures"
    if kind in ("option_buy", "option_sell"):
        return "bse_options" if exchange == "BFO" else "options"
    if kind == "future":
        return "bse_futures" if exchange == "BFO" else "futures"
    return "equity_delivery" if (product or "").upper() in ("DELIVERY", "CNC") else "equity_intraday"


def rates_for(seg: str, overrides: dict | None = None) -> dict:
    r = dict(RATES[seg])
    r.update((overrides or {}).get(seg) or {})
    return r


def compute(kind: str, product: str | None, exchange: str | None, side: str, qty: float,
            entry: float, exit_price: float, overrides: dict | None = None) -> dict:
    """Charges for a full round trip (entry + exit). For an open trade pass the live price as exit_price."""
    seg = segment(kind, product, exchange)
    r = rates_for(seg, overrides)
    buy_v, sell_v = (entry * qty, exit_price * qty) if side == "BUY" else (exit_price * qty, entry * qty)

    def brok(v):
        cap = float(r["brok_cap"])
        return min(cap, v * float(r["brok_pct"]) * PCT) if r.get("brok_pct") else cap

    b = brok(buy_v) + brok(sell_v)
    stt = buy_v * r["stt_buy"] * PCT + sell_v * r["stt_sell"] * PCT
    txn = (buy_v + sell_v) * r["txn"] * PCT
    sebi = (buy_v + sell_v) * SEBI_PCT * PCT
    stamp = buy_v * r["stamp"] * PCT
    dp = float(r.get("dp") or 0)
    gst = (b + txn + sebi + dp) * GST_PCT * PCT
    parts = {"brokerage": b, "stt": stt, "exchange": txn, "sebi": sebi, "stamp": stamp, "gst": gst, "dp": dp}
    parts = {k: round(v, 2) for k, v in parts.items()}
    return {"segment": seg, **parts, "total": round(sum(parts.values()), 2)}


def income_tax(net: float, tax_cfg: dict | None = None) -> float:
    """Estimated income tax on a positive net profit at your slab rate (+ cess)."""
    c = tax_cfg or {}
    rate = float(c.get("income_tax_pct", 30)) * (1 + float(c.get("cess_pct", 4)) / 100)
    return round(max(0.0, net) * rate / 100, 2)
