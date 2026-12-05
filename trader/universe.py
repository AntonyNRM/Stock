"""What we analyse: Nifty 50 stocks, main indices, MCX commodities, and their F&O contracts."""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from datetime import date, datetime

import requests

from trader.data.instruments import find

NIFTY50_CSV = "https://archives.nseindia.com/content/indices/ind_nifty50list.csv"

# Fallback if NSE's list can't be downloaded. Symbols missing from Angel's master are skipped.
NIFTY50_FALLBACK = [
    "ADANIENT", "ADANIPORTS", "APOLLOHOSP", "ASIANPAINT", "AXISBANK", "BAJAJ-AUTO", "BAJFINANCE",
    "BAJAJFINSV", "BEL", "BHARTIARTL", "CIPLA", "COALINDIA", "DRREDDY", "EICHERMOT", "ETERNAL",
    "GRASIM", "HCLTECH", "HDFCBANK", "HDFCLIFE", "HINDALCO", "HINDUNILVR", "ICICIBANK", "INDIGO",
    "INFY", "ITC", "JIOFIN", "JSWSTEEL", "KOTAKBANK", "LT", "M&M", "MARUTI", "MAXHEALTH",
    "NESTLEIND", "NTPC", "ONGC", "POWERGRID", "RELIANCE", "SBILIFE", "SBIN", "SHRIRAMFIN",
    "SUNPHARMA", "TATACONSUM", "TMPV", "TATAMOTORS", "TATASTEEL", "TCS", "TECHM", "TITAN", "TRENT",
    "ULTRACEMCO", "WIPRO",
]

# (display name, Angel index symbol, F&O underlying name)
INDICES = [
    ("NIFTY 50", "Nifty 50", "NIFTY"),
    ("BANK NIFTY", "Nifty Bank", "BANKNIFTY"),
    ("FIN NIFTY", "Nifty Fin Service", "FINNIFTY"),
]

MCX_COMMODITIES = ["GOLD", "GOLDM", "SILVER", "SILVERM", "CRUDEOIL", "CRUDEOILM", "NATURALGAS",
                   "COPPER", "ZINC", "ALUMINIUM", "LEAD"]

# Extra words used to match news to a symbol (symbol itself is always used).
ALIASES = {
    "RELIANCE": ["Reliance Industries", "RIL", "Jio", "Mukesh Ambani"],
    "TCS": ["Tata Consultancy"], "INFY": ["Infosys"], "HDFCBANK": ["HDFC Bank"],
    "ICICIBANK": ["ICICI Bank"], "SBIN": ["SBI", "State Bank of India"], "KOTAKBANK": ["Kotak Mahindra", "Kotak Bank"],
    "AXISBANK": ["Axis Bank"], "BHARTIARTL": ["Bharti Airtel", "Airtel"], "ITC": ["ITC Ltd"],
    "LT": ["Larsen & Toubro", "L&T", "Larsen and Toubro"], "HINDUNILVR": ["Hindustan Unilever", "HUL"],
    "BAJFINANCE": ["Bajaj Finance"], "BAJAJFINSV": ["Bajaj Finserv"], "BAJAJ-AUTO": ["Bajaj Auto"],
    "MARUTI": ["Maruti Suzuki"], "M&M": ["Mahindra & Mahindra", "Mahindra"], "TATAMOTORS": ["Tata Motors"],
    "TMPV": ["Tata Motors"], "TATASTEEL": ["Tata Steel"], "TATACONSUM": ["Tata Consumer"],
    "SUNPHARMA": ["Sun Pharma"], "DRREDDY": ["Dr Reddy", "Dr. Reddy"], "CIPLA": ["Cipla"],
    "ADANIENT": ["Adani Enterprises", "Adani Group"], "ADANIPORTS": ["Adani Ports"],
    "ASIANPAINT": ["Asian Paints"], "ULTRACEMCO": ["UltraTech"], "NTPC": ["NTPC"], "ONGC": ["ONGC"],
    "POWERGRID": ["Power Grid"], "COALINDIA": ["Coal India"], "HCLTECH": ["HCL Tech", "HCLTech"],
    "TECHM": ["Tech Mahindra"], "WIPRO": ["Wipro"], "TITAN": ["Titan Company", "Titan"],
    "NESTLEIND": ["Nestle India"], "JSWSTEEL": ["JSW Steel"], "HINDALCO": ["Hindalco"],
    "GRASIM": ["Grasim"], "EICHERMOT": ["Eicher Motors", "Royal Enfield"], "HDFCLIFE": ["HDFC Life"],
    "SBILIFE": ["SBI Life"], "APOLLOHOSP": ["Apollo Hospitals"], "ETERNAL": ["Eternal", "Zomato", "Blinkit"],
    "TRENT": ["Trent", "Zudio"], "BEL": ["Bharat Electronics"], "SHRIRAMFIN": ["Shriram Finance"],
    "JIOFIN": ["Jio Financial"], "INDIGO": ["IndiGo", "InterGlobe Aviation"], "MAXHEALTH": ["Max Healthcare"],
    "NIFTY": ["Nifty", "Sensex", "Dalal Street", "Indian stocks", "Indian equities", "stock market"],
    "BANKNIFTY": ["Bank Nifty", "banking stocks", "RBI"], "FINNIFTY": ["Fin Nifty", "financial stocks"],
    "GOLD": ["gold"], "GOLDM": ["gold"], "SILVER": ["silver"], "SILVERM": ["silver"],
    "CRUDEOIL": ["crude", "oil price", "Brent", "OPEC"], "CRUDEOILM": ["crude", "oil price", "Brent", "OPEC"],
    "NATURALGAS": ["natural gas"], "COPPER": ["copper"], "ZINC": ["zinc"], "ALUMINIUM": ["aluminium", "aluminum"],
    "LEAD": ["lead prices"],
}


