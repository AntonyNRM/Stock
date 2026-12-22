"""Order engine + smart-stop monitor + trade journal. Paper and real trades, side by side.

Real orders only go out when ALL of these hold:
  1. config/settings.yaml has trading.allow_live: true (you set it yourself)
  2. you clicked a REAL button and confirmed in the dashboard
  3. kill switch is off and today's real loss is under trading.daily_max_loss_inr
  4. the market for that exchange is open, the price is within 5% of the live price,
     and Angel One says you have enough funds/margin
Everything else is paper (simulated with live prices).
"""
from __future__ import annotations

import csv
import json
import math
import threading
import re
import time
import uuid
from datetime import datetime, time as dtime, timedelta, timezone
from pathlib import Path

from trader.pipeline import IST, market_status, now_ist
from trader.strategy import estimate
from trader.trading import charges as CH
from trader.broker import lock as _lock
from trader.trading.decisions import DecisionLog

DONE = {"CLOSED", "REJECTED", "CANCELLED", "FIRED", "EXPIRED"}
ENTRY_EVERY = 60          # Claude buy: entry re-check every minute (quick model)
QUICK_REVIEW = 120        # Claude buy trades: Claude reviews the open trade every 2 minutes (quick model)
URGENT = ("BREAKING NEWS", "NEWS AGAINST A FRESH ENTRY", "ESTIMATE TURNED AGAINST THE TRADE")
JOURNAL_FIELDS = ["date", "time_in", "time_out", "mode", "category", "symbol", "side", "qty", "entry", "exit",
                  "pnl", "pnl_pct", "charges", "net_pnl", "exit_reason", "signal", "signal_score", "signal_confidence", "held_min", "id"]
DEFAULT_MAX_LOSS = {"stock": 5, "holding": 8, "future": 3, "commodity": 3, "option_buy": 30, "option_sell": 50}


def round_tick(price: float, tick: float, up: bool | None = None) -> float:
    tick = tick or 0.05
    n = price / tick
    n = math.ceil(n) if up is True else math.floor(n) if up is False else round(n)
    return round(n * tick, 2)


def book_of(q: dict) -> dict:
    """Best bid / ask and last-trade time from an Angel FULL quote."""
    def best(side):
        for lvl in ((q.get("depth") or {}).get(side) or []):
            try:
                p = float(lvl.get("price") or 0)
            except (TypeError, ValueError):
                p = 0
            if p > 0:
                return p
        return None
    ltt = None
    for k in ("exchTradeTime", "lastTradeTime"):
        try:
            ltt = datetime.strptime(str(q.get(k)), "%d-%b-%Y %H:%M:%S").replace(tzinfo=IST).timestamp()
            break
        except (TypeError, ValueError):
            pass
    try:
        vol = float(q.get("tradeVolume") or 0)
    except (TypeError, ValueError):
        vol = 0.0
    try:
        ltp = float(q.get("ltp") or 0) or None
    except (TypeError, ValueError):
        ltp = None
    def qty(side):
        tot = 0.0
        for lvl in ((q.get("depth") or {}).get(side) or []):
            try:
                if float(lvl.get("price") or 0) > 0:
                    tot += float(lvl.get("quantity") or 0)
            except (TypeError, ValueError):
                pass
        return tot
    try:
        oi = float(q.get("opnInterest") or 0)
    except (TypeError, ValueError):
        oi = 0.0
    return {"bid": best("buy"), "ask": best("sell"), "last_trade_ts": ltt, "volume": vol, "ltp": ltp,
            "bid_qty": qty("buy"), "ask_qty": qty("sell"), "oi": oi, "has_depth": "depth" in q,
            "fetched": q.get("_ts") or time.time(), "high": q.get("high"), "low": q.get("low")}


def liquidity_of(bk: dict | None, side: str, qty: float, kind: str = "stock", exiting: bool = False) -> dict:
    """Can `qty` units be bought / sold right now without chasing the price?

    Entering a BUY (or exiting a SELL) takes the sellers (ask side); entering a SELL (or exiting a BUY) takes the buyers.
    Returns ok (False = do not trade), score 0-100, fill_qty (what the best 5 levels hold) and the reason in words."""
    if not bk or not bk.get("has_depth"):
        return {"ok": True, "known": False, "score": 60, "fill_qty": None, "why": "liquidity not checked yet (no order book)"}
    takes_ask = (side == "BUY") != exiting
    other = "sellers" if takes_ask else "buyers"
    px = bk.get("ask") if takes_ask else bk.get("bid")
    avail = float(bk.get("ask_qty") if takes_ask else bk.get("bid_qty") or 0)
    bid, ask, vol = bk.get("bid"), bk.get("ask"), float(bk.get("volume") or 0)
    spread = (ask - bid) / ask * 100 if bid and ask else None
    max_spread = 5.0 if kind in ("option_buy", "option_sell") else 1.0
    if not px or avail <= 0:
        return {"ok": False, "known": True, "score": 0, "fill_qty": 0, "spread_pct": spread,
                "why": f"no {other} in the order book"}
    if vol <= 0 and not exiting:
        return {"ok": False, "known": True, "score": 5, "fill_qty": avail, "spread_pct": spread, "why": "no trades today"}
    if spread is not None and spread > max_spread * (2 if exiting else 1):
        return {"ok": False, "known": True, "score": 10, "fill_qty": avail, "spread_pct": round(spread, 2),
                "why": f"bid/ask spread {spread:.1f}% (max {max_spread * (2 if exiting else 1):.0f}%)"}
    score = 100.0
    if spread is not None:
        score -= min(50.0, spread / max_spread * 50)
    if qty and avail < qty * 2:
        score -= 30 if avail >= qty else 45
    if vol and qty and vol < qty * 20:
        score -= 15
    why = (f"{int(avail):,} available from {other} at the best 5 prices"
           + (f", spread {spread:.2f}%" if spread is not None else "") + (f", {int(vol):,} traded today" if vol else ""))
    if qty and avail < qty:
        why = f"only {int(avail):,} of {int(qty):,} available from {other} at the best 5 prices" + why[why.index(" at the best 5 prices") + 21:]
    return {"ok": True, "known": True, "score": round(max(0.0, score)), "fill_qty": avail,
            "spread_pct": round(spread, 2) if spread is not None else None, "why": why}


def angel_stamp(price: float, what: str, bk: dict) -> dict:
    """Proof of where a fill price came from: the Angel One quote it was taken from, with exact times."""
    lt = bk.get("last_trade_ts")
    return {"price": price, "source": what, "bid": bk.get("bid"), "ask": bk.get("ask"), "ltp": bk.get("ltp"),
            "last_trade": datetime.fromtimestamp(lt, IST).strftime("%H:%M:%S") if lt else None,
            "quoted_at": datetime.fromtimestamp(bk.get("fetched") or time.time(), IST).strftime("%Y-%m-%d %H:%M:%S")}


def _order_time(o: dict) -> str | None:
    for k in ("exchtime", "exchorderupdatetime", "updatetime"):
        if o.get(k):
            return str(o[k])
    return None


def mark_price(ltp: float, bk: dict) -> float:
    """Price used for P&L and exits. LTP while it is fresh and inside the bid/ask; otherwise the mid of bid and ask."""
    bid, ask = bk.get("bid"), bk.get("ask")
    if not bid or not ask or ask < bid:
        return ltp
    stale = bk.get("last_trade_ts") is None or time.time() - bk["last_trade_ts"] > 120
    if stale or not (bid <= ltp <= ask):
        return round((bid + ask) / 2, 2)
    return ltp


