# Bot Ibnu — "Gacor Stabil" (Mega Tournament 2026-12-19)

Paket deploy Railway untuk akun Exness Standard Cent Ibnu, XAUUSD M5,
via Exness Trading API (bukan MT5). **Belum di-deploy** — file saja.

## ⚠️ Baca caveat ini dulu (wajib sampai ke Ibnu)

- Strategi ini pemenang **best-of-3.274.388 kombinasi in-sample**
  (mega tournament 19 Des 2026). Angka backtest **menggelembung**
  karena seleksi; bukan janji profit live.
- **OOS 17–19 Des: -461 USC / DD -507 / 6 trade / WR 16,7%** — jeblok.
- **Neighbor median cuma +4.441** (min -2.137): geser satu parameter
  dikit, hasil jatuh jauh. Ini titik rapuh, bukan plateau.
- Fractal Drift adalah **rebuild dari deskripsi publik** (source
  SchizoQuant protected), bukan indicator aslinya.
- **Step-lock butuh bot online tick-by-tick.** Kalau Railway/bot mati,
  lock tidak terpasang; posisi SMC cuma dilindungi SL/TP awal broker.
  Bot mencoba menggeser SL broker tiap tier lock; kalau gagal
  terkonfirmasi, lock dijaga virtual oleh bot (bisa slip/gap).
- Feed backtest TradingView OANDA ≠ Exness: spread/slippage/sinyal
  live bisa beda.

## Strategi persis

Chief 1 posisi, tie **Fractal > SMC**, re-entry di bar exit yang sama
diblokir, spread cap $0,60, trading 24 jam, tanpa TP offset.

1. **[swing] Fractal** rebuild L30, dimSmooth5, drift20, dispW0,5,
   pressSmooth3, threshold0,4, protection0,5, impulse **OFF**,
   filter sisi **EMA200**, SL **2,5×ATR14**, TP **5R**, tanpa time
   stop, tanpa step-lock.
2. **[sniper] SMC** CHoCH swing5 + **confluence3** (≥1 family lain
   dari 12 family turnamen — RangeBreakout, SNR, EMA Cross, VWAP,
   RSI, Bollinger, MACD, Stochastic, ADX-EMA, Wyckoff, SMC, Alignment
   — sinyal searah di bar -3..0, union semua parameternya),
   SL **2,5×ATR14**, TP **4R**, time stop **48 bar**, step-lock Ibnu
   **$6→5, $10→9, $15→14, $20→19, $25→24**
   (60→50 … 250→240 pips; 1 pip = $0,10).

## Backtest (bukan janji)

TV OANDA:XAUUSD M5, **18 Nov–17 Des 2026 WIB**, lot **0,10**, spread
3,5 USC/trade dipotong, entry close+half-spread:

| Net | DD | Trade | WR | PF | Ratio | Median risk |
|---:|---:|---:|---:|---:|---:|---:|
| +8.473 USC | -264 USC | 66 | 72,7% | 4,50 | 32,07 | 137 USC/trade |

Scout: Fractal +6.359/18 trade, SMC +2.114/48. Exit: LOCK 37, TP 10,
SL 18, TIME 1. Tanpa step-lock: +7.399/DD -893 — lock menyumbang
Δnet +1.074 dan memangkas DD di backtest ini.
Verifikasi paket: `python3 crosscheck_backtest.py` mereproduksi
**+8.473 / DD -264 / n66 persis** dari data turnamen (butuh file data
di `~/workspace/backtest/`; di Railway tidak dijalankan).

## ⚠️ Keputusan lot & deposit

- **Default kode lot 0,10** (`FIXED_LOT=0.10`). Bot Ibnu sebelumnya
  lot **0,20** — paket ini sengaja **tidak** meng-hardcode 0,20.
  Keputusan lot ada di Ibnu/pemilik akun: set `FIXED_LOT` di Railway
  Variables. Lot 0,20 = semua angka di atas ×2 (DD backtest -528,
  median risk ~274 USC/trade, DD OOS -1.014).
- Panduan deposit (dari DD backtest + OOS + kerapuhan neighbor,
  bukan dari net): lot 0,10 → **minimum 1.500 USC, nyaman 3.000+**;
  lot 0,20 → **minimum 3.000 USC, nyaman 5.000+** (sama seperti
  rekomendasi bot Ibnu sebelumnya). Di bawah itu, satu streak buruk
  bisa menghabiskan modal sebelum strategi sempat bekerja.
- Satu SL ≈ 137 USC di lot 0,10 (median) — cek persennya terhadap
  saldo asli Ibnu sebelum flip live.

## Deploy ke Railway

1. Buat service baru dari folder ini (Dockerfile). **Jangan** timpa
   service bot lama tanpa sadar — deploy ini mengganti strategi bot
   yang jalan di service tersebut. Kalau posisi lama masih terbuka,
   tutup dulu atau terima posisi diadopsi tanpa lock/time-stop
   (bot log `Adopted-unknown` + Telegram).
2. Isi Variables dari `.env.example`. Secret hanya di Railway
   Variables, tidak pernah di chat/repo. Hapus var basi bot lama
   (`STRATEGY`, `ATR_LEN`, `TP_OFFSET_USD`, dll. — `STRATEGY`
   diabaikan kode, sisanya tidak dibaca strategi ini).
3. **`DRY_RUN=true` dulu.** Cek log startup: `strategy=
   ibnu_gacor_stabil`, gates lengkap, `lot dari FIXED_LOT=...`,
   bootstrap ≥261 bar, lalu scan log per bar
   (`FRACTAL=... SMC=... confluence=...` / blocker persisnya).
4. Flip `DRY_RUN=false` hanya oleh Ibnu/pemilik akun setelah langkah
   3 benar dan lot/deposit diputuskan. Itu switch live uang asli.
5. Telegram opsional: isi token+chat ID; command `/status /posisi
   /saldo /pnl /kalender /chart`. Notifikasi start + command loop
   jalan SEBELUM bot menunggu market buka, jadi deploy weekend /
   daily break tetap membalas `/start` dll. Wallpaper PnL card reset
   tiap redeploy (filesystem container).

## File

- `bot.py` — loop utama, scan log, step-lock tick, adopsi posisi,
  Telegram commands (adaptasi bot EMA+SMC+Fractal yang sudah live).
- `strategy.py` — logika murni: Fractal rebuild, SMC, 12 family
  confluence, lock Ibnu. Strategi dipaksa di `bot.py`; evaluator lama
  masih ada di file tapi tidak dijalankan.
- `exness_client.py` — Exness API signed client + websocket tick.
- `telegram_notify.py`, `chart_card.py` — notifikasi + kartu chart.
- `test_ibnu.py` — `python3 test_ibnu.py` (lock simetris BUY/SELL,
  sinyal nyata, default lot, strategi dipaksa).
- `crosscheck_backtest.py` — reproduksi angka turnamen.
- `Dockerfile`, `railway.json`, `requirements.txt`, `.env.example`.

## Catatan operasional

- History bootstrap 500 bar M5; seeding EMA200/confluence live
  memakai ≤500 bar, backtest memakai ribuan — sinyal awal bisa beda
  tipis dari chart/backtest sampai history live panjang.
- Posisi Fractal tanpa time stop bisa terbuka berhari-hari termasuk
  weekend gap (TP 5R/SL 2,5×ATR tetap di broker).
- State posisi (`position_state.json`) hilang saat redeploy: posisi
  terbuka jadi adopted-unknown, lock/time-stop berhenti, TP/SL
  broker tetap. Jangan redeploy saat posisi SMC sedang di-lock
  kecuali sadar konsekuensinya.
