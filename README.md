# XAU EMA Cross Step-Lock Bot — Exness

Bot auto-trading XAUUSD untuk akun Exness platform (bukan
MetaTrader) lewat Exness Trading API resmi. Jalan di Railway.

## Strategi

- **Entry:** EMA18 cross EMA74 di close candle M5.
  Cross ke atas = BUY, cross ke bawah = SELL, eksekusi market di
  awal candle berikutnya. Satu posisi dalam satu waktu.
- **TP:** tetap 300 pips ($30.00), nempel di order (server-side).
- **Trailing step-lock (SL+):**
  - profit peak +60 pips → SL+ terkunci di +50 pips
  - profit peak +100 pips → SL+ terkunci di +90 pips
  - profit peak +150 pips → SL+ terkunci di +140 pips
  - profit peak +200 pips → SL+ terkunci di +190 pips
  - profit peak +250 pips → SL+ terkunci di +240 pips
- **SL awal: tidak ada.** Sebelum profit +60 pips, posisi hanya
  exit kalau kena TP atau sinyal EMA berbalik (flip: posisi ditutup
  lalu buka arah sebaliknya).
- Step-lock dimonitor bot per tick; saat harga retrace menyentuh
  level lock, bot menutup posisi market. Karena itu **bot harus
  selalu online** — kalau bot mati, yang melindungi posisi hanya
  TP server-side.

### Hasil backtest (referensi, bukan jaminan)

XAUUSD OANDA TF5m, 17 Nov – 16 Des, lot 0.1, spread diasumsikan
$0.30/trade: 81 entry, win rate 75.3%, net +2,079 USC, drawdown
terburuk -600 USC, TP kena 2×, lock exit 61×, flip exit 18×.
Loss terbesar satu trade -279 USC. Hasil masa lalu tidak menjamin
hasil di masa depan — strategi ini tanpa SL awal, jadi loss per
trade bisa besar.

### ⚠️ PENTING: angka backtest di atas akun CENT (USC)

Backtest dihitung untuk akun **Standard Cent**, jadi 2,079 USC =
$20.79. Di akun **Standard USD biasa, lot yang sama nilainya
100× lipat**. Samakan dulu tipe akun sebelum menentukan
`FIXED_LOT`:

| Akun & lot | TP 300 pips ≈ | Loss terbesar backtest ≈ | Drawdown backtest ≈ |
|---|---|---|---|
| Cent, lot 0.1 | +297 USC ($2.97) | -279 USC | -600 USC |
| Standard USD, lot 0.1 | +$297 | -$279 | -$600 |
| Standard USD, lot 0.01 | +$29.70 | -$27.90 | -$60 |

Jadi kalau akunnya Standard USD dan modalnya kecil, mulai dari
lot 0.01, **bukan** 0.1. Lot diatur bebas dari variable Railway
`FIXED_LOT` tanpa ubah kode.

## Cara deploy

### 1. Upload ke GitHub

Upload semua file ini ke **root** repo GitHub (branch `main`) —
`Dockerfile` dan `bot.py` harus terlihat langsung di halaman
utama repo, bukan di dalam folder lagi, supaya Railway langsung
mendeteksinya. Jangan pernah upload API key / private key ke
GitHub; key hanya diisi di Railway Variables.

### 2. Buat service di Railway

Railway → New Project → Deploy from GitHub repo → pilih repo ini.
Railway otomatis build dari `Dockerfile`.

### 3. Isi Variables di Railway

Railway → service → tab **Variables**, isi:

| Variable | Isi |
|---|---|
| `EXNESS_API_KEY` | API key dari Exness Personal Area → Key Management |
| `EXNESS_PRIVATE_KEY` | Private key pasangannya (hex 128 char / PEM) |
| `EXNESS_ACCOUNT_ID` | ID akun platform Exness (angka, bukan login MT5) |
| `FIXED_LOT` | **Lot per trade, bebas diganti dari sini** (default `0.1`) |
| `DRY_RUN` | `true` untuk tes tanpa order asli, `false` untuk live |
| `TELEGRAM_BOT_TOKEN` | (opsional) token bot Telegram |
| `TELEGRAM_CHAT_ID` | (opsional) chat id tujuan notif |

API key harus punya akses **Trading Full** dan ter-scope ke akun
yang dipakai trading. Akun juga harus sudah terverifikasi penuh
(POI/POA) agar API trading aktif.

Variable lain (opsional, ada default-nya): `SYMBOL`, `INTERVAL`,
`EMA_FAST`, `EMA_SLOW`, `TP_PIPS`, `LOCK_TIERS`, `MAX_SPREAD_USD`.
Lihat `.env.example` untuk daftar lengkapnya.

### 4. Tes dulu, baru live

1. Deploy pertama biarkan `DRY_RUN=true`. Cek log Railway: bot
   harus online, bootstrap candle berhasil, dan log `Scan` muncul
   tiap candle M5 close.
2. Kalau log bersih, ubah `DRY_RUN=false` di Variables. Railway
   restart otomatis dan bot mulai trading beneran.
3. **Ganti lot kapan pun cukup ubah `FIXED_LOT` di Variables**
   (misal `0.1` → `0.2`), tidak perlu ubah kode. Service restart
   otomatis dan lot baru berlaku untuk entry berikutnya.

## File

- `bot.py` — loop utama: tick, candle M5, entry/flip, step-lock
- `strategy.py` — logika murni EMA cross + step-lock (ada test-nya)
- `exness_client.py` — client Exness Trading API (REST + WebSocket)
- `telegram_notify.py` — notif Telegram (opsional)
- `test_strategy.py` — unit test: `python test_strategy.py`
- `Dockerfile`, `railway.json` — konfigurasi deploy Railway
