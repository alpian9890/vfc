# Plan — `vie wd` / `vie withdraw`

Status: Draft v0.1 · Tanggal: 2026-12-25
Command: `vie wd`, `vie withdraw` (alias)
Scope: withdraw token vie ke wallet yang sudah terhubung & terverifikasi.

---

## 1. Tujuan

1. Menampilkan wallet/metode withdraw yang tersedia beserta saldo dan batas minimum.
2. Memvalidasi pilihan wallet, address, amount, dan fee tanpa menyentuh state.
3. Captcha wajib untuk submit, dengan **dua mode**:
   - `manual` (default): pengguna melihat gambar bergrid lalu mengetik koordinat.
   - `codex`: koordinat diminta ke Codex CLI otomatis.
4. Submit hanya terjadi bila `--submit yes` diberikan.
5. Setiap captcha yang diproses disimpan di `~/.viefaucet/logs/diagnostics/`
   dengan timestamp agar bisa direview sebelum submit.

---

## 2. Fakta API (terverifikasi 2026-12-25)

Base `https://viefaucet.com`, Bearer token vie, header `vie-version: 1.1.0`,
`tz`, `Accept: application/json`.

| Endpoint | Metode | Isi |
|---|---|---|
| `/api/withdraw` | GET | `{currencies:[{_id,name,code,provider,price,balance,minAmount,requireMemo,estimatedFee}]}` |
| `/api/withdraw/{methodId}/fee` | GET | Fee jaringan (khusus `ccpayment-direct`) |
| `/api/withdraw/{methodId}` | POST | `{address, amount, captcha, agreeToProcessLater?, memo?}` |
| `/api/withdraw/history` | GET | Riwayat (`items[].status`) |
| `/api/user/address` | GET | Address tersimpan (`verified` boolean) |
| `/api/user/address` | POST | Tambah address (butuh konfirmasi email) |
| `/api/ct` | GET | `{captcha: data-uri JPEG, id, width, height}` |

Konversi: `1` unit koin = `1e5` token. `minAmount` dalam token.

Data akun saat ini: saldo 2071.3 token, USDT FaucetPay `minAmount=500`,
address `trinketrealme@gmail.com` **verified**.

Captcha payload:

```json
{"type":"rocket-captcha","token":"<base64(JSON{x,y,percentX,percentY,id})>","id":"<id>"}
```

`percentX = floor(x/width*100)`, `percentY = floor(y/height*100)`,
token = base64 standar dari JSON urutan `percentX,percentY,id,x,y`.
Tidak ada jawaban = `x=0,y=0`.

---

## 3. UX Command

```
vie wd [opsi]
vie withdraw [opsi]

Opsi:
  --wallet <code>          Kode wallet (usdt, doge, ...). Case-insensitive.
  --provider <name>        Pilih provider bila kode sama lebih dari satu.
  --amount <max|angka>     Jumlah token (default: max = seluruh saldo).
  --submit yes             Benar-benar mengirim withdraw. Tanpa ini = dry-run.
  --solver manual|codex    Sumber koordinat captcha (default: manual).
  --captcha-timeout <dtk>  Batas waktu solver codex (default 120, 10..600).
  --captcha-coords <x,y>   Koordinat manual non-interaktif.
  --captcha none           Kirim x=0,y=0 (tidak ada gambar terbalik).
  --memo <teks>            Wajib bila metode requireMemo.
  --history                Tampilkan riwayat withdraw vie.
  --json                   Output JSON.
  --quiet / --no-spinner   Ikuti opsi jaringan vie yang ada.
```

Contoh:

```
vie wd
vie wd --wallet usdt
vie wd --wallet usdt --amount max
vie wd --wallet usdt --amount max --submit yes
vie wd --wallet usdt --amount max --submit yes --solver codex
vie wd --wallet usdt --amount max --solver codex          # dry-run + review
vie wd --wallet usdt --submit yes --captcha-coords 147,170
```

Aturan:
- Tanpa `--submit yes` (literal) → dry-run; tidak ada POST withdraw.
- `--solver codex` tanpa `--submit` tetap memanggil codex agar pengguna bisa
  menilai akurasi sebelum submit.
