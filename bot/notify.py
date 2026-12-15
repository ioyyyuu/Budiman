"""Notifikasi Telegram opsional."""
from __future__ import annotations

import logging

import requests

from .config import Config

log = logging.getLogger("notify")


def telegram(cfg: Config, text: str) -> None:
    if not (cfg.telegram_bot_token and cfg.telegram_chat_id):
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{cfg.telegram_bot_token}/sendMessage",
            json={"chat_id": cfg.telegram_chat_id, "text": text},
            timeout=10,
        )
    except requests.RequestException as exc:
        log.warning("Telegram gagal: %s", exc)
