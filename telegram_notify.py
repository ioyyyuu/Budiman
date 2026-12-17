"""Telegram notifications for the EMA Cross Step-Lock bot.

Setup (Railway Variables, never in chat / git):
  TELEGRAM_BOT_TOKEN = token from @BotFather
  TELEGRAM_CHAT_ID   = your chat id

If either variable is empty, notify() silently does nothing, so the
trading bot still runs without Telegram.
"""
import json
import logging
import os
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

log = logging.getLogger("ema-steplock.telegram")

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")


def _now_wib() -> str:
    return datetime.now(ZoneInfo("Asia/Jakarta")).strftime(
        "%d %b %Y, %H:%M:%S WIB")


def format_start(symbol, interval, lot, dry_run, account_id,
                 ema_fast, ema_slow, tp_pips, balance_usc=None) -> str:
    mode = ("🟡 DRY RUN — no real orders" if dry_run
            else "🔴 LIVE — REAL ACCOUNT")
    balance_line = ""
    if balance_usc is not None:
        balance_line = (f"💵 Modal: {balance_usc:,.2f} USC "
                        f"(≈ ${balance_usc / 100:,.2f})\n")
    return (
        "🥇 *XAU EMA CROSS STEP-LOCK — EXNESS* 🥇\n"
        "━━━━━━━━━━━━━━━\n"
        "🤖 Bot online & siap tempur\n"
        f"{mode}\n\n"
        f"📊 Pair: {symbol}\n"
        f"⏱️ Timeframe: {interval}m  |  🕐 Trading 24 jam\n"
        f"⚙️ Strategi: EMA{ema_fast} cross EMA{ema_slow}, "
        f"TP {tp_pips:.0f} pips\n"
        "🔒 Trailing step-lock: +60→SL+50, +100→SL+90, "
        "+150→SL+140, +200→SL+190, +250→SL+240 pips\n"
        f"📦 Lot: {lot} (fixed)\n"
        f"🏦 Akun: {account_id} (Exness platform)\n"
        f"{balance_line}\n"
        "👀 Menunggu EMA cross…\n"
        f"🕐 {_now_wib()}"
    )


def format_entry(sig, lot, symbol, interval) -> str:
    is_buy = sig.side == "buy"
    emoji = "🟢" if is_buy else "🔴"
    side = "BUY 📈" if is_buy else "SELL 📉"
    return (
        "🥇 *XAU EMA CROSS — ENTRY* 🥇\n"
        "━━━━━━━━━━━━━━━\n"
        f"{emoji} *{side}  {symbol}*\n"
        f"📌 EMA fast {sig.ema_fast:,.2f} cross EMA slow "
        f"{sig.ema_slow:,.2f}\n"
        f"⏱️ TF: {interval}m  |  🕐 {_now_wib()}\n\n"
        f"💰 Harga entry (referensi): ${sig.entry_price:,.2f}\n"
        f"🎯 TP: ${sig.tp:,.2f} (300 pips)\n"
        "🔒 SL awal: tidak ada — step-lock aktif setelah "
        "profit +60 pips (SL+50)\n"
        f"📦 Lot: {lot}"
    )


def format_close(reason, symbol, pnl_usc=None, balance_usc=None,
                 kind=None) -> str:
    """kind: 'tp' | 'lock' | 'flip' | None (generic close)."""
    titles = {
        "tp": "🎯 *KENA TP 300 PIPS* 🎯",
        "lock": "🔒 *STEP-LOCK KENA* 🔒",
        "flip": "🔄 *EXIT SINYAL BERBALIK* 🔄",
    }
    title = titles.get(kind, "🥇 *XAU EMA CROSS — POSISI DITUTUP* 🥇")
    pnl_line = ""
    if pnl_usc is not None:
        pnl_line = (f"• PnL: {pnl_usc:+,.2f} USC "
                    f"(≈ ${pnl_usc / 100:+,.2f})\n")
    balance_line = ""
    if balance_usc is not None:
        balance_line = (f"💵 *Modal tersisa: {balance_usc:,.2f} USC "
                        f"(≈ ${balance_usc / 100:,.2f})*\n")
    return (
        f"{title}\n"
        "━━━━━━━━━━━━━━━\n"
        f"📊 {symbol}\n"
        f"📌 Alasan: {reason}\n"
        f"{pnl_line}"
        f"{balance_line}"
        f"🕐 {_now_wib()}"
    )


def format_reject(reason, symbol) -> str:
    return (
        "🥇 *XAU EMA CROSS — DITOLAK* 🥇\n"
        "━━━━━━━━━━━━━━━\n"
        f"📊 {symbol}\n"
        f"📌 {reason}\n"
        f"🕐 {_now_wib()}"
    )


def notify(text: str) -> bool:
    if not TOKEN or not CHAT_ID:
        return False
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    payload = json.dumps(
        {"chat_id": CHAT_ID, "text": text, "parse_mode": "Markdown"}
    ).encode()
    req = urllib.request.Request(
        url, data=payload,
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status == 200
    except Exception as e:  # never crash trading on a failed notif
        log.warning("Telegram notify failed: %s", e)
        return False
