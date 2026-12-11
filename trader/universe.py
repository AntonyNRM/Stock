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

# (display name, cash exchange, Angel index symbol(s), F&O underlying name, F&O exchange)
# Expiries (checked Dec 2026): weekly = NIFTY (Tuesday) and SENSEX (Thursday); all others monthly only.
INDICES = [
    ("NIFTY 50", "NSE", ["Nifty 50"], "NIFTY", "NFO"),
    ("BANK NIFTY", "NSE", ["Nifty Bank"], "BANKNIFTY", "NFO"),
    ("FIN NIFTY", "NSE", ["Nifty Fin Service"], "FINNIFTY", "NFO"),
    ("MIDCAP NIFTY", "NSE", ["NIFTY MID SELECT", "Nifty Midcap Select", "NIFTY MIDCAP SELECT"], "MIDCPNIFTY", "NFO"),
    ("NIFTY NEXT 50", "NSE", ["Nifty Next 50", "NIFTY NEXT 50"], "NIFTYNXT50", "NFO"),
    ("SENSEX", "BSE", ["SENSEX"], "SENSEX", "BFO"),
    ("BANKEX", "BSE", ["BANKEX"], "BANKEX", "BFO"),
    ("SENSEX 50", "BSE", ["SNSX50", "SENSEX50", "SENSEX 50"], "SENSEX50", "BFO"),
]
WEEKLY_INDEX = {"NIFTY": "Tuesday", "SENSEX": "Thursday"}

# MCX contract size in PRICE units (MCX quotes gold per 10 g, metals per kg, crude per barrel...).
# Angel's lot size is not always in those units (LEAD shows 5 = 5 tonnes), so P&L and contract value use this.
MCX_UNITS = {"GOLD": 100, "GOLDM": 10, "GOLDGUINEA": 1, "GOLDPETAL": 1, "GOLDTEN": 1, "SILVER": 30, "SILVERM": 5,
             "SILVERMIC": 1, "CRUDEOIL": 100, "CRUDEOILM": 10, "NATURALGAS": 1250, "NATGASMINI": 250,
             "COPPER": 2500, "ZINC": 5000, "LEAD": 5000, "ALUMINIUM": 5000, "ZINCMINI": 1000, "LEADMINI": 1000,
             "ALUMINI": 1000}


def mcx_mult(name: str, angel_lot: float) -> float:
    """Rupees per 1 point move per 1 unit of Angel order quantity."""
    units = MCX_UNITS.get(str(name).upper())
    try:
        lot = float(angel_lot or 1)
    except (TypeError, ValueError):
        lot = 1.0
    return round(units / lot, 6) if units and lot else 1.0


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
    "MIDCPNIFTY": ["Nifty Midcap", "midcap stocks", "mid-cap"], "NIFTYNXT50": ["Nifty Next 50"],
    "SENSEX": ["Sensex", "BSE Sensex"], "BANKEX": ["Bankex", "BSE Bankex"], "SENSEX50": ["Sensex 50"],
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
    fno_ex: str = "NFO"      # where its futures / options trade (NFO for NSE, BFO for BSE)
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


def option_chain(instruments: list[dict], name: str, today: date, exchange: str = "NFO",
                 include_today: bool = False, skip: int = 0) -> tuple[date | None, list[dict]]:
    """Nearest-expiry options for an underlying (after today, or from today when include_today).
    skip=1 gives the expiry after that one."""
    exps = option_expiries(instruments, name, today, exchange, include_today)
    if len(exps) <= skip:
        return None, []
    exp = exps[skip]
    return exp, [i for i in instruments if i.get("exch_seg") == exchange and i.get("name") == name
                 and (i.get("instrumenttype") or "").upper() in {"OPTIDX", "OPTSTK", "OPTFUT", "OPTCOM"}
                 and _parse_expiry(i.get("expiry", "")) == exp]


def option_expiries(instruments: list[dict], name: str, today: date, exchange: str = "NFO",
                    include_today: bool = False) -> list[date]:
    by_exp: dict[date, list[dict]] = {}
    for inst in instruments:
        if inst.get("exch_seg") != exchange or inst.get("name") != name:
            continue
        if (inst.get("instrumenttype") or "").upper() not in {"OPTIDX", "OPTSTK", "OPTFUT", "OPTCOM"}:
            continue
        exp = _parse_expiry(inst.get("expiry", ""))
        if exp and (exp > today or (include_today and exp == today)):
            by_exp.setdefault(exp, []).append(inst)
    return sorted(by_exp)


def strike_of(inst: dict) -> float:
    return float(inst.get("strike") or 0) / 100.0


def option_type(inst: dict) -> str:
    return str(inst.get("symbol", ""))[-2:].upper()


def build_universe(instruments: list[dict], today: date, stock_symbols: list[str] | None = None,
                   holdings: list[dict] | None = None) -> list[Underlying]:
    out: list[Underlying] = []
    fno_names = {i.get("name") for i in instruments
                 if i.get("exch_seg") == "NFO" and (i.get("instrumenttype") or "").upper() in {"FUTSTK", "FUTIDX"}}
    idx_fno = {(i.get("exch_seg"), i.get("name")) for i in instruments
               if i.get("exch_seg") in ("NFO", "BFO") and (i.get("instrumenttype") or "").upper() in {"FUTIDX", "OPTIDX"}}

    for display, ex, idx_symbols, fno_name, fno_ex in INDICES:
        inst = next((x for x in (find(instruments, ex, s) for s in idx_symbols) if x), None)
        if inst:
            out.append(Underlying(fno_name, display, "index", ex, inst["symbol"], inst["token"],
                                  ALIASES.get(fno_name, []), fno=(fno_ex, fno_name) in idx_fno, fno_ex=fno_ex))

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
                                  lot_size=int(float(fut.get("lotsize") or 1)), tick=tick_of(fut), fno_ex="MCX"))
    return out
