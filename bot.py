"""XAUUSD EMA Cross + Step-Lock Trailing bot (Exness Trading API).

Runs on Railway and trades an Exness platform account (NOT
MetaTrader) via the official Exness Trading API.

Strategy (see strategy.py for the full definition + backtest):
  * Entry on EMA(18)/EMA(74) cross at the M5 close, filled at the
    next bar open. One position at a time.
  * TP 300 pips attached server-side. NO initial stop loss.
  * Stepped profit-lock trailing managed by this bot on every tick:
    +60 pips -> SL+50, +100 -> SL+90, +150 -> SL+140,
    +200 -> SL+190, +250 -> SL+240. When price retraces to the
    locked level the bot closes the position at market.
  * Opposite EMA cross while a position is open: close it (flip)
    and open the opposite direction.

IMPORTANT: because there is no initial SL and the lock is managed
by this process, the bot must stay online. If it goes down, only
the server-side TP protects the position.

Credentials only from environment variables. DRY_RUN=true (the
default) logs the orders it *would* send and tracks a virtual
position, without trading. Set DRY_RUN=false to go live.
"""
from __future__ import annotations

import logging
import os
import signal
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from exness_client import ExnessApiError, ExnessClient, ExnessWS
from strategy import (Candle, Signal, StrategyConfig, cross_signal,
                      favorable_pips, fixed_lot, lock_for_peak,
                      lock_price, parse_lock_tiers, round_price,
                      tp_price)
import telegram_notify

log = logging.getLogger("ema-steplock.bot")

BOT_COMMENT = "ema-steplock-v1"

# ============================================================
# LOT — ubah di sini saja, lalu push ke GitHub.
# Railway akan redeploy otomatis dengan lot baru.
# (Tidak lagi dibaca dari Railway Variables.)
LOT = 0.3
# ============================================================


def _env_float(name: str, default: float) -> float:
    return float(os.getenv(name, str(default)))


def _env_int(name: str, default: int) -> int:
    return int(os.getenv(name, str(default)))


def _env_bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in (
        "1", "true", "yes", "on")


@dataclass
class BotConfig:
    api_key: str = field(default_factory=lambda: os.getenv(
        "EXNESS_API_KEY", ""))
    private_key: str = field(default_factory=lambda: os.getenv(
        "EXNESS_PRIVATE_KEY", ""))
    account_id: str = field(default_factory=lambda: os.getenv(
        "EXNESS_ACCOUNT_ID", ""))
    gateway: str = field(default_factory=lambda: os.getenv(
        "EXNESS_GATEWAY_URL", "https://api.exness.com"))
    symbol: str = field(default_factory=lambda: os.getenv(
        "SYMBOL", "XAUUSD"))
    interval: int = field(default_factory=lambda: _env_int("INTERVAL", 5))
    tz_name: str = field(default_factory=lambda: os.getenv(
        "TIMEZONE", "UTC"))
    # Safe default: first deploy is a dry run. Flip to false in
    # Railway Variables when ready to trade real money.
    dry_run: bool = field(default_factory=lambda: _env_bool(
        "DRY_RUN", True))
    snapshot_poll_seconds: int = field(default_factory=lambda: _env_int(
        "SNAPSHOT_POLL_SECONDS", 60))
    bootstrap_bars: int = field(default_factory=lambda: _env_int(
        "BOOTSTRAP_BARS", 300))
    strategy: StrategyConfig = field(default_factory=lambda: StrategyConfig(
        ema_fast=_env_int("EMA_FAST", 18),
        ema_slow=_env_int("EMA_SLOW", 74),
        tp_pips=_env_float("TP_PIPS", 300.0),
        lock_tiers=parse_lock_tiers(os.getenv(
            "LOCK_TIERS", "60:50,100:90,150:140,200:190,250:240")),
        fixed_lot=LOT,
        max_spread_usd=_env_float("MAX_SPREAD_USD", 0.60),
    ))


def _parse_ts(value) -> datetime | None:
    if not value:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _floor_bar(dt: datetime, interval: int) -> datetime:
    dt = dt.replace(second=0, microsecond=0)
    return dt - timedelta(minutes=dt.minute % interval)


def _find_number(obj, keys) -> float | None:
    """Depth-first search for the first numeric value under any of
    keys (case-insensitive). API field names vary; stay defensive."""
    wanted = {k.lower() for k in keys}
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in wanted and isinstance(v, (int, float)) \
                    and not isinstance(v, bool):
                return float(v)
        for v in obj.values():
            found = _find_number(v, keys)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = _find_number(v, keys)
            if found is not None:
                return found
    return None


