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

from trader.config import AngelCredentials


class LoginError(RuntimeError):
    pass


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

    # ---- market data ---------------------------------------------------
    def ltp(self, exchange: str, symbol: str, token: str) -> float | None:
        resp = self.api.ltpData(exchange, symbol, token)
        data = resp.get("data") if resp else None
        return float(data["ltp"]) if data and "ltp" in data else None

    def quotes(self, exchange_tokens: dict[str, list[str]], mode: str = "FULL") -> list[dict]:
        """mode: LTP, OHLC or FULL. exchange_tokens like {"NSE": ["2885"], "NFO": [...]}."""
        resp = self.api.getMarketData(mode, exchange_tokens)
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
