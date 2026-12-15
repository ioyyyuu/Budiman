"""Indikator teknikal murni Python (tanpa pandas/numpy).

Semantik mengikuti Pine Script sebisa mungkin:
- ta.ema  -> EMA alpha = 2/(length+1)
- ta.rma  -> Wilder smoothing alpha = 1/length (dipakai ATR, RSI, DMI/ADX)
- ta.atr  -> RMA dari True Range
- ta.rsi  -> RSI Wilder
- ta.dmi  -> +DI/-DI/ADX Wilder
"""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass
class Candle:
    time: int  # unix seconds (open time, UTC)
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


class Ema:
    def __init__(self, length: int):
        self.alpha = 2.0 / (length + 1)
        self.value: float | None = None

    def step(self, src: float) -> float:
        if self.value is None:
            self.value = src
        else:
            self.value = self.alpha * src + (1 - self.alpha) * self.value
        return self.value


class Rma:
    """Wilder smoothing, setara ta.rma di Pine."""

    def __init__(self, length: int):
        self.alpha = 1.0 / length
        self.value: float | None = None

    def step(self, src: float) -> float:
        if self.value is None:
            self.value = src
        else:
            self.value = self.alpha * src + (1 - self.alpha) * self.value
        return self.value


class Sma:
    def __init__(self, length: int):
        self.length = length
        self.buf: list[float] = []

    def step(self, src: float) -> float:
        self.buf.append(src)
        if len(self.buf) > self.length:
            self.buf.pop(0)
        return sum(self.buf) / len(self.buf)


class Rsi:
    def __init__(self, length: int):
        self.up = Rma(length)
        self.down = Rma(length)
        self.prev: float | None = None

    def step(self, close: float) -> float:
        if self.prev is None:
            self.prev = close
            return 50.0
        change = close - self.prev
        self.prev = close
        avg_up = self.up.step(max(change, 0.0))
        avg_down = self.down.step(max(-change, 0.0))
        if avg_down == 0:
            return 100.0 if avg_up > 0 else 50.0
        rs = avg_up / avg_down
        return 100.0 - 100.0 / (1.0 + rs)


class Atr:
    def __init__(self, length: int):
        self.rma = Rma(length)
        self.prev_close: float | None = None

    def step(self, candle: Candle) -> float:
        if self.prev_close is None:
            tr = candle.high - candle.low
        else:
            tr = max(
                candle.high - candle.low,
                abs(candle.high - self.prev_close),
                abs(candle.low - self.prev_close),
            )
        self.prev_close = candle.close
        return self.rma.step(tr)


class Dmi:
    """+DI, -DI, ADX ala ta.dmi(diLength, adxSmoothing) di Pine."""

    def __init__(self, di_length: int = 14, adx_smoothing: int = 14):
        self.tr_rma = Rma(di_length)
        self.plus_rma = Rma(di_length)
        self.minus_rma = Rma(di_length)
        self.adx_rma = Rma(adx_smoothing)
        self.prev: Candle | None = None

    def step(self, candle: Candle) -> tuple[float, float, float]:
        if self.prev is None:
            self.prev = candle
            return 0.0, 0.0, 0.0
        up = candle.high - self.prev.high
        down = self.prev.low - candle.low
        plus_dm = up if (up > down and up > 0) else 0.0
        minus_dm = down if (down > up and down > 0) else 0.0
        tr = max(
            candle.high - candle.low,
            abs(candle.high - self.prev.close),
            abs(candle.low - self.prev.close),
        )
        self.prev = candle
        tr_s = self.tr_rma.step(tr)
        if tr_s == 0:
            return 0.0, 0.0, 0.0
        plus_di = 100.0 * self.plus_rma.step(plus_dm) / tr_s
        minus_di = 100.0 * self.minus_rma.step(minus_dm) / tr_s
        denom = plus_di + minus_di
        dx = 0.0 if denom == 0 else 100.0 * abs(plus_di - minus_di) / denom
        adx = self.adx_rma.step(dx)
        return plus_di, minus_di, adx


class EhlersSuperSmoother:
    """Ehlers 2-pole Super Smoother, port persis dari Pine aslinya.

    Period boleh berubah tiap bar (dipakai cloud adaptif), state ss persisten.
    """

    def __init__(self):
        self.prev_ss: float | None = None   # ss[1] di Pine
        self.prev2_ss: float | None = None  # ss[2] di Pine
        self.prev_src: float | None = None
        self.bar = 0

    def step(self, src: float, period: float) -> float:
        p = max(period, 2)
        a1 = math.exp(-math.sqrt(2) * math.pi / p)
        b1 = 2.0 * a1 * math.cos(math.sqrt(2) * math.pi / p)
        c2 = b1
        c3 = -a1 * a1
        c1 = 1.0 - c2 - c3
        if self.bar < 3 or self.prev_ss is None:
            new = src
        else:
            prev_src = self.prev_src if self.prev_src is not None else src
            ss1 = self.prev_ss
            ss2 = self.prev2_ss if self.prev2_ss is not None else src
            new = c1 * (src + prev_src) * 0.5 + c2 * ss1 + c3 * ss2
        self.prev2_ss = self.prev_ss
        self.prev_ss = new
        self.prev_src = src
        self.bar += 1
        return new


def safe_div(num: float, den: float, fallback: float = 0.0) -> float:
    if den == 0 or math.isnan(num) or math.isnan(den):
        return fallback
    return num / den


def resample(candles: list[Candle], minutes: int) -> list[Candle]:
    """Gabung candle M1 menjadi TF lebih besar, selaras batas UTC.

    Bucket terakhir dibuang karena belum tentu tertutup.
    """
    step = minutes * 60
    buckets: dict[int, Candle] = {}
    order: list[int] = []
    for c in candles:
        key = (c.time // step) * step
        if key not in buckets:
            buckets[key] = Candle(key, c.open, c.high, c.low, c.close, c.volume)
            order.append(key)
        else:
            b = buckets[key]
            b.high = max(b.high, c.high)
            b.low = min(b.low, c.low)
            b.close = c.close
            b.volume += c.volume
    result = [buckets[k] for k in sorted(order)]
    return result[:-1] if len(result) > 1 else result
