"""Thin wrapper over Angel One SmartAPI (smartapi-python).

Notes on the official library (v1.5.5):
- It hard-codes a fixed public IP in the X-ClientPublicIP header. We override it with
  ANGEL_PUBLIC_IP so requests carry the static IP you registered on your SmartAPI app.
- On errors it writes request headers (including your API key) to ./logs/. That folder
  is git-ignored; don't share it.
"""
from __future__ import annotations

import socket
from datetime import datetime

import pyotp

from trader.broker import lock as _lock
from trader.config import AngelCredentials


class LoginError(RuntimeError):
    pass


class RateLimited(RuntimeError):
    pass


class _QuoteGate:
    """At most one market-data call every `spacing` seconds (1.0 s = 3,600 an hour, under Angel's 5,000),
    and a cool-down after Angel says 'exceeding access rate'."""
    def __init__(self, spacing: float = 1.0, cooldown: float = 90.0):
        import threading
        self.spacing, self.cooldown = spacing, cooldown
        self.lock = threading.Lock()
        self.next_at = 0.0
        self.blocked_until = 0.0
        self.calls = 0

    def wait(self) -> None:
        import time
        with self.lock:
            now = time.time()
            if now < self.blocked_until:
                raise RateLimited(f"Angel rate limit: pausing price requests for {self.blocked_until - now:.0f}s more")
            delay = max(0.0, self.next_at - now)
            self.next_at = max(now, self.next_at) + self.spacing
            self.calls += 1
        if delay:
            time.sleep(delay)

    def blocked(self) -> None:
        import time
        with self.lock:
            self.blocked_until = time.time() + self.cooldown


QUOTE_GATE = _QuoteGate()


def _local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