- `--captcha-coords` dan `--captcha none` mengalahkan `--solver` (tidak
  memanggil model).
- `--wallet` wajib untuk detail; tanpa itu hanya menampilkan tabel.
- Kode wallet yang punya >1 provider (mis. DOGE) wajib `--provider`, atau
  vie memilih pool terbesar dan mencetak peringatan.

### Output daftar

```
Wallet vie (saldo 2071.3 tokens)
CODE  PROVIDER          MIN     POOL        TOKEN/COIN   ADDRESS
USDT  faucetpay         500     3.8589874   1.012        trinketrealme@gmail.com (verified)
DOGE  faucetpay         500     8.4116414   0.050444     -
PEPE  ccpayment         500     10139.15    0.00000391   -
...
```

### Output detail + dry-run

```
Wallet   : USDT - FaucetPay
Method   : 61fd55b639ae3119185ddaa4
Rate     : 1 token = 0.00098814 USDT (price 1.012)
Address  : trinketrealme@gmail.com (verified)
Amount   : 2071.3 token = 0.020472 USDT
Minimum  : 500 token
Fee      : 0 (pool faucetpay)
Sisa     : 0 token setelah withdraw
Captcha  : diperlukan (solver manual)
Status   : DRY-RUN — tambahkan --submit yes untuk mengirim
```

### Output submit

```
Captcha  : id 6b2e... koordinat 147,170 (solver codex)
Simpan   : ~/.viefaucet/logs/diagnostics/withdraw-20261225T101500Z-sheet.jpg
           ~/.viefaucet/logs/diagnostics/withdraw-20261225T101500Z-marked.jpg
           ~/.viefaucet/logs/diagnostics/withdraw-20261225T101500Z.json
POST /api/withdraw/61fd... 200 0.41s IN ~180 B OUT ~96 B
Status   : request diterima; riwayat: pending
Saldo    : 2071.3 -> 2071.3 (menunggu proses) / -2071.3 bila langsung terpotong
```

---

## 4. Alur Captcha

### 4.1 Umum

1. `GET /api/ct` → simpan `raw` (JPEG) + metadata (`id`, `width`, `height`).
2. Buat `sheet.jpg` = gambar 4× dengan garis grid tiap 50 px dan label
   koordinat asli 0..300 (agar manusia bisa menyebut titik).
3. Dapatkan koordinat dari solver.
4. Buat `marked.jpg` = gambar asli + titik merah di koordinat.
5. Simpan `sheet.jpg`, `marked.jpg`, dan `.json` metadata ke
   `~/.viefaucet/logs/diagnostics/withdraw-<UTC timestamp>-*`.
6. Bila `--submit yes`: bentuk token, POST, laporkan hasil.
7. Captcha ditolak (`403`/`reload:"captcha"`) → ambil `/api/ct` baru, ulangi
   maksimal 3 percobaan, tiap percobaan file baru (timestamp berbeda).

### 4.2 Manual

- Jika `--captcha-coords`/`--captcha none` diberikan → pakai itu.
- Jika tidak dan stdin TTY → tampilkan path `sheet.jpg`, minta:
  ```
  Buka gambar: ~/.viefaucet/logs/diagnostics/withdraw-20261225T101500Z-sheet.jpg
  Ketik koordinat (x,y) pusat gambar terbalik, atau "none":
  Koordinat>
  ```
- Validasi `0 <= x < width`, `0 <= y < height`; selain itu ulangi.
- stdin bukan TTY tanpa koordinat → exit 2 dengan pesan jelas.

### 4.3 Codex

Perintah yang dijalankan (tanpa shell, argumen list):

```
codex --no-daemon exec --dangerously-bypass-approvals-and-sandbox <prompt> -i <sheet.jpg>
```

Prompt (satu pesan, tanpa tool):

