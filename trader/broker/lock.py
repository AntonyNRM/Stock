"""REAL MONEY LOCK (14 Dec 2026, Antony): testing is still in progress, so this app must not place or change
any real order on Angel One. While REAL_ORDERS_LOCKED is True, every order call in trader/broker/angel.py
refuses and the trade manager treats the Real trading switch as off, whatever the dashboard, settings.yaml
or a bot says. Only change it to False when Antony himself asks for real trading."""
REAL_ORDERS_LOCKED = True
LOCKED_MSG = "real orders are locked in the code (paper testing only)"
