"""Download Angel One's instrument list and save JSON files per segment.

Run:  python scripts/update_instruments.py        (no login needed)
Output: data/cache/instruments_{all,equity,index,futures_options,commodities}.json
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trader.config import ROOT, load_settings  # noqa: E402
from trader.data.cache import JsonCache  # noqa: E402
from trader.data.instruments import load_instruments, split_segments  # noqa: E402


def main() -> int:
    settings = load_settings()
    cache = JsonCache(ROOT / settings["cache"]["dir"])
    instruments = load_instruments(cache, refresh="--refresh" in sys.argv)
    for name, items in split_segments(instruments, settings).items():
        path = cache.set(f"instruments_{name}", items)
        print(f"{name:<16} {len(items):>7,}  -> {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
