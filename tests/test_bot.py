import math
import unittest

from bot.broker import order_succeeded, parse_candles, parse_positions
from bot.config import Config
from bot.indicators import Candle, EhlersSuperSmoother, Ema, Rsi, resample
from bot.risk import calculate_lot
from bot.strategy import SmartTrend


def make_candles(closes, start=1_700_000_000, step=180):
    candles = []
    prev = closes[0]
    for i, close in enumerate(closes):
        candles.append(Candle(
            time=start + i * step,
            open=prev,
            high=max(prev, close) + 0.4,
            low=min(prev, close) - 0.4,
            close=close,
            volume=100.0,
        ))
        prev = close
    return candles


class TestIndicators(unittest.TestCase):
    def test_ema_converges(self):
        ema = Ema(10)
        value = 0.0
        for _ in range(200):
            value = ema.step(100.0)
        self.assertAlmostEqual(value, 100.0, places=6)

    def test_rsi_extremes(self):
        rsi = Rsi(14)
        value = 50.0
        for i in range(100):
            value = rsi.step(100.0 + i)
        self.assertGreater(value, 90)

    def test_ehlers_smooths_noise(self):
        ss = EhlersSuperSmoother()
        out = [ss.step(100 + (5 if i % 2 else -5), 10) for i in range(100)]
        self.assertLess(abs(out[-1] - 100), 2.0)

    def test_resample_m1_to_m3_drops_last_bucket(self):
        candles = [Candle(1_700_000_100 + i * 60, 10 + i, 11 + i, 9 + i, 10.5 + i, 1)
                   for i in range(9)]
        result = resample(candles, 3)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0].open, 10)
        self.assertEqual(result[0].close, 12.5)
        self.assertEqual(result[0].volume, 3)


class TestStrategy(unittest.TestCase):
    def test_flat_market_no_crash(self):
        cfg = Config()
        candles = make_candles([2000.0] * 400)
        results = SmartTrend(cfg).evaluate(candles)
        self.assertEqual(len(results), 400)

    def test_trend_flip_produces_buy_signal(self):
        cfg = Config()
        closes = []
        price = 2400.0
        for i in range(300):  # downtrend panjang
            price -= 0.5 + math.sin(i / 7) * 0.3
            closes.append(price)
        for i in range(80):  # sideways, score kembali netral
            price += math.sin(i / 4) * 0.8
            closes.append(price)
        for i in range(150):  # reversal naik
            price += 1.4 + math.sin(i / 5) * 0.3
            closes.append(price)
        results = SmartTrend(cfg).evaluate(make_candles(closes))
        buys = [r.signal for r in results if r.signal and r.signal.side == "buy"]
        self.assertTrue(buys, "harusnya ada sinyal buy setelah flip bullish")
        signal = buys[0]
        self.assertLess(signal.sl, signal.entry)
        self.assertGreater(signal.tp2, signal.entry)
        self.assertGreater(signal.sl_distance, 0)

    def test_preset_scalping_scaling(self):
        strategy = SmartTrend(Config(preset="Scalping"))
        self.assertAlmostEqual(strategy.sensitivity, 1.25)
        self.assertEqual(strategy.atr_period, 13)
        self.assertEqual(strategy.min_score, 40)


class TestRisk(unittest.TestCase):
    def test_fixed_lot(self):
        self.assertEqual(calculate_lot(Config(), equity=1000, sl_distance=5), 0.01)

    def test_risk_lot(self):
        cfg = Config(lot_mode="risk", risk_percent=1.0, max_lot=1.0)
        # equity 10000, risiko 1% = 100 USD, SL 5 USD/oz, kontrak 100
        # lot = 100 / (5*100) = 0.20
        self.assertAlmostEqual(calculate_lot(cfg, 10000, 5.0), 0.20)

    def test_risk_lot_too_small_returns_zero(self):
        cfg = Config(lot_mode="risk", risk_percent=0.5)
        self.assertEqual(calculate_lot(cfg, equity=100, sl_distance=20.0), 0.0)


class TestBrokerParsing(unittest.TestCase):
    def test_parse_candles_variants(self):
        payload = {"data": [
            {"time": 1700000000, "open": 1, "high": 2, "low": 0.5, "close": 1.5,
             "tickVolume": 10},
            {"time": "2023-11-14T22:16:20Z", "open": 1.5, "high": 2, "low": 1,
             "close": 1.8, "volume": 5},
        ]}
        candles = parse_candles(payload)
        self.assertEqual(len(candles), 2)
        self.assertEqual(candles[0].volume, 10)

    def test_parse_positions(self):
        payload = [
            {"ticket": 123, "symbol": "XAUUSDm", "type": "Buy",
             "volume": 0.01, "comment": "SmartTrendXAU", "profit": 3.2},
            {"ticket": 124, "symbol": "XAUUSDm", "type": 1,
             "volume": 0.02, "comment": "manual"},
            {"ticket": 125, "symbol": "EURUSD", "type": "BuyLimit", "volume": 0.01},
        ]
        positions = parse_positions(payload)
        self.assertEqual(len(positions), 2)  # pending BuyLimit disaring
        self.assertEqual(positions[0].side, "buy")
        self.assertEqual(positions[1].side, "sell")

    def test_parse_candles_documented_shape(self):
        # Bentuk asli /PriceHistory menurut dokumentasi bridge.
        payload = [{"time": 1791796500, "openPrice": 2650.1, "highPrice": 2651.0,
                    "lowPrice": 2649.8, "closePrice": 2650.7, "tickVolume": 42,
                    "spread": 25, "volume": 0}]
        candles = parse_candles(payload)
        self.assertEqual(len(candles), 1)
        self.assertEqual(candles[0].close, 2650.7)
        self.assertEqual(candles[0].volume, 42)

    def test_parse_positions_documented_shape(self):
        # Order object asli: orderType 0=Buy, lots=lot, volume=lot x 10000.
        payload = [{"ticket": 123456789, "symbol": "XAUUSDm", "orderType": 0,
                    "lots": 0.01, "volume": 100, "comment": "SmartTrendXAU",
                    "expertId": 9152026, "profit": 1.5, "state": 10009}]
        positions = parse_positions(payload)
        self.assertEqual(len(positions), 1)
        self.assertEqual(positions[0].volume, 0.01)
        self.assertEqual(positions[0].expert_id, 9152026)

    def test_order_succeeded(self):
        self.assertTrue(order_succeeded({"ticket": 1, "state": 10009}))
        self.assertFalse(order_succeeded({"state": 10004}))
        self.assertFalse(order_succeeded({}))
        self.assertFalse(order_succeeded({"ticket": 1, "state": 0}))
        self.assertFalse(order_succeeded({"ticket": 1}))


if __name__ == "__main__":
    unittest.main()
