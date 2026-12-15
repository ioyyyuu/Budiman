"""State persisten sederhana (JSON).

Di Railway filesystem bersifat ephemeral kecuali kamu memasang Volume.
Pasang Volume dan arahkan STATE_FILE ke path volume, mis. /data/state.json,
supaya bot tidak mengulang sinyal / lupa hitungan harian setelah redeploy.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone


@dataclass
class State:
    last_processed_bar: int = 0
    trades_today: int = 0
    day: str = ""
    equity_day_start: float = 0.0
    last_signal: dict = field(default_factory=dict)
    status: str = "starting"
    updated_at: str = ""

    @classmethod
    def load(cls, path: str) -> "State":
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
            return cls(**known)
        except (OSError, ValueError):
            return cls()

    def save(self, path: str) -> None:
        self.updated_at = datetime.now(timezone.utc).isoformat()
        tmp = f"{path}.tmp"
        directory = os.path.dirname(os.path.abspath(path))
        os.makedirs(directory, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(asdict(self), fh, indent=2)
        os.replace(tmp, path)

    def roll_day(self, equity: float) -> None:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if self.day != today:
            self.day = today
            self.trades_today = 0
            if equity > 0:
                self.equity_day_start = equity
