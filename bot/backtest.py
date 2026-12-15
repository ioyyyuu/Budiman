"""Backtest sederhana dari CSV candle M3.

Format CSV: time,open,high,low,close,volume
(time = unix seconds atau ISO-8601). Ekspor dari MT5 / TradingView,
lalu sesuaikan nama kolomnya.

Asumsi konservatif:
- Entry di open candle berikutnya setelah sinyal (bukan close sinyal).
- Jika SL dan TP kena di candle yang sama, dianggap SL kena duluan.
- Biaya = spread tetap per trade dalam satuan harga (default 0.30 USD).
- Satu posisi pada satu waktu, posisi berlawanan menutup posisi lama.

Contoh:
    python -m bot.backtest data/xauusd_m3.csv --spread 0.30 --tp-target 2
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from datetime import datetime, timezone

from .config import Config
from .indicators import Candle
from .strategy import SmartTrend


@dataclass
class Trade:
    side: str
    entry: float
    exit: float
    pnl_price: float  # dalam satuan harga (USD/oz untuk XAUUSD)
    reason: str


def load_csv(path: str) -> list[Candle]:
    candles: list[Candle] = []
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            raw_time = row.get("time") or row.get("timestamp") or row.get("date")
            try:
                ts = int(float(raw_time))
            except (TypeError, ValueError):
                dt = datetime.fromisoformat(str(raw_time).replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                ts = int(dt.timestamp())
            candles.append(Candle(
                time=ts,
                open=float(row["open"]), high=float(row["high"]),
                low=float(row["low"]), close=float(row["close"]),
                volume=float(row.get("volume") or 0),
            ))
    candles.sort(key=lambda c: c.time)
    return candles


def run_backtest(candles: list[Candle], cfg: Config, spread: float) -> list[Trade]:
    results = SmartTrend(cfg).evaluate(candles)
    trades: list[Trade] = []
    position: dict | None = None

    for i, (candle, result) in enumerate(zip(candles, results)):
        if position:
            side = position["side"]
            hit_sl = candle.low <= position["sl"] if side == "buy" else candle.high >= position["sl"]
            hit_tp = candle.high >= position["tp"] if side == "buy" else candle.low <= position["tp"]
            exit_price = reason = None
            if hit_sl:
                exit_price, reason = position["sl"], "SL"
            elif hit_tp:
                exit_price, reason = position["tp"], "TP"
            if exit_price is not None:
                pnl = (exit_price - position["entry"]) * (1 if side == "buy" else -1) - spread
                trades.append(Trade(side, position["entry"], exit_price, pnl, reason))
                position = None

        signal = result.signal
        if signal and i + 1 < len(candles):
            if position and position["side"] == signal.side:
                continue
            if position:  # sinyal berlawanan menutup posisi lama di open berikutnya
                exit_price = candles[i + 1].open
                pnl = (exit_price - position["entry"]) * (
                    1 if position["side"] == "buy" else -1) - spread
                trades.append(Trade(position["side"], position["entry"],
                                    exit_price, pnl, "flip"))
                position = None
            entry = candles[i + 1].open
            sign = 1 if signal.side == "buy" else -1
            position = {
                "side": signal.side,
                "entry": entry,
                "sl": entry - sign * signal.sl_distance,
                "tp": entry + sign * signal.sl_distance * {
                    1: cfg.tp1_rr, 2: cfg.tp2_rr, 3: cfg.tp3_rr}[cfg.tp_target],
            }
    return trades


def main() -> None:
    parser = argparse.ArgumentParser(description="Backtest SmartTrend XAUUSD")
    parser.add_argument("csv", help="file CSV candle M3")
    parser.add_argument("--spread", type=float, default=0.30)
    parser.add_argument("--preset", default="Scalping")
    parser.add_argument("--tp-target", type=int, default=2)
    args = parser.parse_args()

    cfg = Config.from_env()
    cfg.preset = args.preset
    cfg.tp_target = args.tp_target
    candles = load_csv(args.csv)
    trades = run_backtest(candles, cfg, args.spread)

    wins = [t for t in trades if t.pnl_price > 0]
    losses = [t for t in trades if t.pnl_price <= 0]
    gross_win = sum(t.pnl_price for t in wins)
    gross_loss = abs(sum(t.pnl_price for t in losses))
    print(f"Candle : {len(candles)}")
    print(f"Trade  : {len(trades)} (win {len(wins)} / loss {len(losses)})")
    if trades:
        print(f"Winrate: {len(wins) / len(trades) * 100:.1f}%")
        print(f"Profit factor: {gross_win / gross_loss:.2f}" if gross_loss else "Profit factor: inf")
        print(f"Net (satuan harga, lot 1.0 = x{cfg.contract_size:.0f} USD): "
              f"{sum(t.pnl_price for t in trades):.2f}")


if __name__ == "__main__":
    main()
