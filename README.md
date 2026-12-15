# Bot XAUUSD TF 3M — SmartTrend Pro (Railway + Exness)

Bot trading otomatis untuk **XAUUSD timeframe 3 menit**, port Python dari
indikator open-source **SmartTrend Pro [WillyAlgoTrader] v1.1.0**
(Pine Script v6, file aslinya ada di `pine/`). Bot jalan sebagai worker
Python di **Railway** dan mengeksekusi order ke akun **MT5 Exness**.

> ⚠️ **Default `DRY_RUN=true`** — bot hanya mencatat sinyal, tidak mengirim
> order sungguhan. Uji di akun **demo** dulu minimal beberapa hari sebelum
> mempertimbangkan akun live. Trading forex/gold berisiko kehilangan modal;
> bot ini alat bantu eksekusi strategi, bukan jaminan profit.

## Apakah Exness mendukung API WebSocket trading?

**Tidak untuk akun retail MT5.** Exness tidak menerbitkan API key
REST/WebSocket untuk akun trading retail. Jalur resminya:

| Jalur | Untuk siapa | Catatan |
|---|---|---|
| MT4/MT5 + Expert Advisor (EA) | Retail | EA jalan di terminal desktop / VPS (termasuk VPS Exness bila memenuhi syarat) |
| Bridge pihak ketiga (REST/WebSocket ke MT5) | Retail yang mau bot di cloud | Bot ini memakai jalur ini |

