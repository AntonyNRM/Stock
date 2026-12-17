"""Decision log: one line per event, in order, kept on disk (data/logs/decisions-YYYY-MM-DD.jsonl).

Every buy, sell, re-check, model vote, liquidity check, price-feed problem and Auto Trade pick is written here with
its reason and the numbers behind it, so a bad day can be replayed step by step and the rules improved.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))


class DecisionLog:
    def __init__(self, folder: Path, keep_days: int = 120):
        self.dir = Path(folder)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.keep_days = keep_days
        self.seq = 0
        self._last: dict[str, tuple[float, str]] = {}      # throttle repeated identical events

    def _file(self, day: str) -> Path:
        return self.dir / f"decisions-{day}.jsonl"

    def write(self, kind: str, msg: str, trade: dict | None = None, every: float = 0, **data) -> None:
        """kind: BUY / SELL / ARM / FIRE / SKIP / CHECK / AI / EXIT / CLOSE / BOT / FEED / ERROR / NOTE.
        every > 0: write the same kind+trade+message at most once per `every` seconds."""
        now = datetime.now(IST)
        key = f"{kind}:{(trade or {}).get('id')}:{msg[:80]}"
        if every:
            last = self._last.get(key)
            if last and time.time() - last[0] < every:
                return
            self._last[key] = (time.time(), msg)
        rec = {"t": now.strftime("%H:%M:%S.%f")[:-3], "kind": kind, "msg": msg}
        if trade:
            rec |= {"trade": trade.get("id"), "symbol": trade.get("symbol"), "mode": trade.get("mode"),
                    "bot": trade.get("bot")}
        if data:
            rec["data"] = data
        with self.lock:
            self.seq += 1
            rec["n"] = self.seq
            try:
                with open(self._file(now.strftime("%Y-%m-%d")), "a") as f:
                    f.write(json.dumps(rec, default=str, ensure_ascii=False) + "\n")
            except OSError:
                pass

    def read(self, day: str | None = None, trade: str | None = None, symbol: str | None = None,
             kinds: list[str] | None = None, limit: int = 2000) -> list[dict]:
        day = day or datetime.now(IST).strftime("%Y-%m-%d")
        f = self._file(day)
        if not f.exists():
            return []
        out = []
        with open(f) as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if trade and r.get("trade") != trade:
                    continue
                if symbol and symbol.upper() not in str(r.get("symbol") or "").upper():
                    continue
                if kinds and r.get("kind") not in kinds:
                    continue
                out.append(r)
        return out[-limit:]

    def days(self) -> list[str]:
        return sorted((p.stem.replace("decisions-", "") for p in self.dir.glob("decisions-*.jsonl")), reverse=True)

    def prune(self) -> None:
        cut = (datetime.now(IST) - timedelta(days=self.keep_days)).strftime("%Y-%m-%d")
        for d in self.days():
            if d < cut:
                try:
                    self._file(d).unlink()
                except OSError:
                    pass