class Bot:
    def __init__(self, cfg: BotConfig):
        self.cfg = cfg
        self.tz = ZoneInfo(cfg.tz_name)
        self.client = ExnessClient(cfg.api_key, cfg.private_key,
                                   cfg.account_id, gateway=cfg.gateway)
        self.bars: list[Candle] = []
        self.cur: dict | None = None  # forming bar
        self.last_bid: float | None = None
        self.last_ask: float | None = None
        self.last_tick_at: float = 0.0
        # position: {position_id, side, open_price, volume,
        #            peak_pips, lock_pips, closing, last_close_try}
        self.position: dict | None = None
        self.point_digits = 2
        self.point = 0.01
        self.vol_min = 0.01
        self.vol_max = 200.0
        self.vol_step = 0.01
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._last_snapshot_at = 0.0
        self._snapshot_keys_logged = False
        self._max_candles = 300

    def _now_tz(self) -> datetime:
        return datetime.now(timezone.utc).astimezone(self.tz)

    # -- startup ---------------------------------------------------------
    def startup(self) -> None:
        cfg = self.cfg
        st = cfg.strategy
        log.info("Starting EMA cross step-lock bot: %s %dm EMA%d/%d "
                 "TP=%.0f pips tiers=%s lot=%s dry_run=%s",
                 cfg.symbol, cfg.interval, st.ema_fast, st.ema_slow,
                 st.tp_pips, st.lock_tiers, st.fixed_lot, cfg.dry_run)
        ap = self.client.discover_access_point()
        log.info("Access Point: %s", ap)
        acct = self.client.get_account()
        settings = acct.get("settings", {}) if isinstance(acct, dict) else {}
        log.info("Account %s ok (currency=%s leverage=%s)",
                 cfg.account_id, settings.get("currency"),
                 settings.get("leverage"))
        try:
            limits = self.client.get_limits()
            self._max_candles = self._limits_max_candles(limits)
            log.info("Limits loaded (max candles/request=%d)",
                     self._max_candles)
        except ExnessApiError as e:
            log.warning("Could not load limits (%s); using defaults", e)
        instruments = self.client.get_instruments()
        if cfg.symbol not in instruments:
            # Exness platform symbols have no MT suffix: gold is
            # "XAUUSD" here, "XAUUSDc" on MT cent accounts.
            for alt in ("XAUUSD", "XAUUSDc", "XAUUSDm"):
                if alt in instruments:
                    log.warning("Symbol %s not available; using %s",
                                cfg.symbol, alt)
                    cfg.symbol = alt
                    break
            else:
                gold_like = [s for s in instruments if "XAU" in s.upper()]
                raise SystemExit(
                    f"Instrument {cfg.symbol} is not available on this "
                    f"account. Gold-like symbols: {gold_like or 'none'} "
                    f"(total instruments: {len(instruments)})")
        cond = self.client.get_instrument_condition(cfg.symbol)
        self._apply_condition(cond)
        self._bootstrap()
        self._adopt_snapshot_position()
        telegram_notify.notify(telegram_notify.format_start(
            cfg.symbol, cfg.interval, st.fixed_lot, cfg.dry_run,
            cfg.account_id, st.ema_fast, st.ema_slow, st.tp_pips,
            balance_usc=self._fetch_balance_usc()))
        log.info("Startup complete: %d closed bars, position=%s",
                 len(self.bars), bool(self.position))

    def _limits_max_candles(self, limits: dict) -> int:
        try:
            for m in limits["limits"]["rest"]["methods"]:
                if m.get("api_operation_id") == "getCandleHistory":
                    return int(m["limits"]["max_candles_per_request"])
        except Exception:
            pass
        return 300

    def _apply_condition(self, cond: dict) -> None:
        self.point_digits = int(cond.get("point_digits", 2))
        self.point = 10 ** (-self.point_digits)
        for key, attr in (("volume_min", "vol_min"),
                          ("volume_max", "vol_max"),
                          ("volume_step", "vol_step")):
            try:
                val = cond.get(key)
                if val is not None:
                    setattr(self, attr, float(val))
            except (TypeError, ValueError):
                pass
        trade_mode = str(cond.get("trade_mode", "")).lower()
        log.info("Instrument %s: digits=%d contract_size=%s "
                 "volume min/max/step=%s/%s/%s trade_mode=%s",
                 self.cfg.symbol, self.point_digits,
                 cond.get("contract_size"), self.vol_min, self.vol_max,
                 self.vol_step, trade_mode)
        waited = 0
        while "close" in trade_mode or "disable" in trade_mode:
            # XAUUSD daily break (~21:58-23:02 UTC): wait for the
            # reopen instead of crash-looping into the API rate limit.
            if waited == 0:
                log.warning("Instrument %s not tradable right now "
                            "(trade_mode=%s) - waiting for reopen",
                            self.cfg.symbol, trade_mode)
            elif waited % 1800 == 0:
                log.info("Still waiting for %s (%d min, trade_mode=%s)",
                         self.cfg.symbol, waited // 60, trade_mode)
            time.sleep(60)
            waited += 60
            try:
                cond = self.client.get_instrument_condition(
                    self.cfg.symbol)
            except ExnessApiError as e:
                log.warning("Could not re-check condition (%s)", e)
                continue
            trade_mode = str(cond.get("trade_mode", "")).lower()
        if waited:
            log.info("Instrument %s tradable again after %d min",
                     self.cfg.symbol, waited // 60)

    def _bootstrap(self) -> None:
        cfg = self.cfg
        n = min(cfg.bootstrap_bars, self._max_candles)
        now = datetime.now(timezone.utc)
        # Widen the lookback after weekends/holidays until enough
        # closed bars come back (EMA74 needs warm-up history).
        windows_minutes = [(n + 5) * cfg.interval, 48 * 60, 72 * 60,
                           82 * 60]
        bars: list[Candle] = []
        for window in windows_minutes:
            if len(bars) >= n:
                break
            start = now - timedelta(minutes=window)
            try:
                raw = self.client.get_candles(
                    cfg.symbol, f"M{cfg.interval}", start, to_dt=now,
                    price_type="both")
            except ExnessApiError as e:
                log.warning("Bootstrap lookback %d min failed (%s); "
                            "keeping %d bars", window, e, len(bars))
                break
            fetched = []
            for item in raw:
                bar = self._parse_candle(item)
                if bar is None:
                    continue
                bar_start = _floor_bar(bar.time.astimezone(self.tz),
                                       cfg.interval)
                if bar_start + timedelta(minutes=cfg.interval) <= \
                        _floor_bar(self._now_tz(), cfg.interval):
                    fetched.append(Candle(
                        time=bar_start, open=bar.open, high=bar.high,
                        low=bar.low, close=bar.close, volume=bar.volume))
            fetched.sort(key=lambda b: b.time)
            if len(fetched) > len(bars) and (
                    not bars or fetched[-1].time >= bars[-1].time):
                bars = fetched
        self.bars = bars[-500:]
        need = cfg.strategy.ema_slow + 2
        if len(self.bars) < need:
            log.warning("Bootstrap returned only %d closed bars "
                        "(need %d+ for EMA%d); signals stay blocked "
                        "until live ticks fill the history",
                        len(self.bars), need, cfg.strategy.ema_slow)
        else:
            log.info("Bootstrap: %d closed bars", len(self.bars))

    @staticmethod
    def _parse_candle(item: dict) -> Candle | None:
        try:
            t = _parse_ts(item.get("time"))
            if t is None:
                return None
            if isinstance(item.get("bid"), dict):
                side = item["bid"]
                o, h, l, c = (float(side["open"]), float(side["high"]),
                              float(side["low"]), float(side["close"]))
            else:
                o, h, l, c = (float(item["open"]), float(item["high"]),
                              float(item["low"]), float(item["close"]))
            return Candle(time=t, open=o, high=h, low=l, close=c,
                          volume=float(item.get("volume", 0) or 0))
        except (KeyError, TypeError, ValueError):
            return None

    # -- position state ----------------------------------------------------
    @staticmethod
    def _extract_positions(snapshot: dict) -> list[dict]:
        for key in ("positions", "open_positions", "items"):
            val = snapshot.get(key)
            if isinstance(val, list):
                out = []
                for item in val:
                    if isinstance(item, dict) and "position" in item:
                        item = item["position"]
                    if isinstance(item, dict):
                        out.append(item)
                return out
        return []

    def _adopt(self, pos: dict) -> None:
        side = str(pos.get("direction", "")).lower()
        open_price = float(pos.get("open_price", 0) or 0)
        # Peak profit before the restart is unknown; seed it from the
        # current quote so an already-profitable position gets its
        # lock tier immediately, and log that it is an estimate.
        peak = 0.0
        if self.last_bid is not None and open_price > 0:
            price = self.last_bid if side == "buy" else self.last_ask
            if price is not None:
                peak = max(0.0, favorable_pips(side, open_price, price))
        self.position = {
            "position_id": str(pos.get("position_id")),
            "side": side,
            "open_price": open_price,
            "volume": str(pos.get("volume", "")),
            "peak_pips": peak,
            "lock_pips": lock_for_peak(peak, self.cfg.strategy.lock_tiers),
            "closing": False,
            "last_close_try": 0.0,
        }
        log.info("Adopted open position %s %s @ %s (peak seeded %.0f "
                 "pips, lock=%s)", self.position["position_id"], side,
                 open_price, peak, self.position["lock_pips"])

    def _adopt_snapshot_position(self) -> None:
        try:
            snap = self.client.get_snapshot()
        except ExnessApiError as e:
            log.warning("Snapshot failed at startup (%s); assuming flat",
                        e)
            return
        if not self._snapshot_keys_logged:
            log.info("Snapshot keys: %s", sorted(snap.keys()))
            log.info("Account state: %s", snap.get("account_state"))
            self._snapshot_keys_logged = True
        for pos in self._extract_positions(snap):
            if str(pos.get("instrument")) != self.cfg.symbol:
                continue
            if str(pos.get("state", "open")) != "open":
                continue
            self._adopt(pos)
            return

    def reconcile_snapshot(self) -> None:
        """Periodic check: did TP close our position, or did an
        untracked position appear?"""
        if self.cfg.dry_run:
            return
        try:
            snap = self.client.get_snapshot()
        except ExnessApiError as e:
            log.warning("Snapshot reconcile failed: %s", e)
            return
        mine = None
        for pos in self._extract_positions(snap):
            if str(pos.get("instrument")) != self.cfg.symbol:
                continue
            if str(pos.get("state", "open")) == "open":
                mine = pos
                break
        closed_id = None
        with self._lock:
            if self.position and not mine:
                log.info("Position %s no longer open (TP hit / "
                         "closed by server)",
                         self.position["position_id"])
                closed_id = self.position["position_id"]
                self.position = None
            elif mine and not self.position:
                log.info("Found untracked open position %s; adopting",
                         mine.get("position_id"))
                self._adopt(mine)
        if closed_id is not None:
            self._notify_close("TP kena / posisi tutup oleh server",
                               closed_id, kind="tp")

    # -- ticks / bars --------------------------------------------------------
    def on_tick(self, msg: dict) -> None:
        try:
            if msg.get("instrument") != self.cfg.symbol:
                return
            bid = float(msg["bid"])
            ask = float(msg["ask"])
        except (KeyError, TypeError, ValueError):
            return
        ts = _parse_ts(msg.get("timestamp")) or datetime.now(timezone.utc)
        bar_start = _floor_bar(ts.astimezone(self.tz), self.cfg.interval)
        with self._lock:
            self.last_bid, self.last_ask = bid, ask
            self.last_tick_at = time.time()
            self._check_step_lock(bid, ask)
            if self.cur is None:
                self.cur = {"time": bar_start, "open": bid, "high": bid,
                            "low": bid, "close": bid, "volume": 1}
                return
            if bar_start != self.cur["time"]:
                closed = Candle(time=self.cur["time"],
                                open=self.cur["open"],
                                high=self.cur["high"],
                                low=self.cur["low"],
                                close=self.cur["close"],
                                volume=float(self.cur["volume"]))
                self.cur = {"time": bar_start, "open": bid, "high": bid,
                            "low": bid, "close": bid, "volume": 1}
                self._on_bar_close(closed)
            else:
                self.cur["high"] = max(self.cur["high"], bid)
                self.cur["low"] = min(self.cur["low"], bid)
                self.cur["close"] = bid
                self.cur["volume"] += 1

    def _check_step_lock(self, bid: float, ask: float) -> None:
        """Tick-level stepped profit lock. Caller holds the lock."""
        pos = self.position
        if pos is None or pos.get("closing"):
            return
        side = pos["side"]
        price = bid if side == "buy" else ask
        profit_pips = favorable_pips(side, pos["open_price"], price)
        if profit_pips > pos["peak_pips"]:
            pos["peak_pips"] = profit_pips
            new_lock = lock_for_peak(
                profit_pips, self.cfg.strategy.lock_tiers)
            if new_lock != pos["lock_pips"]:
                pos["lock_pips"] = new_lock
                if new_lock is not None:
                    log.info("Step-lock naik: peak %.0f pips -> "
                             "SL+ terkunci di +%.0f pips (harga %.2f)",
                             profit_pips, new_lock, lock_price(
                                 side, pos["open_price"], new_lock))
        # Dry-run positions also simulate the server-side TP here.
        if self.cfg.dry_run and \
                profit_pips >= self.cfg.strategy.tp_pips:
            self._close_position("TP 300 pips kena", kind="tp")
            return
        lock = pos["lock_pips"]
        if lock is not None and profit_pips <= lock:
            # Throttle close retries so a failing API is not spammed
            # on every tick.
            if time.time() - pos.get("last_close_try", 0) < 10:
                return
            pos["last_close_try"] = time.time()
            log.info("Step-lock kena: profit %.0f pips <= lock +%.0f "
                     "pips, closing", profit_pips, lock)
            self._close_position(
                f"Step-lock kena di +{lock:.0f} pips", kind="lock")

    def on_event(self, msg: dict) -> None:
        if msg.get("event_type") != "transaction_event":
            return
        payload = msg.get("payload") or msg
        positions = (payload.get("positions")
                     if isinstance(payload, dict) else None)
        if not positions:
            return
        closed_id = None
        with self._lock:
            if not self.position:
                return
            for pos in positions:
                if str(pos.get("position_id")) == \
                        self.position["position_id"] \
                        and str(pos.get("state")) == "closed":
                    log.info("Transaction event: position %s closed",
                             self.position["position_id"])
                    closed_id = self.position["position_id"]
                    self.position = None
        if closed_id is not None:
            self._notify_close("TP kena / posisi tutup oleh server",
                               closed_id, kind="tp")

    # -- bar close: EMA cross entry / flip -----------------------------------
    def _on_bar_close(self, closed: Candle) -> None:
        self.bars.append(closed)
        self.bars = self.bars[-500:]
        st = self.cfg.strategy
        closes = [b.close for b in self.bars]
        side, ef, es = cross_signal(closes, st.ema_fast, st.ema_slow)
        pos = self.position
        pos_info = ""
        if pos is not None:
            pos_info = (f" | posisi {pos['side']} @ "
                        f"{pos['open_price']:.2f} peak "
                        f"{pos['peak_pips']:.0f} pips lock "
                        f"{pos['lock_pips']}")
        log.info("Scan %s C=%.2f EMA%d=%.2f EMA%d=%.2f diff=%+.2f%s",
                 closed.time.strftime("%H:%M"), closed.close,
                 st.ema_fast, ef or 0, st.ema_slow, es or 0,
                 (ef - es) if ef is not None and es is not None else 0,
                 pos_info)
        if side is None or len(self.bars) < st.ema_slow + 2:
            return
        if self.last_bid is None or self.last_ask is None:
            log.info("EMA cross %s tapi nunggu tick harga", side)
            return
        if pos is not None and pos["side"] == side:
            return  # already positioned in the cross direction
        if pos is not None:
            log.info("EMA cross berbalik (%s) - flip posisi", side)
            self._close_position("Sinyal EMA berbalik (flip)",
                                 kind="flip")
            if self.position is not None:
                log.warning("Flip close belum berhasil; entry %s "
                            "ditunda bar berikutnya", side)
                return
        spread = self.last_ask - self.last_bid
        if st.max_spread_usd > 0 and spread > st.max_spread_usd:
            log.info("EMA cross %s dilewati: spread $%.2f > $%.2f",
                     side, spread, st.max_spread_usd)
            return
        entry_ref = self.last_ask if side == "buy" else self.last_bid
        sig = Signal(side=side, entry_price=entry_ref,
                     tp=tp_price(side, entry_ref, st.tp_pips),
                     ema_fast=ef, ema_slow=es)
        self._open_signal(sig)

    # -- order execution -------------------------------------------------------
    def _open_signal(self, sig: Signal) -> None:
        cfg = self.cfg
        lot = fixed_lot(cfg.strategy.fixed_lot, self.vol_min,
                        self.vol_max, self.vol_step)
        if lot <= 0:
            msg = (f"Lot {cfg.strategy.fixed_lot} di bawah minimum "
                   f"broker ({self.vol_min}); sinyal dilewati")
            log.warning(msg)
            telegram_notify.notify(
                telegram_notify.format_reject(msg, cfg.symbol))
            return
        tp = round_price(sig.tp, self.point_digits)
        vol_str = f"{lot:.2f}".rstrip("0").rstrip(".") or "0"
        log.info("SIGNAL %s entry_ref=%.2f tp=%.2f lot=%s",
                 sig.side, sig.entry_price, tp, vol_str)
        if cfg.dry_run:
            log.info("[DRY RUN] would open %s %s %s TP %s (no SL, "
                     "step-lock managed by bot)",
                     sig.side, vol_str, cfg.symbol, tp)
            self.position = {
                "position_id": "dry-run",
                "side": sig.side,
                "open_price": sig.entry_price,
                "volume": vol_str,
                "peak_pips": 0.0,
                "lock_pips": None,
                "closing": False,
                "last_close_try": 0.0,
            }
            telegram_notify.notify(telegram_notify.format_entry(
                sig, lot, cfg.symbol, cfg.interval))
            return
        try:
            ack = self.client.open_position(
                cfg.symbol, sig.side, vol_str,
                take_profit_price=f"{tp:.{self.point_digits}f}",
                comment=BOT_COMMENT)
        except ExnessApiError as e:
            log.error("open_position failed: %s", e)
            telegram_notify.notify(telegram_notify.format_reject(
                f"Order gagal: {e.code or e}", cfg.symbol))
            return
        op_id = str(ack.get("operation_id", ""))
        log.info("Order ACK operation_id=%s, waiting confirmation",
                 op_id)
        result = self.client.wait_for_operation(op_id, timeout=30)
        if result.get("status") != "confirmed":
            log.error("Order not confirmed: %s (%s)",
                      result.get("status"),
                      result.get("error_message")
                      or result.get("error_code"))
            log.info("Balance at reject: %s USC",
                     self._fetch_balance_usc())
            telegram_notify.notify(telegram_notify.format_reject(
                f"Order tidak terkonfirmasi: {result.get('status')}",
                cfg.symbol))
            self.reconcile_snapshot()
            return
        # Use the server's actual open price for lock maths.
        server_pos = self._find_our_position()
        open_price = sig.entry_price
        position_id = op_id
        if server_pos is not None:
            position_id = str(server_pos.get("position_id"))
            try:
                open_price = float(server_pos.get("open_price")
                                   or open_price)
            except (TypeError, ValueError):
                pass
        self.position = {
            "position_id": position_id,
            "side": sig.side,
            "open_price": open_price,
            "volume": vol_str,
            "peak_pips": 0.0,
            "lock_pips": None,
            "closing": False,
            "last_close_try": 0.0,
        }
        log.info("Position opened: %s @ %.2f", position_id, open_price)
        telegram_notify.notify(telegram_notify.format_entry(
            sig, lot, cfg.symbol, cfg.interval))

    def _find_our_position(self) -> dict | None:
        try:
            snap = self.client.get_snapshot()
        except ExnessApiError:
            return None
        for pos in self._extract_positions(snap):
            if str(pos.get("instrument")) == self.cfg.symbol and \
                    str(pos.get("state", "open")) == "open":
                return pos
        return None

    # -- close + notification --------------------------------------------------
    def _fetch_balance_usc(self) -> float | None:
        try:
            acct = self.client.get_account()
        except Exception as e:
            log.warning("Balance fetch failed: %s", e)
            return None
        return _find_number(acct, ("balance", "equity", "free_margin",
                                   "margin_free", "available_balance"))

    def _fetch_close_pnl_usc(self, pos_id) -> float | None:
        try:
            now = datetime.now(timezone.utc)
            items = self.client.get_deals_history(
                now - timedelta(hours=6), now, deal_type="close",
                instrument=self.cfg.symbol)
        except Exception as e:
            log.warning("Close-deal fetch failed: %s", e)
            return None
        for deal in items:
            deal_pos = None
            for key in ("position_id", "positionId", "position"):
                if isinstance(deal, dict) and deal.get(key) is not None:
                    deal_pos = str(deal[key])
                    break
            if deal_pos is not None and deal_pos == str(pos_id):
                return _find_number(deal, ("profit", "pnl",
                                           "realized_pnl",
                                           "net_profit"))
        return None

    def _notify_close(self, reason: str, pos_id, kind=None):
        pnl = self._fetch_close_pnl_usc(pos_id) if pos_id else None
        if kind is None and pnl is not None:
            kind = "tp" if pnl > 0 else "flip" if pnl < 0 else None
        balance = self._fetch_balance_usc()
        log.info("Close notify: kind=%s pnl_usc=%s balance_usc=%s",
                 kind, pnl, balance)
        telegram_notify.notify(telegram_notify.format_close(
            reason, self.cfg.symbol, pnl_usc=pnl,
            balance_usc=balance, kind=kind))

    def _close_position(self, reason: str, kind=None) -> None:
        pos = self.position
        if pos is None:
            return
        pos_id = pos["position_id"]
        if self.cfg.dry_run or pos_id == "dry-run":
            log.info("[DRY RUN] would close position (%s)", reason)
            self.position = None
            telegram_notify.notify(telegram_notify.format_close(
                reason, self.cfg.symbol, kind=kind))
            return
        pos["closing"] = True
        try:
            ack = self.client.close_position(pos_id)
            op_id = str(ack.get("operation_id", ""))
            result = self.client.wait_for_operation(op_id, timeout=30)
            log.info("Close %s: %s", pos_id, result.get("status"))
            if result.get("status") != "confirmed":
                log.error("Close %s not confirmed (%s); position kept, "
                          "will retry", pos_id, result.get("status"))
                pos["closing"] = False
                telegram_notify.notify(telegram_notify.format_reject(
                    f"Close posisi belum terkonfirmasi "
                    f"({result.get('status')}); bot tetap pegang "
                    f"posisi dan coba lagi", self.cfg.symbol))
                return
        except ExnessApiError as e:
            log.error("close_position failed: %s; position kept", e)
            pos["closing"] = False
            telegram_notify.notify(telegram_notify.format_reject(
                f"Close posisi gagal: {e}; bot tetap pegang posisi "
                f"dan coba lagi", self.cfg.symbol))
            return
        self.position = None
        self._notify_close(reason, pos_id, kind=kind)

    # -- main loop ---------------------------------------------------------------
    def run(self) -> None:
        self.startup()
        ticks_ws = ExnessWS(
            self.client,
            f"/v1/server-events/accounts/{self.cfg.account_id}/ws/ticks",
            {"event": "ticks", "instruments": [self.cfg.symbol]},
            self.on_tick, name="ticks")
        events_ws = ExnessWS(
            self.client,
            f"/v1/server-events/accounts/{self.cfg.account_id}/ws/events",
            {"event": "transactions"},
            self.on_event, name="events")
        ticks_ws.start()
        events_ws.start()
        log.info("WebSocket threads started; entering main loop")
        try:
            while not self._stop.is_set():
                now = time.time()
                if now - self._last_snapshot_at >= \
                        self.cfg.snapshot_poll_seconds:
                    self._last_snapshot_at = now
                    self.reconcile_snapshot()
                if self.last_tick_at and now - self.last_tick_at > 300:
                    log.warning("No ticks for %.0fs; WS may be down "
                                "(auto-reconnect active)",
                                now - self.last_tick_at)
                    self.last_tick_at = now
                self._stop.wait(timeout=5)
        finally:
            ticks_ws.stop()
            events_ws.stop()
            log.info("Bot stopped")

    def stop(self) -> None:
        self._stop.set()


def main() -> int:
    logging.basicConfig(
        level=logging.INFO, stream=sys.stdout,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S")
    cfg = BotConfig()
    missing = [n for n, v in (
        ("EXNESS_API_KEY", cfg.api_key),
        ("EXNESS_PRIVATE_KEY", cfg.private_key),
        ("EXNESS_ACCOUNT_ID", cfg.account_id)) if not v]
    if missing:
        log.error("Missing required environment variables: %s",
                  ", ".join(missing))
        return 2
    bot = Bot(cfg)

    def _sig(*_a):
        log.info("Shutdown signal received")
        bot.stop()

    signal.signal(signal.SIGINT, _sig)
    signal.signal(signal.SIGTERM, _sig)
    try:
        bot.run()
    except SystemExit as e:
        log.error("Startup failed: %s", e)
        return 1
    except ExnessApiError as e:
        log.error("Exness API error, exiting: %s", e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
