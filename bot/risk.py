"""Sizing lot dan batas risiko harian."""
from __future__ import annotations

import math

from .config import Config


def calculate_lot(cfg: Config, equity: float, sl_distance: float) -> float:
    """Hitung lot. XAUUSD: 1 lot = contract_size oz, jadi kerugian per lot
    saat SL kena = sl_distance (USD/oz) * contract_size."""
    if cfg.lot_mode == "risk" and equity > 0 and sl_distance > 0:
        risk_money = equity * cfg.risk_percent / 100.0
        raw = risk_money / (sl_distance * cfg.contract_size)
    else:
        raw = cfg.fixed_lot
    steps = math.floor(raw / cfg.lot_step)
    lot = round(steps * cfg.lot_step, 2)
    if lot < cfg.min_lot:
        # Di mode risk, lot di bawah minimum berarti risiko terlalu besar
        # untuk equity saat ini -> jangan paksa naik ke min lot.
        return cfg.min_lot if cfg.lot_mode != "risk" else 0.0
    return min(lot, cfg.max_lot)
