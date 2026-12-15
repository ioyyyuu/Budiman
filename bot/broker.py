"""Adapter broker lewat MetaTrader API (https://metatraderapi.net).

Kenapa perlu bridge? Exness tidak menyediakan REST/WebSocket trading
untuk akun retail MT5. Jalur resminya MT4/MT5 (EA di terminal desktop /
VPS). Bridge pihak ketiga ini menghubungkan akun MT5 Exness kamu ke
REST + WebSocket, sehingga bot Python di Railway bisa jalan tanpa
terminal MT5 / VPS Windows.

Catatan Exness: nama simbol gold tergantung tipe akun (Standard=
XAUUSDm, Standard Cent=XAUUSDc, Pro/Raw Spread/Zero=XAUUSD, Raw/Zero
kadang XAUUSDr/XAUUSDz) dan nama server berbentuk Exness-MT5Real<N>
untuk live / Exness-MT5Trial<N> untuk demo. Keduanya harus persis.

PERINGATAN: bridge meminta login + password utama MT5. Itu berarti pihak
ketiga memegang kredensial trading kamu. Uji dulu di akun DEMO, baca
ketentuan layanannya, dan jangan pernah menaruh password di repo/chat —
password hanya dimasukkan di dashboard bridge, bot ini hanya memegang
API key bridge (MTAPI_KEY) lewat Railway Variables.

Dokumentasi endpoint: https://app.metatraderapi.net/docs
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import requests

from .config import Config
from .indicators import Candle

log = logging.getLogger("broker")


@dataclass
class Position:
    ticket: str
    symbol: str
    side: str        # "buy" | "sell"
    volume: float
    comment: str = ""
    expert_id: int = 0
    profit: float = 0.0


def _first(d: dict, *keys: str, default: Any = None) -> Any:
    lower = {str(k).lower(): v for k, v in d.items()}
    for key in keys:
        if key.lower() in lower and lower[key.lower()] is not None:
            return lower[key.lower()]
    return default


def _as_list(payload: Any) -> list:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("data", "result", "candles", "bars", "orders", "positions", "items"):
            if isinstance(payload.get(key), list):
                return payload[key]
    return []


def parse_candles(payload: Any) -> list[Candle]:
    candles: list[Candle] = []
    for row in _as_list(payload):
        if not isinstance(row, dict):
            continue
        raw_time = _first(row, "time", "timestamp", "date", "datetime", "openTime")
        if raw_time is None:
            continue
        if isinstance(raw_time, (int, float)):
            ts = int(raw_time / 1000) if raw_time > 10_000_000_000 else int(raw_time)
        else:
            text = str(raw_time).replace("Z", "+00:00")
            try:
                dt = datetime.fromisoformat(text)
            except ValueError:
                try:
                    dt = datetime.strptime(text, "%Y.%m.%d %H:%M:%S")
                except ValueError:
                    continue
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            ts = int(dt.timestamp())
        try:
            candles.append(Candle(
                time=ts,
                # Bentuk asli /PriceHistory: openPrice/highPrice/lowPrice/closePrice
                open=float(_first(row, "openPrice", "open", "o")),
                high=float(_first(row, "highPrice", "high", "h")),
                low=float(_first(row, "lowPrice", "low", "l")),
                close=float(_first(row, "closePrice", "close", "c")),
                volume=float(_first(row, "tickVolume", "volume", "tick_volume", "v", default=0) or 0),
            ))
        except (TypeError, ValueError):
            continue
    candles.sort(key=lambda c: c.time)
    # buang duplikat timestamp, simpan yang terakhir
    deduped: list[Candle] = []
    for c in candles:
        if deduped and deduped[-1].time == c.time:
            deduped[-1] = c
        else:
            deduped.append(c)
    return deduped


def parse_positions(payload: Any) -> list[Position]:
    positions: list[Position] = []
    for row in _as_list(payload):
        if not isinstance(row, dict):
            continue
        ticket = _first(row, "ticket", "id", "positionId", "orderId")
        if ticket is None:
            continue
        raw_type = _first(row, "type", "operation", "side", "orderType", default="")
        text = str(raw_type).lower()
        if "limit" in text or "stop" in text:
            continue  # pending order, bukan posisi terbuka
        if text in ("0", "buy", "long") or "buy" in text:
            side = "buy"
        elif text in ("1", "sell", "short") or "sell" in text:
            side = "sell"
        else:
            continue  # pending order / tipe tidak dikenal, bukan posisi market
        # Order object bridge: lots = lot, volume = lot x 10000 (integer).
        lots = _first(row, "lots", "lot")
        if lots is None:
            raw_vol = float(_first(row, "volume", default=0) or 0)
            lots = raw_vol / 10000.0 if raw_vol >= 100 else raw_vol
        positions.append(Position(
            ticket=str(ticket),
            symbol=str(_first(row, "symbol", default="")),
            side=side,
            volume=float(lots or 0),
            comment=str(_first(row, "comment", default="") or ""),
            expert_id=int(_first(row, "expertId", "magic", default=0) or 0),
            profit=float(_first(row, "profit", "pl", default=0) or 0),
        ))
    return positions


class MtApiBroker:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.base = cfg.mtapi_base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({"x-api-key": cfg.mtapi_key})

    def _get(self, path: str, **params: Any) -> Any:
        params = {"id": self.cfg.mtapi_account_id, **params}
        resp = self.session.get(f"{self.base}{path}", params=params, timeout=30)
        resp.raise_for_status()
        return resp.json()

    # --- market data ---
    def candles_m1(self, days: int) -> list[Candle]:
        now = datetime.now(timezone.utc)
        start = now - timedelta(days=days)
        payload = self._get(
            "/PriceHistory",
            symbol=self.cfg.symbol,
            **{
                "from": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "to": (now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "timeFrame": "M1",  # di-resample ke TF target oleh bot
            },
        )
        return parse_candles(payload)

    def quote(self) -> tuple[float, float]:
        payload = self._get("/GetQuote", symbol=self.cfg.symbol)
        data = payload.get("data", payload) if isinstance(payload, dict) else {}
        bid = float(_first(data, "bid", default=0) or 0)
        ask = float(_first(data, "ask", default=0) or 0)
        return bid, ask

    # --- akun & posisi ---
    def account(self) -> dict:
        payload = self._get("/AccountSummary")
        return payload.get("data", payload) if isinstance(payload, dict) else {}

    def equity(self) -> float:
        data = self.account()
        return float(_first(data, "equity", "balance", default=0) or 0)

    def positions(self) -> list[Position]:
        return parse_positions(self._get("/OpenedOrders"))

    def bot_positions(self) -> list[Position]:
        return [
            p for p in self.positions()
            if p.symbol == self.cfg.symbol
            and (p.expert_id == self.cfg.expert_id or self.cfg.comment in p.comment)
        ]

    # --- eksekusi ---
    def market_order(self, side: str, volume: float, sl: float, tp: float,
                     client_order_id: str) -> dict:
        payload = self._get(
            "/OrderSend",
            symbol=self.cfg.symbol,
            operation=0 if side == "buy" else 1,
            volume=volume,
            stoploss=round(sl, 2),
            takeprofit=round(tp, 2),
            comment=self.cfg.comment,
            expertId=self.cfg.expert_id,
            clientOrderId=client_order_id,
        )
        log.info("OrderSend %s %.2f lot -> %s", side, volume, payload)
        return payload if isinstance(payload, dict) else {"raw": payload}

    def close_position(self, ticket: str) -> dict:
        payload = self._get("/OrderClose", ticket=ticket)
        log.info("OrderClose %s -> %s", ticket, payload)
        return payload if isinstance(payload, dict) else {"raw": payload}


def order_succeeded(payload: dict) -> bool:
    """state=10009 (TRADE_RETCODE_DONE) berarti order tereksekusi di MT5."""
    data = payload.get("data", payload) if isinstance(payload, dict) else {}
    if not isinstance(data, dict):
        return False
    state = _first(data, "state", "retcode", "code")
    # HTTP 200 bukan berarti filled: hanya state 10009 yang sukses.
    # state 0 / ticket tanpa state TIDAK boleh dianggap berhasil.
    return str(state) == "10009"
