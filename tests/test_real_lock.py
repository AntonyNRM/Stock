import pytest

angel = pytest.importorskip("trader.broker.angel")


class _Boom:
    def __getattr__(self, name):
        raise AssertionError(f"Angel API called ({name}) while real orders are locked")


def test_broker_refuses_every_real_order_while_locked():
    c = angel.AngelClient.__new__(angel.AngelClient)
    c.api = _Boom()
    oid, err = c.place_limit_order("SBIN-EQ", "3045", "NSE", "BUY", 1, 800.0, "INTRADAY")
    assert oid is None and "locked" in err
    oid, err = c.place_sl_order("SBIN-EQ", "3045", "NSE", "SELL", 1, 790.0, 789.0, "INTRADAY")
    assert oid is None and "locked" in err
    assert "locked" in c.modify_sl_order("1", "SBIN-EQ", "3045", "NSE", 1, 790.0, 789.0, "INTRADAY")
