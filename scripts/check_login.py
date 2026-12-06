"""Step 1 test: log in to Angel One, show account basics and a few live prices, log out.

Run from the project folder:   python scripts/check_login.py
Places NO orders.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trader.broker.angel import AngelClient, LoginError  # noqa: E402
from trader.config import ROOT, load_credentials, load_settings  # noqa: E402
from trader.data.cache import JsonCache  # noqa: E402
from trader.data.instruments import find, load_instruments  # noqa: E402


def main() -> int:
    settings = load_settings()
    creds = load_credentials()
    print("1) Checking .env ...")
    if creds.missing():
        print(f"   Missing: {', '.join(creds.missing())}. Fill them in .env and rerun.")
        return 1
    print(f"   OK. Static IP sent to Angel One: {creds.public_ip or '(not set - using library default!)'}")

    print("2) Logging in with TOTP ...")
    try:
        client = AngelClient(creds)
        profile = client.login()
    except LoginError as e:
        print(f"   {e}")
        return 1
    print(f"   Logged in as {profile.get('name', '?')} ({profile.get('clientcode', '?')})")
    print(f"   Exchanges enabled: {', '.join(profile.get('exchanges', []))}")

    try:
        print("3) Funds ...")
        funds = client.funds()
        print(f"   Available cash: {funds.get('availablecash', '?')}")

        print("4) Loading instrument list (cached as JSON) ...")
        cache = JsonCache(ROOT / settings["cache"]["dir"])
        instruments = load_instruments(cache, settings["cache"]["instruments_max_age_hours"])
        print(f"   {len(instruments):,} instruments")

        print("5) Live prices for watchlist ...")
        for w in settings.get("watchlist", []):
            inst = find(instruments, w["exchange"], w["symbol"])
            if not inst:
                print(f"   {w['exchange']}:{w['symbol']}  not found in instrument list")
                continue
            price = client.ltp(w["exchange"], inst["symbol"], inst["token"])
            print(f"   {w['exchange']}:{inst['symbol']:<20} {price}")
    finally:
        client.logout()
        print("6) Logged out. All good if you see prices above.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