class TradeManager:
    def __init__(self, settings: dict, data_dir: Path, get_client, get_payload, analyst=None, log=print):
        self.cfg = settings.get("trading", {}) or {}
        self.settings_cache_dir = (settings.get("cache") or {}).get("dir")
        self.charge_cfg = settings.get("charges") or {}
        self.tax_cfg = settings.get("tax") or {}
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.file = self.dir / "trades.json"
        self.journal = self.dir / "journal.csv"
        self.get_client = get_client
        self.get_payload = get_payload
        self.analyst = analyst
        self.log = log
        self.dlog = DecisionLog(self.dir / "decisions")      # every decision, in order, kept on disk
        self.dlog.prune()
        self.lock = threading.RLock()
        self.state = self._load()
        # trade history database (data/market.db): every closed trade + each open trade's price path
        try:
            from trader.trading.tradedb import TradeDB
            dbp = (settings.get("database") or {}).get("path")
            root = Path(__file__).resolve().parents[2]
            path = (root / dbp) if dbp else (self.dir.parent / "market.db" if self.dir.name == "trades" else self.dir / "market.db")
            self.tdb = TradeDB(path)
            self.tdb.backfill(self.state.get("trades") or [])
        except Exception as e:                          # the database is a record, never a reason to stop trading
            self.tdb = None
            log(f"Trade database unavailable: {e}")
        from trader.trading.lessons import PathBook
        self.paths = PathBook()                          # minute prices today (index, underlyings) for the lessons
        self.playbook_refresh = None                     # set by serve.py: rebuilds the local AI's playbook
        self._ai_review_busy = False
        self._ai_review_at = 0.0
        try:
            self._lessons_backfill()
        except Exception as e:
            log(f"Lessons backfill: {e}")
        self.funds_cache: tuple[float, dict] = (0.0, {})
        self.market_change: float | None = None
        self.vix: float | None = None
        self.last_price_ts: float | None = None
        self.book: dict[str, dict] = {}       # token -> bid / ask / last trade time (from the FULL quote)
        self.last_tick = None
        self.last_tick_error: str | None = None
        self.hold_entries_until = 0.0         # after an internet / sleep gap: no new auto entries until this time
        self._last_tick_wall = None
        self._ai_busy: set[str] = set()
        self.live = None                 # LiveNews (set by serve.py): world + open-trade news every 30 s
        if self.analyst is not None:
            self.analyst.paused = not self.state.get("ai_on", True)

    # ---- persistence -----------------------------------------------------------
    def _load(self) -> dict:
        if self.file.exists():
            try:
                return json.loads(self.file.read_text())
            except Exception:
                pass
        return {"trades": [], "kill_switch": False}

    def _save(self) -> None:
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, default=str, indent=1))
        tmp.replace(self.file)

    def _note(self, t: dict, msg: str) -> None:
        t.setdefault("log", []).append({"t": now_ist().strftime("%d %b %H:%M:%S"), "msg": msg})
        self.log(f"[{t['mode'].upper()}] {t['symbol']}: {msg}")
        self.dlog.write("NOTE", msg, t)

    def _book_info(self, t: dict) -> dict:
        """Price source and age for the log: what the app actually saw from Angel One."""
        bk = t.get("book") or self.book.get(f'{t["exchange"]}:{t["token"]}') or {}
        now = time.time()
        return {"ltp_used": t.get("ltp"), "last_trade": t.get("last_traded"), "mark_src": t.get("mark_src"),
                "bid": bk.get("bid"), "ask": bk.get("ask"), "bid_qty": bk.get("bid_qty"), "ask_qty": bk.get("ask_qty"),
                "volume": bk.get("volume"),
                "quote_age_s": round(now - bk["fetched"], 1) if bk.get("fetched") else None,
                "last_trade_age_s": round(now - bk["last_trade_ts"], 1) if bk.get("last_trade_ts") else None,
                "price_age_s": round(now - t["ltp_ts"], 1) if t.get("ltp_ts") else None}

    @property
    def real_locked(self) -> bool:
        """Real money locked in the code (trader/broker/lock.py REAL_ORDERS_LOCKED). Paper only."""
        return bool(_lock.REAL_ORDERS_LOCKED)

    @property
    def allow_live(self) -> bool:
        """Top-bar switch wins; config/settings.yaml trading.allow_live is the starting value.
        Always False while real orders are locked in the code."""
        if self.real_locked:
            return False
        v = self.state.get("allow_live")
        return bool(self.cfg.get("allow_live", False)) if v is None else bool(v)

    # ---- your daily rules: max trades a day, stop for the day at a profit target -----------
    def rules(self) -> dict:
        r = {"max_trades_per_day": int(self.cfg.get("max_trades_per_day", 3)),
             "daily_profit_target_inr": float(self.cfg.get("daily_profit_target_inr", 10000)),
             "exit_on_target": bool(self.cfg.get("exit_on_target", False)),
             "target_basis": self.cfg.get("daily_target_basis", "after_tax"),
             "book_profit_inr": float(self.cfg.get("book_profit_inr", 4000)),
             "book_hold_prob": int(self.cfg.get("book_hold_prob", 70)),
             "book_scope": self.cfg.get("book_scope", "auto")}
        r.update(self.state.get("rules") or {})
        return r

    def trades_today(self, mode: str) -> int:
        today = now_ist().strftime("%Y-%m-%d")
        return sum(1 for t in self.state["trades"] if t["mode"] == mode and str(t.get("created", "")).startswith(today)
                   and t["state"] not in ("REJECTED", "CANCELLED", "ARMED", "FIRED", "EXPIRED"))

    def target_hit(self, mode: str) -> bool:
        tgt = self.rules()["daily_profit_target_inr"]
        return bool(tgt) and self.today_target_pnl(mode) >= tgt

    def _check_target(self) -> None:
        today = now_ist().strftime("%Y-%m-%d")
        done = self.state.setdefault("target_done", {})
        for mode in ("paper", "real"):
            if self.target_hit(mode) and done.get(mode) != today:
                done[mode] = today
                self.log(f"Daily profit target reached in {mode}: ₹{self.today_target_pnl(mode):,.0f} {self._basis_word()}. No new {mode} trades today.")
                if self.rules()["exit_on_target"]:
                    for t in self.state["trades"]:
                        if t["mode"] == mode and t["state"] in ("OPEN", "PENDING"):
                            if t["state"] == "PENDING":
                                self._cancel_entry(t, "daily profit target reached")
                            else:
                                self._exit(t, "daily profit target reached", t.get("ltp"))

    def _ai_on(self) -> bool:
        """Claude / Local is really able to answer. Out of credit (Anthropic says 'credit balance too low') counts as
        OFF, so your typed stop-loss and the rule-based exits manage the trade instead of waiting for an answer."""
        a = self.analyst
        if not (a and getattr(a, "active", a.enabled)):
            return False
        cur = getattr(a, "current", None) or a
        try:
            if callable(getattr(cur, "budget_mode", None)) and cur.budget_mode() == "stopped":
                if not getattr(self, "_ai_down_noted", False):
                    self.dlog.write("AI", "Claude is unavailable (credit too low / stopped): rule-based stops and exits are used", None)
                    self._ai_down_noted = True
                return False
        except Exception:
            pass
        self._ai_down_noted = False
        return True

    def set_switches(self, fields: dict) -> dict:
        with self.lock:
            if "allow_live" in fields and fields["allow_live"] and self.real_locked:
                self.state["allow_live"] = False
                self.log("Real trading switch refused: real orders are locked in the code (paper testing only)")
            elif "allow_live" in fields:
                self.state["allow_live"] = bool(fields["allow_live"])
                self.log(f"Real trading switched {'ON' if self.state['allow_live'] else 'OFF'} from the dashboard")
            if "rules" in fields:
                cur = self.state.setdefault("rules", {})
                for k, cast in (("max_trades_per_day", int), ("daily_profit_target_inr", float), ("exit_on_target", bool),
                                ("target_basis", str), ("book_profit_inr", float), ("book_hold_prob", int),
                                ("book_scope", str)):
                    if k in fields["rules"] and fields["rules"][k] not in (None, ""):
                        cur[k] = cast(fields["rules"][k])
                self.log(f"Daily rules: {self.rules()}")
            if "claude" in fields:
                c = self.state.setdefault("claude_cfg", {})
                f = fields["claude"] or {}
                if f.get("capital") not in (None, ""):
                    if abs(float(f["capital"]) - self.claude_cfg()["capital"]) >= 1.0:     # a new amount: start counting again
                        c["capital"] = max(0.0, float(f["capital"]))
                        c["set_at"] = now_ist().strftime("%Y-%m-%d %H:%M:%S")
                if f.get("mode") in ("paper", "real"):
                    if f["mode"] == "real" and not self.allow_live:
                        raise ValueError("Turn on the Real trading switch first.")
                    c["mode"] = f["mode"]
                self.log(f"Claude trading: {self.claude_cfg()}")
            if "paper_reset" in fields:
                amt = float(fields["paper_reset"] or 0)
                if amt <= 0:
                    raise ValueError("Enter the paper money to start again with (₹)")
                self.state["paper_account"] = {"start": amt, "set_at": now_ist().strftime("%Y-%m-%d %H:%M:%S")}
                self.dlog.write("NOTE", f"Paper money reset to ₹{amt:,.0f}", None)
            if "ai_on" in fields:
                self.state["ai_on"] = bool(fields["ai_on"])
                if self.analyst is not None:
                    self.analyst.paused = not self.state["ai_on"]
                self.log(f"Claude switched {'ON' if self.state['ai_on'] else 'OFF'} from the dashboard")
            self._save()
            return self.account()

    # ---- account ------------------------------------------------------------
    def funds(self) -> dict:
        ts, data = self.funds_cache
        if time.time() - ts < 60:
            return data
        c = self.get_client()
        data = {}
        if c:
            try:
                f = c.funds()
                data = {"available": float(f.get("availablecash") or f.get("net") or 0), "raw_net": f.get("net")}
            except Exception as e:
                data = {"error": str(e)}
        self.funds_cache = (time.time(), data)
        return data

    @staticmethod
    def _net_of(t: dict) -> float:
        """Rupees a closed trade made or lost after charges (gross P&L if charges were never worked out)."""
        return float(t["net_pnl"] if t.get("net_pnl") is not None else (t.get("pnl") or 0))

    def _closed_net(self, mode: str, since: str = "", pred=None) -> float:
        """Net P&L (after charges) of trades of this mode closed at or after `since` ('YYYY-MM-DD HH:MM:SS')."""
        return round(sum(self._net_of(t) for t in self.state["trades"]
                         if t["mode"] == mode and t["state"] == "CLOSED" and str(t.get("closed") or "") >= since
                         and (pred is None or pred(t))), 2)

    def paper_account(self) -> dict:
        """Paper money works like a real account: every closed paper trade's profit or loss AFTER charges stays in it,
        day after day. Only 'Reset paper money' (start + set_at) starts it again."""
        pa = self.state.get("paper_account") or {}
        start = float(pa.get("start") or self.cfg.get("paper_capital_inr", 100000))
        since = str(pa.get("set_at") or "")
        pnl = self._closed_net("paper", since)
        return {"start": start, "set_at": since or None, "pnl": pnl, "balance": round(start + pnl, 2)}

    def paper_balance(self) -> float:
        """Cash free for new paper trades: the account balance minus money held by open paper trades."""
        blocked = sum(t.get("capital") or 0 for t in self.state["trades"] if t["mode"] == "paper" and t["state"] not in DONE)
        return round(self.paper_account()["balance"] - blocked, 2)

    def today_pnl(self, mode: str) -> float:
        today = now_ist().strftime("%Y-%m-%d")
        tot = 0.0
        for t in self.state["trades"]:
            if t["mode"] != mode or not str(t.get("created", "")).startswith(today):
                continue
            if t["state"] in ("OPEN", "EXITING", "CLOSED"):
                tot += t.get("pnl") or 0
        return round(tot, 2)

    # ---- charges, taxes, net profit -------------------------------------------------
    def _costs(self, t: dict, price: float | None) -> None:
        """Charges for the round trip at this price (live price while open, exit price once closed)."""
        e = t.get("entry_price")
        if not e or not price:
            return
        c = CH.compute(t["kind"], t.get("product"), t.get("exchange"), t["side"], t["qty"] * (t.get("mult") or 1), e, price,
                       self.charge_cfg)
        t["charges"] = c
        t["net_pnl"] = round((t.get("pnl") or 0) - c["total"], 2)
        t["income_tax_est"] = CH.income_tax(t["net_pnl"], self.tax_cfg)

    def _angel_price_at(self, c, t: dict, when: str) -> tuple[float, str] | None:
        """Last price Angel One printed for this contract at or before `when` (from its 1-minute candles).
        A candle labelled 15:14 ends at 15:15:00, so it is the last full minute before an exit at 15:15:01."""
        at = datetime.strptime(when, "%Y-%m-%d %H:%M:%S").replace(tzinfo=IST)
        rows = c.candles(t["exchange"], t["token"], "ONE_MINUTE", at - timedelta(minutes=60), at + timedelta(minutes=1))
        best = None
        for r in rows or []:
            try:
                ts = datetime.fromisoformat(str(r[0]))
            except ValueError:
                continue
            if ts + timedelta(minutes=1) <= at + timedelta(seconds=1) and float(r[4]) > 0:
                best = (float(r[4]), ts.strftime("%H:%M"))
        return best

    def verify_paper_prices(self) -> int:
        """Older paper trades closed before fills were stamped with an Angel quote: re-price their exit from
        Angel One's own 1-minute data at the exact exit time. Runs once at start-up; keeps a backup."""
        c = self.get_client()
        if not c or not hasattr(c, "candles"):
            return 0
        cutoff = (now_ist() - timedelta(days=25)).strftime("%Y-%m-%d")
        todo = [t for t in self.state["trades"] if t["mode"] == "paper" and t["state"] == "CLOSED" and not t.get("exit_quote")
                and t.get("closed") and str(t["closed"]) >= cutoff and t.get("entry_price")]
        if not todo:
            return 0
        backup = self.file.with_name(f"trades.before-angel-check-{now_ist().strftime('%Y%m%d-%H%M%S')}.json")
        backup.write_text(self.file.read_text() if self.file.exists() else json.dumps(self.state, default=str))
        n = 0
        for t in todo:
            try:
                got = self._angel_price_at(c, t, str(t["closed"])[:19])
                time.sleep(0.4)                                  # Angel allows ~3 candle requests a second
            except Exception as e:
                self.log(f"Angel check {t['symbol']}: {e}")
                continue
            if not got:
                t["exit_quote"] = {"price": t["exit_price"], "source": "not re-checked (no Angel trade data)", "quoted_at": t["closed"]}
                continue
            px, minute = got
            old = t["exit_price"]
            t["exit_quote"] = {"price": px, "source": f"Angel 1-min close {minute}", "quoted_at": t["closed"],
                               "corrected": f"was {old}" if abs(px - old) > 1e-6 else None}
            if abs(px - old) > 1e-6:
                t["exit_price"] = round(px, 2)
                t["pnl"], t["pnl_pct"] = self._pnl(t, px)
                self._costs(t, px)
                self._note(t, f"Exit re-priced from Angel One data: {old} -> {px} (last trade in the {minute} minute, "
                              f"before the {str(t['closed'])[11:19]} exit). Net P&L now ₹{t.get('net_pnl', 0):,.2f}")
                n += 1
        self._save()
        self.log(f"Angel price check: {n} paper exits corrected (backup {backup.name})")
        return n

    def _today_trades(self, mode: str) -> list[dict]:
        today = now_ist().strftime("%Y-%m-%d")
        return [t for t in self.state["trades"] if t["mode"] == mode and str(t.get("created", "")).startswith(today)
                and t["state"] in ("OPEN", "EXITING", "CLOSED")]

    def today_net(self, mode: str) -> float:
        """Today's profit after brokerage, STT, exchange fees, SEBI fee, stamp duty and GST."""
        return round(sum(t.get("net_pnl", t.get("pnl") or 0) for t in self._today_trades(mode)), 2)

    def today_after_tax(self, mode: str) -> float:
        n = self.today_net(mode)
        return round(n - CH.income_tax(n, self.tax_cfg), 2)

    def _basis(self) -> str:
        return (self.state.get("rules") or {}).get("target_basis") or self.cfg.get("daily_target_basis", "after_tax")

    def _basis_word(self) -> str:
        return {"after_tax": "after charges and estimated income tax", "after_charges": "after charges",
                "gross": "before charges"}.get(self._basis(), "")

    def today_target_pnl(self, mode: str) -> float:
        b = self._basis()
        return self.today_after_tax(mode) if b == "after_tax" else self.today_net(mode) if b == "after_charges" \
            else self.today_pnl(mode)

    def daily(self) -> list[dict]:
        """One row per day: trades, gross profit, every charge, net, estimated income tax, take-home; paper and real."""
        days: dict[str, dict] = {}
        for t in self.state["trades"]:
            if t["state"] not in ("OPEN", "EXITING", "CLOSED") or not t.get("entry_price"):
                continue
            d = days.setdefault(str(t.get("created", ""))[:10], {})
            m = d.setdefault(t["mode"], {"trades": 0, "open": 0, "wins": 0, "gross": 0.0, "charges": 0.0,
                                         "parts": {k: 0.0 for k in CH.NAMES}, "items": []})
            c0 = (t.get("charges") or {}).get("total") or 0
            m["items"].append({
                "id": t["id"], "time_in": (t.get("entry_quote") or {}).get("quoted_at", "")[11:] or str(t.get("opened") or t.get("created", "")[11:]),
                "time_out": str(t.get("closed") or "")[11:19], "entry_src": (t.get("entry_quote") or {}).get("source"),
                "exit_src": (t.get("exit_quote") or {}).get("source"), "entry_q": t.get("entry_quote"), "exit_q": t.get("exit_quote"),
                "symbol": t["symbol"], "kind": t.get("kind"), "side": t["side"], "qty": t["qty"], "state": t["state"],
                "entry": t.get("entry_price"), "exit": t.get("exit_price") if t["state"] == "CLOSED" else t.get("ltp"),
                "gross": round(t.get("pnl") or 0, 2), "charges": round(c0, 2), "net": round((t.get("pnl") or 0) - c0, 2),
                "pnl_pct": t.get("pnl_pct"), "reason": t.get("exit_reason") or ("open" if t["state"] != "CLOSED" else ""),
                "how": "Claude" if t.get("claude_full") else ""})
            m["trades"] += 1
            m["open"] += t["state"] != "CLOSED"
            m["wins"] += t["state"] == "CLOSED" and (t.get("net_pnl", t.get("pnl")) or 0) > 0
            m["gross"] += t.get("pnl") or 0
            c = t.get("charges") or {}
            m["charges"] += c.get("total") or 0
            for k in CH.NAMES:
                m["parts"][k] += c.get(k) or 0
        out = []
        for day in sorted(days, reverse=True):
            row = {"date": day}
            for mode in ("paper", "real"):
                m = days[day].get(mode)
                if not m:
                    row[mode] = None
                    continue
                net = m["gross"] - m["charges"]
                tax = CH.income_tax(net, self.tax_cfg)
                row[mode] = {"trades": m["trades"], "open": m["open"], "wins": m["wins"], "gross": round(m["gross"], 2),
                             "charges": round(m["charges"], 2), "parts": {k: round(v, 2) for k, v in m["parts"].items()},
                             "net": round(net, 2), "income_tax": tax, "take_home": round(net - tax, 2),
                             "items": sorted(m["items"], key=lambda i: i["net"])}
            out.append(row)
        return out

    def account(self) -> dict:
        return {
            "allow_live": self.allow_live, "real_locked": self.real_locked, "kill_switch": self.state.get("kill_switch", False),
            "funds": self.funds(), "paper_balance": self.paper_balance(), "paper_account": self.paper_account(),
            "today_real": self.today_pnl("real"), "today_paper": self.today_pnl("paper"),
            "today_net": {m: self.today_net(m) for m in ("paper", "real")},
            "today_after_tax": {m: self.today_after_tax(m) for m in ("paper", "real")},
            "today_target_pnl": {m: self.today_target_pnl(m) for m in ("paper", "real")},
            "target_basis": self._basis(), "target_basis_words": self._basis_word(),
            "tax_rate": self.tax_cfg.get("income_tax_pct", 30),
            "daily_max_loss": float(self.cfg.get("daily_max_loss_inr", 500)),
            "max_open": int(self.cfg.get("max_open_trades", 3)),
            "default_max_loss": DEFAULT_MAX_LOSS | (self.cfg.get("default_max_loss_pct") or {}),
            "last_tick": self.last_tick, "last_tick_error": self.last_tick_error, "last_price_ts": self.last_price_ts,
                "pricing_needed": getattr(self, "pricing_needed", True),
            "market_change": self.market_change,
            "ai": self.analyst.status() if self.analyst else {"enabled": False},
            "claude": self.claude_cfg(),
            "rules": self.rules(), "trades_today": {m: self.trades_today(m) for m in ("paper", "real")},
            "target_hit": {m: self.target_hit(m) for m in ("paper", "real")},
            "live_news": ({k: v for k, v in self.live.snapshot().items() if k in ("last_run", "every_seconds", "requests")}
                          if self.live else None),
        }

    # ---- helpers ------------------------------------------------------------
    def _exchange_open(self, exchange: str) -> bool:
        m = market_status()
        return m["mcx_open"] if exchange == "MCX" else m["nse_open"]

    def _quote_book(self, exchange: str, token: str) -> tuple[float | None, dict]:
        feed = getattr(self, "feed", None)
        q = feed.fresh(exchange, str(token), 3.0) if feed is not None else None   # streamed in the last 3 s
        if q and q.get("ltp"):
            bk = book_of(q)
            self.book[f"{exchange}:{token}"] = bk
            return float(q["ltp"]), bk
        c = self.get_client()
        if not c:
            return None, {}
        try:
            q = c.quotes({exchange: [str(token)]}, "FULL")
            if q and q[0].get("ltp"):
                bk = book_of(q[0])
                self.book[f"{exchange}:{token}"] = bk
                return float(q[0]["ltp"]), bk
        except Exception:
            pass
        return self._ltp(exchange, token), {}

    def _book_cached(self, exchange: str, token: str, max_age: float = 120.0) -> dict | None:
        """Latest order book for a contract we may not hold yet (stream / live-quote cache), no new API call."""
        feed = getattr(self, "feed", None)
        q = feed.fresh(exchange, str(token), max_age) if feed is not None else None
        if q:
            return book_of(q)
        return self.book.get(f"{exchange}:{token}")

    def _cached_ltp(self, exchange: str, token: str, max_age: float = 120.0) -> float | None:
        """Last price from the stream / live-quote cache only: never an Angel call (safe inside the lock)."""
        feed = getattr(self, "feed", None)
        q = feed.fresh(exchange, str(token), max_age) if feed is not None else None
        try:
            if q and float(q.get("ltp") or 0) > 0:
                return float(q["ltp"])
        except (TypeError, ValueError):
            pass
        b = self.book.get(f"{exchange}:{token}") or {}
        return b.get("ltp") or b.get("last") or None

    def _ltp(self, exchange: str, token: str) -> float | None:
        c = self.get_client()
        if not c:
            return None
        try:
            q = c.quotes({exchange: [str(token)]}, "LTP")
            return float(q[0]["ltp"]) if q else None
        except Exception:
            return None

    def _product(self, kind: str, product: str | None, exchange: str) -> str:
        if product in {"INTRADAY", "DELIVERY", "CARRYFORWARD"}:
            if exchange in {"NFO", "BFO", "MCX"} and product == "DELIVERY":
                return "CARRYFORWARD"
            return product
        return "DELIVERY" if kind == "holding" else "INTRADAY"

    def _sign(self, t: dict) -> int:
        return 1 if t["side"] == "BUY" else -1

    def _pnl(self, t: dict, price: float) -> tuple[float, float]:
        e = t.get("entry_price") or t["entry_limit"]
        pnl = (price - e) * t["qty"] * (t.get("mult") or 1) * self._sign(t)
        pct = (price - e) / e * 100 * self._sign(t) if e else 0.0
        return round(pnl, 2), round(pct, 2)

    def _required(self, t: dict, price: float) -> float:
        c = self.get_client()
        if t["mode"] == "real" and c:
            m = c.margin_required(t["exchange"], t["token"], t["qty"], price, t["product"], t["side"])
            if m:
                return m
        value = price * t["qty"] * (t.get("mult") or 1)
        k = t["kind"]
        if k in ("option_buy",) or t["product"] == "DELIVERY":
            return value
        if k == "stock":
            return value / 5          # intraday leverage approx
        return value * (0.12 if "NIFTY" in t["symbol"] else 0.2)

    # ---- place --------------------------------------------------------------
    def place(self, req: dict) -> dict:
        if req.get("entry_mode") in ("auto", "claude"):
            return self.arm(req)
        with self.lock:
            mode = "real" if req.get("mode") == "real" else "paper"
            o = req.get("order") or {}
            side = "SELL" if req.get("side") == "SELL" else "BUY"
            kind = o.get("kind", "stock")
            lots = max(1, int(float(req.get("lots") or req.get("qty") or 1)))
            lot = int(o.get("lot") or 1)
            qty = lots * lot if kind not in ("stock", "holding") else int(float(req.get("qty") or 1))
            tick = float(o.get("tick") or 0.05)
            if not o.get("symbol") or not o.get("token"):
                raise ValueError("Missing instrument")

            if mode == "real":
                if not self.allow_live:
                    raise ValueError("Real trading is off. Turn on the 'Real trading' switch at the top first.")
                if not req.get("confirm"):
                    raise ValueError("Real orders need your confirmation")
                if self.state.get("kill_switch"):
                    raise ValueError("Kill switch is ON. Turn it off to place real orders.")
                if self.today_net("real") <= -abs(float(self.cfg.get("daily_max_loss_inr", 500))):
                    raise ValueError("Daily loss limit reached. No more real orders today.")
            rules = self.rules()
            if rules["max_trades_per_day"] and not self._no_day_caps(mode) and self.trades_today(mode) >= rules["max_trades_per_day"]:
                raise ValueError(f"Daily limit reached: {rules['max_trades_per_day']} {mode} trades today. "
                                 "Change it under 'Day rules' at the top if you really want more.")
            if self.target_hit(mode):
                raise ValueError(f"Daily profit target of ₹{rules['daily_profit_target_inr']:,.0f} reached "
                                 f"(today ₹{self.today_target_pnl(mode):,.0f} {self._basis_word()}). Done for the day.")
            open_n = sum(1 for t in self.state["trades"] if t["mode"] == mode and t["state"] not in DONE)
            if mode == "real" and open_n >= int(self.cfg.get("max_open_trades", 3)):
                raise ValueError(f"Already {open_n} open real trades (limit {self.cfg.get('max_open_trades', 3)}).")
            if mode == "real" and not self._exchange_open(o.get("exchange", "NSE")):
                raise ValueError("Market is closed for this exchange. Real orders only during market hours.")

            market = str(req.get("order_type") or "").upper() == "MARKET"
            ltp, bk = self._quote_book(o["exchange"], o["token"])
            ltp = ltp or float(req.get("price") or 0)
            if not ltp:
                raise ValueError("No live price available for this instrument")
            buf = float(self.cfg.get("limit_buffer_pct", 0.3)) / 100
            if market:
                # "Market" = buy at the best ask / sell at the best bid right now. Sent as a LIMIT at that price
                # plus a small buffer, because SEBI does not allow plain market orders from API / algo trading.
                best = bk.get("ask") if side == "BUY" else bk.get("bid")
                if not best:
                    raise ValueError(f"No {'seller' if side == 'BUY' else 'buyer'} in the order book right now, so a market "
                                     f"{side.lower()} can't fill. Use a limit price instead.")
                if abs(best - ltp) / ltp > 0.05:
                    raise ValueError(f"Market {side.lower()} blocked: the best {'ask' if side == 'BUY' else 'bid'} is {best}, "
                                     f"{abs(best - ltp) / ltp * 100:.0f}% away from the last price {ltp}. This contract hardly "
                                     "trades; you would pay far more than it is worth.")
                ltp = best
                price = best * (1 + buf if side == "BUY" else 1 - buf)
            else:
                price = float(req.get("price") or 0) or ltp * (1 + buf if side == "BUY" else 1 - buf)
            price = round_tick(price, tick, up=(side == "BUY"))
            if abs(price - ltp) / ltp > 0.05:
                raise ValueError(f"Limit price {price} is more than 5% away from live price {ltp}")
            value = price * qty * float(o.get("mult") or 1)
            if mode == "real" and value > float(self.cfg.get("max_order_value_inr", 200000)):
                raise ValueError(f"Order value ₹{value:,.0f} is above your max order value setting")

            target = float(req["target"]) if req.get("target") else None
            stop = float(req["stop"]) if req.get("stop") else None
            # stop_mode: smart = watch + explain, exit at max loss % | claude = Claude decides at the SL |
            #            hard = exit as soon as the SL is crossed
            stop_mode = req.get("stop_mode") or ("claude" if req.get("ai_sl") else "smart")
            if stop_mode not in ("smart", "claude", "hard"):
                stop_mode = "smart"
            if target:
                target = round_tick(target, tick)
            max_loss = float(req.get("max_loss_pct") or (DEFAULT_MAX_LOSS | (self.cfg.get("default_max_loss_pct") or {})).get(kind, 5))
            t = {
                "id": uuid.uuid4().hex[:10], "created": now_ist().strftime("%Y-%m-%d %H:%M:%S"),
                "mode": mode, "kind": kind, "key": req.get("key") or o["symbol"], "symbol": o["symbol"],
                "token": str(o["token"]), "exchange": o["exchange"], "tick": tick, "lot": lot, "side": side,
                "mult": float(o.get("mult") or 1),
                "qty": qty, "product": self._product(kind, req.get("product"), o["exchange"]),
                "entry_limit": price, "order_type": "MARKET" if market else "LIMIT", "target": target, "soft_stop": stop, "max_loss_pct": max_loss,
                "auto_target": bool(req.get("auto_target", True)), "smart_stop": bool(req.get("smart_stop", True)),
                "exit_on_bad_news": bool(req.get("exit_on_bad_news", True)),
                "stop_mode": stop_mode, "ai_exit": stop_mode == "claude" or bool(req.get("ai_exit", False)),
                "ai_manage": bool(req.get("ai_manage", False)), "typed_stop": bool(req.get("typed_stop", False)),
                "claude_full": bool(req.get("claude_full", False)), "bot": req.get("bot"),
                "signal": req.get("signal") or {}, "state": "PENDING", "ltp": ltp, "pnl": 0.0, "pnl_pct": 0.0,
                "rest": bool(req.get("rest")),
                "peak_pct": 0.0, "watch": {"status": "waiting for fill", "reasons": []}, "log": [],
            }
            need = self._required(t, price)
            t["capital"] = round(need, 2)
            if mode == "real":
                avail = self.funds().get("available")
                if avail is not None and need > avail:
                    raise ValueError(f"Not enough funds: needs about ₹{need:,.0f}, available ₹{avail:,.0f}")
                c = self.get_client()
                if not c:
                    raise ValueError("Not logged in to Angel One")
                oid, err = c.place_limit_order(t["symbol"], t["token"], t["exchange"], side, qty, price, t["product"])
                if not oid:
                    t["state"] = "REJECTED"
                    self._note(t, f"Entry rejected: {err}")
                    self.state["trades"].append(t); self._save()
                    raise ValueError(f"Broker rejected the order: {err}")
                t["entry_order_id"] = oid
                self._note(t, f"Real LIMIT {side} {qty} @ {price} sent (order {oid})")
            else:
                if need > self.paper_balance():
                    raise ValueError(f"Not enough paper balance: needs ₹{need:,.0f}, have ₹{self.paper_balance():,.0f}")
                self._note(t, f"Paper LIMIT {side} {qty} @ {price} placed")
            self.state["trades"].append(t)
            self._save()
            self._tick_trade(t, {t["token"]: ltp})       # paper fills right away if marketable
            self._save()
            return t

    # ---- auto entry: Auto buy / Auto sell (rules) and Claude buy / Claude sell -----------------
    def arm(self, req: dict) -> dict:
        """Park an order that fires by itself at the right moment. Same checks as a normal order when it fires."""
        if req.get("claude_full"):
            cc = self.claude_cfg()
            req = dict(req, mode=cc["mode"], confirm=cc["mode"] == "real", ai_manage=True, stop_mode="claude",
                       entry_mode="claude")
        with self.lock:
            mode = "real" if req.get("mode") == "real" else "paper"
            o = req.get("order") or {}
            side = "SELL" if req.get("side") == "SELL" else "BUY"
            how = req["entry_mode"]
            if not o.get("symbol") or not o.get("token"):
                raise ValueError("Missing instrument")
            if mode == "real":
                if not self.allow_live:
                    raise ValueError("Real trading is off. Turn on the 'Real trading' switch at the top first.")
                if not req.get("confirm"):
                    raise ValueError("Real orders need your confirmation")
                if self.state.get("kill_switch"):
                    raise ValueError("Kill switch is ON. Turn it off first.")
            if self.target_hit(mode):
                raise ValueError("Daily profit target already reached. Done for the day.")
            for x in self.state["trades"]:
                if x["state"] == "ARMED" and x["token"] == str(o["token"]) and x["side"] == side and x["mode"] == mode:
                    raise ValueError("There is already an auto order waiting for this one. Untick it first to change it.")
            want = float(req["price"]) if req.get("price") else None
            fire_req = {k: v for k, v in req.items() if k not in ("entry_mode", "price")}
            t = {"id": uuid.uuid4().hex[:10], "created": now_ist().strftime("%Y-%m-%d %H:%M:%S"), "mode": mode,
                 "kind": o.get("kind", "stock"), "key": req.get("key") or o["symbol"], "symbol": o["symbol"],
                 "token": str(o["token"]), "exchange": o.get("exchange", "NSE"), "side": side, "lot": int(o.get("lot") or 1),
                 "qty": int(float(req.get("lots") or req.get("qty") or 1)) * (int(o.get("lot") or 1) if o.get("kind") not in ("stock", "holding") else 1),
                 "product": self._product(o.get("kind", "stock"), req.get("product"), o.get("exchange", "NSE")),
                 "state": "ARMED", "entry_mode": how, "claude_full": bool(req.get("claude_full")), "max_loss_pct": float(req.get("max_loss_pct") or 5), "want_price": want, "arm_req": fire_req, "armed_ts": time.time(),
                 "target": req.get("target"), "soft_stop": req.get("stop"), "signal": req.get("signal") or {},
                 "ltp": None, "pnl": 0.0, "pnl_pct": 0.0, "log": [], "bot": req.get("bot"),
                 "watch": {"status": "waiting for the right moment", "reasons": []}}
            who = "Claude picks the entry" if how == "claude" else (
                f"buys when the price reaches {want}" if side == "BUY" and want else
                f"sells when the price reaches {want}" if want else "enters when the signal, price and news line up")
            self._note(t, f"{'Claude' if how == 'claude' else 'Auto'} {side.lower()} armed ({mode}): {who}. "
                          "Cancelled automatically at the end of the day.")
            self.state["trades"].append(t)
            self.dlog.write("ARM", f"{how} {side} armed for {o['symbol']} x{t['qty']}", t,
                            signal=t["signal"], target=t["target"], stop=t["soft_stop"], want=want,
                            max_loss_pct=t["max_loss_pct"], instrument=t["kind"])
            self._save()
            return t

    # ---- Auto Trade: one button per tab; picks, enters and exits on its own within your limits ----------
    BOT_LISTS = {"stocks": ["stocks"], "commodities": ["commodities"], "futures": ["futures"],
                 "indexopt": ["index_options_buy"], "comopt": ["commodity_options_buy"], "options": ["options_buy"]}
    BOT_NAMES = {"stocks": "Stocks", "commodities": "Commodities", "futures": "Futures", "indexopt": "Index options",
                 "comopt": "Commodity options", "options": "Stock options"}

    def autotrade(self, req: dict) -> dict:
        """Start or stop Auto Trade for one tab. Start needs: max_trades, max_loss (₹), profit_target (₹)."""
        cat = req.get("cat")
        if cat not in self.BOT_LISTS:
            raise ValueError("Unknown tab for Auto Trade")
        with self.lock:
            bots = self.state.setdefault("bots", {})
            if not req.get("on"):
                b = bots.get(cat)
                if b and b.get("on"):
                    self._bot_stop(cat, b, "stopped by you", exit_open=bool(req.get("exit_open")))
                self._save()
                return bots.get(cat) or {}
            n, loss, prof = int(req.get("max_trades") or 0), float(req.get("max_loss") or 0), float(req.get("profit_target") or 0)
            if n < 1 or loss <= 0 or prof <= 0:
                raise ValueError("Give the number of trades (1+), the maximum loss (₹) and the profit target (₹)")
            mode = "real" if req.get("mode") == "real" else "paper"
            if mode == "real":
                if not self.allow_live:
                    raise ValueError("Real trading is off. Turn on the 'Real trading' switch at the top first.")
                if not req.get("confirm"):
                    raise ValueError("Real Auto Trade needs your confirmation")
                if self.state.get("kill_switch"):
                    raise ValueError("Kill switch is ON. Turn it off first.")
            bots[cat] = {"cat": cat, "name": self.BOT_NAMES[cat], "on": True, "mode": mode, "max_trades": n,
                         "max_loss": loss, "profit_target": prof, "started": now_ist().strftime("%Y-%m-%d %H:%M:%S"),
                         "run": uuid.uuid4().hex[:8], "status": "looking for the best trade", "log": []}
            self._bot_note(bots[cat], f"Started ({mode}): up to {n} trades, stop at −₹{loss:,.0f} loss or +₹{prof:,.0f} profit")
            self._save()
            return bots[cat]

    def _bot_note(self, b: dict, msg: str) -> None:
        b.setdefault("log", []).append(f"{now_ist().strftime('%H:%M:%S')} {msg}")
        b["log"] = b["log"][-30:]
        self.log(f"Auto Trade {b['name']}: {msg}")
        self.dlog.write("BOT", f"{b['name']}: {msg}", None, bot=f"{b.get('cat')}:{b.get('run')}")

    def _bot_trades(self, b: dict) -> list[dict]:
        tag = f"{b['cat']}:{b['run']}"
        return [t for t in self.state["trades"] if t.get("bot") == tag]

    def _risk_per_trade(self, b: dict, st: dict) -> float:
        """Rupees one new trade may lose. Paper with no day caps: the run's max loss split over its planned trades,
        the same for every trade (it does not shrink after losses, or the next trades would get a 1% stop)."""
        if self._no_day_caps(b.get("mode")):
            return float(b["max_loss"]) / max(1, int(b.get("max_trades") or 1))
        left = b["max_loss"] + min(0.0, st["net"])                     # loss budget still unused
        n = b["max_trades"] - st["entered"]
        return left / max(1, n) if n > 1 else left

    def _no_day_caps(self, mode: str | None) -> bool:
        """Antony (22 Dec): paper has no daily cap on the number of trades or losses: just carry on.
        Real trading keeps its limits (and is locked anyway)."""
        return mode == "paper" and not self.cfg.get("paper_day_limits", False)

    def _loss_stops(self, b: dict) -> bool:
        """Antony (22 Dec): paper is the analysis phase, so a paper run keeps trading (and learning) after a bad day;
        each trade's own stop and early exits still apply. Real runs always stop at their max loss."""
        return not self._no_day_caps(b.get("mode")) and (b.get("mode") == "real" or bool(self.cfg.get("paper_day_loss_stop", False)))

    def _bot_stop(self, cat: str, b: dict, why: str, exit_open: bool = True) -> None:
        b["on"], b["status"], b["stopped"] = False, f"stopped: {why}", now_ist().strftime("%H:%M:%S")
        for t in self._bot_trades(b):
            if t["state"] == "ARMED":
                t["state"] = "CANCELLED"; self._note(t, f"Auto Trade stopped ({why})")
            elif exit_open and t["state"] in ("OPEN", "PENDING"):
                try:
                    self._exit(t, f"Auto Trade stopped: {why}", t.get("ltp"))
                except Exception as e:
                    self._note(t, f"Auto Trade could not exit: {e}")
        self._bot_note(b, f"Stopped: {why}")

    def bot_status(self, b: dict) -> dict:
        ts = self._bot_trades(b)
        net = sum((t.get("net_pnl") if t.get("net_pnl") is not None else (t.get("pnl") or 0)) for t in ts
                  if t["state"] in ("OPEN", "EXITING", "CLOSED"))
        entries = [t for t in ts if t["state"] in ("OPEN", "EXITING", "CLOSED", "PENDING")]
        return {"net": round(net, 2), "entered": len(entries), "open": sum(t["state"] in ("OPEN", "EXITING", "PENDING") for t in ts),
                "waiting": sum(t["state"] == "ARMED" for t in ts), "trades": [
                    {"symbol": t["symbol"], "state": t["state"], "net": t.get("net_pnl", t.get("pnl")),
                     "entry": t.get("entry_price"), "exit": t.get("exit_price"), "why": t.get("exit_reason")} for t in ts
                    if t["state"] not in ("CANCELLED", "EXPIRED", "FIRED")]}

    def _bots_tick(self) -> None:
        bots = self.state.get("bots") or {}
        for cat, b in bots.items():
            if not b.get("on"):
                continue
            st = self.bot_status(b)
            b.update(net=st["net"], entered=st["entered"])
            if self.state.get("kill_switch"):
                self._bot_stop(cat, b, "kill switch", exit_open=False); continue
            if st["net"] <= -b["max_loss"] and self._loss_stops(b):
                self._bot_stop(cat, b, f"max loss reached (₹{st['net']:,.0f})"); continue
            if st["net"] >= b["profit_target"]:
                self._bot_stop(cat, b, f"profit target reached (+₹{st['net']:,.0f})"); continue
            if str(b["started"])[:10] != now_ist().strftime("%Y-%m-%d"):
                self._bot_stop(cat, b, "new day", exit_open=False); continue
            for t in self._bot_trades(b):                    # a pick the entry rules cancelled is not picked again
                if t["state"] in ("CANCELLED", "EXPIRED") and t["token"] not in (b.get("skipped") or []):
                    b.setdefault("skipped", []).append(t["token"])
                    self._bot_note(b, f"Skipped {t['symbol']}: {((t.get('log') or [{}])[-1].get('msg') or '')[:160]}")
            if st["open"] or st["waiting"]:
                b["status"] = (f"in a trade ({st['entered']}/{b['max_trades']}), P&L {st['net']:+,.0f}" if st["open"]
                               else "waiting for the right entry on its pick")
                continue
            if st["entered"] >= b["max_trades"] and not self._no_day_caps(b.get("mode")):
                self._bot_stop(cat, b, f"all {b['max_trades']} trades done, P&L ₹{st['net']:+,.0f}"); continue
            if not self._exchange_open("MCX" if cat in ("commodities", "comopt") else "NSE"):
                b["status"] = "market closed: waiting for it to open"; continue
            until, _blk = self._loss_guard(b)
            if time.time() < until:
                b["status"] = f"cooling down after a loss until {datetime.fromtimestamp(until, IST).strftime('%H:%M')}"; continue
            if time.time() < self.hold_entries_until:
                b["status"] = "prices just came back after a gap: waiting for fresh data"; continue
            pick = self._bot_pick(cat, b, st)
            if not pick:
                continue
            row, why = pick
            o = row["order"]
            units = (row.get("units") or o.get("lot") or 1) if o.get("kind") != "stock" else (row.get("qty") or 1)
            entry = row.get("entry") or row.get("price")
            stop_loss_rs = abs(entry - row["stop"]) * units if row.get("stop") else entry * units * 0.05
            per_trade_cap = self._risk_per_trade(b, st)
            max_loss_pct = max(1.0, min(self._bot_max_loss_pct(o.get("kind"), float(DEFAULT_MAX_LOSS.get(o.get("kind"), 5))),
                                        per_trade_cap / (entry * units) * 100))
            req = {"mode": b["mode"], "side": o["side"], "key": row.get("key"), "order": o,
                   "lots": row.get("qty") if o.get("kind") == "stock" else 1,
                   "qty": row.get("qty") if o.get("kind") == "stock" else 1, "entry_mode": "auto",
                   "target": row.get("target"), "stop": row.get("stop"), "max_loss_pct": round(max_loss_pct, 1),
                   "product": "INTRADAY", "auto_target": True, "smart_stop": True, "exit_on_bad_news": True,
                   "stop_mode": "claude" if self._ai_on() else "smart", "ai_manage": self._ai_on(),
                   "confirm": b["mode"] == "real", "bot": f"{cat}:{b['run']}",
                   "signal": {"action": row.get("action"), "score": row.get("score"), "confidence": row.get("confidence"),
                              "est": row.get("est")}}
            try:
                self.arm(req)
                b["status"] = f"picked {o['symbol']}: waiting for the right entry"
                self._bot_note(b, f"Trade {st['entered'] + 1}/{b['max_trades']}: {o['side']} {o['symbol']} ({why}); "
                                  f"stop-loss risk ≈ ₹{min(stop_loss_rs, per_trade_cap):,.0f}, max loss {max_loss_pct:.1f}%")
            except Exception as e:
                b["status"] = f"could not place: {e}"

    # ---- Scalp (paper): many quick trades, fixed points target and stop, time exit, results recorded by band -------
    SCALP_POINTS = {"SENSEX": 20, "BANKNIFTY": 10, "NIFTY": 5, "FINNIFTY": 5, "MIDCPNIFTY": 5, "NIFTYNXT50": 10,
                    "BANKEX": 10, "SENSEX50": 10}
    SCALP_LISTS = {"indexopt": "index_options_buy", "comopt": "commodity_options_buy"}

    def _scalp_points(self, key: str, exchange: str) -> float:
        pts = {**self.SCALP_POINTS, **(self.cfg.get("scalp_points") or {})}
        k = str(key or "").upper()
        if k in pts:
            return float(pts[k])
        return float(self.cfg.get("scalp_points_mcx", 3) if exchange == "MCX" else self.cfg.get("scalp_points_default", 5))

    def _scalp_levels(self, r: dict, key: str, exchange: str, share_pct: float) -> tuple[float, float, str]:
        """Scalp target = share_pct (25%) of this pick's own predicted move (premium points); stop = the same share of
        its own stop distance, so the model's reward:risk is kept. Floor: half of the index's usual points (Nifty 2.5,
        Bank Nifty 5, Sensex 10, MCX 1.5) so charges and the spread can't eat the whole move. No target: usual points."""
        base = self._scalp_points(key, exchange)
        floor = round(base * float(self.cfg.get("scalp_floor_share", 0.5)), 2)
        try:
            e, tg, sp = float(r["entry"]), float(r.get("target") or 0), float(r.get("stop") or 0)
        except (TypeError, ValueError, KeyError):
            e = tg = sp = 0
        share = share_pct / 100
        if e and tg and abs(tg - e) > 0:
            full = abs(tg - e)
            pts = max(floor, round(full * share, 2))
            spts = max(floor, round(abs(e - sp) * share, 2)) if sp else pts
            return pts, spts, (f"Normal target {full:.1f} pts → {share_pct:.0f}% = {full * share:.1f}"
                               + (f" (raised to the {floor} floor)" if full * share < floor else "")
                               + (f"; stop {share_pct:.0f}% of the normal {abs(e - sp):.1f}" if sp else ""))
        return base, base, f"no predicted target: usual {base} points"

    @staticmethod
    def _band(v: float) -> str:
        v = float(v or 0)
        if v >= 75:
            return "75+"
        lo = int(v // 5 * 5)
        return f"{lo}-{lo + 5}"

    def _scalp_chart(self, ex: str, token: str) -> dict | None:
        """Patterns from the last 2 hours of the UNDERLYING's 1-minute candles (index / future). Fetched from Angel at
        most once a minute per underlying, and only one underlying per tick, so it stays far inside the rate limit."""
        from trader.strategy.patterns import analyse
        cache = self.__dict__.setdefault("_pat_cache", {})
        key = f"{ex}:{token}"
        got = cache.get(key)
        if got and time.time() - got[0] < float(self.cfg.get("scalp_chart_refresh_s", 60)):
            return got[1]
        if getattr(self, "_pat_fetched_this_tick", False):
            return got[1] if got else None
        c = self.get_client()
        if not c or not hasattr(c, "candles"):
            return got[1] if got else None
        self._pat_fetched_this_tick = True
        try:
            end = datetime.now()
            rows = c.candles(ex, str(token), "ONE_MINUTE", end - timedelta(hours=4), end)
            res = analyse(rows, bars=int(self.cfg.get("scalp_chart_bars", 120)))
        except Exception as e:
            res = {"error": str(e)[:120], "patterns": [], "tf": {}, "bars": 0}
        cache[key] = (time.time(), res)
        return res

    CHART_DEFAULTS = [("NIFTY", "NSE", "99926000"), ("BANKNIFTY", "NSE", "99926009"), ("SENSEX", "BSE", "99919000")]

    def chart_list(self) -> list[dict]:
        """Underlyings for the Pattern chart: the main indices plus every index/commodity behind an option signal."""
        seen, out = set(), []
        for k, ex, tok in self.CHART_DEFAULTS:
            seen.add(tok); out.append({"key": k, "exchange": ex, "token": tok})
        recs = (self.get_payload() or {}).get("recommendations") or {}
        for lst in ("index_options_buy", "commodity_options_buy", "commodities"):
            for r in recs.get(lst, []):
                if r.get("u_token") and r["u_token"] not in seen:
                    seen.add(r["u_token"]); out.append({"key": r.get("key"), "exchange": r.get("u_ex"), "token": r["u_token"]})
        return out

    def chart_view(self, ex: str, token: str) -> dict:
        """Last ~2 hours of 1-minute candles for the Pattern chart, the live price on the last candle, the patterns
        found at every minute (to mark on the chart) and what fires right now."""
        from trader.strategy.patterns import analyse
        from trader.data.candles import parse_rows
        cache = self.__dict__.setdefault("_chart_cache", {})
        key = f"{ex}:{token}"
        got = cache.get(key)
        if not got or time.time() - got[0] > float(self.cfg.get("chart_refresh_s", 30)):
            c = self.get_client()
            rows = []
            if c and hasattr(c, "candles"):
                end = datetime.now()
                try:
                    rows = c.candles(ex, str(token), "ONE_MINUTE", end - timedelta(hours=4), end)
                except Exception as e:
                    return {"error": f"Angel candles: {e}", "candles": [], "marks": []}
            cand = parse_rows(rows)[-150:]
            marks = []
            for i in range(30, len(cand) + 1):
                for pt in analyse(cand[:i], bars=120)["patterns"]:
                    marks.append({"i": i - 1, "name": pt["name"], "dir": pt["dir"]})
            got = (time.time(), cand, marks)
            cache[key] = got
        _t, cand, marks = got
        cand = [list(x) for x in cand]
        bk = self._book_cached(ex, token, 10) or {}
        live = bk.get("ltp")
        if live and cand:                                        # move the last candle with the live price
            last = cand[-1]
            last[2], last[3], last[4] = max(last[2], live), min(last[3], live), live
        now = analyse([tuple(x) for x in cand], bars=120) if cand else {"patterns": [], "tf": {}, "trend": 0}
        rec = self._pattern_record()
        return {"candles": [[str(x[0])[11:16], x[1], x[2], x[3], x[4], x[5]] for x in cand], "marks": marks,
                "now": now["patterns"], "tf": now.get("tf"), "trend": now.get("trend"), "live": live,
                "record": rec, "updated": now_ist().strftime("%H:%M:%S")}

    def _pattern_record(self) -> dict[str, dict]:
        """Win rate after charges per pattern name, from closed scalps."""
        out: dict[str, dict] = {}
        for t in self.state["trades"]:
            if not t.get("scalp") or t["state"] != "CLOSED":
                continue
            for name in (t.get("scalp_info") or {}).get("patterns") or ["none"]:
                a = out.setdefault(name, {"trades": 0, "wins": 0})
                a["trades"] += 1
                a["wins"] += self._net_of(t) > 0
        return out

    def scalp_set(self, req: dict) -> dict:
        with self.lock:
            sc = self.state.setdefault("scalp", {})
            if "on" in req:
                sc["on"] = bool(req["on"])
                if sc["on"]:
                    sc["run"] = uuid.uuid4().hex[:8]
                    sc["started"] = now_ist().strftime("%Y-%m-%d %H:%M:%S")
            for k, cast, lo, hi in (("lots", int, 1, 50), ("max_open", int, 1, 6), ("hold_min", float, 1, 30),
                                    ("min_sure", float, 40, 95), ("share_pct", float, 5, 100)):
                if req.get(k) not in (None, ""):
                    sc[k] = max(lo, min(hi, cast(req[k])))
            if req.get("cats") is not None:
                sc["cats"] = [c for c in req["cats"] if c in self.SCALP_LISTS] or ["indexopt"]
            sc.setdefault("lots", int(self.cfg.get("scalp_lots", 10)))
            sc.setdefault("max_open", int(self.cfg.get("scalp_max_open", 3)))
            sc.setdefault("hold_min", float(self.cfg.get("scalp_hold_min", 5)))
            sc.setdefault("min_sure", float(self.cfg.get("scalp_min_sure", 50)))
            sc.setdefault("cats", ["indexopt", "comopt"])
            sc.setdefault("share_pct", float(self.cfg.get("scalp_target_share_pct", 25)))
            self.dlog.write("BOT", f"Scalp (paper) {'ON' if sc.get('on') else 'off'}: {sc['lots']} lots, max {sc['max_open']} open, "
                                   f"exit after {sc['hold_min']} min, min sure {sc['min_sure']}%", None)
            self._save()
            return sc

    def _scalp_trade_tick(self, t: dict, ltp: float, sgn: int) -> bool:
        """Fixed points from the actual fill: target = entry + points, stop = entry - points; exit after hold_min."""
        e = t.get("entry_price")
        if not e:
            return False
        info = t.setdefault("scalp_info", {})
        if not info.get("set"):
            pts = info.get("points") or 5
            spts = info.get("stop_points") or pts
            t["target"] = round_tick(e + pts * sgn, float(t.get("tick") or 0.05))
            t["soft_stop"] = round_tick(e - spts * sgn, float(t.get("tick") or 0.05))
            info["set"] = True
            info["opened_ts"] = time.time()
            self._note(t, f"Scalp: target {t['target']} (+{pts} pts), stop {t['soft_stop']} (-{spts} pts), "
                          f"exit after {info.get('hold_min', 5)} min. {info.get('how', '')}")
        hold = float(info.get("hold_min") or 5) * 60
        if time.time() - info.get("opened_ts", time.time()) > hold:
            self._exit(t, f"scalp time exit after {hold / 60:.0f} min", ltp)
            return True
        return False

    def _scalp_tick(self) -> None:
        sc = self.state.get("scalp") or {}
        if not sc.get("on"):
            return
        if self.cfg.get("scalp_paused"):
            sc["status"] = "paused in settings (scalp_paused): no new scalps"
            return
        mine = [t for t in self.state["trades"] if str(t.get("bot") or "").startswith("scalp:")]
        live = [t for t in mine if t["state"] in ("PENDING", "OPEN", "EXITING")]
        if self.state.get("kill_switch"):
            sc["status"] = "kill switch is ON"
            return
        if len(live) >= int(sc.get("max_open", 3)):
            sc["status"] = f"{len(live)} scalps open (max {sc.get('max_open', 3)})"
            return
        recs = (self.get_payload() or {}).get("recommendations") or {}
        busy_keys = {t.get("key") for t in live}
        cool = float(self.cfg.get("scalp_cooldown_s", 60))
        recent = {t.get("key"): t for t in mine if t["state"] == "CLOSED" and t.get("closed")}
        done_bands: dict[str, int] = {}
        for t in mine:
            if t.get("scalp_info"):
                bd = t["scalp_info"].get("sure_band")
                done_bands[bd] = done_bands.get(bd, 0) + 1
        cands, why_last = [], None
        for cat in sc.get("cats") or ["indexopt"]:
            for r in recs.get(self.SCALP_LISTS[cat], []):
                o, e = r.get("order") or {}, r.get("est") or {}
                if not o.get("token") or r.get("action") != "BUY" or o.get("kind") != "option_buy":
                    continue
                ex = o.get("exchange") or "NSE"
                if not self._exchange_open(ex):
                    continue
                sure = ((e.get("win_prob") or 0) + (r.get("confidence") or 0)) / 2
                if sure < float(sc.get("min_sure", 50)):
                    continue
                key = r.get("key")
                if key in busy_keys:
                    continue
                last = recent.get(key)
                if last:
                    try:
                        ago = time.time() - datetime.strptime(str(last["closed"])[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=IST).timestamp()
                        if ago < cool:
                            continue
                    except ValueError:
                        pass
                hm = now_ist().strftime("%H:%M")
                first = self.cfg.get("bot_first_entry_mcx", "09:15") if ex == "MCX" else self.cfg.get("bot_first_entry", "09:30")
                last_e = self.cfg.get("scalp_last_entry_mcx", "23:00") if ex == "MCX" else self.cfg.get("scalp_last_entry", "15:00")
                if hm < str(first) or hm >= str(last_e):
                    why_last = f"outside scalp hours ({first}-{last_e})"
                    continue
                pts, stop_pts, how = self._scalp_levels(r, key, ex, float(sc.get("share_pct", 25)))
                bk = self._book_cached(ex, o["token"], 10) or {}
                bid, ask = bk.get("bid"), bk.get("ask")
                if not bid or not ask:
                    why_last = f"{o['symbol']}: no live bid/ask"
                    continue
                if ask - bid > pts * float(self.cfg.get("scalp_max_spread_share", 0.25)):
                    why_last = f"{o['symbol']}: spread {ask - bid:.2f} too wide for a {pts}-point scalp"
                    continue
                d = self._direction_of("option_buy", o["symbol"], "BUY")
                chart = self._scalp_chart(r.get("u_ex") or ex, r.get("u_token")) if r.get("u_token") else None
                pats = [x for x in ((chart or {}).get("patterns") or []) if x["dir"] == d]
                if self.cfg.get("scalp_need_pattern", True):
                    if chart is None:
                        why_last = f"{o['symbol']}: waiting for the 1-minute chart of {r.get('key')}"
                        continue
                    if not pats:
                        why_last = (f"{o['symbol']}: no 1-minute pattern pointing {d} on {r.get('key')} "
                                    f"(5m trend {(chart or {}).get('trend', 0):+d})")
                        continue
                    # learn: stop using a pattern that keeps losing after charges
                    rec = self._pattern_record()
                    min_n, min_win = int(self.cfg.get("scalp_pattern_min_trades", 15)), float(self.cfg.get("scalp_pattern_min_win", 45))
                    good = [x for x in pats if not (rec.get(x["name"], {}).get("trades", 0) >= min_n and
                                                    100 * rec[x["name"]]["wins"] / rec[x["name"]]["trades"] < min_win)]
                    if not good:
                        why_last = f"{o['symbol']}: only losing patterns right now ({', '.join(x['name'] for x in pats)})"
                        continue
                    pats = good
                same = sum(1 for t in live if self._direction_of(t["kind"], t["symbol"], t["side"]) == d)
                if same >= int(self.cfg.get("bot_max_same_direction", 2) or 99):
                    why_last = f"already {same} scalps betting the same way"
                    continue
                band = self._band(sure)
                pscore = max([x["strength"] for x in pats] or [0])
                cands.append((done_bands.get(band, 0), -pscore, -sure, r, o, sure, (pts, stop_pts, how, pats, chart), bk))
        if not cands:
            sc["status"] = f"no scalp right now{(': ' + why_last) if why_last else ''}"
            return
        cands.sort(key=lambda c: (c[0], c[1], c[2]))  # spread over the sureness bands, then strongest pattern, then surest
        _n, _p, _s, r, o, sure, lv, bk = cands[0]
        pts, stop_pts, how, pats, chart = lv
        lot = int(r.get("units") or o.get("lot") or 1)
        lots = int(sc.get("lots", 10))
        depth = bk.get("ask_qty") or 0
        if depth:
            lots = min(lots, max(1, int(depth * 0.5 // lot)))
        per = float(bk["ask"]) * lot * float(o.get("mult") or 1)
        lots = max(1, min(lots, int(self.paper_balance() * 0.9 // per) if per else lots))
        conf = float(r.get("confidence") or 0)
        try:
            t = self.place({"mode": "paper", "side": "BUY", "key": r.get("key"), "order": o, "lots": lots,
                            "order_type": "MARKET", "stop_mode": "hard", "auto_target": True, "smart_stop": False,
                            "exit_on_bad_news": False, "max_loss_pct": 60, "product": "INTRADAY",
                            "bot": f"scalp:{sc.get('run')}",
                            "signal": {"action": "BUY", "confidence": conf, "est": r.get("est")}})
        except ValueError as e:
            sc["status"] = f"could not place {o['symbol']}: {e}"
            return
        t["scalp"] = True
        t["scalp_info"] = {"patterns": [x["name"] for x in pats], "trend_5m": (chart or {}).get("trend"),
                           "tf": (chart or {}).get("tf"), "points": pts, "stop_points": stop_pts, "how": how, "hold_min": float(sc.get("hold_min", 5)), "sure": round(sure),
                           "confidence": round(conf), "win": (r.get("est") or {}).get("win_prob"),
                           "sure_band": self._band(sure), "conf_band": self._band(conf), "lots": lots,
                           "underlying": r.get("key")}
        sc["status"] = f"scalped {o['symbol']} × {lots} lots ({round(sure)}% sure, +{pts} / -{stop_pts} pts)"
        self.dlog.write("BUY", f"Scalp {o['symbol']} x{lots} lots: {round(sure)}% sure, confidence {round(conf)}%, "
                               f"+{pts}/-{stop_pts} pts, patterns: {', '.join(x['name'] for x in pats) or 'none'}", t)

    def scalp_stats(self) -> dict:
        rows = [t for t in self.state["trades"] if t.get("scalp") and t["state"] == "CLOSED"]

        def agg(key):
            out: dict[str, dict] = {}
            for t in rows:
                k = (t.get("scalp_info") or {}).get(key) or "?"
                a = out.setdefault(k, {"band": k, "trades": 0, "wins": 0, "net": 0.0})
                n = self._net_of(t)
                a["trades"] += 1
                a["wins"] += n > 0
                a["net"] += n
            for a in out.values():
                a["win_pct"] = round(100 * a["wins"] / a["trades"]) if a["trades"] else 0
                a["avg"] = round(a["net"] / a["trades"]) if a["trades"] else 0
                a["net"] = round(a["net"])
            return sorted(out.values(), key=lambda a: a["band"])
        recent = sorted(rows, key=lambda t: str(t.get("closed")), reverse=True)[:15]
        tot = sum(self._net_of(t) for t in rows)
        pat_rows: dict[str, dict] = {}
        for t in rows:
            for name in (t.get("scalp_info") or {}).get("patterns") or ["none"]:
                a = pat_rows.setdefault(name, {"band": name, "trades": 0, "wins": 0, "net": 0.0})
                n = self._net_of(t)
                a["trades"] += 1; a["wins"] += n > 0; a["net"] += n
        for a in pat_rows.values():
            a["win_pct"] = round(100 * a["wins"] / a["trades"]); a["avg"] = round(a["net"] / a["trades"]); a["net"] = round(a["net"])
        return {"by_pattern": sorted(pat_rows.values(), key=lambda a: -a["win_pct"]), "by_sure": agg("sure_band"), "by_conf": agg("conf_band"), "by_underlying": agg("underlying"),
                "total": {"trades": len(rows), "wins": sum(self._net_of(t) > 0 for t in rows), "net": round(tot)},
                "recent": [{"time": str(t.get("closed"))[5:16], "symbol": t["symbol"], "lots": (t.get("scalp_info") or {}).get("lots"),
                            "sure": (t.get("scalp_info") or {}).get("sure"), "conf": (t.get("scalp_info") or {}).get("confidence"),
                            "entry": t.get("entry_price"), "exit": t.get("exit_price"), "net": round(self._net_of(t)),
                            "patterns": (t.get("scalp_info") or {}).get("patterns"),
                            "why": (t.get("exit_reason") or "")[:40]} for t in recent]}

    # ---- missed picks: top picks Auto buy did NOT buy, with the reason and how they did afterwards ---------------
    def _miss(self, p: dict, why: str) -> str:
        """Record a skipped top pick once per day (reason kept up to date) so you can judge if the rules cost money."""
        day = now_ist().strftime("%Y-%m-%d")
        box = self.state.setdefault("missed", {}).setdefault(day, {})
        o = p["row"].get("order") or {}
        m = box.get(p["token"])
        if m is None:
            if len(box) >= 40 or float(p.get("sure") or 0) < float(self.cfg.get("missed_min_sure", 50)):
                return why
            bk = self._book_cached(o.get("exchange") or "NSE", p["token"]) or {}
            sg = 1 if p["side"] == "BUY" else -1
            px = (bk.get("ask") if sg > 0 else bk.get("bid")) or bk.get("ltp") or p["row"].get("entry")
            units = int(p.get("units") or 1) if o.get("kind") != "stock" else 1
            m = box[p["token"]] = {"time": now_ist().strftime("%H:%M"), "symbol": p["symbol"], "tab": p.get("tab"),
                                   "side": p["side"], "exchange": o.get("exchange") or "NSE", "sure": p["sure"],
                                   "confidence": p.get("confidence"), "price": px, "target": p["row"].get("target"),
                                   "stop": p["row"].get("stop"), "units": units,
                                   "unit": "share" if o.get("kind") == "stock" else "lot",
                                   "mult": float(p["row"].get("mult") or o.get("mult") or 1), "reasons": []}
        r = why.split(": ", 1)[-1]
        if not m["reasons"] or m["reasons"][-1]["why"] != r:
            m["reasons"].append({"t": now_ist().strftime("%H:%M"), "why": r})
            m["reasons"] = m["reasons"][-6:]
        return why

    def _missed_tick(self) -> None:
        day = now_ist().strftime("%Y-%m-%d")
        allm = self.state.get("missed") or {}
        for d in [d for d in allm if d < (now_ist() - timedelta(days=10)).strftime("%Y-%m-%d")]:
            allm.pop(d, None)
        bought = {t["token"] for t in self.state["trades"] if str(t.get("created", "")).startswith(day)
                  and t["state"] in ("OPEN", "EXITING", "CLOSED", "PENDING")}
        for tok, m in (allm.get(day) or {}).items():
            m["bought_later"] = tok in bought
            bk = self._book_cached(m["exchange"], tok, 600) or {}
            sg = 1 if m["side"] == "BUY" else -1
            px = (bk.get("bid") if sg > 0 else bk.get("ask")) or bk.get("ltp")       # what you could sell it at now
            if not px or not m.get("price"):
                continue
            m["now"] = px
            m["best"] = max(m.get("best") or px, px) if sg > 0 else min(m.get("best") or px, px)
            m["worst"] = min(m.get("worst") or px, px) if sg > 0 else max(m.get("worst") or px, px)
            if not m.get("hit"):
                if m.get("target") and (px - m["target"]) * sg >= 0:
                    m["hit"] = f"target at {now_ist().strftime('%H:%M')}"
                elif m.get("stop") and (px - m["stop"]) * sg <= 0:
                    m["hit"] = f"stop at {now_ist().strftime('%H:%M')}"
            per = m["units"] * m["mult"]
            m["pnl_now"] = round((px - m["price"]) * sg * per)
            m["pnl_best"] = round((m["best"] - m["price"]) * sg * per)
            m["pnl_worst"] = round((m["worst"] - m["price"]) * sg * per)

    def _same_way_full(self, b: dict, o: dict, side: str) -> str | None:
        """At most bot_max_same_direction (2) open or waiting Auto buy picks betting the same way (up or down).
        11 Dec: 5 puts bought together at 9:30 all lost when the market rose."""
        lim = int(self.cfg.get("bot_max_same_direction", 2) or 0)
        if not lim:
            return None
        d = self._direction_of(o.get("kind", "stock"), o.get("symbol", ""), side)
        key = o.get("key")
        if self.cfg.get("bot_one_per_underlying", True) and key:
            # 15 Dec: TIINDIA put + TIINDIA short at 10:08 = one bet doubled, both stopped (−₹5,391)
            for t in self._bot_trades(b):
                if t["state"] in ("ARMED", "PENDING", "OPEN", "EXITING") and t.get("key") == key:
                    return f"already holding a {key} trade (one bet per stock/index)"
        same = sum(1 for t in self._bot_trades(b) if t["state"] in ("ARMED", "PENDING", "OPEN", "EXITING")
                   and self._direction_of(t["kind"], t["symbol"], t["side"]) == d)
        if same >= lim:
            return f"already {same} picks betting on a {'rise' if d == 'up' else 'fall'} (max {lim} the same way)"
        return None

    def _pick_comment(self, p: dict, b: dict, rank: int) -> dict:
        """One-line status for a ranking row: what Auto buy is doing with this pick right now, and why.
        Returns {"kind": bought|waiting|skip|ready|info, "text": ...}."""
        try:
            day = now_ist().strftime("%Y-%m-%d")
            mine = [t for t in self.state["trades"] if t["token"] == p["token"] and str(t.get("created", "")).startswith(day)
                    and str(t.get("bot") or "").startswith("best:")]
            for t in sorted(mine, key=lambda t: t["created"], reverse=True):
                hm = str(t["created"])[11:16]
                if t["state"] in ("OPEN", "EXITING"):
                    return {"kind": "bought", "text": f"Bought {hm} · open, P&L ₹{(t.get('net_pnl') or t.get('pnl') or 0):+,.0f}"}
                if t["state"] == "CLOSED":
                    return {"kind": "bought", "text": f"Bought {hm} · closed ₹{self._net_of(t):+,.0f} ({(t.get('exit_reason') or '')[:50]})"}
                if t["state"] == "PENDING":
                    return {"kind": "waiting", "text": f"Order placed {hm} · " + ("resting, waiting for sellers (thin book)"
                                                                               if t.get("rest") else "waiting for fill")}
                if t["state"] == "ARMED":
                    return {"kind": "waiting", "text": f"Picked {hm} · {(t.get('watch') or {}).get('status', 'waiting for entry')[:90]}"}
            mode = b.get("mode") or "paper"
            if p.get("open") is False:
                return {"kind": "skip", "text": "Market closed"}
            o = p["row"].get("order") or {}
            bad = self._bot_quality(p["row"], o, p["sure"], mode)
            if not bad:
                ok, why_x = self._near_expiry_ok(o, p["sure"])
                bad = None if ok else why_x
            if not bad and b.get("on") and b.get("run"):
                bad = self._same_way_full(b, o, p["side"])
            if not bad and b.get("on"):
                _u, blocked = self._loss_guard(b)
                if (p.get("key"), self._direction_of(o.get("kind", "stock"), o["symbol"], p["side"])) in blocked:
                    bad = "same direction lost in the last 30 min"
                elif p["token"] in set(b.get("skipped") or []):
                    bad = "skipped earlier, retried after 30 min"
            if not bad and p.get("fill_qty") is not None and p["fill_qty"] * 0.5 < (p.get("units") or 1):
                bad = None if self.thin_rest(mode) else f"order book too thin for 1 {p.get('unit', 'lot')} ({p.get('liq_why', '')})"
                if bad is None:
                    return {"kind": "ready", "text": "Thin book: will place a resting order for 1 lot"}
            if not bad and b.get("money") and b.get("picks") and p.get("need") and p["need"] > b["money"] / b["picks"]:
                bad = f"1 {p.get('unit', 'lot')} needs ₹{p['need']:,.0f}, more than ₹{b['money'] / b['picks']:,.0f} per pick"
            if bad:
                return {"kind": "skip", "text": "Skipped: " + bad}
            if not b.get("on"):
                return {"kind": "info", "text": "Passes the checks · Auto buy is off"}
            if rank >= int(b.get("picks") or 1):
                return {"kind": "info", "text": f"Passes the checks · not in the top {b.get('picks')} (buys when a slot frees up)"}
            return {"kind": "ready", "text": "Passes the checks · buying next (waits for the right entry price)"}
        except Exception as e:
            return {"kind": "info", "text": f"status not available ({e})"}

    def missed(self, day: str | None = None) -> list[dict]:
        day = day or now_ist().strftime("%Y-%m-%d")
        return sorted((self.state.get("missed") or {}).get(day, {}).values(), key=lambda m: m["time"])

    def _prune_skipped(self, b: dict) -> tuple[set, dict, float]:
        """Skipped picks are retried after skip_retry_min minutes. Returns (still skipped, {token: when}, seconds)."""
        at = b.setdefault("skipped_at", {})
        retry = float(self.cfg.get("skip_retry_min", 30)) * 60
        for tok in list(b.get("skipped") or []):
            at.setdefault(tok, time.time())
            if time.time() - at[tok] > retry:
                b["skipped"].remove(tok)
                at.pop(tok, None)
        return set(b.get("skipped") or []), at, retry

    def _bot_pick(self, cat: str, b: dict, st: dict):
        recs = (self.get_payload() or {}).get("recommendations") or {}
        done = {t["token"] for t in self._bot_trades(b) if t["state"] not in ("CANCELLED", "EXPIRED")}
        tried, _at, _r = self._prune_skipped(b)
        _u, blocked = self._loss_guard(b)
        cash = self.paper_balance() if b["mode"] == "paper" else ((self.funds() or {}).get("available") or 0)
        best, best_key, best_n = None, None, None
        for lst in self.BOT_LISTS[cat]:
            for r in recs.get(lst, []):
                o = r.get("order") or {}
                e = r.get("est") or {}
                if not o.get("token") or o["token"] in done or o["token"] in tried or r.get("lean"):
                    continue
                if r.get("action") not in ("BUY", "SELL") or not r.get("entry") or not r.get("target") or not r.get("stop"):
                    continue
                if e and (e.get("win_prob", 0) < 50 or e.get("expected", 0) <= 0):
                    continue
                if (r.get("key"), self._direction_of(o.get("kind", "stock"), o["symbol"], o.get("side") or r["action"])) in blocked:
                    continue
                sure_r = ((e.get("win_prob") or 0) + (r.get("confidence") or 0)) / 2
                if not self._near_expiry_ok(o, sure_r)[0] or self._bot_quality(r, o, sure_r, b["mode"]):
                    continue
                n_sh = None
                if o.get("kind") == "stock":
                    n_sh, size_why = self._stock_size(r, o.get("side") or r["action"], cash or 0,
                                                      max_loss_rs=self._risk_per_trade(b, st),
                                                      fill_all=False)
                    if n_sh < 1:
                        b.setdefault("small", {})[o["token"]] = size_why
                        continue
                units = (r.get("units") or o.get("lot") or 1) if o.get("kind") != "stock" else n_sh
                liq = liquidity_of(self._book_cached(o.get("exchange") or "NSE", o["token"]), o.get("side") or r["action"],
                                   units, o.get("kind", "stock"))
                if not liq["ok"]:
                    continue
                need = r["entry"] * units / 5 if o.get("kind") == "stock" else r["entry"] * units if o.get("kind") == "option_buy" else (r.get("margin_approx") or r["entry"] * units * 0.2)
                if cash and need > cash:
                    continue
                key = (e.get("expected", 0) if e else 0) * (r.get("confidence") or 0) * (0.6 + 0.4 * liq["score"] / 100)
                if best is None or key > best_key:
                    best, best_key, best_n = r, key, n_sh
        if not best:
            small = list((b.get("small") or {}).values())
            if small and cat == "stocks":
                b["status"] = f"no stock trade worth it right now: {small[-1]}"
                return None
            b["status"] = "no trade good enough right now (needs a BUY/SELL signal, 50%+ win chance, positive expected profit, affordable, buyers and sellers in the order book)"
            return None
        e = best.get("est") or {}
        if best_n:
            best = dict(best, qty=best_n, sized=f"sized to {best_n} shares so the target clears charges")
        return best, f"confidence {best.get('confidence')}%, win chance {e.get('win_prob', '–')}%, expected {e.get('expected', 0):+,} per lot"

    # ---- Auto buy best: one panel at the top, ranks the surest picks across the tabs you tick ----------
    BEST_CATS = {"stocks": ["stocks"], "indexopt": ["index_options_buy"], "options": ["options_buy"],
                 "commodities": ["commodities"], "comopt": ["commodity_options_buy"], "futures": ["futures"]}

    def _need(self, r: dict) -> tuple[float, int, str]:
        """Money for one unit of this row (1 share, or 1 lot), units per unit-of-order and the word for it."""
        o = r.get("order") or {}
        if o.get("kind") == "stock":                      # intraday margin per share
            return float(r["entry"]) / (float(self.cfg.get("stock_intraday_leverage", 5)) or 1), 1, "share"
        units = int(r.get("units") or o.get("lot") or 1)
        if o.get("kind") == "option_buy":
            return float(r["entry"]) * units * float(r.get("mult") or o.get("mult") or 1), units, "lot"
        return float(r.get("margin_approx") or r["entry"] * units * 0.2), units, "lot"

    def _money_in_use(self, t: dict) -> float:
        """Rupees a bot trade ties up: premium for option buys, margin (value / leverage) for intraday stocks."""
        v = (t.get("entry_price") or t.get("want_price") or 0) * t["qty"] * (t.get("mult") or 1)
        if t.get("kind") == "stock" and (t.get("product") or "INTRADAY") == "INTRADAY":
            v /= float(self.cfg.get("stock_intraday_leverage", 5)) or 1
        return v

    def _stock_size(self, row: dict, side: str, money: float, max_loss_rs: float | None = None,
                    fill_all: bool = True) -> tuple[int, str]:
        """How many shares for an intraday stock trade so the move to the target is worth it after charges.
        Uses intraday leverage (trading.stock_intraday_leverage, 5x) on `money`, needs at least
        trading.min_stock_net_profit_inr (₹1,000) net at the target, and keeps the loss at the stop within max_loss_rs.
        Returns (shares, reason); 0 shares = not worth trading."""
        entry, tgt, stp = float(row["entry"]), float(row.get("target") or 0), float(row.get("stop") or 0)
        move = abs(tgt - entry)
        if not move:
            return 0, "no target"
        lev = float(self.cfg.get("stock_intraday_leverage", 5)) or 1
        min_net = float(self.cfg.get("min_stock_net_profit_inr", 1000))
        max_n = int(money // (entry / lev)) if money else 0
        if max_loss_rs and stp and abs(entry - stp) > 0:
            max_n = min(max_n, int(max_loss_rs // abs(entry - stp)))
        if max_n < 1:
            return 0, f"₹{money:,.0f} does not cover 1 share"
        exit_px = tgt

        def net(n):
            return n * move - CH.compute("stock", "INTRADAY", "NSE", side, n, entry, exit_px, self.charge_cfg)["total"]
        if net(max_n) < min_net:
            return 0, (f"not worth it: even {max_n} shares make only ₹{net(max_n):,.0f} at the target after charges "
                       f"(minimum ₹{min_net:,.0f})")
        lo, hi = 1, max_n
        while lo < hi:                                   # fewest shares that clear the minimum
            mid = (lo + hi) // 2
            if net(mid) >= min_net:
                hi = mid
            else:
                lo = mid + 1
        n = max_n if fill_all else max(lo, int(row.get("qty") or 0))
        n = min(n, max_n)
        return n, (f"{n} shares: ≈ ₹{net(n):,.0f} net at the target after charges, needs ₹{n * entry / lev:,.0f} "
                   f"margin ({lev:.0f}x intraday)")

    def best_picks(self, cats: list[str] | None = None, limit: int = 8, open_only: bool = False) -> list[dict]:
        """Rank BUY/SELL rows by how SURE the model is (win chance + confidence), then by return on the money.
        sure = average of win chance and signal confidence; return % = expected profit per lot / money per lot."""
        recs = (self.get_payload() or {}).get("recommendations") or {}
        out = []
        for cat in cats or list(self.BEST_CATS):
            for lst in self.BEST_CATS.get(cat, []):
                for r in recs.get(lst, []):
                    o, e = r.get("order") or {}, r.get("est") or {}
                    if not o.get("token") or r.get("lean") or r.get("action") not in ("BUY", "SELL"):
                        continue
                    is_open = self._exchange_open("MCX" if cat in ("commodities", "comopt") else (o.get("exchange") or "NSE"))
                    if open_only and not is_open:
                        continue
                    if not r.get("entry") or not r.get("target") or not r.get("stop") or not e:
                        continue
                    win, conf, exp = e.get("win_prob", 0), r.get("confidence") or 0, e.get("expected", 0)
                    if win < 50 or exp <= 0:
                        continue
                    try:
                        need, units, word = self._need(r)
                    except (TypeError, ValueError):
                        continue
                    units_q = 1 if o.get("kind") == "stock" else units
                    liq = liquidity_of(self._book_cached(o.get("exchange") or "NSE", o["token"]), o.get("side") or r["action"],
                                       units_q, o.get("kind", "stock"))
                    if not liq["ok"]:
                        continue
                    per = exp if o.get("kind") != "stock" else exp / max(1, r.get("qty") or 1)   # stock est is for row qty
                    ret = per / need * 100 if need else 0
                    sure = round((win + conf) / 2)
                    score = round(sure * (1 + min(max(ret, 0), 20) / 40) * (0.6 + 0.4 * liq["score"] / 100), 1)
                    # sureness first, return adds up to +50%, a thin order book takes up to 40% off
                    out.append({"cat": cat, "tab": self.BOT_NAMES.get(cat, cat), "key": r.get("key"), "symbol": o["symbol"],
                                "token": o["token"], "side": o.get("side") or r["action"], "what": r.get("what"),
                                "sure": sure, "win": win, "confidence": conf, "return_pct": round(ret, 2),
                                "expected": round(per), "need": round(need), "unit": word, "score": score,
                                "liquidity": liq["score"], "liq_why": liq["why"], "fill_qty": liq["fill_qty"], "units": units_q,
                                "open": is_open,
                                "exchange": o.get("exchange"), "row": r})
        out.sort(key=lambda x: (not x["open"], -x["score"], -x["sure"]))      # open markets first
        return out[:limit]

    def best_buy(self, req: dict) -> dict:
        """Start / stop Auto buy best. Start: cats (ticked tabs), budget ₹, use_pct (50), picks (1 or 2)."""
        with self.lock:
            b = self.state.get("best") or {}
            if not req.get("on"):
                if b.get("on"):
                    self._bot_stop("best", b, "stopped by you", exit_open=bool(req.get("exit_open")))
                if req.get("cats") is not None:
                    b["cats"] = [c for c in req["cats"] if c in self.BEST_CATS]
                self.state["best"] = b
                self._save()
                return b
            cats = [c for c in (req.get("cats") or []) if c in self.BEST_CATS]
            if not cats:
                raise ValueError("Tick at least one: stocks, index options, stock options, commodities, commodity options or futures")
            mode = "real" if req.get("mode") == "real" else "paper"
            if mode == "real":
                if not self.allow_live:
                    raise ValueError("Real trading is off. Turn on the 'Real trading' switch at the top first.")
                if not req.get("confirm"):
                    raise ValueError("Real Auto buy needs your confirmation")
                if self.state.get("kill_switch"):
                    raise ValueError("Kill switch is ON. Turn it off first.")
            cash = self.paper_balance() if mode == "paper" else float((self.funds() or {}).get("available") or 0)
            budget = float(req.get("budget") or cash or 0)
            if budget <= 0:
                raise ValueError("Enter your budget (₹)")
            pct = min(100.0, max(5.0, float(req.get("use_pct") or 50)))
            # Paper: up to 5 picks at once (more data); Real stays at 1-2
            picks = max(1, min(5 if mode == "paper" else 2, int(req.get("picks") or 1)))
            money = budget * pct / 100
            r = self.rules()
            b = {"cat": "best", "name": "Auto buy best", "on": True, "mode": mode, "cats": cats, "budget": budget,
                 "use_pct": pct, "money": round(money), "picks": picks,
                 "max_trades": int(req.get("max_trades") or r.get("max_trades_per_day") or 3),
                 "max_loss": float(req.get("max_loss") or round(money * 0.1)),
                 "profit_target": float(req.get("profit_target") or r.get("daily_profit_target_inr") or 10000),
                 "started": now_ist().strftime("%Y-%m-%d %H:%M:%S"), "run": uuid.uuid4().hex[:8],
                 "status": "ranking the picks", "log": []}
            self.state["best"] = b
            self._bot_note(b, f"Started ({mode}): {', '.join(self.BOT_NAMES[c] for c in cats)}; ₹{money:,.0f} "
                              f"({pct:.0f}% of ₹{budget:,.0f}) on the top {picks}; stops at −₹{b['max_loss']:,.0f} or "
                              f"+₹{b['profit_target']:,.0f}, max {b['max_trades']} trades")
            self._save()
            return b

    @staticmethod
    def _direction_of(kind: str, symbol: str, side: str) -> str:
        """'up' if the trade wins when the underlying rises, else 'down'."""
        if kind in ("option_buy", "option_sell"):
            call = str(symbol).endswith("CE")
            return "up" if call == (kind == "option_buy") else "down"
        return "up" if side == "BUY" else "down"

    def _loss_guard(self, b: dict) -> tuple[float, set]:
        """After a losing trade: pause new picks for loss_cooldown_min (10) and block the same underlying in the same
        direction for same_dir_block_min (30). Returns (pause-until timestamp, {(key, direction)})."""
        cool = float(self.cfg.get("loss_cooldown_min", 10)) * 60
        block = float(self.cfg.get("same_dir_block_min", 30)) * 60
        until, blocked = 0.0, set()
        for t in self._bot_trades(b):
            if t["state"] != "CLOSED" or (t.get("net_pnl", t.get("pnl")) or 0) >= 0 or not t.get("closed"):
                continue
            try:
                ts = datetime.strptime(t["closed"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=IST).timestamp()
            except ValueError:
                continue
            if time.time() - ts < block:
                blocked.add((t.get("key"), self._direction_of(t["kind"], t["symbol"], t["side"])))
            until = max(until, ts + cool)
        return until, blocked

    def _near_expiry_ok(self, o: dict, sure: float) -> tuple[bool, str]:
        """Options 2 days or less from expiry lose value fast: only when the model is very sure."""
        if o.get("kind") not in ("option_buy", "option_sell"):
            return True, ""
        from trader.strategy.optmodel import parse
        p = parse(o.get("symbol"))
        if not p:
            return True, ""
        days = (p["expiry"] - now_ist()).total_seconds() / 86400
        need = float(self.cfg.get("near_expiry_min_sure", 75))
        if days <= float(self.cfg.get("near_expiry_days", 2)) and sure < need:
            return False, f"expires in {days:.1f} days and the model is only {sure:.0f}% sure (needs {need:.0f}%)"
        return True, ""

    def _signals_stale(self, exchange: str) -> str | None:
        """Auto trades only act on a scan made AFTER today's market open and not too old (9 Dec: the Mac slept
        through 9:15 and Auto buy bought at 9:36 from the 8:45 pre-market scan)."""
        ts = (self.get_payload() or {}).get("generated_ts")
        if not ts:
            return None
        now = now_ist()
        hh, mm = (9, 0) if exchange == "MCX" else (9, 15)
        opened = now.replace(hour=hh, minute=mm, second=0, microsecond=0).timestamp()
        if ts < opened:
            return "signals are from before today's market open: waiting for a fresh scan"
        age = (time.time() - ts) / 60
        lim = float(self.cfg.get("bot_max_signal_age_min", 40))
        if age > lim:
            return f"signals are {age:.0f} min old (limit {lim:.0f}): waiting for a fresh scan"
        return None

    def min_sure(self, mode: str) -> float:
        """Minimum 'sure' % for automatic entries, per mode: set on the Auto buy bar, else trading.bot_min_sure."""
        v = (self.state.get("min_sure") or {}).get(mode)
        return float(v if v is not None else self.cfg.get("bot_min_sure", 60))

    def min_conf(self, mode: str) -> float:
        v = (self.state.get("min_conf") or {}).get(mode)
        return float(v if v is not None else self.cfg.get("bot_min_confidence", 45))

    def set_min_conf(self, mode: str, value) -> dict:
        v = float(value)
        if not 20 <= v <= 90:
            raise ValueError("Min confidence must be between 20 and 90%")
        with self.lock:
            self.state.setdefault("min_conf", {})["real" if mode == "real" else "paper"] = round(v)
            self.dlog.write("BOT", f"Min confidence for {mode.upper()} auto trades set to {v:.0f}%", None)
            self._save()
        return self.state["min_conf"]

    def thin_rest(self, mode: str) -> bool:
        """'Order even if the book is thin': place a resting LIMIT for 1 lot and wait for sellers to arrive."""
        return bool((self.state.get("thin_rest") or {}).get(mode, False))

    def set_thin_rest(self, mode: str, on) -> dict:
        with self.lock:
            self.state.setdefault("thin_rest", {})["real" if mode == "real" else "paper"] = bool(on)
            self.dlog.write("BOT", f"Order on thin books for {mode.upper()} auto trades: {'ON' if on else 'off'}", None)
            self._save()
        return self.state["thin_rest"]

    def set_min_sure(self, mode: str, value) -> dict:
        v = float(value)
        if not 40 <= v <= 95:
            raise ValueError("Min sure must be between 40 and 95%")
        with self.lock:
            self.state.setdefault("min_sure", {})["real" if mode == "real" else "paper"] = round(v)
            self.dlog.write("BOT", f"Min sure for {mode.upper()} auto trades set to {v:.0f}%", None)
            self._save()
        return self.state["min_sure"]

    # ---- is this option overpriced? (17 Dec, Antony) ---------------------------------------
    def _underlying_hv(self, ex: str, token: str, days: int = 20) -> float | None:
        """Annualised historical volatility of the underlying from its cached daily candles (last `days` closes)."""
        import math as _m
        from trader.data.cache import JsonCache
        try:
            if not getattr(self, "_candle_cache", None):
                root = Path(__file__).resolve().parents[2]
                self._candle_cache = JsonCache(root / ((self.settings_cache_dir or "data/cache")))
            rows = sorted(self._candle_cache.get(f"candles_{ex}_{token}_1d") or [], key=lambda r: str(r[0]))
            closes = [float(r[4]) for r in rows[-(days + 1):] if r and float(r[4]) > 0]
        except Exception:
            return None
        if len(closes) < 10:
            return None
        rets = [_m.log(b / a) for a, b in zip(closes, closes[1:])]
        mu = sum(rets) / len(rets)
        sd = (sum((x - mu) ** 2 for x in rets) / (len(rets) - 1)) ** 0.5
        return sd * _m.sqrt(252) if sd > 0 else None

    def _option_overpriced(self, symbol: str, prem: float | None, row: dict) -> tuple[str | None, dict]:
        """Option BUY check: implied volatility (from the premium we would pay, Black-Scholes) vs the underlying's
        normal volatility (20-day historical, and India VIX for index options). Paying far above normal means the
        premium can shrink even if the direction is right (after big news, before results).
        Returns (reason to skip or None, info). Unknown data never blocks."""
        from trader.strategy import optmodel
        info: dict = {}
        if not self.cfg.get("option_iv_check", True) or not prem or not row:
            return None, info
        o = optmodel.parse(symbol)
        ck = (symbol, round(float(prem), 1), row.get("u_ex"), str(row.get("u_token")))
        hit = self._iv_cache.get(ck) if hasattr(self, "_iv_cache") else None
        if hit and time.time() - hit[0] < 60:
            return hit[1], hit[2]
        # cached prices only: an Angel call here ran inside the trade lock for every pick and every page poll,
        # and slowed /api/trades to ~60 s and the 3-second price loop to ~60 s (21 Dec)
        spot = self._cached_ltp(row.get("u_ex") or "NSE", str(row["u_token"])) if row.get("u_token") else None
        spot = spot or row.get("price")
        if not o or not spot:
            return None, info
        t_years = optmodel.years_left(o["expiry"])
        if t_years < 1.0 / 365:                     # expiry day: time value too small for a stable IV
            return None, {"note": "expiry day: IV check skipped"}
        iv = optmodel.implied_vol(float(prem), float(spot), o["strike"], t_years, o["call"])
        ref = self._underlying_hv(row.get("u_ex") or "NSE", str(row.get("u_token") or ""))
        if row.get("category") == "index" or str(row.get("key") or "").upper() in ("NIFTY", "BANKNIFTY", "FINNIFTY",
                                                                                 "MIDCPNIFTY", "SENSEX", "BANKEX", "NIFTYNXT50"):
            if self.vix:
                ref = max(ref or 0, self.vix / 100)
        info = {"iv": round(iv * 100, 1), "normal_vol": round(ref * 100, 1) if ref else None}
        if not ref or iv <= 0.06:                 # no history, or premium at/below intrinsic: nothing to judge
            return None, info
        ratio = iv / ref
        info["ratio"] = round(ratio, 2)
        # 17 Dec backtest (47 option buys): NSE/BSE options at 1.3-1.5x lost 4 of 4 (−₹5.3k); MCX options normally
        # price at 1.2-1.4x their 20-day volatility, so they keep 1.5x
        lim_cfg = self.cfg.get("option_max_iv_ratio", {"NSE": 1.3, "MCX": 1.5})
        if isinstance(lim_cfg, dict):
            lim = float(lim_cfg.get("MCX" if (row.get("u_ex") or row.get("exchange")) == "MCX" else "NSE", 1.5))
        else:
            lim = float(lim_cfg)
        why = None
        if ratio > lim:
            why = (f"option overpriced: implied volatility {iv * 100:.0f}% vs normal {ref * 100:.0f}% "
                   f"({ratio:.1f}x, limit {lim:.1f}x); premium likely to shrink")
        if not hasattr(self, "_iv_cache") or len(self._iv_cache) > 500:
            self._iv_cache = {}
        self._iv_cache[ck] = (time.time(), why, info)
        return why, info

    def _bot_quality(self, row: dict, o: dict, sure: float, mode: str = "paper") -> str | None:
        """Why this pick is not good enough for an automatic trade (None = OK). Added after the 8 Dec losses:
        weak picks (25-45% confidence), calls on a falling market, and late buys locked in by the 3:15 square-off."""
        stale = self._signals_stale(o.get("exchange") or "NSE")
        if stale:
            return stale
        conf = float(row.get("confidence") or 0)
        mc_ = self.min_conf(mode)
        if conf < mc_:
            return f"signal confidence {conf:.0f}% is below {mc_:.0f}% (Min confidence, {mode})"
        need = self.min_sure(mode)
        if sure < need:
            return f"only {sure:.0f}% sure (needs {need:.0f}% for {mode})"
        ex = o.get("exchange") or "NSE"
        last = self.cfg.get("bot_last_entry_mcx", "22:30") if ex == "MCX" else self.cfg.get("bot_last_entry", "14:30")
        if now_ist().strftime("%H:%M") >= str(last):
            return f"too late in the day for a new auto trade (after {last}; the square-off would lock in any loss)"
        first = self.cfg.get("bot_first_entry_mcx", "09:15") if ex == "MCX" else self.cfg.get("bot_first_entry", "09:30")
        if first and now_ist().strftime("%H:%M") < str(first):
            return f"too early: no auto entries before {first} (the first minutes after the open are the jumpiest; 11 Dec)"
        if o.get("kind") == "option_buy":
            prem = self._cached_ltp(o.get("exchange") or "NFO", str(o.get("token")))
            bad_iv, _i = self._option_overpriced(o.get("symbol", ""), prem or row.get("entry"), row)
            if bad_iv:
                return bad_iv
        # The signal leans on the 1h-1d charts (a swing view). Intraday auto entries also need the SHORT charts of the
        # underlying (5m, 10m, 20m) pointing the same way, so we don't buy calls while the index is sliding (8 Dec).
        tfs = row.get("timeframes") or {}
        need_tf = [tf for tf in (self.cfg.get("bot_short_tfs") or ["5m", "10m", "20m"]) if tfs.get(tf) is not None]
        if need_tf and self.cfg.get("bot_require_short_tf", True):
            d = self._direction_of(o.get("kind", "stock"), o.get("symbol", ""), o.get("side") or row.get("action"))
            sg = 1 if d == "up" else -1
            mn = float(self.cfg.get("bot_short_tf_min", 0.1))
            against = [f"{tf} {tfs[tf]:+.2f}" for tf in need_tf if tfs[tf] * sg < mn]
            if against:
                return (f"short-term charts don't confirm the {'rise' if d == 'up' else 'fall'} yet "
                        f"({', '.join(against)}; each needs {'+' if sg > 0 else '-'}{mn})")
        micro = [tf for tf in (self.cfg.get("bot_micro_tfs") or ["1m", "2m", "3m", "4m"]) if tfs.get(tf) is not None]
        if micro and self.cfg.get("bot_require_short_tf", True):
            d = self._direction_of(o.get("kind", "stock"), o.get("symbol", ""), o.get("side") or row.get("action"))
            sg = 1 if d == "up" else -1
            ok = sum(1 for tf in micro if tfs[tf] * sg > 0)
            need = min(len(micro), int(self.cfg.get("bot_micro_need", 3)))
            if ok < need:
                return (f"minute charts don't confirm the {'rise' if d == 'up' else 'fall'} right now: only {ok} of "
                        f"{len(micro)} ({', '.join(f'{tf} {tfs[tf]:+.2f}' for tf in micro)}) agree, needs {need}")
        why = self._lesson_block(row, o, mode) or self._day22_rules(row, o, mode)
        if why:
            return why
        mc, lim = self.market_change, float(self.cfg.get("bot_trend_filter_pct", 0.3))
        if mc is not None and lim and ex != "MCX":
            d = self._direction_of(o.get("kind", "stock"), o.get("symbol", ""), o.get("side") or row.get("action"))
            if d == "up" and mc <= -lim:
                return f"bets on a rise while Nifty is down {mc:+.2f}% today"
            if d == "down" and mc >= lim:
                return f"bets on a fall while Nifty is up {mc:+.2f}% today"
        return None

    def _net_at_target(self, row: dict, o: dict, n: int, basis: str | None = None) -> float:
        """Rupees at the target for n lots (n shares for stocks), counted the way your day target is counted
        (Day rules: take-home after charges + est. income tax / after charges / gross)."""
        units = n if o.get("kind") == "stock" else n * int(row.get("units") or o.get("lot") or 1)
        mult = float(row.get("mult") or o.get("mult") or 1)
        e, tg = float(row["entry"]), float(row.get("target") or 0)
        side = o.get("side") or row.get("action")
        gross = abs(tg - e) * units * mult
        try:
            ch = CH.compute(o.get("kind", "stock"), "INTRADAY", o.get("exchange"), side, units * mult, e, tg, self.charge_cfg)["total"]
        except Exception:
            ch = 0.0
        b = basis or self._basis()
        if b == "gross":
            return gross
        net = gross - ch
        return net - CH.income_tax(net, self.tax_cfg) if b == "after_tax" else net

    # ---- scheduled Auto buy: on at the start time every trading day, off at the stop time -------------------
    def best_schedule(self, req: dict) -> dict:
        """Save the schedule. req: on, start 'HH:MM', stop 'HH:MM', and the panel settings (cats, budget, use_pct,
        picks, mode, confirm). Real mode needs the Real trading switch and your confirmation when you tick it."""
        with self.lock:
            sc = self.state.setdefault("best_schedule", {})
            if not req.get("on"):
                sc["on"] = False
                self.dlog.write("BOT", "Scheduled Auto buy switched OFF", None)
                self._save()
                return sc
            cats = [c for c in (req.get("cats") or []) if c in self.BEST_CATS]
            if not cats:
                raise ValueError("Tick at least one tab for Auto buy first")
            start, stop = str(req.get("start") or "09:15")[:5], str(req.get("stop") or "23:00")[:5]
            for v in (start, stop):
                datetime.strptime(v, "%H:%M")
            if stop <= start:
                raise ValueError("The stop time must be after the start time")
            mode = "real" if req.get("mode") == "real" else "paper"
            if mode == "real" and not (self.allow_live and req.get("confirm")):
                raise ValueError("Scheduled REAL trading needs the Real trading switch ON and your confirmation")
            if req.get("budget") and abs(float(req["budget"]) - float(self._sched_budget(sc) or 0)) > 0.5:
                sc["budget_set_at"] = now_ist().strftime("%Y-%m-%d %H:%M:%S")     # new amount: count results from now
                sc["budget"] = float(req["budget"])
            sc.update(on=True, start=start, stop=stop, cats=cats,
                      use_pct=req.get("use_pct") or 50, picks=req.get("picks") or 1, mode=mode,
                      confirm=bool(req.get("confirm")) if mode == "real" else False)
            self.dlog.write("BOT", f"Scheduled Auto buy ON ({mode}): every trading day {start}-{stop}, "
                                   f"{', '.join(self.BOT_NAMES[c] for c in cats)}", None)
            self._save()
            return sc

    def _sched_budget(self, sc: dict) -> float | None:
        """The scheduled Auto buy budget carries its results: the amount you set plus what Auto buy made or lost
        (after charges) since then, never more than the free cash. So after a loss the next day starts with less."""
        if not sc.get("budget"):
            return None
        mode = sc.get("mode") or "paper"
        pnl = self._closed_net(mode, str(sc.get("budget_set_at") or ""), lambda t: str(t.get("bot") or "").startswith("best:"))
        now = float(sc["budget"]) + pnl
        cash = self.paper_balance() if mode == "paper" else float((self.funds() or {}).get("available") or 0)
        if cash:
            now = min(now, cash + sum(t.get("capital") or 0 for t in self.state["trades"]
                                      if t["mode"] == mode and t["state"] not in DONE))
        return round(max(0.0, now), 2)

    def _schedule_tick(self) -> None:
        sc = self.state.get("best_schedule") or {}
        if not sc.get("on"):
            return
        now = now_ist()
        day, hm = now.strftime("%Y-%m-%d"), now.strftime("%H:%M")
        if now.weekday() >= 5 or day in [str(d) for d in (self.cfg.get("market_holidays") or [])]:
            sc["note"] = "not a trading day"
            return
        b = self.state.get("best") or {}
        if b.get("on") and str(b.get("started"))[:10] != day:
            # yesterday's run (e.g. the Mac slept through midnight): close it first so today's scheduled run can start
            self._bot_stop("best", b, "new day (the ⏰ schedule starts a fresh run)", exit_open=False)
        if hm < sc["start"] and sc.get("last_start_day") != day:
            sc["note"] = f"next start today at {sc['start']}"
        if sc["start"] <= hm < sc["stop"] and sc.get("last_start_day") != day:
            nse = any(c in sc["cats"] for c in ("stocks", "indexopt", "options", "futures"))
            mcx = any(c in sc["cats"] for c in ("commodities", "comopt"))
            if not ((nse and self._exchange_open("NSE")) or (mcx and self._exchange_open("MCX"))):
                sc["note"] = "waiting for the ticked markets to open"
                return
            if self.state.get("kill_switch"):
                sc["note"] = "kill switch is ON: not starting"
                return
            if sc["mode"] == "real" and not self.allow_live:
                sc["note"] = "Real trading switch is off: scheduled REAL run not started"
                return
            sc["last_start_day"] = day
            if b.get("on"):
                sc["note"] = f"already running at {hm}"
                return
            try:
                self.best_buy({"on": True, "cats": sc["cats"], "budget": self._sched_budget(sc), "use_pct": sc.get("use_pct"),
                               "picks": sc.get("picks"), "mode": sc["mode"], "confirm": sc.get("confirm")})
                sc["note"] = f"started at {hm}"
                self.dlog.write("BOT", f"Scheduled Auto buy started at {hm} ({sc['mode']})", None)
            except Exception as e:
                sc["note"] = f"could not start: {e}"
                self.dlog.write("ERROR", f"Scheduled Auto buy could not start: {e}", None)
        elif hm >= sc["stop"] and sc.get("last_stop_day") != day:
            sc["last_stop_day"] = day
            sc["note"] = f"stopped for today at {sc['stop']}; next start on the next trading day at {sc['start']}"
            # stop a run that was going during the window; one you start by hand after the stop time keeps running
            if b.get("on") and str(b.get("started"))[11:16] < sc["stop"]:
                self._bot_stop("best", b, f"scheduled stop at {sc['stop']}", exit_open=False)
                sc["note"] = f"stopped at {hm}; open trades still exit by their own stops and square-off"
                self.dlog.write("BOT", f"Scheduled Auto buy stopped at {hm}", None)

    def _best_tick(self) -> None:
        b = self.state.get("best") or {}
        if not b.get("on"):
            return
        st = self.bot_status(b)
        b.update(net=st["net"], entered=st["entered"])
        if self.state.get("kill_switch"):
            return self._bot_stop("best", b, "kill switch", exit_open=False)
        if st["net"] <= -b["max_loss"] and self._loss_stops(b):
            return self._bot_stop("best", b, f"max loss reached (₹{st['net']:,.0f})")
        if st["net"] >= b["profit_target"]:
            return self._bot_stop("best", b, f"profit target reached (+₹{st['net']:,.0f})")
        if str(b["started"])[:10] != now_ist().strftime("%Y-%m-%d"):
            why = ("new day (the ⏰ schedule starts a fresh run)" if (self.state.get("best_schedule") or {}).get("on")
                   else "new day: Auto buy runs one day at a time; tick ⏰ to start it by itself every trading day")
            return self._bot_stop("best", b, why, exit_open=False)
        for t in self._bot_trades(b):
            # once per cancelled order: re-adding it after every 30-min retry blocked the pick all day and
            # logged the same "Skipped" line every 30 min (16 Dec)
            if t["state"] in ("CANCELLED", "EXPIRED") and not t.get("skip_noted") and t["token"] not in (b.get("skipped") or []):
                t["skip_noted"] = True
                b.setdefault("skipped", []).append(t["token"])
                self._bot_note(b, f"Skipped {t['symbol']}: {((t.get('log') or [{}])[-1].get('msg') or '')[:160]}")
        busy = st["open"] + st["waiting"]
        if busy >= b["picks"]:
            b["status"] = f"{st['open']} open, {st['waiting']} waiting for entry · trades {st['entered']}/{b['max_trades']} · P&L {st['net']:+,.0f}"
            return
        if st["entered"] + st["waiting"] >= b["max_trades"] and not self._no_day_caps(b.get("mode")):
            if not busy:
                self._bot_stop("best", b, f"all {b['max_trades']} trades done, P&L ₹{st['net']:+,.0f}")
            return
        until, blocked = self._loss_guard(b)
        if time.time() < until:
            b["status"] = (f"cooling down after a loss until {datetime.fromtimestamp(until, IST).strftime('%H:%M')} "
                           "(no new buys right after a stop-out)")
            return
        if time.time() < self.hold_entries_until:
            b["status"] = "prices just came back after a gap: waiting for fresh data before buying"
            return
        mine = {t["token"] for t in self._bot_trades(b) if t["state"] not in ("CANCELLED", "EXPIRED", "CLOSED")}
        # money already in use = MARGIN blocked, not contract value: an intraday stock trade blocks price / 5
        # (same leverage _stock_size sizes with). Counting full value made one ₹18.8k PIDILITIND buy look like
        # ₹93.9k, so every later stock pick got 1-2 shares and was skipped as "not worth it" (14 Dec).
        used = sum(self._money_in_use(t) for t in self._bot_trades(b)
                   if t["state"] in ("OPEN", "PENDING", "ARMED", "EXITING") and t["kind"] in ("stock", "option_buy"))
        share = min(b["money"] / b["picks"], b["money"] - used)
        cash = self.paper_balance() if b["mode"] == "paper" else float((self.funds() or {}).get("available") or 0)
        if cash:
            share = min(share, cash)
        # a pick skipped or cancelled earlier is tried again after skip_retry_min (30): one cancel at 9:36 must not
        # block a good pick for the rest of the day (9 Dec)
        skipped, at, retry = self._prune_skipped(b)
        last_bad = None
        whys: list[str] = []
        cands = self.best_picks(b["cats"], limit=500, open_only=True)
        if not cands:
            mk = "MCX" if self._exchange_open("MCX") else "NSE" if self._exchange_open("NSE") else None
            b["status"] = ("all markets closed: waiting for them to open" if not mk else
                           f"no BUY/SELL signal with 50%+ win chance on the open market ({mk}) in the ticked tabs right now"
                           + ("; stock and index picks wait for NSE to open at 9:15" if mk == "MCX" else ""))
            return
        for p in cands:
            if p["token"] in mine:
                continue
            if p["token"] in skipped:
                left = (retry - (time.time() - at.get(p["token"], time.time()))) / 60
                whys.append(self._miss(p, f"{p['symbol']}: skipped earlier, tries again in {max(1, left):.0f} min"))
                continue
            o_ = p["row"]["order"]
            if (p.get("key"), self._direction_of(o_.get("kind", "stock"), o_["symbol"], p["side"])) in blocked:
                self.dlog.write("SKIP", f"{p['symbol']}: same direction on {p.get('key')} lost in the last 30 min", None, every=300)
                whys.append(self._miss(p, f"{p['symbol']}: same direction lost in the last 30 min"))
                continue
            ok, why_x = self._near_expiry_ok(o_, p["sure"])
            if not ok:
                self.dlog.write("SKIP", f"{p['symbol']}: {why_x}", None, every=300)
                whys.append(self._miss(p, f"{p['symbol']}: {why_x}"))
                continue
            bad = self._bot_quality(p["row"], o_, p["sure"], b["mode"])
            if not bad:
                bad = self._same_way_full(b, dict(o_, key=p.get("key") or p["row"].get("key")), p["side"])
            if bad:
                self.dlog.write("SKIP", f"{p['symbol']}: {bad}", None, every=300)
                last_bad = f"{p['symbol']}: {bad}"
                whys.append(self._miss(p, last_bad))
                continue
            n = int(share // p["need"]) if p["need"] else 0
            if p["row"]["order"].get("kind") == "stock":
                n, size_why = self._stock_size(p["row"], p["side"], share,
                                               max_loss_rs=b["max_loss"] / max(1, b["picks"]))
                if n < 1:
                    b.setdefault("skipped", []).append(p["token"])
                    self._bot_note(b, f"Skipped {p['symbol']}: {size_why}")
                    continue
            rest = False
            if p.get("fill_qty"):                                  # never take more than half of what the book holds
                n0 = n
                n = min(n, int(p["fill_qty"] * 0.5 // max(1, p["units"])))
                if n < 1 and n0 >= 1 and self.thin_rest(b["mode"]):
                    n, rest = 1, True                              # your choice: rest 1 lot in the book, wait for sellers
                if n < 1:
                    self.dlog.write("SKIP", f"{p['symbol']}: order book too thin for 1 lot ({p['liq_why']})", None, every=300)
                    whys.append(self._miss(p, f"{p['symbol']}: order book too thin for 1 lot ({p['liq_why']})"))
                    continue
            if n < 1:
                whys.append(self._miss(p, f"{p['symbol']}: ₹{share:,.0f} per pick can't cover 1 lot (₹{p['need']:,.0f})"))
                continue
            # size to the day target: the fewest lots/shares whose profit at the target (counted on your Day-rules basis)
            # covers this pick's share of what is still missing today; if even all we can afford is not enough, take that
            size_note = ""
            tgt_day = float(self.rules().get("daily_profit_target_inr") or 0)
            if tgt_day and not rest and n > 1:
                left = max(0.0, tgt_day - self.today_target_pnl(b["mode"]))
                slots = max(1, b["picks"] - (st["open"] + st["waiting"]))
                want = left / slots
                k = next((k for k in range(1, n + 1) if self._net_at_target(p["row"], o_, k) >= want), None)
                if k is not None:
                    size_note = (f"; sized to {k} of {n} affordable to make ≈ ₹{self._net_at_target(p['row'], o_, k):,.0f} "
                                 f"({self._basis_word()}) toward today's ₹{tgt_day:,.0f} target")
                    n = k
                else:
                    size_note = (f"; all {n} affordable make ≈ ₹{self._net_at_target(p['row'], o_, n):,.0f} "
                                 f"({self._basis_word()}), less than the ₹{want:,.0f} still needed from this pick")
            min_net = float(self.cfg.get("min_auto_net_profit_inr", self.cfg.get("min_stock_net_profit_inr", 1000)))
            net_t = self._net_at_target(p["row"], o_, n)
            if net_t < min_net:
                self.dlog.write("SKIP", f"{p['symbol']}: only ₹{net_t:,.0f} at the target {self._basis_word()} (minimum ₹{min_net:,.0f})",
                                None, every=300)
                last_bad = f"{p['symbol']}: only ₹{net_t:,.0f} at the target {self._basis_word()}"
                whys.append(self._miss(p, last_bad))
                continue
            row, o = p["row"], p["row"]["order"]
            max_loss_pct = self._bot_max_loss_pct(o.get("kind"), float(DEFAULT_MAX_LOSS.get(o.get("kind"), 5)))
            req = {"mode": b["mode"], "side": o["side"], "key": row.get("key"), "order": o, "lots": n, "qty": n,
                   "entry_mode": "auto", "target": row.get("target"), "stop": row.get("stop"), "max_loss_pct": max_loss_pct,
                   "product": "INTRADAY", "auto_target": True, "smart_stop": True, "exit_on_bad_news": True,
                   "stop_mode": "claude" if self._ai_on() else "smart", "ai_manage": self._ai_on(),
                   "confirm": b["mode"] == "real", "bot": f"best:{b['run']}", "rest": rest,
                   "signal": {"action": row.get("action"), "score": row.get("score"), "confidence": row.get("confidence"),
                              "est": row.get("est")}}
            try:
                self.arm(req)
            except Exception as e:
                b.setdefault("skipped", []).append(p["token"])
                self._bot_note(b, f"Could not place {p['symbol']}: {e}")
                continue
            self._bot_note(b, f"Picked #{st['entered'] + st['waiting'] + 1}: {p['side']} {p['symbol']} ({p['tab']}) × {n} {p['unit']}"
                              f"{'s' if n > 1 else ''} ≈ ₹{n * p['need']:,.0f}: {p['sure']}% sure (win {p['win']}%, "
                              f"confidence {p['confidence']}%), return ≈ {p['return_pct']:.1f}% per {p['unit']}; liquidity {p['liquidity']}/100: {p['liq_why']}"
                              f"{size_note}")
            b["status"] = f"picked {p['symbol']}: waiting for the right entry"
            return
        if whys:
            b["status"] = (f"no pick good enough right now: {len(cands)} checked on the open market. Top picks: "
                           + " · ".join(whys[:3]))
            return
        b["status"] = ("no pick good enough or affordable right now (needs BUY/SELL, 50%+ win chance, positive expected "
                       f"profit, and ₹{share:,.0f} per pick must cover 1 {('lot' if b['cats'] != ['stocks'] else 'share')})")

    def claude_cfg(self) -> dict:
        c = {"capital": float(self.cfg.get("claude_capital_inr", 100000)), "mode": "paper"}
        c.update(self.state.get("claude_cfg") or {})
        if c["mode"] == "real" and not self.allow_live:
            c["mode"] = "paper"
        # Claude money is an account too: what Claude's trades made or lost (after charges) since you set it stays in it
        start = float(c["capital"])
        pnl = self._closed_net(c["mode"], str(c.get("set_at") or ""), lambda t: bool(t.get("claude_full")))
        c.update(start=start, pnl=pnl, capital=round(max(0.0, start + pnl), 2))
        return c

    def _claude_share(self, t: dict) -> float:
        """Capital for this Claude trade: what is left of your Claude capital, split over the Claude orders still waiting."""
        cap = self.claude_cfg()["capital"]
        used = sum((x.get("entry_limit") or 0) * x["qty"] * (x.get("mult") or 1) if x["kind"] in ("stock", "holding", "option_buy") else (x.get("capital") or 0)
                   for x in self.state["trades"]
                   if x.get("claude_full") and x["state"] in ("PENDING", "OPEN", "EXITING") and x["mode"] == t["mode"])
        waiting = sum(1 for x in self.state["trades"] if x.get("claude_full") and x["state"] == "ARMED" and x["mode"] == t["mode"])
        return max(0.0, cap - used) / max(1, waiting)

    def _row_for(self, t: dict) -> dict:
        recs = (self.get_payload() or {}).get("recommendations") or {}
        for cat in ("stocks", "commodities", "futures", "options_buy", "options_sell", "index_options_buy",
                    "index_options_sell", "commodity_options_buy", "commodity_options_sell", "holdings", "all"):
            for r in recs.get(cat, []):
                if str((r.get("order") or {}).get("token")) == t["token"]:
                    return r
        return next((r for r in recs.get("all", []) if r.get("key") == t.get("key")), {}) or {}

    def _underlying(self, t: dict) -> tuple[str, str] | None:
        """(token, exchange) of the index / stock behind an option trade; looked up once from the signal row."""
        if "option" not in str(t.get("kind", "")) and not str(t.get("symbol", "")).endswith(("CE", "PE")):
            return None
        if not t.get("u_token"):
            r = self._row_for(t)
            if r.get("u_token"):
                t["u_token"], t["u_ex"] = str(r["u_token"]), r.get("u_ex") or "NSE"
            else:
                sym = str(t.get("symbol", "")).upper()
                for st in ((self.get_payload() or {}).get("recommendations") or {}).get("index_status") or []:
                    for nm in (st.get("fno"), st.get("key")):
                        nm = str(nm or "").upper() if isinstance(nm, str) else ""
                        if nm and st.get("u_token") and sym.startswith(nm) and sym[len(nm):len(nm) + 1].isdigit():
                            t["u_token"], t["u_ex"] = str(st["u_token"]), st.get("u_ex") or "NSE"
                            break
                    if t.get("u_token"):
                        break
        return (t["u_token"], t.get("u_ex") or "NSE") if t.get("u_token") else None

    def _model_price(self, t: dict, prices: dict, bk: dict) -> float | None:
        """Option that hardly trades (no trade for 2+ min and an empty bid or ask): value it from the live
        index / stock price with Black-Scholes, using the volatility implied by the entry price.
        Kept inside the bid / ask that exists, so it never shows more than you could really sell for."""
        u = self._underlying(t)
        spot = (prices.get(f"{u[1]}:{u[0]}") or prices.get(u[0])) if u else None
        if spot:
            t["u_ltp"] = spot
        if not spot or t["state"] != "OPEN" or not t.get("entry_price"):
            return None
        from trader.strategy import optmodel
        if not t.get("iv"):
            if t.get("iv_tried"):
                return None
            t["iv_tried"] = True                          # calibrate once, at the first price after the fill
            t["iv"] = optmodel.calibrate(t["symbol"], t["entry_price"], spot)
            if not t["iv"]:
                return None
            t["u_entry"] = spot
        bid, ask = bk.get("bid"), bk.get("ask")
        ltt = bk.get("last_trade_ts")
        stale = ltt is None or time.time() - ltt > 120
        if not stale or (bid and ask and ask >= bid and (ask - bid) / ask <= 0.05):
            return None                                   # a real, fresh price or a tight two-sided book is better
        fair = optmodel.fair(t["symbol"], spot, t["iv"])
        if fair is None:
            return None
        if ask:
            fair = min(fair, ask)
        if bid:
            fair = max(fair, bid)
        t["mark_src"] = "model"
        return round(fair, 2)

    def _momentum(self, t: dict, ltp: float | None) -> float | None:
        """% move over the last ~3 minutes (positive = rising). Samples are kept on the trade every ~10 s."""
        if not ltp:
            return None
        now = time.time()
        h = t.setdefault("px_hist", [])
        if not h or now - h[-1][0] >= 10:
            h.append([now, ltp])
        while h and now - h[0][0] > 900:
            h.pop(0)
        old = next((p for ts, p in h if now - ts <= 200), None)
        first = h[0]
        if now - first[0] < 60 or not old:
            return None
        return round((ltp - old) / old * 100, 2)

    def _plan_from(self, t: dict, row: dict, ltp: float) -> dict:
        """What buying (or selling) right now at `ltp` is worth: rupees to the target and to the stop, win chance,
        charges and the expected result, using the signal's own levels (option premium for options)."""
        sgn = self._sign(t)
        ar = t.get("arm_req") or {}
        tgt = t.get("target") or ar.get("target") or row.get("target")
        stp = t.get("soft_stop") or ar.get("stop") or row.get("stop")
        lot = int(t.get("lot") or (row.get("order") or {}).get("lot") or 1)
        qty = t.get("qty") or lot
        units = qty * float(t.get("mult") or (row.get("order") or {}).get("mult") or 1)
        p = ((row.get("est") or {}).get("win_prob") or 50) / 100
        up = max(0.0, (tgt - ltp) * sgn) * units if tgt else 0.0
        down = max(0.0, (ltp - stp) * sgn) * units if stp else ltp * units * 0.3
        try:
            ch = CH.compute(t["kind"], t.get("product") or "INTRADAY", t["exchange"], t["side"], units, ltp,
                            tgt or ltp, self.charge_cfg)["total"]
        except Exception:
            ch = 0.0
        known = bool(tgt and stp)
        return {"target": tgt, "stop": stp, "up": round(up), "down": round(down), "p": p, "charges": round(ch),
                "net_up": round(up - ch) if tgt else None,
                "expected": round(p * up - (1 - p) * down - ch) if known else None}

    def _tick_armed(self, t: dict, ltp: float | None) -> None:
        sgn = self._sign(t)
        now = now_ist()
        close_at = dtime(23, 0) if t["exchange"] == "MCX" else dtime(15, 10)
        if self.state.get("kill_switch"):
            t["state"] = "CANCELLED"; self._note(t, "Auto order cancelled (kill switch)"); return
        if str(t["created"])[:10] != now.strftime("%Y-%m-%d") or now.time() >= close_at:
            t["state"] = "EXPIRED"; self._note(t, "Auto order expired at the end of the day without entering"); return
        r = self.rules()
        if self.target_hit(t["mode"]) or (r["max_trades_per_day"] and not self._no_day_caps(t["mode"])
                                          and self.trades_today(t["mode"]) >= r["max_trades_per_day"]):
            t["state"] = "CANCELLED"; self._note(t, "Auto order cancelled: day rule reached (profit target or max trades)"); return
        if not self._exchange_open(t["exchange"]):
            t["watch"] = {"status": "waiting for the market to open", "reasons": []}; return
        if not ltp:
            why = (self.last_tick_error or "no price received yet")[:160]
            t["watch"] = {"status": f"market open, waiting for a live price from Angel ({why})", "reasons": []}; return
        row = self._row_for(t)
        under = 1 if row.get("action") == "BUY" else -1 if row.get("action") == "SELL" else sgn
        news = self._news_now(t.get("key"))
        news_bad = news is not None and news * under <= -0.3
        if t["entry_mode"] == "claude" and self._ai_on():
            ai = t.get("ai") or {}
            t["watch"] = {"status": "Claude is watching for the entry", "reasons": [ai.get("reason", "first check coming")]}
            if ai.get("decision") == "ENTER_NOW" and (ai.get("confidence") or 0) >= 65 and time.time() - ai.get("at", 0) < 120:
                lim = ai.get("limit_price") or ltp
                if abs(lim - ltp) / ltp > 0.005:
                    lim = ltp
                self._fire(t, lim, f"Claude: {ai.get('reason', '')}")
                return
            if ai.get("decision") == "CANCEL" and (ai.get("confidence") or 0) >= 70 and time.time() - ai.get("at", 0) < 120:
                t["state"] = "CANCELLED"; self._note(t, f"Claude cancelled the auto order: {ai.get('reason', '')}"); return
            if time.time() - ai.get("at", 0) > ENTRY_EVERY and t["id"] not in self._ai_busy:
                self._ai_busy.add(t["id"])
                threading.Thread(target=self._ask_entry, args=(t["id"],), daemon=True).start()
            return
        # rule-based (Auto, or Claude buy while Claude is off / out of credit)
        why = []
        if t["entry_mode"] == "claude":
            why.append("Claude is off or out of credit, so the auto rules decide the entry")
        if news_bad:
            t["watch"] = {"status": "holding off: news is against this trade", "reasons": why + [f"fresh news mood {news:+.2f}"]}
            return
        want = t.get("want_price")
        lvl_ = want or row.get("entry")
        est = (row.get("est") or {})
        recs = (self.get_payload() or {}).get("recommendations")
        sig_ok = (row.get("order") or {}).get("side") == t["side"] and row.get("action") in ("BUY", "SELL")
        mom = self._momentum(t, ltp)
        plan = self._plan_from(t, row, ltp)
        t["plan"] = plan
        rising = mom is None or mom * sgn >= 0
        min_chase = float(self.cfg.get("min_chase_profit_inr", 2000))
        t.setdefault("arm_px", ltp)
        ev_ok = plan["expected"] is None or plan["expected"] > 0
        nums = ((f"from {ltp}: ₹{plan['net_up']:,} to the target after charges vs ₹{plan['down']:,} to the stop, "
                 f"win chance {round(plan['p'] * 100)}%, expected {plan['expected']:+,}") if plan["expected"] is not None
                else f"price {ltp}, win chance {round(plan['p'] * 100)}%") \
            + (f", price {'rising' if mom * sgn > 0 else 'falling' if mom * sgn < 0 else 'flat'} {mom:+.2f}% in 3 min"
               if mom is not None else "")

        # 1) the signal behind the order is gone or flipped (checked twice, a minute apart, to ignore a flicker)
        if recs is not None and not want and not sig_ok:
            t.setdefault("bad_since", time.time())
            if time.time() - t["bad_since"] >= 60:
                t["state"] = "CANCELLED"
                self._note(t, "Auto order cancelled: the signal no longer supports this trade, so it won't buy into a "
                              f"move that has turned ({nums})")
                return
        else:
            t.pop("bad_since", None)
        # 2) price already broke through the stop level: buying now would be buying a drop
        if plan["stop"] and (ltp - plan["stop"]) * sgn <= 0:
            t["state"] = "CANCELLED"
            self._note(t, f"Auto order cancelled: price {ltp} is already through the stop {plan['stop']}. It is falling, "
                          "so entering now would start with a loss.")
            return
        # 3) price already jumped past the planned entry
        jumped = lvl_ and (ltp - lvl_) * sgn > lvl_ * 0.002 and (ltp - t["arm_px"]) * sgn > lvl_ * 0.003
        if jumped and plan["expected"] is not None:
            if plan["target"] and (plan["target"] - ltp) * sgn <= 0:
                t["state"] = "CANCELLED"
                self._note(t, f"Auto order cancelled: the move happened without us. Price {ltp} is already past the "
                              f"target {plan['target']}, nothing left to gain.")
                return
            no_chase = bool(t.get("bot")) and not self.cfg.get("bot_chase", False)
            if no_chase:
                # Auto Trade / Auto buy never chase: 3 of the 8 Dec losers were bought after the move had happened
                if plan["expected"] <= 0 or (mom is not None and mom * sgn < -0.3):
                    t["state"] = "CANCELLED"
                    self._note(t, f"Auto order cancelled: price ran past the entry {lvl_} and is now fading ({nums}). Not chasing.")
                    return
                t["watch"] = {"status": f"price ran past the entry {lvl_}: Auto Trade does not chase, waiting for a pull-back",
                              "reasons": [nums]}
                self.dlog.write("SKIP", f"no chase: price {ltp} ran past the entry {lvl_}", t, every=120)
                return
            if plan["net_up"] >= min_chase and plan["p"] >= 0.5 and plan["expected"] > 0 and rising and (sig_ok or want):
                self._fire(t, ltp, f"price jumped past the entry {lvl_} but there is still room: {nums}. "
                                   "Buying at the market price now instead of waiting for a pull-back that may not come.")
                return
            if plan["expected"] <= 0 or plan["net_up"] < min_chase * 0.5 or (mom is not None and mom * sgn < -0.3):
                t["state"] = "CANCELLED"
                self._note(t, f"Auto order cancelled: price ran past the entry {lvl_} and what is left is not worth it "
                              f"({nums}). Not chasing it, so a drop from here can't hurt you.")
                return
            t["watch"] = {"status": f"price ran past the entry {lvl_}: watching whether it is still worth buying",
                          "reasons": [nums, f"buys at market if ₹{min_chase:,.0f}+ is still left to the target with "
                                      "50%+ win chance and the price still moving our way; cancels if it fades"]}
            return
        if want:
            hit = ltp <= want if sgn > 0 else ltp >= want
            t["watch"] = {"status": f"waiting for {want}", "reasons": why + [nums]}
            if hit and ev_ok:
                self._fire(t, want, f"price reached your entry {want}; {nums}")
            return
        good_price = lvl_ is None or (ltp <= lvl_ * 1.002 if sgn > 0 else ltp >= lvl_ * 0.998)
        good_odds = not est or est.get("win_prob", 50) >= 50
        why += [f"signal {'still ' + row.get('action', '') if sig_ok else 'not in favour now'}",
                f"price {ltp} vs signal entry {lvl_}", nums]
        t["watch"] = {"status": "waiting for the right moment", "reasons": why}
        if sig_ok and good_price and good_odds and ev_ok:
            self._fire(t, ltp, f"signal still valid, price at the entry level, no bad news; {nums}")

    def _fire(self, t: dict, price: float, why: str) -> None:
        req = dict(t["arm_req"])
        ai = t.get("ai") or {}
        if t.get("claude_full"):
            kind = (req.get("order") or {}).get("kind", "stock")
            cap = float((DEFAULT_MAX_LOSS | (self.cfg.get("default_max_loss_pct") or {})).get(kind, 5))
            sp, tp, ml = ai.get("stop_price"), ai.get("target_price"), ai.get("max_loss_pct")
            sgn = 1 if t["side"] == "BUY" else -1
            if sp and (price - sp) * sgn > 0:
                req["stop"] = sp
            if tp and (tp - price) * sgn > 0:
                req["target"] = tp
            req["max_loss_pct"] = min(cap, float(ml)) if ml and float(ml) > 0 else cap
            req |= {"stop_mode": "hard", "typed_stop": True, "ai_manage": True, "auto_target": False,
                    "smart_stop": True, "claude_full": True}
            o = req.get("order") or {}
            share = self._claude_share(t)
            lot = int(o.get("lot") or 1)
            unit = 1 if kind in ("stock", "holding") else lot
            probe = {"mode": "paper", "qty": unit, "kind": kind, "product": t.get("product") or "INTRADAY",
                     "symbol": o.get("symbol", ""), "exchange": o.get("exchange"), "token": o.get("token"), "side": t["side"]}
            per = price * unit * float(o.get("mult") or 1) if kind in ("stock", "holding", "option_buy") else (self._required(probe, price) or price * unit)
            n = int(share // per) if per else 0
            if n < 1:
                t["state"] = "CANCELLED"
                self._note(t, f"Not enough Claude capital left: ₹{share:,.0f} available, 1 {'share' if unit == 1 else 'lot'} needs ₹{per:,.0f}")
                return
            req["qty"] = req["lots"] = n
            t["qty"] = n * unit
        # fresh data first: right after an internet drop / sleep, wait for live prices to settle
        if time.time() < self.hold_entries_until:
            left_s = self.hold_entries_until - time.time()
            t["watch"] = {"status": f"waiting {left_s:.0f}s: prices just came back after a gap, checking fresh data first",
                          "reasons": [why]}
            self.dlog.write("SKIP", "entry held: prices just came back after a gap", t, every=60)
            return
        # never buy into a fall: price moving hard against the trade in the last 3 minutes
        mom = self._momentum(t, price)
        lim = float((self.cfg.get("falling_block_pct") or {}).get(t["kind"], 5.0 if t["kind"] in ("option_buy", "option_sell") else 0.8))
        sg = 1 if t["side"] == "BUY" else -1
        if mom is not None and mom * sg <= -lim:
            t["watch"] = {"status": f"not entering: price {'falling' if sg > 0 else 'rising'} {abs(mom):.1f}% in 3 min "
                                    f"(limit {lim}%), waiting for it to settle", "reasons": [why]}
            self.dlog.write("SKIP", f"entry blocked: price moving {mom:+.2f}% in 3 min against the trade (limit {lim}%)", t,
                            every=60, momentum_3m=mom, price=price)
            return
        # option BUY: don't pay a premium far above the underlying's normal volatility (17 Dec)
        if t["kind"] == "option_buy" and t["side"] == "BUY":
            bad_iv, ivi = self._option_overpriced(t["symbol"], price, self._row_for(t))
            t["iv_check"] = ivi
            if bad_iv:
                t["watch"] = {"status": f"not entering: {bad_iv}. Waiting for the premium to cool", "reasons": [why]}
                self.dlog.write("SKIP", f"{t['symbol']}: {bad_iv}", t, every=300, **ivi)
                return
        # liquidity first: is anyone on the other side, and how much can we take without chasing?
        _l, fbk = self._quote_book(t["exchange"], t["token"])
        o = req.get("order") or {}
        unit = 1 if o.get("kind", "stock") in ("stock", "holding") else int(o.get("lot") or 1)
        liq = liquidity_of(fbk, t["side"], t["qty"], o.get("kind", "stock"))
        t["liquidity"] = liq
        if not liq["ok"]:
            t.setdefault("liq_bad_since", time.time())
            waited = time.time() - t["liq_bad_since"]
            if waited > 600:
                t["state"] = "CANCELLED"
                self._note(t, f"Auto order cancelled: no liquidity for 10 minutes ({liq['why']})")
                return
            if not t.get("liq_noted"):
                self._note(t, f"Not entering yet: {liq['why']}. Waiting for buyers and sellers (cancels after 10 min).")
                t["liq_noted"] = True
            t["watch"] = {"status": f"waiting for liquidity: {liq['why']}", "reasons": [why]}
            return
        t.pop("liq_bad_since", None)
        if req.get("rest") and liq.get("fill_qty") is not None and liq["fill_qty"] < t["qty"]:
            self._note(t, f"Order book is thin ({liq['why']}): placing a resting LIMIT for {t['qty']} anyway "
                          f"(your 'order even if thin' setting); it fills when sellers arrive or is cancelled after "
                          f"{self.cfg.get('thin_rest_minutes', 15)} min")
        elif liq.get("fill_qty") and liq["fill_qty"] < t["qty"]:
            n = int(liq["fill_qty"] // unit)
            if n < 1:
                t["watch"] = {"status": f"waiting for liquidity: {liq['why']}", "reasons": [why]}
                return
            self._note(t, f"Order book is thin ({liq['why']}): entering {n * unit} instead of {t['qty']}")
            req["qty"] = req["lots"] = n
            t["qty"] = n * unit
        why = f"{why}; liquidity {liq['score']}/100 ({liq['why']})" if liq.get("known") else why
        self.dlog.write("FIRE", f"Entering {t['side']} {t['symbol']} x{t['qty']} near {price}: {why}", t,
                        liquidity=liq, book={k: (fbk or {}).get(k) for k in ("bid", "ask", "bid_qty", "ask_qty", "volume", "ltp")},
                        quote_age_s=round(time.time() - fbk["fetched"], 1) if (fbk or {}).get("fetched") else None,
                        est=(t.get("signal") or {}).get("est"), ai=t.get("ai"))
        tick = float((req.get("order") or {}).get("tick") or 0.05)
        req["price"] = round_tick(price * (1 + 0.001 if t["side"] == "BUY" else 1 - 0.001), tick, up=(t["side"] == "BUY"))
        try:
            new = self.place(req)
        except ValueError as e:
            t["state"] = "CANCELLED"
            self._note(t, f"Could not enter: {e}")
            return
        t["state"] = "FIRED"
        t["fired_id"] = new["id"]
        new["auto_from"] = t["entry_mode"]
        self._note(t, f"Entered: {why}. Order {new['id']} @ {new['entry_limit']}")
        self._note(new, f"Placed by {'Claude' if t['entry_mode'] == 'claude' else 'Auto'} {t['side'].lower()}: {why}")

    def _ask_entry(self, trade_id: str) -> None:
        try:
            t = self._get(trade_id)
            ctx = self.context(t, "ENTRY", [f"Wanted price: {t.get('want_price') or 'none, you choose'}"])
            ctx["signal_row"] = {k: (self._row_for(t) or {}).get(k) for k in ("action", "entry", "stop", "target", "est", "confidence")}
            res = self.analyst.entry(t, ctx) if hasattr(self.analyst, "entry") else None
            if res:
                self.dlog.write("AI", f"{res.get('engine', 'claude')} ENTRY: {res['decision']} ({res['confidence']}%)", t,
                                reason=res.get("reason"))
                with self.lock:
                    t["ai"] = res
                    self._note(t, f"Claude entry check: {res['decision']} ({res['confidence']}%) {res['reason']}")
                    self._save()
        finally:
            self._ai_busy.discard(trade_id)

    # ---- exit / update / kill -----------------------------------------------------
    def exit(self, trade_id: str, reason: str = "manual exit") -> dict:
        with self.lock:
            t = self._get(trade_id)
            if t["state"] == "ARMED":
                t["state"] = "CANCELLED"
                self._note(t, "Auto order cancelled by you")
            elif t["state"] == "PENDING":
                self._cancel_entry(t, reason)
            elif t["state"] in ("OPEN", "EXITING"):
                self._exit(t, reason, t.get("ltp"))
            self._save()
            return t

    def update(self, trade_id: str, fields: dict) -> dict:
        with self.lock:
            t = self._get(trade_id)
            for k in ("target", "soft_stop", "max_loss_pct"):
                if k in fields and fields[k] not in (None, ""):
                    t[k] = float(fields[k])
            for k in ("auto_target", "smart_stop", "exit_on_bad_news", "ai_exit", "ai_manage"):
                if k in fields:
                    t[k] = bool(fields[k])
            if fields.get("stop_mode") in ("smart", "claude", "hard"):
                t["stop_mode"] = fields["stop_mode"]
                t["ai_exit"] = t["stop_mode"] == "claude"
            self._note(t, f"Settings changed: {', '.join(fields)}")
            self._save()
            return t

    def set_kill(self, on: bool) -> dict:
        """ON = exit EVERY open trade (paper and real), square off every open position in the
        Angel account (intraday, F&O, MCX, today's delivery buys) and block new real orders.
        Long-term holdings (bought on earlier days) are NOT sold."""
        report = {"trades": 0, "broker_positions": 0, "errors": []}
        with self.lock:
            self.state["kill_switch"] = bool(on)
            self.log(f"Kill switch {'ON' if on else 'OFF'}")
            if on:
                app_tokens = set()
                for t in self.state["trades"]:
                    if t["state"] not in DONE:
                        app_tokens.add(str(t["token"]))
                        if t["state"] == "ARMED":
                            t["state"] = "CANCELLED"; self._note(t, "Auto order cancelled (kill switch)")
                        elif t["state"] == "PENDING":
                            self._cancel_entry(t, "kill switch")
                        else:
                            self._exit(t, "kill switch", t.get("ltp"))
                        report["trades"] += 1
                c = self.get_client()
                if c is not None and hasattr(c, "positions"):
                    try:
                        for p in c.positions():
                            qty = int(float(p.get("netqty") or 0))
                            tok = str(p.get("symboltoken"))
                            if not qty or tok in app_tokens:
                                continue
                            ex = p.get("exchange", "NSE")
                            if not self._exchange_open(ex):
                                report["errors"].append(f"{p.get('tradingsymbol')}: market closed")
                                continue
                            ltp = float(p.get("ltp") or 0) or self._ltp(ex, tok)
                            if not ltp:
                                report["errors"].append(f"{p.get('tradingsymbol')}: no price")
                                continue
                            side = "SELL" if qty > 0 else "BUY"
                            buf = float(self.cfg.get("limit_buffer_pct", 0.3)) / 100
                            tick = 0.05
                            price = round_tick(ltp * (1 - buf if side == "SELL" else 1 + buf), tick, up=(side == "BUY"))
                            oid, err = c.place_limit_order(p.get("tradingsymbol"), tok, ex, side, abs(qty), price,
                                                           p.get("producttype") or "INTRADAY")
                            if oid:
                                report["broker_positions"] += 1
                                self.log(f"Kill switch: square-off {side} {abs(qty)} {p.get('tradingsymbol')} @ {price} (order {oid})")
                            else:
                                report["errors"].append(f"{p.get('tradingsymbol')}: {err}")
                    except Exception as e:
                        report["errors"].append(f"positions: {e}")
            self._save()
        return report

    def _get(self, trade_id: str) -> dict:
        for t in self.state["trades"]:
            if t["id"] == trade_id:
                return t
        raise ValueError("Trade not found")

    def _cancel_entry(self, t: dict, reason: str) -> None:
        if t["mode"] == "real" and t.get("entry_order_id"):
            try:
                self.get_client().cancel_order(t["entry_order_id"])
            except Exception as e:
                self._note(t, f"Cancel failed: {e}")
                return
        t["state"] = "CANCELLED"
        self._note(t, f"Entry cancelled ({reason})")

    def _exit(self, t: dict, reason: str, ltp: float | None) -> None:
        self.dlog.write("EXIT", f"Exit decided: {reason}", t, pnl=t.get("pnl"), pnl_pct=t.get("pnl_pct"),
                        net=t.get("net_pnl"), peak_pct=t.get("peak_pct"), est=t.get("est"), ai=t.get("ai"),
                        price_3min=[[round(time.time() - a, 0), b] for a, b in (t.get("px") or [])[-20:]],
                        **self._book_info(t))
        if not self._exchange_open(t["exchange"]):
            t["watch"]["status"] = f"wants to exit ({reason}) - market closed, will act at open"
            t["pending_exit"] = reason
            return
        ltp = ltp or self._ltp(t["exchange"], t["token"]) or t.get("ltp")
        e = t.get("est")
        if e and not t.get("exit_estimate"):
            t["exit_estimate"] = e
            self._note(t, f"Estimate at exit: win chance {e['win_prob']}%, ₹{e['to_target']:,} left to gain vs "
                          f"₹{e['to_stop']:,} to lose, expected {e['expected']:+,} if held")
        if t["mode"] == "paper":
            # a paper exit fills like a real one would: a sell at the best bid, a buy-back at the best ask
            fresh, fbk = self._quote_book(t["exchange"], t["token"])      # never exit on a price that is minutes old
            if fresh and fbk:
                ltp = mark_price(fresh, fbk)
                t["last_traded"], t["book"] = fresh, fbk
            bk = fbk or self.book.get(f'{t["exchange"]}:{t["token"]}') or self.book.get(t["token"]) or {}
            px = bk.get("bid") if t["side"] == "BUY" else bk.get("ask")
            if px and ltp and abs(px - ltp) / ltp <= 0.05:
                self._note(t, f"Paper exit at the {'bid' if t['side'] == 'BUY' else 'ask'} {px} "
                              f"(last trade {t.get('last_traded')}, valued at {ltp}, {t.get('mark_src') or 'ltp'})")
                ltp = px
                t["exit_quote"] = angel_stamp(px, "Angel bid" if t["side"] == "BUY" else "Angel ask", bk)
            else:
                t["exit_quote"] = angel_stamp(ltp, "Angel last trade" if fresh else "last known price (Angel quote failed)", bk)
                self._note(t, f"Paper exit at {ltp} ({t.get('mark_src') or 'ltp'}; bid {bk.get('bid')} / ask {bk.get('ask')}, "
                              f"last trade {t.get('last_traded')})")
            self._close(t, ltp, reason)
            return
        c = self.get_client()
        if t.get("sl_order_id") and t.get("sl_state") == "open":
            o = self._order(t["sl_order_id"])
            if (o.get("status") or o.get("orderstatus") or "").lower() == "complete":
                self._protect_filled(t, o)
                return
            try:
                c.cancel_order(t["sl_order_id"], "STOPLOSS")
                t["sl_state"] = "cancelled"
                self._note(t, f"Protective stop order {t['sl_order_id']} cancelled before the exit")
            except Exception as e:
                self._note(t, f"Could not cancel the protective stop order: {e}")
        if t.get("target_order_id") and t.get("target_state") == "open":
            try:
                c.cancel_order(t["target_order_id"])
                t["target_state"] = "cancelled"
            except Exception as e:
                self._note(t, f"Could not cancel target order: {e}")
        buf = float(self.cfg.get("limit_buffer_pct", 0.3)) / 100
        exit_side = "SELL" if t["side"] == "BUY" else "BUY"
        price = round_tick(ltp * (1 - buf if exit_side == "SELL" else 1 + buf), t["tick"], up=(exit_side == "BUY"))
        oid, err = c.place_limit_order(t["symbol"], t["token"], t["exchange"], exit_side, t["qty"], price, t["product"])
        if oid:
            t.update(state="EXITING", exit_order_id=oid, exit_sent_at=time.time(), exit_reason=reason)
            self._note(t, f"Exit LIMIT {exit_side} @ {price} sent ({reason})")
        else:
            self._note(t, f"Exit order rejected: {err}. Will retry.")

    def _close(self, t: dict, price: float, reason: str) -> None:
        t["exit_price"] = round(price, 2)
        t["pnl"], t["pnl_pct"] = self._pnl(t, price)
        self._costs(t, price)
        t["state"] = "CLOSED"
        t["exit_reason"] = reason
        t["closed"] = now_ist().strftime("%Y-%m-%d %H:%M:%S")
        t["watch"] = {"status": "closed", "reasons": []}
        self.dlog.write("CLOSE", f"CLOSED {t['symbol']} @ {price:.2f}: {reason}", t, entry=t.get("entry_price"),
                        exit=t["exit_price"], qty=t["qty"], pnl=t["pnl"], net=t.get("net_pnl"),
                        held=f"{t.get('opened')} -> {t['closed'][11:]}", exit_quote=t.get("exit_quote"))
        self._note(t, f"Closed @ {price:.2f} ({reason}). P&L ₹{t['pnl']:,.2f} ({t['pnl_pct']:+.2f}%), "
                      f"charges ₹{(t.get('charges') or {}).get('total', 0):,.2f}, net ₹{t.get('net_pnl', t['pnl']):,.2f}")
        self._journal(t)
        if getattr(self, "tdb", None):
            self.tdb.closed(t)
            self._lesson_closed(t)

    def _journal(self, t: dict) -> None:
        if self.journal.exists():
            with open(self.journal) as f:
                head = f.readline().strip().split(",")
            if head != JOURNAL_FIELDS:              # older journal without charge columns: keep it aside
                self.journal.rename(self.journal.with_name(f"journal_before_{now_ist():%Y%m%d%H%M%S}.csv"))
        new = not self.journal.exists()
        try:
            t_in = datetime.strptime(t["created"], "%Y-%m-%d %H:%M:%S")
            t_out = datetime.strptime(t["closed"], "%Y-%m-%d %H:%M:%S")
            held = round((t_out - t_in).total_seconds() / 60)
        except Exception:
            held = ""
        with open(self.journal, "a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=JOURNAL_FIELDS)
            if new:
                w.writeheader()
            sig = t.get("signal") or {}
            w.writerow({"date": t["created"][:10], "time_in": t["created"][11:], "time_out": t.get("closed", "")[11:],
                        "mode": t["mode"], "category": t["kind"], "symbol": t["symbol"], "side": t["side"],
                        "qty": t["qty"], "entry": t.get("entry_price"), "exit": t.get("exit_price"),
                        "pnl": t.get("pnl"), "pnl_pct": t.get("pnl_pct"),
                        "charges": (t.get("charges") or {}).get("total"), "net_pnl": t.get("net_pnl"), "exit_reason": t.get("exit_reason"),
                        "signal": sig.get("action"), "signal_score": sig.get("score"),
                        "signal_confidence": sig.get("confidence"), "held_min": held, "id": t["id"]})

    # ---- monitor ------------------------------------------------------------
    def tick(self) -> None:
        with self.lock:
            if not getattr(self, "_verified", False) and self.get_client():
                self._verified = True
                try:
                    self.verify_paper_prices()
                except Exception as e:
                    self.log(f"Angel price check failed: {e}")
            active = [t for t in self.state["trades"] if t["state"] not in DONE]
            c = self.get_client()
            prices: dict[str, float] = {}
            nifty_tok, vix_tok = "99926000", "99926017"
            if c:
                by_ex: dict[str, list[str]] = {"NSE": [nifty_tok, vix_tok]}
                for t in active:
                    by_ex.setdefault(t["exchange"], []).append(t["token"])
                    u = self._underlying(t)
                    if u:                                   # index / stock price, to value options that hardly trade
                        by_ex.setdefault(u[1], []).append(u[0])
                # prices come from the shared live feed (stream / rate-limited REST); ask Angel directly only
                # for what the feed does not have fresh, so the account never goes over Angel's request limits
                feed = getattr(self, "feed", None)
                cached: dict[str, list[dict]] = {}
                if feed is not None:
                    for ex in list(by_ex):
                        left = []
                        for tok in sorted(set(by_ex[ex])):
                            q = feed.fresh(ex, tok, 10.0)
                            if q:
                                cached.setdefault(ex, []).append(q)
                            else:
                                left.append(tok)
                        by_ex[ex] = left
                    by_ex = {ex: v for ex, v in by_ex.items() if v}
                    if not self._exchange_open("NSE") and "NSE" in by_ex:   # Nifty / VIX don't move after 3:30
                        by_ex["NSE"] = [x for x in by_ex["NSE"] if x not in (nifty_tok, vix_tok)]
                        by_ex = {ex: v for ex, v in by_ex.items() if v}
                errs = []
                for ex in set(by_ex) | set(cached):         # one exchange failing must not freeze the others
                    try:
                        qs = list(cached.get(ex, []))
                        if by_ex.get(ex):
                            qs += c.quotes({ex: sorted(set(by_ex[ex]))}, "FULL")
                        for q in qs:
                            tok = str(q.get("symbolToken"))
                            if q.get("ltp"):
                                # keyed by exchange too: the same token number can be a different instrument
                                # on NSE, BSE, NFO and BFO
                                prices[f"{ex}:{tok}"] = float(q["ltp"])
                                self.book[f"{ex}:{tok}"] = book_of(q)
                            if tok == nifty_tok and q.get("percentChange") is not None:
                                self.market_change = float(q["percentChange"])
                            if tok == vix_tok and q.get("ltp"):
                                self.vix = float(q["ltp"])
                    except Exception as e:
                        errs.append(f"{ex}: {e}")
                self.last_tick_error = f"price feed: {'; '.join(errs)}" if errs else None
                self._note_paths(prices)
                if errs:
                    self.dlog.write("FEED", self.last_tick_error[:300], None, every=30)
                st = getattr(feed, "stream_status", None) if feed is not None else None
                if st and st != getattr(self, "_last_stream_st", None):
                    self.dlog.write("FEED", f"live stream: {st}", None)
                    self._last_stream_st = st
                # nothing to price (no open trades, exchanges closed): not a stalled feed, and the next prices are not a "gap"
                self.pricing_needed = self._exchange_open("NSE") or any(self._exchange_open(t["exchange"]) for t in active)
                if not self.pricing_needed:
                    self.last_price_ts = None
                elif prices:
                    now_ = time.time()
                    gap = now_ - self.last_price_ts if self.last_price_ts else 0
                    if gap > float(self.cfg.get("data_gap_seconds", 30)):
                        hold = float(self.cfg.get("after_gap_hold_seconds", 120))
                        self.hold_entries_until = now_ + hold
                        for x in self.state["trades"]:        # price history from before the gap is not comparable
                            x.pop("px_hist", None); x.pop("px", None); x.pop("vol_hist", None)
                        self.dlog.write("FEED", f"No live prices for {gap:.0f}s (internet down or Mac asleep). Prices are back: "
                                                f"no new auto entries for {hold:.0f}s while fresh data comes in", None,
                                        gap_s=round(gap), resumed=now_ist().strftime("%H:%M:%S"))
                        self.log(f"Price gap of {gap:.0f}s: holding new auto entries for {hold:.0f}s")
                    self.last_price_ts = now_
            self.orders = {}
            if c and any(t["mode"] == "real" for t in active):
                try:
                    self.orders = c.order_book()
                except Exception as e:
                    self.last_tick_error = f"order book: {e}"
            for t in active:
                try:
                    self._tick_trade(t, prices)
                    self._log_check(t)
                except Exception as e:
                    self._note(t, f"monitor error: {e}")
                    self.dlog.write("ERROR", f"monitor error: {e}", t, every=60)
            cap = -abs(float(self.cfg.get("daily_max_loss_inr", 500)))
            if not self.state.get("kill_switch") and self.today_net("real") <= cap:
                self.log("Daily real loss limit hit: kill switch ON")
                self.set_kill(True)
            self._check_target()
            self._ai_loss_tick()
            w = time.time()
            if self._last_tick_wall and w - self._last_tick_wall > 60:
                self.dlog.write("FEED", f"The app was paused for {w - self._last_tick_wall:.0f}s (Mac asleep or busy): "
                                        "no prices were checked in that time", None)
                self.hold_entries_until = max(self.hold_entries_until, w + float(self.cfg.get("after_gap_hold_seconds", 120)))
            self._last_tick_wall = w
            try:
                self._bots_tick()
            except Exception as e:
                self.log(f"Auto Trade error: {e}")
            try:
                self._schedule_tick()
            except Exception as e:
                self.log(f"Auto buy schedule error: {e}")
            try:
                self._best_tick()
            except Exception as e:
                self.log(f"Auto buy best error: {e}")
            self._pat_fetched_this_tick = False
            try:
                self._scalp_tick()
            except Exception as e:
                self.log(f"Scalp error: {e}")
            try:
                self._missed_tick()
            except Exception as e:
                self.log(f"Missed picks error: {e}")
            self.last_tick = now_ist().strftime("%H:%M:%S")
            self._save()

    def _order(self, oid: str | None) -> dict:
        return (getattr(self, "orders", {}) or {}).get(str(oid), {}) if oid else {}

    def _missed_square_off(self, t: dict) -> bool:
        """Close a paper intraday trade still open after its day's square-off time (15:15 NSE/BSE, 23:15 MCX)."""
        try:
            day = datetime.strptime(str(t.get("created"))[:10], "%Y-%m-%d").date()
        except (TypeError, ValueError):
            return False
        hh, mm = (23, 15) if t["exchange"] == "MCX" else (15, 15)
        deadline = datetime(day.year, day.month, day.day, hh, mm, tzinfo=IST)
        now = now_ist()
        if now < deadline + timedelta(minutes=5):
            return False
        if day == now.date() and self._exchange_open(t["exchange"]):
            return False                                   # still trading today: the normal square-off handles it
        when = deadline.strftime("%Y-%m-%d %H:%M:%S")
        px, src = None, None
        if not t.get("sq_tried"):
            t["sq_tried"] = True
            c = self.get_client()
            if c is not None and hasattr(c, "candles"):
                try:
                    got = self._angel_price_at(c, t, when)
                    if got:
                        px, src = got[0], f"Angel 1-min close {got[1]} on {day}"
                except Exception as e:
                    self.log(f"Missed square-off price for {t['symbol']}: {e}")
        if px is None:
            px, src = t.get("ltp") or t.get("entry_price"), "last price the app saw"
        if not px:
            return False
        self.log(f"MISSED SQUARE-OFF: {t['symbol']} was still open after {hh}:{mm:02d} on {day} "
                 f"(app stopped or Mac asleep); closing at {px} ({src})")
        self.dlog.write("EXIT", f"missed square-off: {t['symbol']} closed at {px} ({src})", t)
        self._close(t, px, f"intraday square-off at {hh}:{mm:02d} on {day} (missed: app stopped or Mac asleep; priced at {src})")
        t["closed"] = when
        t["exit_quote"] = {"price": px, "source": src, "quoted_at": when}
        if getattr(self, "tdb", None):
            self.tdb.closed(t)
            self._lesson_closed(t)
        return True

    def _tick_trade(self, t: dict, prices: dict) -> None:
        k = f'{t["exchange"]}:{t["token"]}'
        ltp = prices.get(k, prices.get(t["token"]))
        bk = self.book.get(k) or self.book.get(t["token"])
        if ltp and bk:
            t["last_traded"] = ltp
            t["book"] = bk
            ltp = mark_price(ltp, bk)             # illiquid contract: value at the live bid/ask, not a stale last trade
            t["mark_src"] = "ltp" if ltp == t["last_traded"] else "mid"
        model = self._model_price(t, prices, bk or {})
        if model is not None:
            ltp = model
        if ltp:
            if t.get("ltp") and ltp != t["ltp"]:
                t["prev_ltp"] = t["ltp"]                 # for the up / down arrow and flash on the dashboard
            t["ltp"] = ltp
            t["ltp_ts"] = time.time()
        ltp = t.get("ltp")
        sgn = self._sign(t)

        # 0) missed square-off: the app was stopped / the Mac slept through 3:15 PM (21 Dec: three paper trades
        #    stayed open overnight and logged 200 exit decisions while NSE was closed). The broker squares off
        #    intraday positions itself, so paper closes them at Angel's price at that day's square-off time.
        if t["state"] in ("OPEN", "EXITING") and t["mode"] == "paper" and (t.get("product") or "INTRADAY") == "INTRADAY":
            if self._missed_square_off(t):
                return

        if t["state"] == "ARMED":
            self._tick_armed(t, ltp)
            return

        # 1) waiting for entry fill
        if t["state"] == "PENDING" and t.get("bot") and not t.get("rest"):
            mins = float(self.cfg.get("bot_pending_cancel_min", 10))
            try:
                age = (now_ist() - datetime.strptime(str(t["created"])[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=IST)).total_seconds()
            except (KeyError, ValueError):
                age = 0
            if mins and age > mins * 60:
                # 22 Dec: ICICIBANK PE waited at 13.30 for 20+ min while the price ran to 14.60, holding a slot
                self._cancel_entry(t, f"not filled within {mins:.0f} min (price moved away from the limit {t.get('entry_limit')})")
                return
        if t["state"] == "PENDING":
            if t.get("rest"):
                t.setdefault("rest_since", time.time())
                close_at = dtime(23, 15) if t["exchange"] == "MCX" else dtime(15, 15)
                mins = float(self.cfg.get("thin_rest_minutes", 15))
                if time.time() - t["rest_since"] > mins * 60:
                    self._cancel_entry(t, f"no sellers filled the resting order within {mins:.0f} min")
                    return
                if now_ist().time() >= close_at:
                    self._cancel_entry(t, "market about to close")
                    return
                t["watch"] = {"status": f"resting LIMIT @ {t['entry_limit']}: waiting for sellers (thin order book)",
                              "reasons": []}
            if t["mode"] == "paper" and t.get("rest"):
                # paper fills a resting order only when the book can really fill ALL of it at our price:
                # enough sellers at or below our limit, or enough volume traded at or below it since we placed it
                _f, fbk = self._quote_book(t["exchange"], t["token"])
                fbk = fbk or bk or {}
                av = fbk.get("ask_qty" if sgn > 0 else "bid_qty") or 0
                best = fbk.get("ask" if sgn > 0 else "bid")
                vol = float(fbk.get("volume") or 0)
                t.setdefault("rest_vol0", vol)
                ok_px = best and ((best <= t["entry_limit"]) if sgn > 0 else (best >= t["entry_limit"]))
                ltp_ok = ltp and ((ltp <= t["entry_limit"]) if sgn > 0 else (ltp >= t["entry_limit"]))
                if (ok_px and av >= t["qty"]) or (ltp_ok and vol - t["rest_vol0"] >= 2 * t["qty"]):
                    t["entry_price"] = round(min(best or t["entry_limit"], t["entry_limit"]) if sgn > 0
                                             else max(best or t["entry_limit"], t["entry_limit"]), 2)
                    t["entry_quote"] = angel_stamp(t["entry_price"], "resting LIMIT filled (book/volume enough)", fbk)
                    self._opened(t)
                return
            if t["mode"] == "paper":
                if not self._exchange_open(t["exchange"]):
                    t["watch"] = {"status": "market closed - paper order will fill at open if price allows", "reasons": []}
                elif ltp and (px := ((bk or {}).get("ask") if sgn > 0 else (bk or {}).get("bid")) or ltp) and \
                        (px <= t["entry_limit"] if sgn > 0 else px >= t["entry_limit"]):
                    # paper fills like a real order would: a buy at the ask, a sell at the bid, taken from a
                    # fresh Angel One quote at this exact moment
                    f_ltp, fbk = self._quote_book(t["exchange"], t["token"])
                    fpx = (fbk.get("ask") if sgn > 0 else fbk.get("bid")) if fbk else None
                    if fpx:
                        px = fpx
                    elif f_ltp:
                        px = f_ltp
                    if (px <= t["entry_limit"]) if sgn > 0 else (px >= t["entry_limit"]):
                        t["entry_price"] = round(px, 2)
                        t["entry_quote"] = angel_stamp(t["entry_price"], ("Angel ask" if sgn > 0 else "Angel bid") if fpx
                                                       else "Angel last trade", fbk or bk or {})
                        self._opened(t)
            else:
                o = self._order(t.get("entry_order_id"))
                st = (o.get("status") or o.get("orderstatus") or "").lower()
                if st == "complete":
                    t["entry_price"] = float(o.get("averageprice") or t["entry_limit"])
                    t["entry_quote"] = {"price": t["entry_price"], "source": "Angel order fill (average price)",
                                        "quoted_at": _order_time(o), "order_id": t.get("entry_order_id")}
                    self._opened(t)
                elif st in ("rejected", "cancelled"):
                    t["state"] = "REJECTED" if st == "rejected" else "CANCELLED"
                    self._note(t, f"Entry {st}: {o.get('text', '')}")
            return

        # 2) real exit order in progress
        if t["state"] == "EXITING":
            o = self._order(t.get("exit_order_id"))
            st = (o.get("status") or o.get("orderstatus") or "").lower()
            if st == "complete":
                t["exit_quote"] = {"price": float(o.get("averageprice") or ltp), "source": "Angel order fill (average price)",
                                   "quoted_at": _order_time(o), "order_id": t.get("exit_order_id")}
                self._close(t, float(o.get("averageprice") or ltp), t.get("exit_reason", "exit"))
            elif st in ("rejected", "cancelled") or (st == "open" and time.time() - t.get("exit_sent_at", 0) > 45):
                if st == "open":
                    try:
                        self.get_client().cancel_order(t["exit_order_id"])
                    except Exception:
                        pass
                self._note(t, f"Exit order {st or 'stuck'}, re-sending at new price")
                t["state"] = "OPEN"
                self._exit(t, t.get("exit_reason", "exit"), ltp)
            return

        if t["state"] != "OPEN" or not ltp:
            return
        t["pnl"], t["pnl_pct"] = self._pnl(t, ltp)
        self._costs(t, ltp)
        t["peak_pct"] = max(t.get("peak_pct", 0), t["pnl_pct"])
        if getattr(self, "tdb", None):
            self.tdb.mark(t)
        self._estimate(t)
        if t.get("sl_state") is None and not t.get("protect_tried") and self._protected(t):
            t["protect_tried"] = True                # trades opened before the 22 Dec fix had no protective stop
            self._protect_start(t)
        if self._protect_tick(t, ltp):
            return
        if t.get("pending_exit") and self._exchange_open(t["exchange"]):
            self._exit(t, t.pop("pending_exit"), ltp)
            return
        if t.get("scalp") and self._scalp_trade_tick(t, ltp, sgn):
            return

        # 3) target
        if t.get("target") and t.get("ai_manage") and self._ai_on():
            # Claude exit is ticked: your target is only a check point, Claude decides
            if (ltp >= t["target"] if sgn > 0 else ltp <= t["target"]):
                ai = t.get("ai") or {}
                if time.time() - (ai.get("at") or 0) > 120 and t["id"] not in self._ai_busy:
                    if not t.get("target_asked"):
                        self._note(t, f"Target {t['target']} reached. Claude exit is on, so asking Claude: take profit or hold for more?")
                    t["target_asked"] = True
                    self._ai_busy.add(t["id"])
                    threading.Thread(target=self._ask_ai, args=(t["id"], "TARGET REACHED", [
                        f"Price {ltp} is past the target {t['target']}. Take the profit now or hold for more?"]), daemon=True).start()
        elif t.get("target") and t.get("ai_manage") and t.get("target_order_id") is None:
            # Claude is off / out of credit: fall back to your exit value
            if (ltp >= t["target"] if sgn > 0 else ltp <= t["target"]):
                self._exit(t, f"target {t['target']} hit (Claude unavailable, used your exit value)", ltp)
                return
        elif t.get("target"):
            if t["mode"] == "paper":
                if t.get("auto_target") and (ltp >= t["target"] if sgn > 0 else ltp <= t["target"]):
                    self._close(t, t["target"], "target hit")
                    return
            elif t.get("target_order_id"):
                o = self._order(t["target_order_id"])
                st = (o.get("status") or o.get("orderstatus") or "").lower()
                if st == "complete":
                    t["exit_quote"] = {"price": float(o.get("averageprice") or t["target"]), "source": "Angel order fill (average price)",
                                       "quoted_at": _order_time(o)}
                    self._close(t, float(o.get("averageprice") or t["target"]), "target hit")
                    return
                if st in ("rejected", "cancelled") and t.get("target_state") == "open":
                    t["target_state"] = st
                    self._note(t, f"Target order {st}: {o.get('text', '')}")

        # 3b) profit booking (Antony's rule for automated trades): once net profit after charges reaches
        #     book_profit_inr (₹4,000), take it and move on, unless the chance of reaching the target is high.
        why = self._book_profit(t)
        if why:
            self._exit(t, why, ltp)
            return

        # 3c) exit liquidity: can this position still be sold (or bought back) at a fair price?
        why = self._exit_liquidity(t)
        if why:
            self._exit(t, why, ltp)
            return

        # 4) intraday square-off before the exchange closes
        now = now_ist().time()
        close_at = dtime(23, 15) if t["exchange"] == "MCX" else dtime(15, 15)
        if t["product"] == "INTRADAY" and now >= close_at and self._exchange_open(t["exchange"]):
            self._exit(t, "intraday square-off before close", ltp)
            return

        # 5) break-even protection once the trade has moved 1R in our favour
        e = t["entry_price"]
        if t.get("soft_stop") and not t.get("be_moved"):
            risk = abs(e - t["soft_stop"])
            if risk and (ltp - e) * sgn >= risk:
                t["soft_stop"] = e
                t["be_moved"] = True
                self._note(t, "Moved soft stop to entry (break-even) after a 1R move")

        # 5b) hard stop-loss you typed (exit as soon as it is crossed).
        #     With Claude SL ticked Claude decides instead; if Claude is off or out of credit, your SL is used.
        crossed = t.get("soft_stop") and ((ltp <= t["soft_stop"]) if sgn > 0 else (ltp >= t["soft_stop"]))
        if crossed and t.get("stop_mode") == "hard":
            self._exit(t, f"stop-loss {t['soft_stop']} hit", ltp)
            return
        if crossed and t.get("stop_mode") == "claude" and not self._ai_on() and t.get("typed_stop"):
            self._exit(t, f"stop-loss {t['soft_stop']} hit (Claude unavailable, used your SL)", ltp)
            return

        # 5c) Claude exit: Claude reviews the open trade every 15 minutes and may close it (profit or loss)
        if t.get("ai_manage") and self._ai_on():
            every = QUICK_REVIEW if t.get("claude_full") else 900
            if time.time() - t.get("ai_review_at", 0) > every and t["id"] not in self._ai_busy:
                t["ai_review_at"] = time.time()
                self._ai_busy.add(t["id"])
                threading.Thread(target=self._ask_ai, args=(
                    t["id"], "PERIODIC REVIEW", [f"P&L now {t['pnl_pct']:+.2f}%. Target {t.get('target')}, "
                                                 f"stop {t.get('soft_stop')}. Exit now if profit is at risk or the reason for the trade is gone."],
                    bool(t.get("claude_full"))), daemon=True).start()
            ai = t.get("ai") or {}
            if ai.get("decision") == "EXIT" and (ai.get("confidence") or 0) >= 70 and time.time() - (ai.get("at") or 0) < 900:
                self._exit(t, f"Claude exit: {ai.get('reason', '')}" + (f" ({ai['estimate_view']})" if ai.get("estimate_view") else ""), ltp)
                return

        # 5b2) DANGER: exit at once by rule, no waiting for Claude (Claude-managed trades)
        if t.get("ai_manage") or t.get("stop_mode") == "claude" or t.get("claude_full"):
            why = self._danger(t, ltp)
            if why:
                self._exit(t, f"instant exit: {why}", ltp)
                return

        # 5c2) news turned against a fresh entry (first 45 min) with Claude SL / Claude exit on: act now
        claude_on_trade = t.get("ai_manage") or t.get("stop_mode") == "claude"
        if claude_on_trade and time.time() - t.get("opened_ts", 0) < 2700:
            d = self._sign(t) if t["kind"] not in ("option_buy", "option_sell") else \
                ((-1 if str(t["symbol"]).endswith("PE") else 1) * (1 if t["kind"] == "option_buy" else -1))
            n = self._news_now(t.get("key"))
            if n is not None and n * d <= -0.3:
                if not self._ai_on():
                    self._exit(t, f"news turned against the trade right after entry (mood {n:+.2f}); Claude unavailable, exited by rule", ltp)
                    return
                ai = t.get("ai") or {}
                if ai.get("trigger") != "NEWS AGAINST A FRESH ENTRY" and t["id"] not in self._ai_busy:
                    self._note(t, f"News turned against this fresh entry (mood {n:+.2f}). Asking Claude now.")
                    self._ai_busy.add(t["id"])
                    threading.Thread(target=self._ask_ai, args=(t["id"], "NEWS AGAINST A FRESH ENTRY", [
                        f"Trusted news mood for this name is {n:+.2f} since entry, against the trade. Exit now if the reason for entry is gone."]),
                        daemon=True).start()
        # urgent Claude EXIT (breaking news, news against a fresh entry, estimate turned) applies with Claude SL too
        ai = t.get("ai") or {}
        if claude_on_trade and self._ai_on() and ai.get("decision") == "EXIT" and ai.get("trigger") in URGENT \
                and (ai.get("confidence") or 0) >= 65 and time.time() - (ai.get("at") or 0) < 900:
            self._exit(t, f"Claude exit ({ai['trigger'].lower()}): {ai.get('reason', '')}", ltp)
            return

        # 5d) the per-lot estimate turned clearly against the trade: ask Claude now instead of waiting 15 min
        est = t.get("est") or {}
        if (t.get("ai_manage") or t.get("stop_mode") == "claude") and self._ai_on() and est \
                and est.get("adj_pts", 0) <= -6 and (est.get("win_prob", 50) <= 40 or est.get("expected", 0) < 0) \
                and time.time() - (t.get("ai") or {}).get("at", 0) > 300 and t["id"] not in self._ai_busy:
            if not t.get("est_warned"):
                self._note(t, f"Estimate turned against the trade ({'; '.join(est.get('notes') or [])}): win chance "
                              f"{est['win_prob']}%, expected {est['expected']:+,} from here. Asking Claude.")
                t["est_warned"] = True
            self._ai_busy.add(t["id"])
            threading.Thread(target=self._ask_ai, args=(t["id"], "ESTIMATE TURNED AGAINST THE TRADE", [
                f"Win chance from here {est['win_prob']}%, ₹{est['to_target']:,} still to gain vs ₹{est['to_stop']:,} "
                f"to lose. Changes: {'; '.join(est.get('notes') or []) or 'none'}"]), daemon=True).start()

        # 5e) outlook only down from here (rule-based, when Claude is not deciding): get out before it becomes a loss
        mom = self._momentum(t, ltp)
        claude_deciding = (t.get("ai_manage") or t.get("stop_mode") == "claude") and self._ai_on()
        if est and mom is not None and not claude_deciding and time.time() - (t.get("opened_ts") or time.time()) > 180:
            falling = mom * sgn <= -0.3
            if falling and est.get("win_prob", 50) <= 35 and est.get("expected", 0) < 0 \
                    and t.get("pnl_pct", 0) > -t["max_loss_pct"] * 0.5:
                self._exit(t, f"outlook turned down: price falling {mom:+.2f}% in 3 min, win chance from here "
                              f"{est['win_prob']}%, expected {est['expected']:+,}. Exiting now (P&L {t['pnl_pct']:+.1f}%) "
                              "before it turns into a bigger loss", ltp)
                return
            if t.get("pnl", 0) > 0 and est.get("win_prob", 50) >= 50 and mom * sgn >= 0:
                t["hold_why"] = (f"holding: still {est['win_prob']}% win chance with ₹{est.get('to_target', 0):,} left "
                                 f"to the target and the price moving our way ({mom:+.2f}% in 3 min)")

        # 6) smart stop
        if not t.get("smart_stop"):
            t["watch"] = {"status": "monitoring off", "reasons": []}
            return
        loss_pct = -t["pnl_pct"]
        if loss_pct >= t["max_loss_pct"]:
            self._exit(t, f"max loss {t['max_loss_pct']}% reached (now -{loss_pct:.1f}%)", ltp)
            return
        below = t.get("soft_stop") and ((ltp < t["soft_stop"]) if sgn > 0 else (ltp > t["soft_stop"]))
        if not below:
            t["watch"] = {"status": "OK", "reasons": [f"P&L {t['pnl_pct']:+.2f}%. Max loss allowed {t['max_loss_pct']}%."]
                          + ([t["ladder_why"]] if t.get("ladder_why") else [])
                          + ([t["lock_why"]] if t.get("lock_why") else [])
                          + ([t["book_why"]] if t.get("book_why") else [])
                          + ([t["liq_why"]] if t.get("liq_why") else [])
                          + ([f"Protective stop at {t['sl_trigger']} ({'resting order at Angel One' if t.get('sl_order_id') else 'paper'}): "
                              "trails up as profit grows"] if t.get("sl_state") == "open" else [])
                          + ([t.pop("hold_why")] if t.get("hold_why") else [])}
            return
        verdict, reasons = self._diagnose(t)
        if t.get("book_why"):
            reasons = list(reasons) + [t["book_why"]]
        if t.get("liq_why"):
            reasons = list(reasons) + [t["liq_why"]]
        t["watch"] = {"status": f"WATCHING: {verdict}", "reasons": reasons,
                      "since": t.get("watch", {}).get("since") or now_ist().strftime("%H:%M")}
        if verdict == "REAL BAD NEWS" and t.get("exit_on_bad_news"):
            self._exit(t, "real negative news while below stop", ltp)
            return
        ai = t.get("ai") or {}
        if self._ai_on() and time.time() - (ai.get("at") or 0) > 600 and t["id"] not in self._ai_busy:
            self._ai_busy.add(t["id"])
            threading.Thread(target=self._ask_ai, args=(t["id"], verdict, reasons), daemon=True).start()
        if t.get("ai_exit") and ai.get("decision") == "EXIT" and (ai.get("confidence") or 0) >= 70 \
                and time.time() - (ai.get("at") or 0) < 900:
            self._exit(t, f"Claude advised exit: {ai.get('reason', '')}" + (f" ({ai['estimate_view']})" if ai.get("estimate_view") else ""), ltp)

    # ---- live estimates ---------------------------------------------------------------
    def _news_now(self, key: str | None) -> float | None:
        """Average mood of trusted news for this name in the last 90 minutes (live watcher)."""
        if not self.live or not key:
            return None
        cut = datetime.now(timezone.utc) - timedelta(minutes=90)
        xs = []
        for n in self.live.snapshot(key).get("symbol", []):
            try:
                if n["trust"] >= 0.6 and datetime.fromisoformat(n["published"]) >= cut:
                    xs.append(n["sentiment"])
            except (KeyError, ValueError, TypeError):
                pass
        return round(sum(xs) / len(xs), 2) if xs else None

    def live_inputs(self, key: str | None, direction: int, category: str | None = None) -> dict:
        return {"vix": self.vix, "nifty_change": self.market_change, "news_score": self._news_now(key),
                "direction": direction, "follows_market": category != "commodity"}

    def _exit_liquidity(self, t: dict) -> str | None:
        """Watch the side we must exit into. If buyers (or sellers, for a short) are drying up while an automated
        trade is in profit, take the profit while it can still be filled. Otherwise just say so on the row."""
        liq = liquidity_of(t.get("book"), t["side"], t["qty"], t["kind"], exiting=True)
        t["exit_liq"] = liq
        t.pop("liq_why", None)
        if not liq.get("known"):
            return None
        thin = (not liq["ok"]) or (liq.get("fill_qty") is not None and liq["fill_qty"] < t["qty"])
        t["liq_thin_n"] = (t.get("liq_thin_n") or 0) + 1 if thin else 0
        if not thin:
            return None
        side_word = "buyers" if t["side"] == "BUY" else "sellers"
        t["liq_why"] = f"Exit liquidity is thin: {liq['why']}. Exits may fill slowly or in parts."
        if self._automated(t) and t["liq_thin_n"] >= int(self.cfg.get("liquidity_exit_ticks", 10)) \
                and (t.get("net_pnl") or 0) > 0 and (liq.get("fill_qty") or 0) > 0:
            return (f"liquidity drying up ({liq['why']}): took the profit while {side_word} are still there, "
                    "instead of risking being stuck in the trade")
        return None

    def _log_check(self, t: dict) -> None:
        """Every re-check of an open trade, at most every 30 s (and a warning when its price is old)."""
        if t["state"] not in ("OPEN", "ARMED", "PENDING"):
            return
        info = self._book_info(t)
        age = info.get("quote_age_s")
        if t["state"] == "OPEN" and age is not None and age > 20 and self._exchange_open(t["exchange"]):
            self.dlog.write("FEED", f"price for {t['symbol']} is {age:.0f}s old: decisions are using a stale quote", t,
                            every=60, **info)
        est, liq = t.get("est") or {}, t.get("exit_liq") or t.get("liquidity") or {}
        self.dlog.write("CHECK", f"{t['state']} {t['symbol']}: {(t.get('watch') or {}).get('status', '')}"[:200], t, every=30,
                        pnl=t.get("pnl"), pnl_pct=t.get("pnl_pct"), net=t.get("net_pnl"),
                        win=est.get("win_prob"), expected=est.get("expected"), liquidity=liq.get("score"),
                        momentum_3m=self._momentum(t, t.get("ltp")) if t["state"] == "OPEN" else None, **info)

    # ---- lessons: why trades lost, and which set-ups keep losing (trader/trading/lessons.py) -----------------
    def _note_paths(self, prices: dict) -> None:
        """Once a minute: remember index / underlying prices so entries know what the market did in the last 30 min."""
        now = time.time()
        if now - getattr(self, "_paths_at", 0) < 55:
            return
        self._paths_at = now
        for k, px in (prices or {}).items():
            b = self.book.get(k) or {}
            self.paths.note(k, px, b.get("high"), b.get("low"), now)
        feed = getattr(self, "feed", None)
        qs = {}
        try:
            with feed.lock:
                qs = dict(feed.quotes)
        except Exception:
            pass
        for k, q in qs.items():
            if k not in (prices or {}) and now - float(q.get("ts") or 0) < 120:
                self.paths.note(k, q.get("ltp"), q.get("high"), q.get("low"), now)

    def _today_closed(self, mode: str, before: float | None = None) -> list[dict]:
        day = now_ist().strftime("%Y-%m-%d")
        out = []
        for x in self.state["trades"]:
            if x["state"] == "CLOSED" and x.get("mode") == mode and str(x.get("closed") or "")[:10] == day \
                    and not x.get("scalp") and self._automated(x):
                out.append(x)
        return out

    def _setup(self, *, kind: str, symbol: str, side: str, key: str | None, mode: str, entry, conf, liq,
               u_ex: str | None, u_token, hhmm: str, now: float, self_id: str | None = None) -> dict:
        d = self._direction_of(kind, symbol, side)
        nk = "NSE:99926000"
        uk = f"{u_ex or 'NSE'}:{u_token}" if u_token else None
        closed = self._today_closed(mode)
        lost = [x for x in closed if (x.get("net_pnl", x.get("pnl")) or 0) < 0]
        near = 0
        for x in self.state["trades"]:
            if x.get("id") == self_id or x.get("mode") != mode or x.get("scalp"):
                continue
            ts = x.get("opened_ts") or x.get("fired_ts")
            if ts and 0 <= now - float(ts) <= 120:
                near += 1
        c = {"kind": kind, "dir": d, "hhmm": hhmm, "liq": liq, "premium": float(entry) if entry else None,
             "conf": float(conf) if conf is not None else None, "losses_today": len(lost),
             "same_lost_today": bool(key) and any(x.get("key") == key for x in lost), "entries_near": near,
             "idx_move30": self.paths.move(nk, 30), "idx_off_low": self.paths.off_low(nk),
             "idx_off_high": self.paths.off_high(nk)}
        if uk:
            c.update(und_move30=self.paths.move(uk, 30), und_off_low=self.paths.off_low(uk), und_off_high=self.paths.off_high(uk))
        if c["kind"] not in ("option_buy", "option_sell"):
            c["premium"] = None
        return {k: (round(v, 3) if isinstance(v, float) else v) for k, v in c.items()}

    def _entry_ctx(self, t: dict) -> None:
        from trader.trading.lessons import tags_for
        if t.get("lesson_tags") is not None:
            return
        if "option" in str(t.get("kind")):
            self._underlying(t)
        sig = t.get("signal") or {}
        c = self._setup(kind=t["kind"], symbol=t["symbol"], side=t["side"], key=t.get("key"), mode=t.get("mode", "paper"),
                        entry=t.get("entry_price"), conf=sig.get("confidence"), liq=(t.get("liquidity") or {}).get("score"),
                        u_ex=t.get("u_ex"), u_token=t.get("u_token"), hhmm=t.get("opened") or now_ist().strftime("%H:%M"),
                        now=float(t.get("opened_ts") or time.time()), self_id=t.get("id"))
        t["entry_ctx"], t["lesson_tags"] = c, tags_for(c)

    def _bad_tags(self) -> dict:
        """Set-ups that keep losing: enough automatic trades, few wins, net loss. {tag: 'lost 7 of 8, ₹-9,100'}."""
        if not getattr(self, "tdb", None):
            return {}
        n_min = int(self.cfg.get("lesson_min_trades", 6))
        w_max = float(self.cfg.get("lesson_max_win_pct", 25))
        out = {}
        for g, st in self.tdb.tag_stats().items():
            if g.startswith(("bet on a fall (", "bet on a rise (", "entry ", "confidence ", "bet with the", "2+ losing")):
                continue    # direction, time of day and confidence have their own settings; they go to the AI as data
            if st["n"] >= n_min and st["win_pct"] <= w_max and st["net"] < 0:
                out[g] = f"lost {st['n'] - st['wins']} of {st['n']}, net ₹{st['net']:,}"
        return out

    def _day22_rules(self, row: dict, o: dict, mode: str) -> str | None:
        """Rules from the 22 Dec loss (each 0 = off): puts bought after the market had bounced off its low,
        a ₹2.50 thin option, two entries in the same second."""
        kind = o.get("kind", "stock")
        if kind in ("option_buy", "option_sell"):
            mp = float(self.cfg.get("bot_min_option_premium", 0) or 0)
            if mp and float(row.get("entry") or 0) < mp:
                return f"option premium ₹{float(row.get('entry') or 0):.2f} is under ₹{mp:g} (each tick is too big a %)"
            ml = float(self.cfg.get("bot_min_liquidity", 0) or 0)
            bk = self.book.get(f"{o.get('exchange') or 'NSE'}:{o.get('token')}")
            if ml and bk:
                sc = liquidity_of(bk, o.get("side") or row.get("action"), int(o.get("lot") or 1), kind).get("score")
                if sc is not None and sc < ml:
                    return f"order book liquidity {sc}/100 is under {ml:g}"
        gap = float(self.cfg.get("bot_entry_gap_min", 0) or 0) * 60
        if gap:
            for x in self.state["trades"]:
                ts = x.get("opened_ts") or x.get("fired_ts")
                if x.get("mode") == mode and not x.get("scalp") and x.get("bot") and ts and time.time() - float(ts) < gap:
                    return f"another automatic entry {int((time.time() - float(ts)) / 60)} min ago (one new entry per {gap / 60:g} min)"
        bp = float(self.cfg.get("bot_bounce_block_pct", 0) or 0)
        if bp and (o.get("exchange") or "NSE") != "MCX":
            d = self._direction_of(kind, o.get("symbol", ""), o.get("side") or row.get("action"))
            nk = "NSE:99926000"
            mv = self.paths.move(nk, 30)
            if d == "down":
                off = self.paths.off_low(nk)
                if off is not None and off >= bp and (mv or 0) > 0:
                    return f"bets on a fall but Nifty has bounced {off:.2f}% off today's low (up {mv:+.2f}% in 30 min)"
            else:
                off = self.paths.off_high(nk)
                if off is not None and off >= bp and (mv or 0) < 0:
                    return f"bets on a rise but Nifty has dropped {off:.2f}% from today's high ({mv:+.2f}% in 30 min)"
        return None

    def _lesson_block(self, row: dict, o: dict, mode: str = "paper") -> str | None:
        """Antony (22 Dec): learn from losses. A pick whose set-up has kept losing is skipped, with the lesson named."""
        if not self.cfg.get("lesson_gate", True):
            return None
        bad = self._bad_tags()
        if not bad:
            return None
        from trader.trading.lessons import tags_for
        ex = o.get("exchange") or "NSE"
        liq = None
        try:
            bk = self.book.get(f"{ex}:{o.get('token')}")
            if bk:
                liq = liquidity_of(bk, o.get("side") or row.get("action"), int(o.get("lot") or 1), o.get("kind", "stock")).get("score")
        except Exception:
            liq = None
        c = self._setup(kind=o.get("kind", "stock"), symbol=o.get("symbol", ""), side=o.get("side") or row.get("action"),
                        key=o.get("key") or row.get("key"), mode=mode,
                        entry=row.get("entry"), conf=row.get("confidence"), liq=liq, u_ex=row.get("u_ex"),
                        u_token=row.get("u_token"), hhmm=now_ist().strftime("%H:%M"), now=time.time())
        hit = [g for g in tags_for(c) if g in bad]
        if hit:
            return "lesson from past losses: " + "; ".join(f"{g} ({bad[g]})" for g in hit)
        return None

    def _lesson_closed(self, t: dict) -> None:
        from trader.trading.lessons import explain, tags_for
        if not getattr(self, "tdb", None) or t.get("scalp"):
            return
        try:
            if t.get("lesson_tags") is None:
                self._entry_ctx(t)
            if not t.get("closed_ts"):
                t["closed_ts"] = time.time()
            marks = [m[2] for m in self.tdb.marks_of(t["id"])]
            why = explain(t, t["lesson_tags"], self._bad_tags(), marks)
            t["lesson_why"] = why
            self.tdb.lesson(t, t["lesson_tags"], why, t.get("entry_ctx"))
            if (t.get("net_pnl", t.get("pnl")) or 0) < 0:
                self.dlog.write("NOTE", f"LESSON {t['symbol']}: {why}", t, tags=t["lesson_tags"])
        except Exception as e:
            self.dlog.write("ERROR", f"lesson: {e}", t, every=300)

    def _lessons_backfill(self) -> None:
        """Past closed trades get their set-up tags from what was saved on them (no index path for old trades)."""
        if not getattr(self, "tdb", None):
            return
        from trader.trading.lessons import explain, tags_for
        trades = sorted((x for x in self.state.get("trades") or [] if x.get("state") == "CLOSED" and x.get("entry_price")
                         and not x.get("scalp") and self._automated(x)), key=lambda x: str(x.get("created")))
        done = {}
        for x in trades:
            if x.get("lesson_tags") is None:
                day = str(x.get("created") or "")[:10]
                prev = [y for y in done.get(day, [])]
                lost = [y for y in prev if (y.get("net_pnl", y.get("pnl")) or 0) < 0]
                sig = x.get("signal") or {}
                hh = str(x.get("opened") or str(x.get("created") or "")[11:16])[:5]
                c = {"kind": x.get("kind"), "dir": self._direction_of(x.get("kind", "stock"), x["symbol"], x["side"]),
                     "hhmm": hh, "liq": (x.get("liquidity") or {}).get("score"),
                     "premium": x.get("entry_price") if "option" in str(x.get("kind")) else None,
                     "conf": sig.get("confidence"), "losses_today": len(lost),
                     "same_lost_today": any(y.get("key") == x.get("key") for y in lost) if x.get("key") else False,
                     "entries_near": sum(1 for y in prev if y.get("opened") and hh and abs(
                         (int(str(y["opened"])[:2]) * 60 + int(str(y["opened"])[3:5])) - (int(hh[:2]) * 60 + int(hh[3:5]))) <= 2)}
                x["entry_ctx"], x["lesson_tags"] = c, tags_for(c)
            done.setdefault(str(x.get("created") or "")[:10], []).append(x)
            self.tdb.lesson(x, x["lesson_tags"], x.get("lesson_why") or explain(x, x["lesson_tags"]), x.get("entry_ctx"))

    def lessons_text(self, top: int = 8) -> str:
        """For the local AI's playbook: which set-ups won and lost, and its own lessons from recent losses."""
        if not getattr(self, "tdb", None):
            return ""
        st = sorted(((g, v) for g, v in self.tdb.tag_stats().items() if v["n"] >= 3), key=lambda kv: kv[1]["net"])
        lines = [f"{g}: {v['n']} trades, {v['win_pct']}% won, net ₹{v['net']:,}" for g, v in st[:top]]
        good = [f"{g}: {v['n']} trades, {v['win_pct']}% won, net ₹{v['net']:,}" for g, v in st[::-1][:3] if v["net"] > 0]
        out = []
        if lines:
            out.append("SET-UPS THAT LOST MOST (automatic paper trades): " + "; ".join(lines) + ".")
        if good:
            out.append("SET-UPS THAT WORKED: " + "; ".join(good) + ".")
        ai = self.tdb.ai_lessons(8)
        if ai:
            out.append("YOUR OWN LESSONS FROM RECENT LOSSES: " + " | ".join(f"{a['day']} {a['symbol']} (₹{a['net']:,.0f}): {a['lesson']}" for a in ai))
        return "\n".join(out)

    def _ai_loss_tick(self) -> None:
        """Every 2 min at most: the local AI explains one losing trade it has not looked at yet (background thread)."""
        if self._ai_review_busy or time.time() - self._ai_review_at < 120 or not getattr(self, "tdb", None) \
                or not self.cfg.get("lesson_ai_review", True):
            return
        local = getattr(self.analyst, "local", None)
        if not local or not getattr(local, "active", False) or not hasattr(local, "loss_review"):
            return
        todo = self.tdb.needs_ai(1)
        if not todo:
            return
        self._ai_review_at, self._ai_review_busy = time.time(), True
        job = todo[0]
        t = next((x for x in self.state["trades"] if x.get("id") == job["id"]), {})
        facts = {"symbol": job["symbol"], "kind": job["kind"], "side": t.get("side"), "net_rs": job["net"],
                 "entry": t.get("entry_price"), "exit": t.get("exit_price"), "opened": t.get("opened"),
                 "closed": str(t.get("closed") or "")[11:], "best_pct": t.get("peak_pct"), "final_pct": t.get("pnl_pct"),
                 "exit_reason": str(t.get("exit_reason") or "")[:200], "setup_tags": job["tags"], "setup": job["ctx"],
                 "code_says": job["why"], "pnl_pct_each_minute": [round(m[2], 1) for m in self.tdb.marks_of(job["id"]) if m[2] is not None][:40]}

        def run():
            try:
                r = local.loss_review(facts)
                if r:
                    self.tdb.set_ai(job["id"], str(r.get("why") or "")[:500], str(r.get("lesson") or "")[:300])
                    self.dlog.write("AI", f"Loss review {job['symbol']}: {r.get('why')} | Lesson: {r.get('lesson')}", None)
                    if callable(self.playbook_refresh):
                        self.playbook_refresh()
                else:
                    self.tdb.set_ai(job["id"], "", "")              # don't retry the same trade forever
            except Exception as e:
                self.dlog.write("ERROR", f"AI loss review: {e}", None, every=600)
            finally:
                self._ai_review_busy = False
        threading.Thread(target=run, daemon=True).start()

    def _automated(self, t: dict) -> bool:
        """Placed or managed by the app: Auto Trade, Auto/Claude buy-sell, Claude SL/exit."""
        return bool(t.get("bot") or t.get("auto_from") or t.get("ai_manage") or t.get("claude_full")
                    or t.get("stop_mode") == "claude"
                    or any(str(x.get("msg", "")).startswith("Placed by ") for x in t.get("log") or []))

    def _bot_max_loss_pct(self, kind: str | None, default: float) -> float:
        """22 Dec replay: option buys lost 17-26% before any exit; a tighter cap (bot_option_max_loss_pct, 0 = off)."""
        cap = float(self.cfg.get("bot_option_max_loss_pct", 0) or 0)
        return min(default, cap) if cap and kind == "option_buy" else default

    LADDER = [(1500, 1000), (2000, 1500), (3000, 2250), (4000, 3000), (5000, 4000)]

    def _ladder_table(self, pk: float) -> float | None:
        """The fixed steps (fallback when live order-book data is missing)."""
        steps = [tuple(x) for x in (self.cfg.get("profit_ladder_steps") or self.LADDER)]
        keep = None
        for th, k in steps:
            if pk >= th:
                keep = float(k)
        if steps and pk >= steps[-1][0]:
            keep = max(keep or 0, pk - float(self.cfg.get("profit_ladder_trail_inr", 1000)))
        return keep

    def _flow(self, t: dict) -> dict:
        """Live reading of the contract, from the stream / quote cache only (no Angel call): buyers vs sellers
        waiting in the best-5 book, volume pace over the last 3 minutes vs the 3 before, the price's own 3-minute
        swing (noise) and its 3-minute direction, plus the live win chance and the signal confidence."""
        bk = t.get("book") or {}
        q = float(t.get("qty") or 0) * float(t.get("mult") or 1)
        sg = 1 if t.get("side") == "BUY" else -1
        out: dict = {}
        bq, aq = float(bk.get("bid_qty") or 0), float(bk.get("ask_qty") or 0)
        if bq + aq > 0:
            out["buyers_pct"] = round(100 * bq / (bq + aq))
            out["flow"] = (bq / (bq + aq)) if sg > 0 else (aq / (bq + aq))      # support for our side, 0..1
        now = time.time()
        vh = t.setdefault("vol_hist", [])
        vol = bk.get("volume")
        if vol and (not vh or now - vh[-1][0] >= 10):
            vh.append([now, float(vol)])
        while vh and now - vh[0][0] > 420:
            vh.pop(0)
        if len(vh) >= 3 and now - vh[0][0] >= 300:
            mid = next((v for ts, v in vh if now - ts <= 180), None)
            a, b = (mid or 0) - vh[0][1], vh[-1][1] - (mid or 0)
            if mid and a > 0:
                out["vol_pace"] = round(b / a, 2)                          # >1 = trading picking up
        h = t.get("px_hist") or []
        if len(h) >= 6 and q:
            rngs = []
            for k in range(len(h)):
                w = [p for ts, p in h[k:] if ts - h[k][0] <= 180]
                if len(w) >= 3:
                    rngs.append(max(w) - min(w))
            if rngs:
                rngs.sort()
                out["noise_rs"] = round(rngs[len(rngs) // 2] * q, 0)      # a normal 3-minute swing, in ₹
            old = next((p for ts, p in h if now - ts <= 200), None)
            if old:
                out["mom_pct"] = round(sg * (h[-1][1] - old) / old * 100, 2)
        if bk.get("bid") and bk.get("ask") and q:
            out["spread_rs"] = round((float(bk["ask"]) - float(bk["bid"])) * q, 0)
        wp = (t.get("est") or {}).get("win_prob")
        if wp is not None:
            out["win_prob"] = wp
        conf = (t.get("signal") or {}).get("confidence")
        if conf is not None:
            out["conf"] = conf
        return out

    def _ladder_keep(self, t: dict, peak_net: float | None = None) -> float | None:
        """Antony (22 Dec): a stepping stop in ₹ after charges that only moves up, and DYNAMIC: how much of the best
        profit it keeps follows the live market. Strong (buyers outnumber sellers, volume picking up, price still
        rising, good win chance) = more room so a normal swing doesn't shake the trade out; weak = tighter.
        Never closer than 1.5 normal 3-minute swings plus the spread; never below 40% of the best; never moves down.
        Falls back to the fixed table (₹2k keeps ₹1.5k, ₹4k keeps ₹3k, ...) when live data is missing."""
        if not self.cfg.get("profit_ladder", True) or not self._automated(t) or t.get("scalp"):
            return None
        pk = float(peak_net if peak_net is not None else (t.get("peak_net") or 0))
        prev = t.get("ladder_keep")
        f = self._flow(t) if t.get("book") is not None or t.get("px_hist") else {}
        noise = float(f.get("noise_rs") or 0) + float(f.get("spread_rs") or 0)
        if not self.cfg.get("profit_ladder_dynamic", True) or "flow" not in f or "noise_rs" not in f:
            keep, how = self._ladder_table(pk), "fixed steps (no live order-book reading yet)"
        else:
            start = min(max(1000.0, 2.5 * noise), 2500.0)
            if pk < start:
                keep, how = None, None
                t["ladder_why"] = (f"Stepping stop starts at ₹{start:,.0f} best profit (2.5 normal swings of ₹{noise:,.0f}); "
                                   f"best so far ₹{pk:,.0f}.")
            else:
                mom = f.get("mom_pct")
                parts = {"buyers": (f["flow"], 0.4),
                         "price": (0.5 if mom is None else min(1.0, max(0.0, 0.5 + mom / 4)), 0.3),
                         "volume": (0.5 if f.get("vol_pace") is None else min(1.0, max(0.0, f["vol_pace"] / 2)), 0.15),
                         # sure % / win chance did not predict wins in the reviews, so it counts least
                         "odds": (0.5 if f.get("win_prob") is None else min(1.0, max(0.0, float(f["win_prob"]) / 100)), 0.15)}
                st = sum(v * w for v, w in parts.values())
                ratio = min(0.9, max(0.55, 0.75 - 0.3 * (st - 0.5) * 2))
                keep = pk * ratio
                keep = min(keep, pk - 1.5 * noise)                    # room for a normal swing
                keep = max(keep, 0.4 * pk)
                t["ladder_strength"] = round(st, 2)
                how = (f"strength {st:.2f} → keeps {int(100 * keep / pk) if pk else 0}%: buyers {f.get('buyers_pct')}% of the book, "
                       f"price {mom if mom is not None else '?'}% in 3 min, volume pace {f.get('vol_pace', '?')}x, "
                       f"win chance {f.get('win_prob', '?')}%, normal swing ₹{noise:,.0f}")
        if keep is None:
            return prev
        keep = max(keep, prev or 0)                                   # never moves down
        t["ladder_keep"] = round(keep, 0)
        t["ladder_how"] = how
        return t["ladder_keep"]

    def _ladder_exit(self, t: dict) -> str | None:
        """Exit check behind the stepping stop (the protective stop normally fires first)."""
        net = t.get("net_pnl")
        k = self._ladder_keep(t)
        if k is None or net is None:
            return None
        t["ladder_why"] = (f"Stepping stop: best ₹{float(t.get('peak_net') or 0):,.0f} net, keeps at least ₹{k:,.0f} "
                           f"({t.get('ladder_how') or 'fixed steps'}).")
        if net <= k:
            return f"stepping stop: best ₹{float(t.get('peak_net') or 0):,.0f} net, fell to ₹{net:,.0f}; kept the ₹{k:,.0f} step"
        return None

    def _quick_profit(self, t: dict) -> str | None:
        """Antony's way (22 Dec): take ₹2,000-3,000 and move on. bot_option_take_profit_inr (0 = off)."""
        tp = float(self.cfg.get("bot_option_take_profit_inr", 0) or 0)
        net = t.get("net_pnl")
        if not tp or t.get("kind") != "option_buy" or not self._automated(t) or net is None or net < tp:
            return None
        return f"quick profit: net ₹{net:,.0f} after charges reached ₹{tp:,.0f} (take it and look for the next trade)"

    def _book_profit(self, t: dict) -> str | None:
        if t.get("scalp"):
            return None
        return self._quick_profit(t) or self._ladder_exit(t) or self._profit_lock(t) or self._book_profit_rule(t)

    # Default "decent profit" levels (P&L % of the money in the trade) until enough trades are recorded.
    # 7-22 Dec (64 paper trades): no option that reached +5% ended in a loss, but winners gave back 9-18 points
    # (DRREDDY +28% -> +10%, SUNPHARMA +31% -> +15%); stocks rarely move more than 1% intraday.
    LOCK_DEFAULT = {"option_buy": 10.0, "stock": 0.5, "future": 0.5, "option_sell": 12.0}
    LOCK_BOUNDS = {"option_buy": (6.0, 25.0), "stock": (0.4, 2.0), "future": (0.3, 1.5), "option_sell": (8.0, 30.0)}

    def _lock_level(self, t: dict) -> tuple[float, str]:
        """P&L % at which a trade counts as 'in decent profit', learned from past trades of the same kind
        (median best % they reached, from data/market.db), bounded; thin contracts lock in at 60% of it."""
        kind = t.get("kind") or "stock"
        lvl, how = self.LOCK_DEFAULT.get(kind, 1.0), "default"
        st = (self.tdb.run_stats() if getattr(self, "tdb", None) else {}).get(kind) or {}
        if st.get("runners", 0) >= int(self.cfg.get("profit_lock_min_trades", 8)) and st.get("runner_med", 0) > 0:
            lo, hi = self.LOCK_BOUNDS.get(kind, (0.5, 30.0))
            lvl = min(hi, max(lo, 0.6 * st["runner_med"]))
            how = f"60% of the median best ({st['runner_med']:.1f}%) of {st['runners']} past {kind} trades that got going"
        liq = (t.get("liquidity") or {}).get("score")
        if liq is not None and liq < int(self.cfg.get("profit_lock_thin_score", 80)):
            lvl, how = lvl * 0.6, how + f", thin contract (liquidity {liq}/100): earlier"
        return round(lvl, 2), how

    def _profit_lock(self, t: dict) -> str | None:
        """Antony (22 Dec): don't wait for a fixed ₹ amount; once a trade is in decent profit (by %, from past
        trades), keep most of it. After the lock level is reached the trade exits if it gives back more than
        40% of its best % (25% for thin contracts), and never lets a locked profit turn into a loss."""
        if not self.cfg.get("profit_lock", True) or not self._automated(t):
            return None
        pnl, peak, net = t.get("pnl_pct"), t.get("peak_pct") or 0, t.get("net_pnl")
        if pnl is None or net is None:
            return None
        lvl, how = self._lock_level(t)
        if peak < lvl:
            t["lock_why"] = f"Profit lock at +{lvl}% ({how}); best so far {peak:+.1f}%."
            return None
        thin = "thin" in how
        keep = float(self.cfg.get("profit_lock_keep_thin", 0.75) if thin else self.cfg.get("profit_lock_keep", 0.6))
        floor = max(peak * keep, lvl * 0.5)
        value = float(t.get("entry_price") or 0) * float(t.get("qty") or 0) * float(t.get("mult") or 1)
        ch_pct = 100 * float((t.get("charges") or {}).get("total") or 0) / value if value else 0.0   # same basis as pnl_pct
        floor = max(floor, ch_pct)                   # never let a locked profit become a loss after charges
        if not t.get("lock_noted"):
            t["lock_noted"] = True
            self._note(t, f"Decent profit reached: +{peak:.1f}% (lock level +{lvl}%, {how}). "
                          f"Now keeps at least +{floor:.1f}%.")
        t["lock_floor_pct"] = round(floor, 2)        # the protective stop moves up to this too (22 Dec: TMPV kept +3.3%, not +7.3%)
        t["lock_why"] = f"Profit locked: best +{peak:.1f}%, exits below +{floor:.1f}% (keeps {int(keep * 100)}% of the best)."
        if pnl <= floor and net > 0:
            return (f"profit locked: best +{peak:.1f}%, fell back to {pnl:+.1f}% (floor +{floor:.1f}%, lock level +{lvl}% from {how}). "
                    f"Took ₹{net:,.0f} net instead of giving it back")
        return None

    def _book_profit_rule(self, t: dict) -> str | None:
        """Book about ₹4,000 net (after charges, before income tax) and look for the next trade.
        Hold past it only when the chance of reaching the target is high:
          chance >= 70%  hold, but exit if net falls to 75% of its best (never below ₹4,000)
          60-69%         borderline: hold, exit if net falls to 90% of its best (never below ₹4,000)
          below 60%      exit now
        Once net has been above ₹4,000, falling back to ₹4,000 always exits (give-back guard).
        Returns the exit reason, or None (and sets t["book_why"] for the row)."""
        r = self.rules()
        book = float(r.get("book_profit_inr") or 0)
        t.pop("book_why", None)
        if book <= 0 or (r.get("book_scope", "auto") != "all" and not self._automated(t)):
            return None
        net = t.get("net_pnl")
        if net is None:
            return None
        hold_p = int(r.get("book_hold_prob") or 70)
        border_p = max(0, hold_p - 10)
        peak = t["peak_net"] = max(float(t.get("peak_net") or net), net)
        est = t.get("est") or {}
        chance = est.get("win_prob")
        if peak < book:
            t["book_why"] = f"Profit booking at ₹{book:,.0f} net after charges: ₹{book - net:,.0f} to go (net now ₹{net:,.0f})."
            return None
        ctxt = f"{chance}%" if chance is not None else "unknown"
        if chance is None or chance < border_p:
            return (f"profit booked: net ₹{net:,.0f} after charges reached ₹{book:,.0f}, and the chance of reaching the "
                        f"target is only {ctxt} (below {border_p}%). Took the profit to look for the next trade")
        keep = 0.75 if (chance or 0) >= hold_p else 0.90
        floor = max(book, round(peak * keep))
        if net <= floor and peak > net:
            return (f"profit protected: net fell from ₹{peak:,.0f} to ₹{net:,.0f} (floor ₹{floor:,.0f}), "
                    f"win chance {ctxt}. Booked it before it faded")
        if net < book:
            return f"profit protected: net fell back below ₹{book:,.0f} (best ₹{peak:,.0f}). Booked it"
        zone = "high" if chance >= hold_p else "borderline"
        if not t.get("book_noted") or t["book_noted"] != zone:
            t["book_noted"] = zone
            self._note(t, f"Net ₹{net:,.0f} passed ₹{book:,.0f}. Win chance {chance}% is {zone} "
                          f"({'≥' if zone == 'high' else 'between'} {hold_p if zone == 'high' else f'{border_p}-{hold_p}'}%), so holding "
                          f"with a profit floor at {int(keep * 100)}% of the best net.")
        t["book_why"] = (f"Holding past ₹{book:,.0f}: win chance {chance}% ({zone}). Exits if net falls to ₹{floor:,.0f} "
                         f"({int(keep * 100)}% of best ₹{peak:,.0f}, never below ₹{book:,.0f}).")
        return None

    def _estimate(self, t: dict) -> None:
        sig = t.get("signal") or {}
        d = 1 if (sig.get("action") or t["side"]) in ("BUY", "BUY MORE", "AVERAGE DOWN") else -1
        if t["kind"] == "option_buy":
            d = -1 if str(t["symbol"]).endswith("PE") else 1
        elif t["kind"] == "option_sell":
            d = 1 if str(t["symbol"]).endswith("PE") else -1
        live = self.live_inputs(t.get("key"), d, "commodity" if t["exchange"] == "MCX" else None)
        try:
            t["est"] = estimate.open_trade(t, sig.get("est"), live)
        except Exception:
            t["est"] = None

    def live_estimates(self) -> dict:
        """Signal rows re-scored with live VIX, Nifty move and fresh news (dashboard polls this)."""
        recs = (self.get_payload() or {}).get("recommendations") or {}
        out = {}
        for cat in ("stocks", "commodities", "futures", "options_buy", "options_sell",
                    "index_options_buy", "index_options_sell", "commodity_options_buy", "commodity_options_sell"):
            for r in recs.get(cat, []):
                if not r.get("est"):
                    continue
                d = 1 if r.get("action") == "BUY" else -1
                e = estimate.refresh(r["est"], self.live_inputs(r.get("key"), d, r.get("category")))
                out[f"{cat}:{r.get('key')}:{r.get('what')}"] = {k: e[k] for k in ("win_prob", "expected", "live_notes")}
        return {"vix": self.vix, "nifty_change": self.market_change, "rows": out,
                "at": now_ist().strftime("%H:%M:%S")}

    def _danger(self, t: dict, ltp: float) -> str | None:
        """Signs of manipulation or a big loss coming: returns the reason to exit now, or None."""
        now = time.time()
        sgn = self._sign(t)
        hist = [p for p in t.get("px", []) if now - p[0] <= 180] + [[now, ltp]]
        t["px"] = hist[-20:]
        # 1) abnormal spike against the trade within 2 minutes
        lim = {"option_buy": 12.0, "option_sell": 12.0, "future": 0.8, "commodity": 1.0}.get(t["kind"], 1.2)
        if t["kind"] == "future" and any(x in str(t["symbol"]) for x in ("NIFTY", "SENSEX", "BANKEX")):
            lim = 0.6
        recent = [p[1] for p in hist if now - p[0] <= 120]
        if recent:
            ref = max(recent) if sgn > 0 else min(recent)
            move = (ltp - ref) / ref * 100 * sgn if ref else 0
            if move <= -lim:
                return f"abnormal {abs(move):.1f}% move against the trade within 2 minutes (limit {lim}%)"
        # 2) pump / fear campaign flagged on this name while the trade is losing
        if (t.get("pnl_pct") or 0) < 0:
            row = self._row_for(t)
            flags = " ".join((row.get("flags") or []) + ((row.get("why") or {}).get("fake_summary") or []))
            if "POSSIBLE PUMP" in flags or "POSSIBLE FEAR" in flags:
                return "manipulation flagged (pump / fear posts with no trusted news) and the trade is losing"
        # 3) a big loss is coming: already 60% of the max loss and the odds from here are poor
        est = t.get("est") or {}
        loss = -(t.get("pnl_pct") or 0)
        if t.get("max_loss_pct") and loss >= 0.6 * t["max_loss_pct"] and est and est.get("win_prob", 50) <= 30:
            return (f"loss {loss:.1f}% is {loss / t['max_loss_pct'] * 100:.0f}% of the max loss and the win chance "
                    f"from here is only {est['win_prob']}%")
        return None

    def _opened(self, t: dict) -> None:
        t["state"] = "OPEN"
        t["opened"] = now_ist().strftime("%H:%M:%S")
        t["opened_ts"] = time.time()
        self._note(t, f"Entry filled @ {t['entry_price']}")
        self.dlog.write(t["side"], f"FILLED {t['side']} {t['symbol']} x{t['qty']} @ {t['entry_price']}", t,
                        entry_quote=t.get("entry_quote"), signal=t.get("signal"), target=t.get("target"),
                        stop=t.get("soft_stop"), max_loss_pct=t.get("max_loss_pct"), stop_mode=t.get("stop_mode"),
                        ai_manage=t.get("ai_manage"), liquidity=t.get("liquidity"))
        try:
            self._entry_ctx(t)                   # the set-up at entry, for the lessons (lessons.py)
        except Exception as e:
            self.dlog.write("ERROR", f"entry context: {e}", t, every=300)
        t["protect_tried"] = True
        protected = self._protect_start(t)        # also for Claude-managed exits: the stop must trail (22 Dec bug)
        if t.get("ai_manage") and t.get("target"):
            self._note(t, f"Claude exit is on: no fixed target order. At {t['target']} Claude decides to take profit or hold.")
            return
        if t.get("auto_target") and t.get("target"):
            if t["mode"] == "paper":
                self._note(t, f"Paper target {t['target']} active")
            elif protected:
                self._note(t, f"Target {t['target']} is watched by the app (a resting target order next to the "
                              "protective stop could sell twice); the stop at Angel trails up to lock profit")
            else:
                side = "SELL" if t["side"] == "BUY" else "BUY"
                oid, err = self.get_client().place_limit_order(t["symbol"], t["token"], t["exchange"], side,
                                                               t["qty"], t["target"], t["product"])
                if oid:
                    t.update(target_order_id=oid, target_state="open")
                    self._note(t, f"Target LIMIT {side} @ {t['target']} placed (order {oid})")
                else:
                    self._note(t, f"Target order rejected: {err}")

    # ---- protective stop order: rests at Angel One right after the entry, trails up as profit grows -----------
    def _protected(self, t: dict) -> bool:
        if t.get("scalp"):                       # scalps have their own fixed-point target, stop and time exit
            return False
        if not self.cfg.get("protect_orders", True):
            return False
        return self.cfg.get("protect_scope", "auto") == "all" or self._automated(t)

    def _protect_levels(self, t: dict) -> float | None:
        """Where the protective stop should be now (never loosened):
        1) start: the trade's stop-loss, or the max-loss % from the entry, whichever is closer;
        2) once net profit passes ₹1,000 (or the move reaches 1R): break-even plus charges;
        3) once profit passes the booking level (₹4,000): the profit floor (75% / 90% of the best net, never below ₹4,000);
        4) any time: keep at least half of the best gross profit once it is worth ₹1,000+."""
        e, q = t.get("entry_price"), t["qty"] * (t.get("mult") or 1)
        if not e or not q:
            return None
        sg = 1 if t["side"] == "BUY" else -1
        lvls = [e * (1 - sg * float(t.get("max_loss_pct") or 5) / 100)]
        if t.get("soft_stop"):
            lvls.append(float(t["soft_stop"]))
        ch = float((t.get("charges") or {}).get("total") or 0)
        peak_net = float(t.get("peak_net") or t.get("net_pnl") or 0)
        peak_px = e + sg * (peak_net + ch) / q
        risk = abs(e - float(t["soft_stop"])) if t.get("soft_stop") else None
        if peak_net >= float(self.cfg.get("protect_breakeven_inr", 1000)) or (risk and (peak_px - e) * sg >= risk):
            lvls.append(e + sg * ch / q)                                 # break-even after charges
        book = float(self.rules().get("book_profit_inr") or 0)
        if book and peak_net >= book:
            keep = 0.75 if ((t.get("est") or {}).get("win_prob") or 0) >= int(self.rules().get("book_hold_prob") or 70) else 0.90
            floor = max(book, peak_net * keep)
            lvls.append(e + sg * (floor + ch) / q)
        if peak_net >= 1000:
            lvls.append(e + sg * (0.5 * (peak_net + ch)) / q)
        k = self._ladder_keep(t, peak_net)
        if k is not None:                                                # Antony's stepping stop (₹ kept after charges)
            lvls.append(e + sg * (k + ch) / q)
        if t.get("lock_floor_pct"):                                      # profit lock: stop sits at the lock floor
            lvls.append(e * (1 + sg * float(t["lock_floor_pct"]) / 100))
        best = max(lvls) if sg > 0 else min(lvls)
        old = t.get("sl_trigger")
        if old is not None:
            best = max(best, old) if sg > 0 else min(best, old)
        return best

    def _sl_prices(self, t: dict, trigger: float) -> tuple[float, float]:
        tick = float(t.get("tick") or 0.05)
        sg = 1 if t["side"] == "BUY" else -1
        buf = float(self.cfg.get("protect_limit_buffer_pct", {}).get(t["kind"], 3.0 if t["kind"] in ("option_buy", "option_sell") else 0.5)
                    if isinstance(self.cfg.get("protect_limit_buffer_pct"), dict)
                    else (3.0 if t["kind"] in ("option_buy", "option_sell") else 0.5)) / 100
        trig = round_tick(trigger, tick, up=(sg < 0))
        price = round_tick(trig * (1 - sg * buf), tick, up=(sg < 0))
        return trig, max(tick, price)

    def _protect_start(self, t: dict) -> bool:
        if not self._protected(t):
            return False
        lvl = self._protect_levels(t)
        if not lvl:
            return False
        trig, price = self._sl_prices(t, lvl)
        t["sl_trigger"], t["sl_limit"] = trig, price
        exit_side = "SELL" if t["side"] == "BUY" else "BUY"
        if t["mode"] == "paper":
            t["sl_state"] = "open"
            self._note(t, f"Protective stop (paper) at {trig}: exits if the {'bid' if exit_side == 'SELL' else 'ask'} reaches it")
            self.dlog.write("ARM", f"protective stop {trig} (limit {price})", t, trigger=trig, limit=price)
            return True
        try:
            oid, err = self.get_client().place_sl_order(t["symbol"], t["token"], t["exchange"], exit_side, t["qty"],
                                                        trig, price, t["product"])
        except Exception as e:
            oid, err = None, str(e)
        if oid:
            t.update(sl_order_id=oid, sl_state="open", sl_moved_at=time.time())
            self._note(t, f"Protective STOP-LOSS {exit_side} placed at Angel One: trigger {trig}, limit {price} (order {oid}). "
                          "It works even if this Mac sleeps or loses internet.")
            self.dlog.write("ARM", f"protective stop order at Angel: trigger {trig}, limit {price}", t, order_id=oid)
            return True
        self._note(t, f"Protective stop order rejected: {err}. The app watches the stop itself while it runs.")
        self.dlog.write("ERROR", f"protective stop order rejected: {err}", t)
        return False

    def _protect_filled(self, t: dict, o: dict) -> None:
        px = float(o.get("averageprice") or t.get("sl_limit") or t.get("ltp"))
        t["sl_state"] = "complete"
        t["exit_quote"] = {"price": px, "source": "Angel stop-loss order fill (average price)",
                           "quoted_at": _order_time(o), "order_id": t.get("sl_order_id")}
        if t.get("target_order_id") and t.get("target_state") == "open":
            try:
                self.get_client().cancel_order(t["target_order_id"]); t["target_state"] = "cancelled"
            except Exception:
                pass
        self._close(t, px, f"protective stop at Angel filled (trigger {t.get('sl_trigger')})")

    def _protect_tick(self, t: dict, ltp: float) -> bool:
        """Returns True if the trade was closed by its protective stop."""
        if t.get("sl_state") != "open":
            return False
        sg = 1 if t["side"] == "BUY" else -1
        if t["mode"] == "paper":
            bk = t.get("book") or {}
            px = (bk.get("bid") if sg > 0 else bk.get("ask")) or ltp
            if px and (px <= t["sl_trigger"] if sg > 0 else px >= t["sl_trigger"]):
                if (px >= t["sl_limit"]) if sg > 0 else (px <= t["sl_limit"]):
                    t["sl_state"] = "complete"
                    t["exit_quote"] = angel_stamp(px, "Angel bid (paper stop-loss)" if sg > 0 else "Angel ask (paper stop-loss)", bk)
                    self._close(t, px, f"protective stop hit (trigger {t['sl_trigger']}, paper)")
                    return True
                if not t.get("sl_gap_noted"):
                    t["sl_gap_noted"] = True
                    self._note(t, f"Price gapped through the stop limit {t['sl_limit']} (now {px}): a real stop-limit order would "
                                  "wait unfilled here. Exiting by the app's own rules.")
                    self.dlog.write("EXIT", "price gapped through the protective stop limit", t, price=px)
        else:
            o = self._order(t.get("sl_order_id"))
            st = (o.get("status") or o.get("orderstatus") or "").lower()
            if st == "complete":
                self._protect_filled(t, o)
                return True
            if st in ("rejected", "cancelled") and o:
                t["sl_state"] = st
                self._note(t, f"Protective stop order {st}: {o.get('text', '')}. Placing it again.")
                t.pop("sl_trigger", None)
                self._protect_start(t)
                return False
        # trail it: only tighten, at most every protect_modify_seconds, and only by 2+ ticks
        lvl = self._protect_levels(t)
        if lvl is None:
            return False
        trig, price = self._sl_prices(t, lvl)
        tick = float(t.get("tick") or 0.05)
        if (trig - t["sl_trigger"]) * sg >= 2 * tick and (t["mode"] == "paper" or
                time.time() - t.get("sl_moved_at", 0) >= float(self.cfg.get("protect_modify_seconds", 10))):
            if ltp and (trig >= ltp if sg > 0 else trig <= ltp):        # never place the stop through the market
                return False
            if t["mode"] == "real":
                try:
                    err = self.get_client().modify_sl_order(t["sl_order_id"], t["symbol"], t["token"], t["exchange"],
                                                            t["qty"], trig, price, t["product"])
                except Exception as e:
                    err = str(e)
                if err:
                    self.dlog.write("ERROR", f"could not move the protective stop: {err}", t, every=60)
                    return False
                t["sl_moved_at"] = time.time()
            old = t["sl_trigger"]
            t["sl_trigger"], t["sl_limit"] = trig, price
            self._note(t, f"Protective stop moved {old} → {trig} (locks about ₹{(trig - t['entry_price']) * sg * t['qty'] * (t.get('mult') or 1) - float((t.get('charges') or {}).get('total') or 0):,.0f} net)")
        return False

    def _diagnose(self, t: dict) -> tuple[str, list[str]]:
        """Why is it falling? Real news, whole market, or a likely shakeout/manipulation?"""
        payload = self.get_payload() or {}
        rows = (payload.get("recommendations") or {}).get("all", [])
        row = next((r for r in rows if r.get("key") == t.get("key")), None) or \
            next((r for r in rows if (r.get("order") or {}).get("token") == t["token"]), None)
        w = (row or {}).get("why") or {}
        news = row.get("news", 0) if row else 0
        mc = self.market_change
        reasons = [f"Down {abs(t['pnl_pct']):.1f}% from entry. Will exit at -{t['max_loss_pct']}% (max loss you set)."]
        if mc is not None:
            reasons.append(f"Nifty today: {mc:+.2f}%")
        bad = [n for n in w.get("news", []) if n.get("sentiment", 0) < -0.2]
        if self.live:
            bad += [n for n in self.live.snapshot(t.get("key"))["symbol"] if n["trust"] >= 0.6 and n["sentiment"] < -0.2]
        if news <= -0.3 or bad:
            if bad:
                reasons.append(f"Trusted negative news: {bad[0]['title']} ({bad[0]['source']})")
            return "REAL BAD NEWS", reasons
        if mc is not None and mc <= -0.7 * self._sign(t):
            reasons.append("The whole market is moving against this trade, not just this stock.")
            return "MARKET-WIDE MOVE", reasons
        if w.get("fake") or w.get("fake_summary"):
            reasons.append("Fake / manipulative posts found about this name. The drop has no trusted news behind it.")
            return "POSSIBLE MANIPULATION", reasons
        reasons.append("No real news and the market is calm: looks like a normal pullback or a stop-hunt. Holding.")
        return "NO-NEWS PULLBACK", reasons

    def on_breaking(self, key: str, item: dict) -> None:
        """Strong trusted news just arrived for an open trade: let Claude re-check it now."""
        with self.lock:
            for t in self.state["trades"]:
                if t.get("key") != key or t["state"] != "OPEN" or not self._ai_on():
                    continue
                if not (t.get("ai_manage") or t.get("stop_mode") == "claude"):
                    continue
                if time.time() - (t.get("ai") or {}).get("at", 0) < 180 or t["id"] in self._ai_busy:
                    continue
                self._note(t, f"Breaking news: {item['title']} ({item['source']}). Asking Claude.")
                self._ai_busy.add(t["id"])
                threading.Thread(target=self._ask_ai, args=(t["id"], "BREAKING NEWS", [item["title"]]), daemon=True).start()

    def option_math(self, t: dict, row: dict | None = None) -> dict | None:
        """Fair premium, IV, theta, delta, vega and break-even for an option trade, calculated in code
        (trader/strategy/optcalc.py) so the AI reads numbers instead of guessing them."""
        sym = str(t.get("symbol") or "")
        if not sym.upper().endswith(("CE", "PE")):
            return None
        from trader.strategy import optcalc
        try:
            row = row if row is not None else self._row_for(t)
            u = self._underlying(t)
            spot = None
            if u:
                try:
                    spot = self._ltp(u[1], str(u[0]))
                except Exception:
                    spot = None
            spot = spot or (row or {}).get("price")
            prem = t.get("ltp") or t.get("entry_price") or t.get("entry_limit") or t.get("want_price")
            hv = self._underlying_hv(u[1], str(u[0])) if u else None
            key = str(t.get("key") or "").upper()
            if self.vix and ((row or {}).get("category") == "index" or key in ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY",
                                                                                  "SENSEX", "BANKEX", "NIFTYNXT50")):
                hv = max(hv or 0, self.vix / 100)
            return optcalc.analyse(sym, prem, spot, hv, lot=t.get("lot"),
                                   max_iv_ratio=float(self.cfg.get("option_max_iv_ratio", 1.5)))
        except Exception as e:
            return {"error": f"option maths failed: {str(e)[:80]}"}

    def memory_for(self, t: dict) -> dict | None:
        """Past trades, track record and archived news relevant to this trade (trader/ai/memory.py)."""
        mem = getattr(self, "memory", None)
        if mem is None:
            return None
        try:
            return mem.for_trade(t)
        except Exception as e:
            return {"error": f"memory failed: {str(e)[:80]}"}

    def ask_context(self, question: str) -> dict:
        """What the Ask box sends to the local LLM: market, open trades, top signals, anything the question
        names (with option maths), and memory (track record + archived news matching the question)."""
        payload = self.get_payload() or {}
        recs = payload.get("recommendations") or {}
        rows = recs.get("all", []) or []
        q = question.upper()
        words = set(re.findall(r"[A-Z0-9&]+", q))
        ctx: dict = {"time_now_ist": now_ist().strftime("%a %d %b %Y %H:%M"),
                     "market": {"status": (payload.get("market") or {}).get("label"), "nifty_change_today_pct": self.market_change,
                                "india_vix": self.vix, "market_news_mood": (payload.get("market_news") or {}).get("score"),
                                "breadth": (payload.get("market_ctx") or {}).get("breadth")}}

        def brief(r: dict) -> dict:
            est = r.get("est") if isinstance(r.get("est"), dict) else {}
            return {"key": r.get("key"), "name": r.get("name"), "signal": r.get("action"), "confidence": r.get("confidence"),
                    "price": r.get("price"), "what": r.get("what"), "win_prob": est.get("win_prob"),
                    "profit_at_target_1lot": est.get("profit_at_target"), "loss_at_stop_1lot": est.get("loss_at_stop"),
                    "reasons": (r.get("reasons") or [])[:4], "flags": r.get("flags"), "per_timeframe": r.get("timeframes")}

        with self.lock:
            trades = [dict(t) for t in self.state["trades"]]
        open_ = [t for t in trades if t["state"] not in DONE]
        ctx["open_trades"] = []
        for t in open_[:8]:
            item = {k: t.get(k) for k in ("symbol", "side", "kind", "mode", "qty", "entry_price", "ltp", "pnl", "pnl_pct",
                                          "soft_stop", "target", "state")}
            om = self.option_math(t)
            if om:
                item["option_math"] = om
            ctx["open_trades"].append(item)
        ctx["today_pnl"] = next((d for d in self.daily() if d.get("day") == now_ist().strftime("%Y-%m-%d")), None)
        named = [r for r in rows if str(r.get("key") or "").upper() in words or
                 (r.get("name") and str(r["name"]).upper() in q)][:3]
        ctx["asked_about"] = []
        for r in named:
            item = brief(r)
            opts = []
            for cat in ("index_options_buy", "index_options_sell", "options_buy", "options_sell",
                        "commodity_options_buy", "commodity_options_sell"):
                for orow in recs.get(cat, []) or []:
                    if orow.get("key") == r.get("key") and (orow.get("order") or {}).get("symbol"):
                        od = orow["order"]
                        t = {"symbol": od["symbol"], "ltp": orow.get("premium") or orow.get("entry"), "lot": od.get("lot"),
                             "key": r.get("key"), "kind": od.get("kind"), "token": str(od.get("token")),
                             "u_token": orow.get("u_token"), "u_ex": orow.get("u_ex")}
                        om = self.option_math(t, orow)
                        if om:
                            opts.append(dict(om, list=cat))
            if opts:
                item["option_math"] = opts[:3]
            mem = self.memory_for({"key": r.get("key"), "symbol": r.get("key"), "kind": (r.get("order") or {}).get("kind")})
            if mem:
                item["memory"] = mem
            ctx["asked_about"].append(item)
        top = sorted((r for r in rows if r.get("action") in ("BUY", "SELL")), key=lambda r: -(r.get("confidence") or 0))
        ctx["top_signals_now"] = [brief(r) for r in top[:8]]
        mem = getattr(self, "memory", None)
        if mem is not None:
            try:
                ctx["my_track_record"] = mem.track_record(None)
                ctx["archived_news_matching_question"] = mem.search_news(question, 8)
            except Exception as e:
                ctx["memory_error"] = str(e)[:80]
        return ctx

    def ask(self, question: str, history: list | None = None) -> dict:
        """Ask box: a plain-English question answered by the LOCAL model with the app's data."""
        question = str(question or "").strip()[:1000]
        if not question:
            raise ValueError("Type a question")
        local = getattr(self.analyst, "local", None) or (self.analyst if hasattr(self.analyst, "chat") else None)
        if local is None:
            raise ValueError("The local AI engine is off (settings: local_ai.enabled)")
        ctx = self.ask_context(question)
        res = local.chat(question, ctx, history)
        self.dlog.write("AI", f"Ask: {question[:120]} -> {(res.get('answer') or res.get('error') or '')[:160]}", None)
        return res | {"used": {k: (len(v) if isinstance(v, list) else 1) for k, v in ctx.items() if v}}

    def context(self, t: dict, verdict: str, reasons: list[str]) -> dict:
        """Everything Claude sees about an open trade (also used to explain decisions)."""
        from trader.graph.links import pack_for_claude
        payload = self.get_payload() or {}
        recs = payload.get("recommendations") or {}
        row = next((r for r in recs.get("all", []) if r.get("key") == t.get("key")), {}) or {}
        w = row.get("why") or {}
        nifty = next((r for r in recs.get("all", []) if r.get("key") == "NIFTY"), {}) or {}
        live = self.live.snapshot(t.get("key")) if self.live else {}
        sig_est = (t.get("signal") or {}).get("est")
        extra = {}
        om = self.option_math(t, row)
        if om:
            extra["option_math"] = om
        mem = self.memory_for(t)
        if mem:
            extra["memory"] = mem
        return extra | {
            "why_asking": verdict, "monitor_notes": reasons,
            "market_trend": {"nifty_change_today_pct": self.market_change, "nifty_signal": nifty.get("action"),
                             "nifty_chart_score": nifty.get("tech"), "market_news_mood": (payload.get("market_news") or {}).get("score"),
                             "status": (payload.get("market") or {}).get("label")},
            "chart": {"signal_now": row.get("action"), "score": row.get("score"), "per_timeframe": row.get("timeframes"),
                      "reasons": w.get("chart", [])[:6]},
            "crowd_pattern": {"reddit": [(n["title"], n.get("engagement"), n.get("sentiment")) for n in w.get("social", [])[:4]],
                              "flagged_fake_or_pump": [(n["title"], n.get("flags")) for n in w.get("fake", [])[:3]],
                              "warnings": w.get("fake_summary", [])},
            "news": {"latest_live": [(n["title"], n["source"], n["sentiment"], n["published"][:16]) for n in live.get("symbol", [])[:6]],
                     "trusted_recent": [(n["title"], n["source"], n["sentiment"]) for n in w.get("news", [])[:4]]},
            "related_companies_and_legal": pack_for_claude(row) if row else {},
            "world_now": [(n["title"], n["source"], n["sentiment"]) for n in live.get("world", [])[:8]]
                         or [(n["title"], n.get("source"), n.get("sentiment")) for n in (payload.get("market_news") or {}).get("world", [])[:5]],
            "trade_status": {"held_since": t.get("opened"), "peak_pnl_pct": t.get("peak_pct"), "stop_mode": t.get("stop_mode")},
            "estimate": {
                "note": "Approximate, from the dashboard's model. Use it as one input and say in your reason how it affected the decision.",
                "at_entry_per_lot": {k: (sig_est or {}).get(k) for k in ("per", "profit_at_target", "loss_at_stop", "win_prob", "expected", "range_today")},
                "at_entry_drivers": [(x["label"], x["points"], x["note"]) for x in (sig_est or {}).get("drivers", [])],
                "from_here_whole_position": t.get("est"),
                "live_market": {"india_vix": self.vix, "nifty_change_pct": self.market_change,
                                "vix_at_scan": (payload.get("market_ctx") or {}).get("vix"),
                                "market_breadth_at_scan": (payload.get("market_ctx") or {}).get("breadth")},
                "participation": row.get("flow"),
            },
        }

    def _ask_ai(self, trade_id: str, verdict: str, reasons: list[str], fast: bool = False) -> None:
        try:
            t = self._get(trade_id)
            ctx = self.context(t, verdict, reasons)
            try:
                res = self.analyst.watch(t, ctx, fast=fast)
            except TypeError:                      # older analyst without the quick path
                res = self.analyst.watch(t, ctx)
            if res:
                res["trigger"] = verdict
                self.dlog.write("AI", f"{res.get('engine', 'claude')} {verdict}: {res['decision']} ({res['confidence']}%)", t,
                                reason=res.get("reason"), estimate_view=res.get("estimate_view"),
                                votes=getattr(getattr(self.analyst, "current", None), "last_votes", None)
                                if hasattr(self.analyst, "current") else None)
                with self.lock:
                    t["ai"] = res
                    self._note(t, f"Claude says {res['decision']} ({res['confidence']}%): {res['reason']}"
                                  + (f" Estimate: {res['estimate_view']}" if res.get("estimate_view") else ""))
                    self._save()
        finally:
            self._ai_busy.discard(trade_id)

    # ---- journal stats ------------------------------------------------------------
    def stats(self) -> dict:
        out = {}
        for mode in ("paper", "real"):
            closed = [t for t in self.state["trades"] if t["mode"] == mode and t["state"] == "CLOSED"]
            wins = [t for t in closed if (t.get("pnl") or 0) > 0]
            losses = [t for t in closed if (t.get("pnl") or 0) <= 0]
            open_ = [t for t in self.state["trades"] if t["mode"] == mode and t["state"] in ("OPEN", "EXITING")]
            by_cat: dict[str, dict] = {}
            for t in closed:
                c = by_cat.setdefault(t["kind"], {"trades": 0, "wins": 0, "pnl": 0.0})
                c["trades"] += 1; c["wins"] += (t.get("pnl") or 0) > 0; c["pnl"] = round(c["pnl"] + (t.get("pnl") or 0), 2)
            followed = [t for t in closed if (t.get("signal") or {}).get("action") in ("BUY", "SELL")
                        and t["signal"]["action"] == t["side"]]
            out[mode] = {
                "trades": len(closed), "wins": len(wins), "losses": len(losses),
                "win_rate": round(100 * len(wins) / len(closed), 1) if closed else None,
                "total_pnl": round(sum(t.get("pnl") or 0 for t in closed), 2),
                "total_charges": round(sum((t.get("charges") or {}).get("total") or 0 for t in closed), 2),
                "total_net": round(sum(t.get("net_pnl", t.get("pnl")) or 0 for t in closed), 2),
                "avg_win": round(sum(t["pnl"] for t in wins) / len(wins), 2) if wins else None,
                "avg_loss": round(sum(t["pnl"] for t in losses) / len(losses), 2) if losses else None,
                "unrealized": round(sum(t.get("pnl") or 0 for t in open_), 2),
                "signal_win_rate": round(100 * sum((t.get("pnl") or 0) > 0 for t in followed) / len(followed), 1) if followed else None,
                "signal_trades": len(followed), "by_category": by_cat,
            }
        return out

    def snapshot(self) -> dict:
        with self.lock:
            trades = sorted(self.state["trades"], key=lambda t: t["created"], reverse=True)
            bots = {c: dict(b, **self.bot_status(b)) for c, b in (self.state.get("bots") or {}).items()}
            bb = self.state.get("best") or {}
            best = dict({k: v for k, v in bb.items()}, **(self.bot_status(bb) if bb.get("run") else {}))
            try:
                rk = self.best_picks(bb.get("cats") or list(self.BEST_CATS), limit=8)
                best["ranking"] = [dict({k: v for k, v in p.items() if k != "row"}, comment=self._pick_comment(p, bb, i))
                                   for i, p in enumerate(rk)]
            except Exception:
                best["ranking"] = []
            sc = self.state.get("best_schedule") or {}
            best["schedule"] = dict(sc, budget_now=self._sched_budget(sc)) if sc else {}
            best["min_sure"] = {"paper": self.min_sure("paper"), "real": self.min_sure("real")}
            best["min_conf"] = {"paper": self.min_conf("paper"), "real": self.min_conf("real")}
            best["missed"] = self.missed()
            best["scalp"] = dict(self.state.get("scalp") or {}, stats=self.scalp_stats())
            best["thin_rest"] = {"paper": self.thin_rest("paper"), "real": self.thin_rest("real")}
            return {"account": self.account(), "stats": self.stats(), "daily": self.daily(), "bots": bots, "best": best,
                    "open": [t for t in trades if t["state"] not in DONE],
                    "history": [t for t in trades if t["state"] in DONE][:300]}
