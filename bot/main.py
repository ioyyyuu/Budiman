"""Bot XAUUSD TF 3M — SmartTrend Pro di Railway, eksekusi VT Markets (MT5).

Alur:
1. Ambil candle M1 dari bridge, resample ke M3, buang bucket belum tertutup.
2. Evaluasi strategi pada candle tertutup terakhir (anti-repaint, sama
   seperti barstate.isconfirmed di Pine).
3. Jika ada sinyal baru dan semua batas risiko lolos, kirim market order
   dengan SL + TP (TP_TARGET) ke akun MT5 VT Markets lewat bridge.
4. Health endpoint di PORT untuk Railway: GET /health dan /status.

Default DRY_RUN=true: tidak ada order sungguhan sampai kamu mematikannya.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .broker import MtApiBroker, order_succeeded
from .config import Config
from .indicators import resample
from .notify import telegram
from .risk import calculate_lot
from .state import State
from .strategy import Signal, SmartTrend
from .ws_client import QuoteStream

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("bot")

STATUS: dict = {"status": "starting"}


def start_health_server(port: int) -> None:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = json.dumps(STATUS).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # diamkan log akses
            pass

    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log.info("Health endpoint di port %s", port)


class Bot:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.strategy = SmartTrend(cfg)
        self.broker = MtApiBroker(cfg) if cfg.broker_configured else None
        self.state = State.load(cfg.state_file)
        self.stream = QuoteStream(cfg) if (cfg.use_websocket and self.broker) else None

    def run(self) -> None:
        cfg = self.cfg
        log.info(
            "Bot mulai: %s M%s preset=%s dry_run=%s trading=%s",
            cfg.symbol, cfg.timeframe_minutes, cfg.preset,
            cfg.dry_run, cfg.trading_enabled,
        )
        if self.stream:
            self.stream.start()
        telegram(cfg, f"🤖 Bot {cfg.symbol} M{cfg.timeframe_minutes} mulai "
                      f"(dry_run={cfg.dry_run}, preset={cfg.preset})")
        while True:
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - loop utama tidak boleh mati
                log.exception("Error di tick, lanjut polling berikutnya")
                STATUS["status"] = "error"
            time.sleep(cfg.poll_seconds)

    def tick(self) -> None:
        cfg = self.cfg
        if not self.broker:
            STATUS.update(status="waiting_config",
                          detail="Set MTAPI_KEY dan MTAPI_ACCOUNT_ID di Railway Variables")
            log.warning("Bridge belum dikonfigurasi (MTAPI_KEY / MTAPI_ACCOUNT_ID kosong)")
            return

        candles_m1 = self.broker.candles_m1(cfg.history_days)
        candles = resample(candles_m1, cfg.timeframe_minutes)
        if len(candles) < self.strategy.warmup + 5:
            STATUS.update(status="warming_up", candles=len(candles),
                          needed=self.strategy.warmup + 5)
            log.warning("Candle belum cukup: %s (butuh %s)",
                        len(candles), self.strategy.warmup + 5)
            return

        results = self.strategy.evaluate(candles)
        last = results[-1]
        equity = self.broker.equity()
        self.state.roll_day(equity)
        STATUS.update(
            status="running",
            symbol=cfg.symbol,
            timeframe=f"M{cfg.timeframe_minutes}",
            last_bar=last.bar_time,
            close=last.close,
            direction="bullish" if last.direction == 1 else "bearish",
            score=round(last.score, 1),
            equity=equity,
            dry_run=cfg.dry_run,
            trades_today=self.state.trades_today,
            websocket=bool(self.stream and self.stream.connected),
        )

        if last.bar_time == self.state.last_processed_bar:
            return
        self.state.last_processed_bar = last.bar_time
        log.info("Bar %s close=%.2f dir=%s score=%.1f",
                 last.bar_time, last.close, STATUS["direction"], last.score)

        if last.signal:
            self.handle_signal(last.signal, equity)
        self.state.save(cfg.state_file)

    def handle_signal(self, signal: Signal, equity: float) -> None:
        cfg = self.cfg
        assert self.broker is not None
        desc = (f"{signal.side.upper()} ({signal.kind}) {cfg.symbol} "
                f"score={signal.score:.0f} entry~{signal.entry:.2f} "
                f"SL={signal.sl:.2f} TP{cfg.tp_target}={signal.tp_for(cfg.tp_target):.2f}")
        log.info("Sinyal: %s", desc)
        self.state.last_signal = asdict(signal)

        if not cfg.trading_enabled:
            log.warning("TRADING_ENABLED=false, sinyal dilewati")
            return
        if self.state.trades_today >= cfg.max_trades_per_day:
            log.warning("Batas %s trade/hari tercapai", cfg.max_trades_per_day)
            return
        if (self.state.equity_day_start > 0 and equity > 0
                and equity < self.state.equity_day_start
                * (1 - cfg.max_daily_loss_percent / 100.0)):
            log.warning("Batas rugi harian %.1f%% tercapai, berhenti hari ini",
                        cfg.max_daily_loss_percent)
            telegram(cfg, "🛑 Batas rugi harian tercapai, bot berhenti trading hari ini")
            return

        bid, ask = self._quote()
        spread = ask - bid if ask > bid > 0 else 0.0
        if cfg.max_spread > 0 and spread > cfg.max_spread:
            log.warning("Spread %.2f > batas %.2f, sinyal dilewati", spread, cfg.max_spread)
            return

        positions = self.broker.bot_positions()
        opposite = [p for p in positions if p.side != signal.side]
        same = [p for p in positions if p.side == signal.side]
        if same:
            log.info("Sudah ada posisi %s dari bot, tidak menambah", signal.side)
            return
        if opposite and not cfg.close_on_opposite:
            log.info("Ada posisi berlawanan dan CLOSE_ON_OPPOSITE=false, dilewati")
            return
        if len(positions) >= cfg.max_open_positions and not opposite:
            log.info("Posisi terbuka sudah %s (maks %s)",
                     len(positions), cfg.max_open_positions)
            return

        lot = calculate_lot(cfg, equity, signal.sl_distance)
        if lot <= 0:
            log.warning("Lot hasil hitung 0 (risiko terlalu besar untuk equity), dilewati")
            return

        if cfg.dry_run:
            log.info("[DRY_RUN] Akan %s %.2f lot | %s", signal.side, lot, desc)
            telegram(cfg, f"🧪 [DRY_RUN] {desc} lot={lot}")
            self.state.trades_today += 1
            return

        for pos in opposite:
            self.broker.close_position(pos.ticket)
            log.info("Posisi berlawanan %s ditutup", pos.ticket)

        client_id = f"{cfg.symbol}-{signal.bar_time}-{signal.side}"
        result = self.broker.market_order(
            signal.side, lot, signal.sl, signal.tp_for(cfg.tp_target), client_id
        )
        if order_succeeded(result):
            self.state.trades_today += 1
            telegram(cfg, f"✅ Order {desc} lot={lot}")
        else:
            log.error("Order ditolak broker/bridge: %s", result)
            telegram(cfg, f"❌ Order ditolak: {desc}\n{result}")

    def _quote(self) -> tuple[float, float]:
        if self.stream and self.stream.bid > 0 and self.stream.ask > 0:
            return self.stream.bid, self.stream.ask
        assert self.broker is not None
        return self.broker.quote()


def main() -> None:
    cfg = Config.from_env()
    start_health_server(cfg.port)
    Bot(cfg).run()


if __name__ == "__main__":
    main()