Karena bot harus jalan di Railway (Linux, tanpa terminal MT5), repo ini
memakai bridge **[MetaTrader API](https://metatraderapi.net)**: kamu
menghubungkan akun MT5 Exness di dashboard mereka, lalu bot memanggil
REST (`/PriceHistory`, `/OrderSend`, `/OpenedOrders`, …) dan WebSocket
stream (`wss://api.metatraderapi.net/v1/stream`) dengan API key.
Biaya bridge saat repo ini dibuat: ±€12/akun/bulan (cek harga terbaru di
situs mereka). Alternatif bridge lain yang lebih mapan adalah
[MetaApi](https://metaapi.cloud) — adapter-nya belum termasuk di repo ini.

> 🔐 **Penting soal keamanan:** bridge meminta login + password utama MT5,
> artinya pihak ketiga memegang kredensial trading kamu. Itu risiko nyata.
> Mitigasinya: mulai dari akun demo, gunakan akun live terpisah dengan saldo
> terbatas kalau lanjut, aktifkan 2FA di akun bridge, dan jangan pernah
> menaruh password MT5 di repo, chat, atau Railway Variables — password
> hanya dimasukkan di dashboard bridge. Bot ini hanya memegang API key
> bridge.

## Cara kerja strategi

Port setia dari Pine aslinya:

1. **AVTE** — harga difilter Ehlers Super Smoother, band dari Kaufman
   adaptive ATR yang ratcheting; close menembus band = flip tren.
2. **Momentum score 0–100** — EMA 50/200 (±15), RSI (±10), MACD histogram
   (±12), volume (±8), ADX (±8), simetris di sekitar 50.
3. Sinyal **Buy/Sell** saat flip + score melewati ambang preset; sinyal
   **pullback** di dalam tren yang sudah terbentuk.
4. **SL** dari adaptive ATR × multiplier (atau % / struktur swing),
   **TP1/TP2/TP3** = 1.5R / 2.5R / 4.0R. Yang dipasang ke broker satu TP
   (`TP_TARGET`, default TP2).
5. Evaluasi hanya pada **candle M3 yang sudah tertutup** (anti-repaint,
   setara `barstate.isconfirmed`), warmup 200 bar.

Preset default **Scalping** (sensitivity ×0.5, ATR period ×0.6, min score
40) karena timeframe-nya 3 menit, sesuai panduan indikator aslinya.
Ganti lewat `PRESET=Balanced` kalau sinyal terasa terlalu agresif.

Pengaman eksekusi:

- `DRY_RUN=true` secara default
- Maks 1 posisi bot terbuka, sinyal berlawanan menutup posisi lama
- Lot tetap 0.01 atau sizing dari % risiko (`LOT_MODE=risk`)
- Batas trade per hari dan batas rugi harian (% equity awal hari)
- Filter spread maksimum, kill switch `TRADING_ENABLED=false`
- Idempotency: `clientOrderId` per bar+sisi, bar yang sama tidak diproses dua kali

## Deploy ke Railway

1. Di [railway.app](https://railway.app): **New Project → Deploy from GitHub
   repo** → pilih repo ini. Railway membaca `railway.toml` + `Dockerfile`.
2. Buka service → **Variables**, isi minimal:
   - `MTAPI_KEY` dan `MTAPI_ACCOUNT_ID` dari dashboard bridge
   - `SYMBOL` — samakan dengan nama simbol di MT5 kamu. Di Exness nama
     gold tergantung tipe akun: Standard `XAUUSDm`, Standard Cent
     `XAUUSDc`, Pro/Raw Spread/Zero `XAUUSD` (Raw/Zero kadang
     `XAUUSDr`/`XAUUSDz`). Kalau salah, bot tidak akan dapat candle.
   - Biarkan `DRY_RUN=true` untuk pengujian pertama.
3. (Opsional, disarankan) Pasang **Volume** di service, mount ke `/data`,
   lalu set `STATE_FILE=/data/state.json` supaya state bot awet setelah
   redeploy.
4. Cek log deploy dan endpoint `/health` — status `running` berisi harga,
   arah tren, score, dan equity terakhir. Status `waiting_config` berarti
   variabel bridge belum terisi.
5. Setelah sinyal dry-run terlihat masuk akal di demo beberapa hari dan
   kamu paham risikonya, set `DRY_RUN=false` untuk eksekusi sungguhan
   (tetap di demo dulu!).

Satu replika saja (`numReplicas = 1` di `railway.toml`) — dua instance
akan berebut mengirim order yang sama.

## Menyiapkan bridge + akun Exness

1. Buat akun **demo MT5** di Exness (Personal Area → My accounts → buka
   akun demo; Exness menyebutnya akun *trial*). Catat nomor login,
   password utama, dan nama server persisnya — demo berbentuk
   `Exness-MT5Trial<N>`, live `Exness-MT5Real<N>`. Nama server juga ada
   di detail akun di Personal Area dan email pembukaan akun. Pastikan
   akunnya akun **MT5**, bukan akun khusus Exness Terminal/Trade app
   (akun itu tidak bisa login ke MetaTrader).
2. Daftar di metatraderapi.net, buat seat MT5 dengan data demo tersebut
   (server + login + password utama, bukan password investor).
3. Ambil **API key** (`mt5api_...`, ditampilkan sekali) dan **account
   id** (UUID) dari dashboard mereka, masukkan ke Railway Variables.
4. Verifikasi nama simbol gold di Market Watch MT5 sesuai tipe akun
   (lihat tabel suffix di atas) dan set `SYMBOL` sesuai itu persis,
   termasuk huruf suffix-nya.

Catatan akun Standard Cent (`XAUUSDc`): saldo/equity ditampilkan dalam
cent (USC) dan volume dalam cent lot — 1 cent lot gold = 1 oz =
0.01 lot standar. Jadi `FIXED_LOT=1.00` di akun cent setara 0.01 lot
standar, dan `MAX_LOT` diset 1.00 sebagai pengaman. `CONTRACT_SIZE`
tetap 100: equity dalam USC membuat kerugian per cent lot saat SL
kena = jarak SL (USD/oz) x 100 USC, sehingga mode `LOT_MODE=risk`
tetap benar. Batas rugi harian berbasis % equity juga tetap valid.

## Jalan lokal & test

```bash
pip install -r requirements.txt
python -m unittest discover -s tests -v
MTAPI_KEY=... MTAPI_ACCOUNT_ID=... DRY_RUN=true python -m bot.main
```

## Backtest

Siapkan CSV candle M3 (`time,open,high,low,close,volume`), lalu:

```bash
python -m bot.backtest data/xauusd_m3.csv --spread 0.30 --preset Scalping
```

Asumsi konservatif: entry di open candle berikutnya, SL didahulukan bila
SL dan TP kena di candle yang sama, biaya spread tetap per trade.
Hasil backtest bukan jaminan hasil live — spread gold melebar saat news
dan sesi sepi, dan itu tidak tertangkap model spread tetap.

## Struktur repo

```
bot/
  main.py       loop utama, health endpoint, eksekusi sinyal
  strategy.py   port SmartTrend Pro (AVTE, score, cloud, pullback, TP/SL)
  indicators.py EMA/RMA/RSI/ATR/DMI/Ehlers Super Smoother, resample M1→M3
  broker.py     adapter REST bridge MetaTrader API
  ws_client.py  stream WebSocket quote (pemantauan bid/ask)
  risk.py       sizing lot fixed / % risiko
  state.py      state persisten JSON
  notify.py     notifikasi Telegram opsional
  backtest.py   backtest dari CSV
pine/           kode Pine asli SmartTrend Pro (referensi)
tests/          unit test
railway.toml    konfigurasi deploy Railway
Dockerfile
.env.example    daftar variabel (salin ke Railway Variables)
```

## Variabel lingkungan

Lihat `.env.example` untuk daftar lengkap beserta nilai defaultnya.
Yang paling penting: `MTAPI_KEY`, `MTAPI_ACCOUNT_ID`, `SYMBOL`,
`DRY_RUN`, `PRESET`, `LOT_MODE`/`FIXED_LOT`/`RISK_PERCENT`,
`MAX_DAILY_LOSS_PERCENT`, `MAX_SPREAD`.

## Lisensi & atribusi

Indikator SmartTrend Pro © WillyAlgoTrader, diterbitkan open-source di
TradingView (Mozilla Public License 2.0 secara default untuk script
open-source TradingView). Kode Pine aslinya disertakan apa adanya di
`pine/` dengan header penulisnya. Port Python di `bot/` adalah karya
turunan untuk penggunaan pribadi.