class AngelClient:
    def __init__(self, creds: AngelCredentials):
        missing = creds.missing()
        if missing:
            raise LoginError(f"Missing in .env: {', '.join(missing)}")
        from SmartApi import SmartConnect  # imported late so tests run without the package

        self.creds = creds
        self.api = SmartConnect(api_key=creds.api_key)
        if creds.public_ip:
            self.api.clientPublicIp = creds.public_ip
        self.api.clientLocalIp = _local_ip()
        self.profile: dict | None = None

    # ---- session -------------------------------------------------------
    def login(self) -> dict:
        totp = pyotp.TOTP(self.creds.totp_secret).now()
        resp = self.api.generateSession(self.creds.client_code, self.creds.mpin, totp)
        if not resp or not resp.get("status"):
            msg = (resp or {}).get("message", "no response")
            code = (resp or {}).get("errorcode", "")
            raise LoginError(f"Login failed: {msg} {code}".strip())
        self.profile = resp["data"]
        return self.profile

    def logout(self) -> None:
        try:
            self.api.terminateSession(self.creds.client_code)
        except Exception:
            pass

    @property
    def feed_token(self) -> str | None:
        return self.api.getfeedToken()

    # ---- account -------------------------------------------------------
    def funds(self) -> dict:
        return self.api.rmsLimit().get("data") or {}

    def holdings(self) -> list[dict]:
        resp = self.api.holding()
        return (resp or {}).get("data") or []

    # ---- orders (LIVE) ---------------------------------------------------
    # SEBI rules from April 2026: API orders must come from your registered static IP,
    # and MARKET / IOC orders are not allowed for algos. So we only send LIMIT orders.
    def place_limit_order(self, symbol: str, token: str, exchange: str, side: str, qty: int,
                          price: float, product: str) -> tuple[str | None, str | None]:
        if _lock.REAL_ORDERS_LOCKED:
            return None, _lock.LOCKED_MSG
        params = {
            "variety": "NORMAL", "tradingsymbol": symbol, "symboltoken": str(token),
            "transactiontype": side, "exchange": exchange, "ordertype": "LIMIT",
            "producttype": product, "duration": "DAY", "price": f"{price:.2f}",
            "quantity": str(int(qty)), "squareoff": "0", "stoploss": "0",
        }
        resp = self.api.placeOrderFullResponse(params)
        if resp and resp.get("status") and resp.get("data"):
            return str(resp["data"].get("orderid")), None
        return None, (resp or {}).get("message") or "order rejected by broker"

    def positions(self) -> list[dict]:
        """Today's open positions in the Angel account (intraday, F&O, MCX, today's delivery buys)."""
        resp = self.api.position()
        return (resp or {}).get("data") or []

    def place_sl_order(self, symbol: str, token: str, exchange: str, side: str, qty: int, trigger: float,
                       price: float, product: str) -> tuple[str | None, str | None]:
        """Stop-loss LIMIT order that rests at Angel One: when the price touches `trigger`, a LIMIT order at `price`
        goes to the exchange. It works even if this Mac sleeps or loses internet (allowed for API algos: it is a limit order)."""
        if _lock.REAL_ORDERS_LOCKED:
            return None, _lock.LOCKED_MSG
        params = {
            "variety": "STOPLOSS", "tradingsymbol": symbol, "symboltoken": str(token),
            "transactiontype": side, "exchange": exchange, "ordertype": "STOPLOSS_LIMIT",
            "producttype": product, "duration": "DAY", "price": f"{price:.2f}", "triggerprice": f"{trigger:.2f}",
            "quantity": str(int(qty)), "squareoff": "0", "stoploss": "0",
        }
        resp = self.api.placeOrderFullResponse(params)
        if resp and resp.get("status") and resp.get("data"):
            return str(resp["data"].get("orderid")), None
        return None, (resp or {}).get("message") or "stop-loss order rejected by broker"

    def modify_sl_order(self, order_id: str, symbol: str, token: str, exchange: str, qty: int, trigger: float,
                        price: float, product: str) -> str | None:
        """Move a resting stop-loss order (trailing). Returns an error message or None."""
        if _lock.REAL_ORDERS_LOCKED:
            return _lock.LOCKED_MSG
        resp = self.api.modifyOrder({
            "variety": "STOPLOSS", "orderid": str(order_id), "ordertype": "STOPLOSS_LIMIT", "producttype": product,
            "duration": "DAY", "price": f"{price:.2f}", "triggerprice": f"{trigger:.2f}", "quantity": str(int(qty)),
            "tradingsymbol": symbol, "symboltoken": str(token), "exchange": exchange})
        if resp and resp.get("status"):
            return None
        return (resp or {}).get("message") or "modify rejected"

    def cancel_order(self, order_id: str, variety: str = "NORMAL") -> None:
        self.api.cancelOrder(order_id, variety)

    def order_book(self) -> dict[str, dict]:
        resp = self.api.orderBook()
        return {str(o.get("orderid")): o for o in ((resp or {}).get("data") or [])}

    def margin_required(self, exchange: str, token: str, qty: int, price: float, product: str, side: str) -> float | None:
        try:
            resp = self.api.getMarginApi({"positions": [{
                "exchange": exchange, "qty": int(qty), "price": float(price), "productType": product,
                "token": str(token), "tradeType": side}]})
            data = (resp or {}).get("data") or {}
            v = data.get("totalMarginRequired")
            return float(v) if v is not None else None
        except Exception:
            return None

    # ---- market data ---------------------------------------------------
    def ltp(self, exchange: str, symbol: str, token: str) -> float | None:
        resp = self.api.ltpData(exchange, symbol, token)
        data = resp.get("data") if resp else None
        return float(data["ltp"]) if data and "ltp" in data else None

    def quotes(self, exchange_tokens: dict[str, list[str]], mode: str = "FULL") -> list[dict]:
        """mode: LTP, OHLC or FULL. exchange_tokens like {"NSE": ["2885"], "NFO": [...]} (up to 50 tokens in all).
        Every caller goes through one gate: Angel allows about 10 market-data calls a second, 500 a minute and
        5,000 an hour, and blocks the whole account for a while when you go over."""
        QUOTE_GATE.wait()
        try:
            resp = self.api.getMarketData(mode, exchange_tokens)
        except Exception as e:
            if "access rate" in str(e).lower():
                QUOTE_GATE.blocked()
            raise
        if isinstance(resp, dict) and "access rate" in str(resp.get("message", "")).lower():
            QUOTE_GATE.blocked()
            raise RuntimeError(f"Angel: {resp.get('message')}")
        return (resp.get("data") or {}).get("fetched", []) if resp else []

    def candles(self, exchange: str, token: str, interval: str,
                start: datetime, end: datetime) -> list[list]:
        """interval: ONE_MINUTE, THREE_MINUTE, FIVE_MINUTE, TEN_MINUTE, FIFTEEN_MINUTE,
        THIRTY_MINUTE, ONE_HOUR, ONE_DAY. Rows: [time, open, high, low, close, volume]."""
        resp = self.api.getCandleData({
            "exchange": exchange,
            "symboltoken": token,
            "interval": interval,
            "fromdate": start.strftime("%Y-%m-%d %H:%M"),
            "todate": end.strftime("%Y-%m-%d %H:%M"),
        })
        return (resp or {}).get("data") or []

    def oi_history(self, exchange: str, token: str, interval: str, start: datetime, end: datetime) -> list:
        """Open interest over time for a futures / options contract. Same intervals and rate limit as candles()."""
        return self._data(self.api.getOIData({
            "exchange": exchange, "symboltoken": token, "interval": interval,
            "fromdate": start.strftime("%Y-%m-%d %H:%M"), "todate": end.strftime("%Y-%m-%d %H:%M")}))

    def put_call_ratio(self) -> list:
        """Put-call ratio for every underlying in one call: [{"pcr": 1.04, "tradingSymbol": "NIFTY..FUT"}, ...]."""
        return self._data(self.api.putCallRatio())

    @staticmethod
    def _data(resp) -> list:
        if not isinstance(resp, dict) or not resp.get("status"):
            r = resp if isinstance(resp, dict) else {}
            raise RuntimeError(f"Angel: {r.get('message') or 'no response'} {r.get('errorcode') or ''}".strip())
        return resp.get("data") or []
