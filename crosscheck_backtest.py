"""Cross-check paket vs mega tournament 2026-12-19 gacor stabil.

Data: ~/workspace/backtest/oanda_xauusd_5m_1mo.json (TV OANDA:XAUUSD
M5). Periode entry 18 Nov-17 Des 2026 WIB, lot 0.10, spread 3.5
USC/trade, entry close+half-spread $0.175, chief 1 posisi tie Fractal,
re-entry bar exit diblokir, SL menang tie, lock SMC aktif dari
favorable excursion dan exit lock dicek mulai bar berikutnya.
Expect: net +8,473 / DD -264 / n66.
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from strategy import (Candle, StrategyConfig, atr_series,
                      confluence_family_sides, ema_series,
                      fractal_drift_series, _pivot_sides)

WIB = timezone(timedelta(hours=7))
START = datetime(2026, 11, 18, tzinfo=WIB)
END = datetime(2026, 12, 17, tzinfo=WIB)
LOCK = [(6, 5), (10, 9), (15, 14), (20, 19), (25, 24)]


def main():
    path = os.path.expanduser(
        "~/workspace/backtest/oanda_xauusd_5m_1mo.json")
    raw = json.load(open(path))
    bars = [Candle(time=datetime.fromtimestamp(b["t"], timezone.utc),
                   open=b["o"], high=b["h"], low=b["l"], close=b["c"],
                   volume=b["v"]) for b in raw]
    n = len(bars)
    C = [b.close for b in bars]; H = [b.high for b in bars]
    L = [b.low for b in bars]
    atr = atr_series(bars, 14)
    fcfg = StrategyConfig(fractal_length=30, fractal_dim_smooth=5,
                          fractal_drift_lb=20, fractal_disp_w=0.5,
                          fractal_press_smooth=3, fractal_base_thr=0.4,
                          fractal_protection=0.5, fractal_impulse_atr=99.0)
    flips = fractal_drift_series(bars, fcfg)["flips"]
    ema200 = ema_series(C, 200)
    frac = [(i, flips[i]) for i in range(260, n - 1)
            if flips[i] and C[i] != ema200[i]
            and (C[i] > ema200[i]) == (flips[i] == 1)
            and START <= bars[i + 1].time.astimezone(WIB) < END]
    smc_all = _pivot_sides(H, L, C, 5, True)
    fam = confluence_family_sides(bars)
    smc = []
    for i in range(260, n - 1):
        s = smc_all[i]
        if not s or not (START <= bars[i + 1].time.astimezone(WIB) < END):
            continue
        if any(name != "SMC" and any(sides[j] == s
               for j in range(i - 3, i + 1))
               for name, sides in fam.items()):
            smc.append((i, s))
    print(f"signals fractal={len(frac)} smc_confluence={len(smc)}")

    def events(base, scout, sl_m, tp_r, ts, lock):
        ev = []
        for i, s in base:
            dist = sl_m * atr[i]; entry = C[i] + 0.175 * s
            tp_dist = tp_r * dist
            levels = [(t, v) for t, v in LOCK if v < tp_dist] if lock else []
            limit = min(i + 1 + ts, n) if ts else n
            xi = pnl = reason = None; active = None
            for j in range(i + 1, limit):
                fav = (H[j] - entry) if s == 1 else (entry - L[j])
                adv = (entry - L[j]) if s == 1 else (H[j] - entry)
                if adv >= dist:
                    xi, pnl, reason = j, -dist * 10.0, "SL"; break
                if fav >= tp_dist:
                    xi, pnl, reason = j, tp_dist * 10.0, "TP"; break
                if active is not None and adv >= -active:
                    xi, pnl, reason = j, active * 10.0, "LOCK"; break
                for trig, val in levels:
                    if fav >= trig and (active is None or val > active):
                        active = val
            if xi is None:
                xi = min(limit - 1, n - 1)
                pnl = (C[xi] - entry) * s * 10.0; reason = "TIME/END"
            ev.append(dict(signal_i=i, exit_i=xi, pnl=pnl - 3.5,
                           scout=scout, reason=reason))
        return ev

    tagged = [(e["signal_i"], 0, e) for e in
              events(frac, "fractal", 2.5, 5.0, 0, False)]
    tagged += [(e["signal_i"], 1, e) for e in
               events(smc, "smc", 2.5, 4.0, 48, True)]
    tagged.sort(key=lambda x: (x[0], x[1]))
    trades, last = [], -1
    for sig, _, e in tagged:
        if sig <= last:
            continue
        trades.append(e); last = e["exit_i"]
    eq = peak = dd = 0.0
    for t in trades:
        eq += t["pnl"]; peak = max(peak, eq); dd = min(dd, eq - peak)
    wins = sum(1 for t in trades if t["pnl"] > 0)
    print(f"net={eq:+.1f} dd={dd:.1f} n={len(trades)} "
          f"wr={100*wins/len(trades):.1f}%")
    for scout in ("fractal", "smc"):
        sub = [t for t in trades if t["scout"] == scout]
        print(scout, len(sub), f"{sum(t['pnl'] for t in sub):+.1f}")
    from collections import Counter
    print("exits", dict(Counter(t["reason"] for t in trades)))
    assert (round(eq), round(dd), len(trades)) == (8473, -264, 66), \
        "MISMATCH vs tournament +8473/-264/66"
    print("CROSSCHECK OK: +8,473 / DD -264 / n66 persis turnamen")


if __name__ == "__main__":
    main()
