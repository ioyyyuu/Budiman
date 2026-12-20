"""Tests paket Ibnu gacor stabil. Jalankan: python3 -m pytest -q
atau python3 test_ibnu.py (tanpa pytest)."""
import json
import os
from datetime import datetime, timezone

from strategy import (Candle, StrategyConfig, evaluate_ibnu_signal,
                      ibnu_diagnostics, ibnu_lock_offset)
import telegram_notify


def test_lock_buy_sell_symmetric():
    # 1 pip = $0.10; 60 pips = $6 -> lock $5, dst.
    assert ibnu_lock_offset(1, 4000.0, 4005.9, None) is None
    assert ibnu_lock_offset(1, 4000.0, 4006.0, None) == 5.0
    assert ibnu_lock_offset(1, 4000.0, 4025.0, 5.0) == 24.0
    assert ibnu_lock_offset(-1, 4000.0, 3994.0, None) == 5.0
    assert ibnu_lock_offset(-1, 4000.0, 3975.0, 5.0) == 24.0
    # tidak pernah mundur
    assert ibnu_lock_offset(1, 4000.0, 4001.0, 14.0) == 14.0
    assert ibnu_lock_offset(-1, 4000.0, 3999.0, 14.0) == 14.0


def _real_bars():
    path = os.path.expanduser(
        "~/workspace/backtest/oanda_xauusd_5m_1mo.json")
    if not os.path.exists(path):
        return None
    raw = json.load(open(path))
    return [Candle(time=datetime.fromtimestamp(b["t"], timezone.utc),
                   open=b["o"], high=b["h"], low=b["l"], close=b["c"],
                   volume=b["v"]) for b in raw]


def test_evaluate_matches_tournament_signals():
    bars = _real_bars()
    if bars is None:
        return  # data turnamen tidak ada di mesin deploy; skip
    cfg = StrategyConfig()
    # Sampel bar sinyal nyata dari crosscheck (fractal 64, smc 120
    # mentah); evaluate penuh per bar O(n^2) jadi disampel tiap 17 bar
    # dan wajib cocok scout/exit-nya. Hitungan persis ada di
    # crosscheck_backtest.py (+8,473/DD-264/n66).
    found = {"fractal": 0, "smc": 0}
    for i in range(260, len(bars) - 1, 17):
        sig = evaluate_ibnu_signal(bars[:i + 1], bars[i].close - 0.175,
                                   bars[i].close + 0.175, 0.35, cfg)
        if sig is None:
            continue
        found[sig.scout] += 1
        if sig.scout == "fractal":
            assert sig.time_stop_bars == 0 and not sig.step_lock
            assert abs(abs(sig.tp - sig.entry_price) - 5 * sig.risk) < 1e-6
        else:
            assert sig.time_stop_bars == 48 and sig.step_lock
            assert abs(abs(sig.tp - sig.entry_price) - 4 * sig.risk) < 1e-6
        assert abs(sig.risk - 2.5 * sig.atr) < 1e-6
        assert sig.atr_period == 14 and sig.tp_offset_usd == 0.0
    assert found["fractal"] > 0 and found["smc"] > 0, found


def test_spread_and_history_block():
    bars = _real_bars()
    if bars is None:
        return
    cfg = StrategyConfig()
    assert evaluate_ibnu_signal(bars[:200], 1, 2, 0.35, cfg) is None
    assert evaluate_ibnu_signal(bars, 1, 2, 0.61, cfg) is None


def test_bot_defaults_lot_and_forced_strategy():
    os.environ.pop("FIXED_LOT", None)
    os.environ["STRATEGY"] = "ema_smc"  # var basi harus diabaikan
    import importlib
    import bot
    importlib.reload(bot)
    cfg = bot.BotConfig()
    assert cfg.strategy.fixed_lot == 0.10
    assert cfg.strategy_name == "ibnu_gacor_stabil"
    assert cfg.bootstrap_bars == 500


