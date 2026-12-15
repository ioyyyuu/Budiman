"""Port Python dari SmartTrend Pro [WillyAlgoTrader] v1.1.0 (Pine Script v6).

Yang diport: AVTE (Ehlers Super Smoother + Kaufman adaptive ATR + ratcheting
bands), momentum score simetris 0-100, trend cloud, 4 filter opsional,
pullback signal, preset, dan TP/SL dengan jarak risiko dibekukan saat entry.

Yang tidak diport: dashboard, watermark, label visual, alert format webhook
(bot ini yang mengeksekusi, bukan mengirim alert).

Sumber Pine asli ada di pine/SmartTrend-Pro-WillyAlgoTrader.pine
(open-source di TradingView, Mozilla Public License 2.0 secara default).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from .config import Config
from .indicators import Atr, Candle, Dmi, EhlersSuperSmoother, Ema, Rsi, Sma, safe_div


@dataclass
class Signal:
    side: str            # "buy" | "sell"
    kind: str            # "flip" | "pullback"
    score: float
    strong: bool
    bar_time: int
    entry: float         # close candle sinyal (harga referensi)
    sl: float
    tp1: float
    tp2: float
    tp3: float
    sl_distance: float
    atr: float

    def tp_for(self, target: int) -> float:
        return {1: self.tp1, 2: self.tp2, 3: self.tp3}.get(target, self.tp2)


@dataclass
class BarResult:
    bar_time: int
    close: float
    direction: int       # 1 bullish, -1 bearish (AVTE)
    score: float
    cloud_bull: bool
    signal: Signal | None


class SmartTrend:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        # Preset scaling, sama seperti Pine
        preset = cfg.preset
        self.sensitivity = cfg.sensitivity * {
            "Conservative": 1.4, "Aggressive": 0.7, "Scalping": 0.5,
        }.get(preset, 1.0)
        self.atr_period = round(cfg.atr_period * {
            "Conservative": 1.3, "Aggressive": 0.8, "Scalping": 0.6,
        }.get(preset, 1.0))
        if preset == "Conservative":
            self.min_score = max(cfg.min_score, 70)
        elif preset == "Aggressive":
            self.min_score = min(cfg.min_score, 45)
        elif preset == "Scalping":
            self.min_score = min(cfg.min_score, 40)
        else:
            self.min_score = cfg.min_score
        if cfg.strong_only:
            self.min_score = max(self.min_score, 75)
        self.warmup = max(self.atr_period * 3, 200)

    def evaluate(self, candles: list[Candle]) -> list[BarResult]:
        cfg = self.cfg
        results: list[BarResult] = []

        ema50, ema200 = Ema(50), Ema(200)
        macd_fast, macd_slow, macd_signal = Ema(12), Ema(26), Ema(9)
        rsi14 = Rsi(14)
        pull_rsi = Rsi(cfg.pullback_sensitivity)
        pull_ema = Ema(cfg.pullback_sensitivity * 3)
        dmi = Dmi(14, 14)
        raw_atr = Atr(self.atr_period)
        vol_sma20, vol_ema_fast, vol_ema_slow = Sma(20), Ema(10), Ema(25)
        atr_pct_sma = Sma(50)

        filtered = EhlersSuperSmoother()
        cloud_fast_ss = EhlersSuperSmoother()
        cloud_slow_ss = EhlersSuperSmoother()

        closes: list[float] = []
        a_atr: float | None = None
        upper = lower = None
        direction = 1
        prev_direction = 1
        prev_macd_hist = 0.0
        prev_pull_rsi = 50.0
        prev_cloud_bull = False

        for i, c in enumerate(candles):
            closes.append(c.close)
            e50 = ema50.step(c.close)
            e200 = ema200.step(c.close)
            macd_line = macd_fast.step(c.close) - macd_slow.step(c.close)
            macd_hist = macd_line - macd_signal.step(macd_line)
            rsi = rsi14.step(c.close)
            p_rsi = pull_rsi.step(c.close)
            p_ema = pull_ema.step(c.close)
            di_p, di_m, adx = dmi.step(c)

            has_volume = c.volume > 0
            v_sma = vol_sma20.step(c.volume) if has_volume else 0.0
            v_fast = vol_ema_fast.step(c.volume) if has_volume else 0.0
            v_slow = vol_ema_slow.step(c.volume) if has_volume else 0.0

            # --- Kaufman adaptive ATR ---
            raw = raw_atr.step(c)
            if i >= self.atr_period:
                direction_move = abs(c.close - closes[i - self.atr_period])
                volatility = sum(
                    abs(closes[j] - closes[j - 1])
                    for j in range(i - self.atr_period + 1, i + 1)
                )
                er = safe_div(direction_move, volatility, 0.5)
            else:
                er = 0.5
            fast_sc, slow_sc = 2.0 / 3.0, 2.0 / 31.0
            sc = (er * (fast_sc - slow_sc) + slow_sc) ** 2
            a_atr = raw if a_atr is None else a_atr + sc * (raw - a_atr)

            # --- AVTE ---
            filt = filtered.step(c.close, max(round(self.atr_period / 2), 3))
            upper_band = filt + self.sensitivity * a_atr
            lower_band = filt - self.sensitivity * a_atr
            if upper is None or lower is None:
                upper, lower = upper_band, lower_band
            prev_close = closes[i - 1] if i > 0 else c.close
            if lower_band > lower or prev_close < lower:
                lower = lower_band
            if upper_band < upper or prev_close > upper:
                upper = upper_band
            prev_direction = direction
            if c.close > upper:
                direction = 1
            elif c.close < lower:
                direction = -1
            flip_bull = direction == 1 and prev_direction == -1
            flip_bear = direction == -1 and prev_direction == 1

            # --- Momentum score (simetris, v1.1) ---
            score = 50.0
            if c.close > e50 > e200:
                score += 15.0
            elif c.close < e50 < e200:
                score -= 15.0
            if 50 < rsi < 70:
                score += 10.0
            elif 30 < rsi <= 50:
                score -= 10.0
            if macd_hist > 0 and macd_hist > prev_macd_hist:
                score += 12.0
            elif macd_hist < 0 and macd_hist < prev_macd_hist:
                score -= 12.0
            if has_volume and v_sma > 0:
                price_chg = c.close - prev_close
                if c.volume > v_sma * 1.2:
                    score += 8.0 if price_chg > 0 else -8.0 if price_chg < 0 else 0.0
                elif c.volume < v_sma * 0.8:
                    score += -4.0 if price_chg > 0 else 4.0
            if adx > 20:
                score += 8.0 if di_p > di_m else -8.0 if di_m > di_p else 0.0
            score = max(0.0, min(100.0, score))

            # --- Trend cloud ---
            atr_pct = safe_div(a_atr, c.close, 0.01) * 100.0
            vol_ratio = safe_div(atr_pct, atr_pct_sma.step(atr_pct), 1.0)
            cloud_fast_len = {
                "Fast": 21, "Smooth": 55, "Minimal": 34,
            }.get(cfg.cloud_style, round(max(13, min(55, 34.0 / max(vol_ratio, 0.5)))))
            cloud_slow_len = round(cloud_fast_len * 2.618)
            cloud_fast = cloud_fast_ss.step(c.close, cloud_fast_len)
            cloud_slow = cloud_slow_ss.step(c.close, min(cloud_slow_len, 200))
            cloud_bull = cloud_fast > cloud_slow
            cloud_bear = cloud_fast < cloud_slow

            # --- Filters ---
            vol_ok = (v_fast > v_slow) if (cfg.use_volume_filter and has_volume) else True
            adx_ok = adx > 20.0 if cfg.use_adx_filter else True
            bull_trend_ok = cloud_bull if cfg.use_trend_filter else True
            bear_trend_ok = cloud_bear if cfg.use_trend_filter else True
            bull_mom_ok = (macd_hist > 0 and macd_hist > prev_macd_hist) if cfg.use_momentum_filter else True
            bear_mom_ok = (macd_hist < 0 and macd_hist < prev_macd_hist) if cfg.use_momentum_filter else True
            bull_pass = bull_trend_ok and vol_ok and adx_ok and bull_mom_ok
            bear_pass = bear_trend_ok and vol_ok and adx_ok and bear_mom_ok

            warmed = i >= self.warmup
            sell_threshold = 100 - self.min_score
            signal: Signal | None = None

            def make_signal(side: str, kind: str) -> Signal:
                sl_dist = self._sl_distance(candles, i, a_atr)
                sign = 1 if side == "buy" else -1
                return Signal(
                    side=side, kind=kind, score=score,
                    strong=(score >= 75 if side == "buy" else score <= 25),
                    bar_time=c.time, entry=c.close,
                    sl=c.close - sign * sl_dist,
                    tp1=c.close + sign * sl_dist * cfg.tp1_rr,
                    tp2=c.close + sign * sl_dist * cfg.tp2_rr,
                    tp3=c.close + sign * sl_dist * cfg.tp3_rr,
                    sl_distance=sl_dist, atr=a_atr,
                )

            if warmed and flip_bull and score >= self.min_score and bull_pass:
                signal = make_signal("buy", "flip")
            elif warmed and flip_bear and score <= sell_threshold and bear_pass:
                signal = make_signal("sell", "flip")
            elif warmed and cfg.show_pullback:
                if (direction == 1 and not flip_bull and c.close <= p_ema
                        and p_rsi < 35 and p_rsi > prev_pull_rsi and bull_pass):
                    signal = make_signal("buy", "pullback")
                elif (direction == -1 and not flip_bear and c.close >= p_ema
                        and p_rsi > 65 and p_rsi < prev_pull_rsi and bear_pass):
                    signal = make_signal("sell", "pullback")

            results.append(BarResult(c.time, c.close, direction, score, cloud_bull, signal))
            prev_macd_hist = macd_hist
            prev_pull_rsi = p_rsi
            prev_cloud_bull = cloud_bull

        return results

    def _sl_distance(self, candles: list[Candle], i: int, a_atr: float) -> float:
        cfg = self.cfg
        close = candles[i].close
        if cfg.sl_mode == "Percentage":
            return close * cfg.sl_percentage / 100.0
        if cfg.sl_mode == "Structure":
            window = candles[max(0, i - cfg.swing_lookback + 1): i + 1]
            swing_range = max(c.high for c in window) - min(c.low for c in window)
            return swing_range * 0.5 if swing_range > 0 else a_atr * 2.0
        return a_atr * cfg.sl_atr_multiplier
