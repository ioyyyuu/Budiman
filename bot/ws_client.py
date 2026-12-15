"""Stream WebSocket bridge: quote & candle live.

Bot tetap mengambil candle historis via REST untuk perhitungan strategi
(supaya warmup 200+ bar terpenuhi), WebSocket dipakai untuk memantau
bid/ask terakhir dan status koneksi. Jika WebSocket putus, polling REST
tetap jalan — eksekusi tidak bergantung pada stream ini.

Dokumentasi: https://www.metatraderapi.net/docs/streaming/
"""
from __future__ import annotations

import json
import logging
import threading
import time

from .config import Config

log = logging.getLogger("ws")


class QuoteStream(threading.Thread):
    def __init__(self, cfg: Config):
        super().__init__(daemon=True, name="quote-stream")
        self.cfg = cfg
        self.bid = 0.0
        self.ask = 0.0
        self.connected = False
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        try:
            import websocket  # websocket-client
        except ImportError:
            log.warning("websocket-client tidak terpasang, stream dilewati")
            return
        url = (
            self.cfg.mtapi_base_url.replace("https://", "wss://").replace("http://", "ws://")
            + f"/v1/stream?id={self.cfg.mtapi_account_id}"
        )
        backoff = 5
        while not self._stop.is_set():
            try:
                ws = websocket.create_connection(
                    url, header=[f"x-api-key: {self.cfg.mtapi_key}"], timeout=30
                )
                self.connected = True
                backoff = 5
                ws.send(json.dumps({
                    "action": "subscribe_candles",
                    "symbol": self.cfg.symbol,
                    "timeframe": f"M{self.cfg.timeframe_minutes}",
                }))
                log.info("WebSocket terhubung, subscribe %s M%s",
                         self.cfg.symbol, self.cfg.timeframe_minutes)
                while not self._stop.is_set():
                    raw = ws.recv()
                    if not raw:
                        continue
                    frame = json.loads(raw)
                    if frame.get("type") == "QUOTE":
                        data = frame.get("data") or {}
                        self.bid = float(data.get("bid") or self.bid)
                        self.ask = float(data.get("ask") or self.ask)
            except Exception as exc:  # noqa: BLE001 - stream tidak boleh mematikan bot
                self.connected = False
                log.warning("WebSocket putus (%s), reconnect %ss", exc, backoff)
                self._stop.wait(backoff)
                backoff = min(backoff * 2, 120)
            finally:
                self.connected = False