def test_telegram_starts_before_market_closed_wait():
    """Regression: weekend deploy sat in _apply_condition's
    trading_disabled wait with Telegram never started, so /start
    went unanswered. Telegram thread + commands + start notify must
    happen BEFORE that wait, exactly once, and commands must not
    crash pre-bootstrap (no bars/ticks/position yet)."""
    import bot as bot_mod

    cfg = bot_mod.BotConfig()
    cfg.account_id = "123456"
    orig_client_cls = bot_mod.ExnessClient
    bot_mod.ExnessClient = lambda *a, **kw: object()
    try:
        b = bot_mod.Bot(cfg)
    finally:
        bot_mod.ExnessClient = orig_client_cls

    calls = []
    sent = []
    threads = []

    class FakeThread:
        def __init__(self, target=None, daemon=None, name=None):
            threads.append(name)
            self.target = target

        def start(self):
            calls.append("thread-start")

    class StubClient:
        def discover_access_point(self):
            return "stub"

        def get_account(self):
            return {"settings": {"currency": "USC", "leverage": 2000},
                    "balance": 1500.0}

        def get_limits(self):
            raise bot_mod.ExnessApiError(None, "stub", "stub")

        def get_instruments(self):
            return {"XAUUSD": {}}

        def get_instrument_condition(self, symbol):
            return {"trade_mode": "trading_disabled"}

        def get_snapshot(self):
            return {"account_state": {"balance": 1500.0}}

    b.client = StubClient()

    def fake_apply_condition(cond):
        # The market-closed wait: Telegram must already be live here.
        calls.append("apply-condition")
        assert b._telegram_started and b._start_notified
        assert threads == ["telegram-commands"]
        # Commands pre-bootstrap: no bars, no ticks, no position.
        b._cmd_status()
        b._cmd_posisi()
        b._cmd_chart()
        b._cmd_saldo()

    b._apply_condition = fake_apply_condition
    b._bootstrap = lambda: calls.append("bootstrap")
    b._count_trades_today = lambda: None
    b._adopt_snapshot_position = lambda: None

    orig_thread = bot_mod.threading.Thread
    orig_set = telegram_notify.set_commands
    orig_notify = telegram_notify.notify
    bot_mod.threading.Thread = FakeThread
    telegram_notify.set_commands = lambda: calls.append("set-commands")
    telegram_notify.notify = lambda txt: sent.append(txt) or True
    try:
        b.startup()
        # Idempotent: post-bootstrap / run() safety calls do nothing.
        b._start_telegram()
        b._start_telegram()
    finally:
        bot_mod.threading.Thread = orig_thread
        telegram_notify.set_commands = orig_set
        telegram_notify.notify = orig_notify

    assert calls.index("set-commands") < calls.index("apply-condition")
    assert calls.index("thread-start") < calls.index("apply-condition")
    assert threads == ["telegram-commands"]  # exactly one thread
    starts = [t for t in sent if "IBNU GACOR STABIL" in t]
    assert len(starts) == 1  # start notification exactly once
    assert any("STATUS BOT" in t and "belum selesai" in t for t in sent)
    assert any("snapshot posisi belum dicek" in t for t in sent)
    assert any("Chart belum siap" in t for t in sent)
    assert any("SALDO" in t for t in sent)
    assert b._startup_complete


def test_telegram_start_ibnu():
    txt = telegram_notify.format_start(
        "XAUUSD", 5, 0.10, True, "123", 0, 0, 0,
        strategy_name="ibnu_gacor_stabil")
    assert "IBNU GACOR STABIL" in txt and "Step-lock SMC" in txt
    assert "Lot: 0.1" in txt


if __name__ == "__main__":
    test_lock_buy_sell_symmetric()
    test_evaluate_matches_tournament_signals()
    test_spread_and_history_block()
    test_bot_defaults_lot_and_forced_strategy()
    test_telegram_starts_before_market_closed_wait()
    test_telegram_start_ibnu()
    print("ALL TESTS PASS")