> Attached: a JPEG of nine small photos in a 3x3 layout, enlarged 4x with thin
> green gridlines. Green labels are coordinates in the original 300x300 pixel
> space. One photo may be rotated 180 degrees. Reply with exactly two short
> lines: line 1 = `x=<int>,y=<int>` at the center of the rotated photo (or
> `none`), line 2 = one short sentence naming the object. Do not use tools.

Penanganan:
- Binary dicari lewat `shutil.which("codex")`. Bila tidak ada:
  ```
  vie: solver codex tidak tersedia: `codex` tidak ditemukan di PATH.
  Perbaikan:
    1. Pasang Codex CLI lalu login (`codex login`), atau
    2. Jalankan tanpa --solver codex untuk mode manual.
  ```
  exit 14.
- Timeout `--captcha-timeout` (default 120 s). Habis → exit 12 dengan saran
  menaikkan timeout atau memakai manual.
- Parse baris pertama dengan regex `x=(\d+),\s*y=(\d+)` (atau `none`).
  Gagal parse → exit 12, tampilkan 3 baris terakhir output codex (disanitasi).
- Keluaran mentah codex (maks 2 KiB) disimpan di `.json` untuk audit.
- Tidak ada retry otomatis ke model lain.

### 4.4 Penyimpanan

```
~/.viefaucet/logs/diagnostics/
├── withdraw-20261225T101500Z-sheet.jpg
├── withdraw-20261225T101500Z-marked.jpg
└── withdraw-20261225T101500Z.json
```

`.json` berisi: `timestamp`, `method_id`, `code`, `provider`, `amount`,
`address_mask` (disamarkan), `captcha_id`, `width`, `height`, `solver`,
`coords`, `answer_line`, `raw_reply` (disanitasi), `submitted` (bool),
`response_status`. Token captcha dan bearer **tidak** disimpan.

Pruning mengikuti aturan diagnostik yang ada (umur 7 hari / kuota log).

---

## 5. Arsitektur

```
src/vie/
├── adapters/api/withdraw.py     # GET methods/address/history, POST withdraw, GET /api/ct
├── adapters/captcha/            # (baru) gambar + solver
│   ├── images.py                # grid sheet, red dot, encode/decode data-uri
│   └── codex.py                 # subprocess codex + parsing
├── services/withdraw.py         # resolusi wallet, validasi, alur captcha, submit
├── core/models.py               # CommandName.WITHDRAW + model
└── presentation/
    ├── text.py                  # tabel wallet & ringkasan
    └── progress.py              # (pakai yang ada untuk request line)
```

Detail:

- **Gambar** memakai Pillow **hanya jika tersedia**. Bila tidak ada, `sheet.jpg`
  dan `marked.jpg` dilewati, dan koordinat manual tetap bisa (pengguna membuka
  halaman web), tetapi mode codex dinonaktifkan dengan pesan jelas.
  Pillow sudah ada di environment pengguna saat ini; jangan menambah dependency
  wajib ke `pyproject.toml` tanpa keputusan Anda.
- **Subprocess codex** memakai `subprocess.run([...], capture_output=True,
  timeout=...)`, tanpa shell, environment diwarisi.
- **Submit** memakai `PersistentTransport.request("POST", ...)` yang sudah
  method-aware.
- **Address** disamarkan di output (`trin…@gmail.com`), kecuali `--json`
  menyertakan nilai penuh hanya bila `--show-address` diberikan.

---

## 6. Validasi & Error

| Kondisi | Exit | Tindakan |
|---|---|---|
| Belum login | 11 | `vie login` |
| `--wallet` tidak ada di daftar | 2 | tampilkan kode tersedia |
| Kode wallet ambigu tanpa `--provider` | 2 | tampilkan daftar provider |
| Address belum ada | 11 | arahkan tambah address di web |
| Address belum verified | 11 | arahkan konfirmasi email |
| `requireMemo` tanpa `--memo` | 2 | minta memo |
| `amount > saldo` | 2 | tampilkan saldo |
| `amount < minAmount` | 2 | tampilkan minimum |
| Amount bukan angka/max | 2 | pesan format |
| `--submit` bukan `yes` | 2 | pesan bahwa harus literal yes |
| Captcha tidak ada (403) | 12 | ambil baru, maks 3x |
| Codex tidak terpasang | 14 | pesan perbaikan |
| Codex timeout/parse gagal | 12 | saran manual/timeout |
| Fee endpoint 400 | — | lanjut tanpa fee, catat warning |
| Sukses | 0 | tampilkan status + sisa saldo |
| Jaringan/5xx | 10 | retry 2x lalu berhenti |

