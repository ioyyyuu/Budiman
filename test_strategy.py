"""Unit tests for the pure strategy logic. Run: python -m pytest -q
(or plain: python test_strategy.py)"""
from strategy import (cross_signal, ema_series, favorable_pips,
                      lock_for_peak, lock_price, parse_lock_tiers,
                      tp_price)


def test_ema_series_constant():
    assert ema_series([10.0] * 50, 18) == [10.0] * 50


def test_cross_up_is_buy():
    closes = [100.0] * 100 + [100.0 + i * 0.5 for i in range(1, 40)]
    sides = [cross_signal(closes[:i], 18, 74)[0]
             for i in range(2, len(closes) + 1)]
    assert "buy" in sides
    assert "sell" not in sides


def test_cross_down_is_sell():
    closes = ([100.0 + i * 0.5 for i in range(100)]
              + [150.0 - i * 0.5 for i in range(1, 80)])
    sides = [cross_signal(closes[:i], 18, 74)[0]
             for i in range(2, len(closes) + 1)]
    assert "sell" in sides
    assert sides.count("buy") <= 1


def test_lock_tiers_client_scheme():
    assert lock_for_peak(0) is None
    assert lock_for_peak(59.9) is None
    assert lock_for_peak(60) == 50
    assert lock_for_peak(99) == 50
    assert lock_for_peak(100) == 90
    assert lock_for_peak(149) == 90
    assert lock_for_peak(150) == 140
    assert lock_for_peak(200) == 190
    assert lock_for_peak(250) == 240
    assert lock_for_peak(299) == 240


def test_parse_lock_tiers():
    assert parse_lock_tiers("60:50,100:90") == ((60.0, 50.0),
                                                 (100.0, 90.0))


def test_pips_and_prices():
    # Gold: 1 pip = $0.10. Long from 3700, bid 3706 -> +60 pips.
    assert favorable_pips("buy", 3700.0, 3706.0) == 60.0
    assert favorable_pips("sell", 3700.0, 3694.0) == 60.0
    assert lock_price("buy", 3700.0, 50) == 3705.0
    assert lock_price("sell", 3700.0, 50) == 3695.0
    assert tp_price("buy", 3700.0, 300) == 3730.0
    assert tp_price("sell", 3700.0, 300) == 3670.0


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"PASS {name}")
    print("All tests passed.")
