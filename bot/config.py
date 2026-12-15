"""Konfigurasi bot dari environment variables (Railway Variables)."""
from __future__ import annotations

import os
from dataclasses import dataclass


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _float(name: str, default: float) -> float:
    raw = os.getenv(name)
    return float(raw) if raw not in (None, "") else default


def _int(name: str, default: int) -> int:
    raw = os.getenv(name)
    return int(raw) if raw not in (None, "") else default


@dataclass
class Config:
    # --- Broker bridge (MetaTrader API / metatraderapi.net) ---
    mtapi_key: str = ""
    mtapi_account_id: str = ""
    mtapi_base_url: str = "https://api.metatraderapi.net"
    use_websocket: bool = True

    # --- Instrumen & timeframe ---
    # Exness memakai suffix per tipe akun: Standard=XAUUSDm,
    # Standard Cent=XAUUSDc, Pro/Raw Spread/Zero=XAUUSD (Raw/Zero
    # kadang XAUUSDr/XAUUSDz). Cek nama persis di Market Watch MT5
    # kamu, lalu set SYMBOL sesuai itu.
    symbol: str = "XAUUSD"
    timeframe_minutes: int = 3

    # --- Strategi SmartTrend Pro ---
    preset: str = "Scalping"  # Conservative | Balanced | Aggressive | Scalping
    sensitivity: float = 2.5
    atr_period: int = 21
    min_score: int = 55
    strong_only: bool = False
    show_pullback: bool = True
    pullback_sensitivity: int = 8
    cloud_style: str = "Adaptive"  # Adaptive | Fast | Smooth | Minimal
    use_trend_filter: bool = False
    use_volume_filter: bool = False
    use_adx_filter: bool = False
    use_momentum_filter: bool = False

    # --- Risk management ---
    sl_mode: str = "ATR"  # ATR | Percentage | Structure
    sl_atr_multiplier: float = 1.5
    sl_percentage: float = 1.0
    swing_lookback: int = 10
    tp1_rr: float = 1.5
    tp2_rr: float = 2.5
    tp3_rr: float = 4.0
    tp_target: int = 2  # TP mana yang dipasang ke broker (1, 2, atau 3)

    # --- Eksekusi & keamanan ---
    dry_run: bool = True            # True = sinyal hanya dicatat, tidak ada order
    trading_enabled: bool = True    # kill switch
    lot_mode: str = "fixed"         # fixed | risk
    fixed_lot: float = 0.01
    risk_percent: float = 0.5       # % equity per trade (lot_mode=risk)
    max_lot: float = 0.10
    min_lot: float = 0.01
    lot_step: float = 0.01
    contract_size: float = 100.0    # XAUUSD umumnya 100 oz per 1 lot
    max_open_positions: int = 1
    close_on_opposite: bool = True
    max_trades_per_day: int = 10
    max_daily_loss_percent: float = 3.0
    max_spread: float = 0.60        # dalam satuan harga (USD untuk XAUUSD), 0 = mati
    comment: str = "SmartTrendXAU"
    expert_id: int = 9152026  # magic number, penanda posisi milik bot

    # --- Operasional ---
    poll_seconds: int = 20
    history_days: int = 7
    state_file: str = "state.json"
    port: int = 8080
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            mtapi_key=os.getenv("MTAPI_KEY", ""),
            mtapi_account_id=os.getenv("MTAPI_ACCOUNT_ID", ""),
            mtapi_base_url=os.getenv("MTAPI_BASE_URL", "https://api.metatraderapi.net"),
            use_websocket=_bool("USE_WEBSOCKET", True),
            symbol=os.getenv("SYMBOL", "XAUUSD"),
            timeframe_minutes=_int("TIMEFRAME_MINUTES", 3),
            preset=os.getenv("PRESET", "Scalping"),
            sensitivity=_float("SENSITIVITY", 2.5),
            atr_period=_int("ATR_PERIOD", 21),
            min_score=_int("MIN_SCORE", 55),
            strong_only=_bool("STRONG_ONLY", False),
            show_pullback=_bool("SHOW_PULLBACK", True),
            pullback_sensitivity=_int("PULLBACK_SENSITIVITY", 8),
            cloud_style=os.getenv("CLOUD_STYLE", "Adaptive"),
            use_trend_filter=_bool("USE_TREND_FILTER", False),
            use_volume_filter=_bool("USE_VOLUME_FILTER", False),
            use_adx_filter=_bool("USE_ADX_FILTER", False),
            use_momentum_filter=_bool("USE_MOMENTUM_FILTER", False),
            sl_mode=os.getenv("SL_MODE", "ATR"),
            sl_atr_multiplier=_float("SL_ATR_MULTIPLIER", 1.5),
            sl_percentage=_float("SL_PERCENTAGE", 1.0),
            swing_lookback=_int("SWING_LOOKBACK", 10),
            tp1_rr=_float("TP1_RR", 1.5),
            tp2_rr=_float("TP2_RR", 2.5),
            tp3_rr=_float("TP3_RR", 4.0),
            tp_target=_int("TP_TARGET", 2),
            dry_run=_bool("DRY_RUN", True),
            trading_enabled=_bool("TRADING_ENABLED", True),
            lot_mode=os.getenv("LOT_MODE", "fixed"),
            fixed_lot=_float("FIXED_LOT", 0.01),
            risk_percent=_float("RISK_PERCENT", 0.5),
            max_lot=_float("MAX_LOT", 0.10),
            min_lot=_float("MIN_LOT", 0.01),
            lot_step=_float("LOT_STEP", 0.01),
            contract_size=_float("CONTRACT_SIZE", 100.0),
            max_open_positions=_int("MAX_OPEN_POSITIONS", 1),
            close_on_opposite=_bool("CLOSE_ON_OPPOSITE", True),
            max_trades_per_day=_int("MAX_TRADES_PER_DAY", 10),
            max_daily_loss_percent=_float("MAX_DAILY_LOSS_PERCENT", 3.0),
            max_spread=_float("MAX_SPREAD", 0.60),
            comment=os.getenv("ORDER_COMMENT", "SmartTrendXAU"),
            expert_id=_int("EXPERT_ID", 9152026),
            poll_seconds=_int("POLL_SECONDS", 20),
            history_days=_int("HISTORY_DAYS", 7),
            state_file=os.getenv("STATE_FILE", "state.json"),
            port=_int("PORT", 8080),
            telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
            telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", ""),
        )

    @property
    def broker_configured(self) -> bool:
        return bool(self.mtapi_key and self.mtapi_account_id)
