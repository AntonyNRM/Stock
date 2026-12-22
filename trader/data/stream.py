"""Angel One streaming prices (SmartAPI WebSocket V2, Snap Quote mode).

Every tick is pushed to us, so prices move on screen as they trade and no request limit applies.
Ticks are converted to the same shape as a REST FULL quote and stored in the shared LiveQuotes cache,
which the page and the trade monitor both read. If the stream drops, REST polling takes over until it
reconnects.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
EX_CODE = {"NSE": 1, "NFO": 2, "BSE": 3, "BFO": 4, "MCX": 5}
CODE_EX = {v: k for k, v in EX_CODE.items()}
SNAP_QUOTE = 3
MAX_TOKENS = 1000                     # Angel: up to 1,000 subscriptions per connection


def tick_to_quote(d: dict) -> tuple[str, dict] | None:
    """SmartWebSocketV2 Snap Quote dict -> (exchange, Angel FULL-style quote). Prices arrive in paise."""
    ex = CODE_EX.get(d.get("exchange_type"))
    tok = str(d.get("token") or "").strip("\x00 ")
    if not ex or not tok or not d.get("last_traded_price"):
        return None
    div = 100.0
    ltp = d["last_traded_price"] / div
    close = (d.get("closed_price") or 0) / div or None
    levels_a = [x for x in d.get("best_5_buy_data") or [] if x.get("price")]
    levels_b = [x for x in d.get("best_5_sell_data") or [] if x.get("price")]
    # the library has swapped the two lists in some versions: the side with the higher prices is the ask side
    if levels_a and levels_b and min(x["price"] for x in levels_a) >= max(x["price"] for x in levels_b):
        levels_a, levels_b = levels_b, levels_a
    buy = sorted(({"price": x["price"] / div, "quantity": x.get("quantity")} for x in levels_a), key=lambda x: -x["price"])
    sell = sorted(({"price": x["price"] / div, "quantity": x.get("quantity")} for x in levels_b), key=lambda x: x["price"])
    ltt = d.get("last_traded_timestamp") or 0
    if ltt > 1e12:
        ltt /= 1000
    q = {"symbolToken": tok, "exchange": ex, "ltp": ltp, "close": close,
         "netChange": round(ltp - close, 2) if close else None,
         "percentChange": round((ltp - close) / close * 100, 2) if close else None,
         "tradeVolume": d.get("volume_trade_for_the_day"), "opnInterest": d.get("open_interest"),
         "totBuyQuan": d.get("total_buy_quantity"), "totSellQuan": d.get("total_sell_quantity"),
         "depth": {"buy": buy, "sell": sell}}
    if ltt:
        q["exchTradeTime"] = datetime.fromtimestamp(ltt, IST).strftime("%d-%b-%Y %H:%M:%S")
    return ex, q


class AngelStream:
    def __init__(self, get_client, get_tokens, cache, log=print):
        self.get_client = get_client        # -> AngelClient (logged in) or None
        self.get_tokens = get_tokens        # -> {"NSE": [...], "MCX": [...]}  (same as LiveQuotes)
        self.cache = cache                  # LiveQuotes
        self.log = log
        self.connected = False
        self.ticks = 0
        self.error: str | None = None
        self.subscribed: set[tuple[str, str]] = set()
        self.sws = None
        cache.stream = self

    def _wanted(self) -> list[tuple[str, str]]:
        out = []
        for ex, toks in (self.get_tokens() or {}).items():
            if ex in EX_CODE:
                out += [(ex, str(t)) for t in toks if t]
        return out[:MAX_TOKENS]

    def _subscribe(self, pairs: list[tuple[str, str]]) -> None:
        if not pairs or not self.sws:
            return
        by: dict[int, list[str]] = {}
        for ex, t in pairs:
            by.setdefault(EX_CODE[ex], []).append(t)
        self.sws.subscribe("dash00001", SNAP_QUOTE, [{"exchangeType": k, "tokens": v} for k, v in by.items()])
        self.subscribed |= set(pairs)

    def _on_data(self, wsapp, d) -> None:
        try:
            r = tick_to_quote(d)
            if r:
                self.cache.ingest(r[0], r[1], src="stream")
                self.ticks += 1
        except Exception as e:
            self.error = f"tick: {e}"

    def _run_once(self) -> None:
        from SmartApi.smartWebSocketV2 import SmartWebSocketV2
        logging.getLogger("logzero_default").setLevel(logging.WARNING)   # the library logs every message
        try:
            import logzero
            logzero.loglevel(logging.WARNING)
        except Exception:
            pass
        c = self.get_client()
        prof = getattr(c, "profile", None) or {}
        jwt, feed = prof.get("jwtToken"), prof.get("feedToken") or getattr(c, "feed_token", None)
        if not (c and jwt and feed):
            raise RuntimeError("not logged in yet")
        self.attempts = getattr(self, "attempts", 0) + 1
        if not self.ticks and self.attempts % 2 == 0:        # never got a tick: try the other token form
            jwt = jwt[7:] if jwt.startswith("Bearer ") else "Bearer " + jwt
        sws = SmartWebSocketV2(jwt, c.creds.api_key, c.creds.client_code, feed, max_retry_attempt=0)
        self.sws, self.subscribed = sws, set()

        def on_open(wsapp):
            self.connected, self.error = True, None
            self.log("Live price stream connected")
            self._subscribe(self._wanted())

        def on_error(*a):
            self.connected = False
            self.error = " ".join(str(x) for x in a)[:200]

        def on_close(*a):
            self.connected = False

        sws.on_open, sws.on_data, sws.on_error, sws.on_close = on_open, self._on_data, on_error, on_close
        # smartapi-python's _on_close(self, wsapp) breaks with newer websocket-client, which passes
        # (wsapp, close_status_code, close_msg): "takes 2 positional arguments but 4 were given"
        sws._on_close = lambda wsapp, *rest: on_close(wsapp, *rest)
        sws.connect()                       # blocks until the connection ends

    def _resubscriber(self) -> None:
        while True:
            time.sleep(15)
            if self.connected:
                try:
                    new = [p for p in self._wanted() if p not in self.subscribed]
                    self._subscribe(new[:MAX_TOKENS - len(self.subscribed)])
                except Exception as e:
                    self.error = f"subscribe: {e}"

    def loop(self) -> None:
        threading.Thread(target=self._resubscriber, daemon=True).start()
        wait = 5
        while True:
            try:
                self._run_once()
            except Exception as e:
                self.error = str(e)[:200]
            self.connected = False
            time.sleep(wait)
            wait = min(wait * 2, 120) if not self.ticks else 5