---

## 7. Checkpoint

### W0 — Plan (selesai)
- [x] Analisis endpoint & captcha.
- [x] Verifikasi data akun (USDT address verified).
- [x] Keputusan dual solver (manual/codex) + artefak diagnostic.

### W1 — Adapter read-only (selesai)
- [x] `WithdrawClient`: methods, address, history, fee.
- [x] Model `WithdrawMethod`, `WithdrawAddress`.
- [x] Test parsing dengan fixture JSON nyata (disanitasi).

### W2 — Tabel & detail wallet (selesai)
- [x] `vie wd` menampilkan tabel (code, provider, min, pool, rate, address).
- [x] `--wallet` menampilkan detail + perhitungan amount.
- [x] Masking address di output teks.

### W3 — Validasi & dry-run (selesai)
- [x] Resolusi wallet/ provider, amount max/angka, min, saldo.
- [x] `--submit yes` gate; tanpa itu dry-run tanpa POST.
- [x] `--history` dan `--json`.

### W4 — Captcha manual (selesai)
- [x] `GET /api/ct`, simpan raw + sheet bergrid + json (timestamp).
- [x] Prompt koordinat, `--captcha-coords`, `--captcha none`.
- [x] Marked image + validasi rentang koordinat.

### W5 — Captcha via codex (selesai)
- [x] Deteksi `codex` di PATH, pesan jelas bila tidak ada (exit 14).
- [x] Jalankan subprocess tanpa shell, timeout configurable.
- [x] Parse `x,y` + objek, simpan raw reply tersanitasi.
- [x] Test dengan fake `codex` script (bukan model asli).

### W6 — Submit & verifikasi (selesai)
- [x] Bentuk token captcha, POST withdraw.
- [x] Tangani 403/reload dengan captcha baru (maks 3).
- [x] Baca ulang history untuk konfirmasi status.
- [x] Tampilkan sisa saldo sebelum/sesudah.

### W7 — Hardening
- [ ] Redaksi token/address di log; artefak 0600.
- [ ] Pruning mengikuti aturan diagnostik.
- [ ] README + `--help`, test E2E dengan amount 500 (minimal).
- [ ] `pytest` penuh hijau.

---

## 8. Risiko

| Risiko | Mitigasi |
|---|---|
| Captcha berubah bentuk | Grid + koordinat relatif (percent) tetap dipakai; test manual |
| Model salah titik | Dry-run default; `marked.jpg` untuk verifikasi; max 3 percobaan |
| Codex mahal | Opt-in eksplisit; timeout; tidak ada retry otomatis |
| Codex tidak terpasang | Deteksi dini, exit 14, pesan perbaikan |
| Pillow tidak ada | Mode codex mati, manual tetap jalan; pesan jelas |
| Withdraw terkirim tak sengaja | Wajib `--submit yes` literal + dry-run default |
| Fee endpoint 400 | Lanjut tanpa fee |
| Address bocor di log | Masking + artefak 0600 |

---

## 9. Definition of Done

- `vie wd` menampilkan wallet dan mendukung `--wallet`, `--amount`, `--history`.
- Dry-run tidak pernah POST.
- `--submit yes` mengirim withdraw dengan captcha manual atau codex.
- Codex tidak terpasang → pesan jelas (exit 14), tanpa fallback diam-diam.
- Setiap captcha menghasilkan `sheet.jpg`, `marked.jpg`, dan `.json` bertimestamp
  di `~/.viefaucet/logs/diagnostics/`.
- Tidak ada token/bearer/captcha-token yang tersimpan atau tercetak.
- Test unit/integration hijau; E2E withdraw minimum berhasil.