@dataclass
class Underlying:
    key: str                 # e.g. RELIANCE, NIFTY, GOLD
    display: str
    category: str            # stock | index | commodity
    exchange: str            # exchange of the instrument we chart
    symbol: str
    token: str
    aliases: list[str] = field(default_factory=list)
    lot_size: int = 1
    fno: bool = False        # has futures/options on NFO
    holding: bool = False    # you own it (from Angel One holdings)
    tick: float = 0.05       # minimum price step


def tick_of(inst: dict) -> float:
    """Angel's master stores tick size in paise (5.0 = Rs 0.05)."""
    try:
        t = float(inst.get("tick_size") or 5) / 100
        return t if t > 0 else 0.05
    except (TypeError, ValueError):
        return 0.05


def _parse_expiry(s: str) -> date | None:
    try:
        return datetime.strptime(s.strip().upper(), "%d%b%Y").date()
    except (ValueError, AttributeError):
        return None


def fetch_nifty50() -> list[str]:
    try:
        r = requests.get(NIFTY50_CSV, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        rows = list(csv.DictReader(io.StringIO(r.text)))
        syms = [row["Symbol"].strip() for row in rows if row.get("Symbol")]
        if len(syms) >= 45:
            return syms
    except Exception:
        pass
    return NIFTY50_FALLBACK


def nearest_contract(instruments: list[dict], exchange: str, name: str, itypes: set[str],
                     today: date, min_days: int = 0) -> dict | None:
    best, best_exp = None, None
    for inst in instruments:
        if inst.get("exch_seg") != exchange or inst.get("name") != name:
            continue
        if (inst.get("instrumenttype") or "").upper() not in itypes:
            continue
        exp = _parse_expiry(inst.get("expiry", ""))
        if exp is None or (exp - today).days < min_days:
            continue
        if best_exp is None or exp < best_exp:
            best, best_exp = inst, exp
    return best


def option_chain(instruments: list[dict], name: str, today: date, exchange: str = "NFO") -> tuple[date | None, list[dict]]:
    """Nearest-expiry options (expiring after today) for an underlying."""
    by_exp: dict[date, list[dict]] = {}
    for inst in instruments:
        if inst.get("exch_seg") != exchange or inst.get("name") != name:
            continue
        if (inst.get("instrumenttype") or "").upper() not in {"OPTIDX", "OPTSTK"}:
            continue
        exp = _parse_expiry(inst.get("expiry", ""))
        if exp and exp > today:
            by_exp.setdefault(exp, []).append(inst)
    if not by_exp:
        return None, []
    exp = min(by_exp)
    return exp, by_exp[exp]


def strike_of(inst: dict) -> float:
    return float(inst.get("strike") or 0) / 100.0


def option_type(inst: dict) -> str:
    return str(inst.get("symbol", ""))[-2:].upper()


def build_universe(instruments: list[dict], today: date, stock_symbols: list[str] | None = None,
                   holdings: list[dict] | None = None) -> list[Underlying]:
    out: list[Underlying] = []
    fno_names = {i.get("name") for i in instruments
                 if i.get("exch_seg") == "NFO" and (i.get("instrumenttype") or "").upper() in {"FUTSTK", "FUTIDX"}}

    for display, idx_symbol, fno_name in INDICES:
        inst = find(instruments, "NSE", idx_symbol)
        if inst:
            out.append(Underlying(fno_name, display, "index", "NSE", inst["symbol"], inst["token"],
                                  ALIASES.get(fno_name, []), fno=fno_name in fno_names))

    seen = set()
    for sym in stock_symbols or fetch_nifty50():
        inst = find(instruments, "NSE", f"{sym}-EQ")
        if inst:
            seen.add(sym)
            out.append(Underlying(sym, sym, "stock", "NSE", inst["symbol"], inst["token"],
                                  ALIASES.get(sym, []), fno=sym in fno_names, tick=tick_of(inst)))

    held = {}
    for h in holdings or []:
        sym = str(h.get("tradingsymbol", "")).replace("-EQ", "").replace("-BE", "").strip()
        if sym:
            held[sym] = h
    for u in out:
        if u.key in held:
            u.holding = True
    for sym, h in held.items():
        if sym in seen:
            continue
        ex = h.get("exchange") or "NSE"
        inst = find(instruments, ex, h.get("tradingsymbol", "")) or find(instruments, "NSE", f"{sym}-EQ") \
            or find(instruments, "BSE", sym)
        if inst:
            out.append(Underlying(sym, sym, "stock", inst["exch_seg"], inst["symbol"], inst["token"],
                                  ALIASES.get(sym, []), fno=sym in fno_names, holding=True, tick=tick_of(inst)))

    for name in MCX_COMMODITIES:
        fut = nearest_contract(instruments, "MCX", name, {"FUTCOM"}, today, min_days=3)
        if fut:
            out.append(Underlying(name, f"{name} {fut.get('expiry', '')}", "commodity", "MCX",
                                  fut["symbol"], fut["token"], ALIASES.get(name, []),
                                  lot_size=int(float(fut.get("lotsize") or 1)), tick=tick_of(fut)))
    return out
