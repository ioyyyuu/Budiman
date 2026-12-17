"""EMA cross + stepped profit-lock trailing strategy (pure logic, no I/O).

Strategy (backtested on XAUUSD OANDA TF5m, 17 Nov - 16 Dec, lot 0.1):
  * Entry: EMA(18) crosses EMA(74) on the M5 close.
    Cross up -> BUY, cross down -> SELL, filled at the next bar open.
  * Take profit: fixed 300 pips ($30.00 on gold, 1 pip = $0.10),
    attached to the order server-side.
  * Trailing: stepped profit lock ("SL+"):
        peak profit >=  60 pips -> lock SL+ at  +50 pips
        peak profit >= 100 pips -> lock SL+ at  +90 pips
        peak profit >= 150 pips -> lock SL+ at +140 pips
        peak profit >= 200 pips -> lock SL+ at +190 pips
        peak profit >= 250 pips -> lock SL+ at +240 pips
    Before the first tier there is NO stop loss: the position only
    exits on TP, on the lock after it activates, or on an opposite
    EMA cross (flip). The lock is managed by the bot tick by tick
    (the Exness API client has no modify-SL call), so the bot must
    stay online for the lock to protect the position.

Backtest summary (that month, spread $0.30/trade assumed):
  81 entries, WR 75.3%, net +2,079 USC at lot 0.1, worst drawdown
  -600 USC, TP hit 2x, lock exit 61x, flip exit 18x.
  Past backtest results do not guarantee future performance.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

PIP_USD = 0.10  # gold: 1 pip = $0.10 price move

# (peak profit trigger pips, locked profit pips)
DEFAULT_LOCK_TIERS = ((60, 50), (100, 90), (150, 140), (200, 190),
                      (250, 240))


@dataclass
class Candle:
    """One closed bar. ``time`` is the bar OPEN time (tz-aware)."""

    time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


@dataclass
class StrategyConfig:
    ema_fast: int = 18
    ema_slow: int = 74
    tp_pips: float = 300.0
    lock_tiers: tuple = DEFAULT_LOCK_TIERS
    fixed_lot: float = 0.1
    max_spread_usd: float = 0.60  # 0 = no spread guard


@dataclass
class Signal:
    side: str  # "buy" | "sell"
    entry_price: float  # ask for buy, bid for sell (reference price)
    tp: float
    ema_fast: float
    ema_slow: float


def ema_series(values: list[float], period: int) -> list[float]:
    if period <= 0:
        raise ValueError("EMA period must be positive")
    if not values:
        return []
    k = 2.0 / (period + 1)
    out = []
    e = values[0]
    for v in values:
        e = v * k + e * (1 - k)
        out.append(e)
    return out


def cross_signal(closes: list[float], fast: int, slow: int):
    """Return ("buy"|"sell"|None, ema_fast_last, ema_slow_last).

    A cross is detected on the last closed bar versus the bar before
    it, exactly as in the backtest.
    """
    if len(closes) < 2:
        return None, None, None
    ef = ema_series(closes, fast)
    es = ema_series(closes, slow)
    side = None
    if ef[-2] <= es[-2] and ef[-1] > es[-1]:
        side = "buy"
    elif ef[-2] >= es[-2] and ef[-1] < es[-1]:
        side = "sell"
    return side, ef[-1], es[-1]


def parse_lock_tiers(text: str) -> tuple:
    """Parse "60:50,100:90,..." into ((60, 50), (100, 90), ...)."""
    tiers = []
    for part in str(text).split(","):
        part = part.strip()
        if not part:
            continue
        trigger, lock = part.split(":")
        tiers.append((float(trigger), float(lock)))
    tiers.sort()
    if not tiers:
        raise ValueError("LOCK_TIERS must not be empty")
    for trigger, lock in tiers:
        if lock >= trigger:
            raise ValueError(
                f"lock {lock} must be below its trigger {trigger}")
    return tuple(tiers)


def lock_for_peak(peak_pips: float, tiers=DEFAULT_LOCK_TIERS):
    """Locked profit (pips) for a given peak favorable move, or None."""
    lock = None
    for trigger, locked in tiers:
        if peak_pips >= trigger:
            lock = locked
    return lock


def favorable_pips(side: str, entry_price: float, price: float) -> float:
    """Profit in pips if closed at ``price`` (bid for long, ask for
    short -- the caller passes the correct side of the quote)."""
    if side == "buy":
        return (price - entry_price) / PIP_USD
    return (entry_price - price) / PIP_USD


def lock_price(side: str, entry_price: float, lock_pips: float) -> float:
    if side == "buy":
        return entry_price + lock_pips * PIP_USD
    return entry_price - lock_pips * PIP_USD


def tp_price(side: str, entry_price: float, tp_pips: float) -> float:
    if side == "buy":
        return entry_price + tp_pips * PIP_USD
    return entry_price - tp_pips * PIP_USD


def fixed_lot(lot: float, vol_min: float, vol_max: float,
              vol_step: float) -> float:
    """Fixed lot floored to the broker volume step; 0 below minimum."""
    if vol_step > 0:
        lot = math.floor(lot / vol_step) * vol_step
    if lot < vol_min:
        return 0.0
    return min(lot, vol_max)


def round_price(value: float, digits: int) -> float:
    return round(value, digits)
