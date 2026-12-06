"""Angel One instrument master: download once a day, cache as JSON, split by segment."""
from __future__ import annotations

from typing import Iterable

import requests

from trader.data.cache import JsonCache

SCRIP_MASTER_URL = (
    "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"
)

FUTURES = {"FUTSTK", "FUTIDX", "FUTCOM"}
OPTIONS = {"OPTSTK", "OPTIDX", "OPTFUT", "OPTCOM"}


def download_instruments(timeout: int = 60) -> list[dict]:
    resp = requests.get(SCRIP_MASTER_URL, timeout=timeout)
    resp.raise_for_status()
    return resp.json()


def load_instruments(cache: JsonCache, max_age_hours: float = 20, refresh: bool = False) -> list[dict]:
    if not refresh:
        cached = cache.get("instruments_all", max_age_seconds=max_age_hours * 3600)
        if cached is not None:
            return cached
    data = download_instruments()
    cache.set("instruments_all", data)
    return data


def classify(inst: dict) -> str:
    """Return one of: equity, index, future, option, other."""
    itype = (inst.get("instrumenttype") or "").upper()
    if itype in FUTURES:
        return "future"
    if itype in OPTIONS:
        return "option"
    if itype in {"AMXIDX", "INDEX"}:
        return "index"
    if inst.get("exch_seg") in {"NSE", "BSE"} and str(inst.get("symbol", "")).endswith("-EQ"):
        return "equity"
    return "other"


def split_segments(instruments: Iterable[dict], settings: dict) -> dict[str, list[dict]]:
    seg = settings.get("segments", {})
    eq_ex = set(seg.get("equity", ["NSE"]))
    fo_ex = set(seg.get("futures_options", ["NFO"]))
    mcx_ex = set(seg.get("commodities", ["MCX"]))
    out: dict[str, list[dict]] = {"equity": [], "index": [], "futures_options": [], "commodities": []}
    for inst in instruments:
        ex = inst.get("exch_seg")
        kind = classify(inst)
        if ex in mcx_ex and kind in {"future", "option"}:
            out["commodities"].append(inst)
        elif ex in fo_ex and kind in {"future", "option"}:
            out["futures_options"].append(inst)
        elif ex in eq_ex and kind == "equity":
            out["equity"].append(inst)
        elif ex in eq_ex and kind == "index":
            out["index"].append(inst)
    return out


def find(instruments: Iterable[dict], exchange: str, symbol: str) -> dict | None:
    sym = symbol.lower()
    for inst in instruments:
        if inst.get("exch_seg") == exchange and (
            str(inst.get("symbol", "")).lower() == sym or str(inst.get("name", "")).lower() == sym
        ):
            return inst
    return None
