# Plan — `vie start --youtube-views`

Status: Draft v0.1 · Tanggal: 2026-12-25
Command: `vie start --youtube-views`
Referensi UI: `/root/seofast-referer/src/seofast` (hanya dibaca, tidak diubah)
Scope: **hanya task YouTube views** (`type=ads`). Subscribe/like di luar scope.

---

## 1. Tujuan

Menjalankan task YouTube views dari halaman
`https://viefaucet.com/app/offerwall/youtube-wall` secara terus-menerus
(loop) sampai daftar task habis atau pengguna menekan CTRL+C.

Per task:

1. Ambil task `type=ads`.
2. `start` task → dapat `attemptId`, `url` landing, `videoId`, `duration`, token.
3. **Touch** URL landing lewat HTTP GET (tanpa browser).
4. Jalankan timer selama `duration` detik dengan progress bar.
5. `timer-status` (`action=complete`, `watchedTime=duration`).
6. `complete` → dapat `earned`.
7. Ulangi dari langkah 1.

Setiap request ke server ditampilkan di terminal beserta elapsed time dan
estimasi data IN/OUT. Timer ditampilkan sebagai progress bar.

---

## 2. Fakta API (terverifikasi 2026-12-25)

### 2.1 Rantai viefaucet → Aviso

```
GET  /api/offerwall/aviso-user-signature        (Bearer viefaucet)
     -> {"signature":"<64 hex>"}

iframe: https://viecash.io/offerwall/aviso/index.html
        ?userHash=sha256(email)&userId=<vie user id>&signature=<sig>
        &ptcOnly=true&apiKey=ak_...
```

- `userHash` = `sha256(email.lower().strip())`.
- Widget memetakan `youtube:views` → `ads`
  (`[["youtube:views","ads"],["youtube:subscriptions","sub"],["youtube:likes","like"]]`).
- `userId` dan `userSig` wajib dikirim saat `start`; tanpa itu
  `403 {"code":"identity_signature_required"}`.

### 2.2 Endpoint Aviso (`https://aviso.bz/api/v1`)

Header wajib semua request:

```
X-API-Key: ak_4478389f05751e426b10de293b4499894d3f707d
Accept-Language: en
Origin: https://viecash.io
Referer: https://viecash.io/
User-Agent: <UA efektif vie>
```

| Endpoint | Metode | Body/Query | Response penting |
|---|---|---|---|
| `/youtube/tasks/identify` | POST | `{email\|hash, ip:null, userAgent, fingerprint:null}` | `{id, email, hash, youtube}` |
| `/youtube/tasks/available` | GET | `email\|hash`, `type=ads`, `platform` | `{ads:[...], currency, currencySymbol, currencyPrecision, vpn, ip}` |
| `/youtube/tasks/counters` | GET | `email\|hash`, `platform` | `{counters:{ads,like,sub}, ip}` |
| `/youtube/tasks/start` | POST | `{taskId, email\|hash, type:"ads", platform, userId, userSig}` | `{reportId, campaignId, attemptId, videoId, url, name, duration, success, amount}` |
| `/youtube/tasks/timer-status` | POST | `{attemptId, action:"complete", watchedTime}` + `X-Attempt-Token` | `{status:"good"\|"bad", verified, watchedTime, requiredTime}` |
| `/youtube/tasks/complete` | POST | `{attemptId}` + `X-Attempt-Token` | `{attemptId, taskType:"youtube.view", earned, currency...}` |
| `/youtube/tasks/cancel` | POST | `{email\|hash, taskId}` | 200 kosong |
| `/youtube/tasks/hide` | POST | `{taskId, type:"ads", email\|hash}` | 200 kosong |

Catatan hasil uji:

- Task `ads` saat ini: `duration=1`, `sourceTraffic="blogspot"`,
  `amount` 18.5–20.4 tokens, `url=null` di daftar (URL hanya dari `start`).
- `start` mengembalikan URL landing
  `https://playviewvideo.blogspot.com?video_id=...&timer=1&report_id=...
   &task_id=...&partner_user_id=...&token=<hex>`.
- `attemptId` di body `start` = `report_id` di URL; `token` di URL dipakai
  sebagai header `X-Attempt-Token` untuk `timer-status` dan `complete`.
- `start` pada task yang masih in-progress mengembalikan `attemptId` yang sama
  dengan token baru (resume), bukan attempt baru.
- `timer-status` bisa mengembalikan `verified:false` (`status:"bad"`) jika
  `watchedTime` salah; `complete` tetap bisa membayar. Tetap kirim
  `watchedTime` yang benar, dan catat warning bila `verified:false`.
- Setelah kuota harian habis, `available?type=ads` tidak lagi punya key `ads`
  (hanya currency/ip). Ini **bukan error**.
- `counters.ads` turun sesuai task yang selesai; reset harian 21:00 UTC,
  task baru muncul tiap 30–60 menit.
- Reward Aviso masuk ke viefaucet sebagai `provider:"YoutubeWall"` status
  `approved` pada `GET /api/offerwall/history`.

### 2.3 Endpoint viefaucet untuk verifikasi akhir

| Endpoint | Kegunaan |
|---|---|
| `GET /api/user/me` | Balance sebelum/sesudah loop |
| `GET /api/offerwall/history?page=1&limit=N` | Konfirmasi entri `YoutubeWall` |
| `GET /api/offerwall/aviso-user-signature` | Signature untuk `start` |

Token/sesi: `~/.viefaucet/session.json` (`access_token`). Identitas:
`identity.user_id`, `identity.email`, `identity.username`.

---

## 3. UX Command

```
vie start --youtube-views [opsi]

Opsi:
  --limit <n>             Maksimum task sukses (0 = tanpa batas; default 0)
  --max-rounds <n>        Maksimum putaran ambil-daftar (0 = tanpa batas)
  --delay <detik>         Jeda antar task (default: config 2)
  --wait-refresh <detik>  Saat daftar kosong, tunggu lalu cek ulang
                          (0 = langsung selesai; default 0)
  --no-touch              Lewati GET landing (tidak disarankan)
  --no-balance            Jangan ambil balance viefaucet sebelum/sesudah
  --dry-run               Hanya tampilkan task yang tersedia
  --request-timeout <dtk> Timeout per request (default: config 30)
  --json                  Event JSON Lines
  --quiet                 Sembunyikan progres/ringkasan HTTP
  --no-spinner            Tanpa animasi spinner
  --ipv4 / --ipv6         Preferensi keluarga alamat (mengikuti API vie)
```

`vie start` tanpa `--youtube-views` → exit 2 dengan pesan bahwa saat ini hanya
mode `--youtube-views` yang tersedia.

---

## 4. Alur Runtime

```
1. Muat config + session. Tanpa sesi -> exit 11 ("jalankan vie login").
2. GET /api/offerwall/aviso-user-signature  (simpan signature + waktu)
3. POST /youtube/tasks/identify              (email) -> hash
4. GET  /youtube/tasks/counters              (tampilkan sisa kuota)
5. Loop:
   a. GET /youtube/tasks/available?type=ads
      - tidak ada key "ads" / array kosong -> daftar habis
      - filter: inProgress=false, id belum ada di set "dicoba"
      - jika semua inProgress -> coba resume task inProgress (start ulang)
   b. POST /youtube/tasks/start
      - 403 identity_signature_required -> refresh signature, retry sekali
      - 403 limit_reached / user_banned -> stop dengan pesan jelas
   c. GET landing url (touch) kecuali --no-touch
      - non-2xx -> warning, lanjut
   d. Timer progress selama duration detik
   e. POST timer-status (complete, watchedTime=duration)
   f. POST complete -> earned
   g. Tampilkan hasil; delay; ulangi
6. Ringkasan; exit 0 (termasuk CTRL+C), kecuali error fatal.
```

Aturan penting:

- `duration` dari `start` (bukan dari daftar) karena bisa berbeda.
- `watchedTime = duration`; timer tidak boleh selesai lebih cepat.
- Timer tetap berjalan walau terminal tidak fokus (tidak perlu visibility).
- Token `X-Attempt-Token` hanya untuk `timer-status` dan `complete`; request
  lain tetap memakai `X-API-Key`.
- `identify` cukup sekali per run; ulangi bila server menolak identitas.
- Signature viefaucet di-refresh bila `start` mengembalikan 403
  `identity_signature_required`, atau bila umur signature > 10 menit.
- `--dry-run` hanya memanggil `identify`, `counters`, `available`; tidak
  `start`.
- CTRL+C pertama: hentikan loop dengan rapi (task yang sedang berjalan
  dibiarkan; tidak dipaksa `cancel`), tampilkan ringkasan, exit 0.
- CTRL+C kedua saat ringkasan: exit 130.

---

## 5. Tampilan Terminal

Mengikuti gaya `seofast` (indentasi, tag `[i]`/`[!]`/`[X]`, `✔`/`✘`) tetapi
memakai istilah vie.

### 5.1 Request line (setiap HTTP)

Format satu baris setelah request selesai:

```
POST /youtube/tasks/start 200 0.84s IN ~1.2 KiB OUT ~412 B [IPv6, new, attempt 1]
GET  https://playviewvideo.blogspot.com/... 200 0.61s IN ~38.4 KiB OUT ~286 B
```

- `elapsed` = durasi request (detik, 2 desimal).
- `IN`/`OUT` = estimasi byte dari `NetworkUsage` (body + header).
- `[family, connection, attempt]` mengikuti `HttpProgress` vie yang sudah ada.
- Saat request berjalan, spinner menampilkan path + elapsed berjalan + IN/OUT
  sementara (sudah ada di `presentation/progress.py`; perlu generalisasi
  method GET/POST).

### 5.2 Task header + timer

```
[i] Sesi: trinket <trinketrealme@gmail.com> | kuota ads: 235
[i] Mulai loop YouTube views. Tekan CTRL+C untuk berhenti.

[1/∞] YT/VIEW · duration 1s · +18.5 tokens
      video_id: W8iKLLpFGUU
      url: https://playviewvideo.blogspot.com?video_id=...
      GET  https://playviewvideo.blogspot.com/... 200 0.61s IN ~38.4 KiB OUT ~286 B
      ████████████████████████ 100%    0s
      POST /youtube/tasks/timer-status 200 0.42s IN ~96 B OUT ~180 B
      POST /youtube/tasks/complete 200 0.55s IN ~128 B OUT ~210 B
      ✔ paid · +18.5 tokens · saldo vie: 444.4
```

Progress bar:

- Lebar 24 blok (`█`/`░`), persen, sisa detik.
- Render 1 detik sekali di stdout dengan `\r\033[2K`.
- Jika stdout bukan TTY: cetak satu baris per 25% (`25%`, `50%`, `75%`, `100%`).
- Saat timer berjalan tidak ada request, sehingga tidak bertabrakan dengan
  spinner HTTP.

### 5.3 Saat daftar habis

```
[i] Tidak ada task views tersedia saat ini.
    counters: ads=0 like=25 sub=7
    Task baru biasanya muncul tiap 30–60 menit; reset harian 21:00 UTC.
    Gunakan --wait-refresh <detik> untuk menunggu otomatis.
```

### 5.4 Ringkasan

```
=== Ringkasan ===
  berhasil : 12
  gagal    : 1
  total    : 13
  earned   : +222.0 tokens (Aviso)
  saldo    : 444.4 -> 666.4 (+222.0)
  durasi   : 3m 42s
  data     : 41 request | IN ~0.9 MiB OUT ~24 KiB
```

### 5.5 JSON Lines

Satu objek per baris:

```json
{"event":"request","method":"POST","path":"/youtube/tasks/start","status":200,"elapsed_s":0.84,"in":1229,"out":412,"attempt":1,"family":"IPv6","connection":"new"}
{"event":"task_started","task_id":8438356,"attempt_id":63853219,"video_id":"W8iKLLpFGUU","duration":1,"amount":18.5}
{"event":"timer","elapsed":1,"total":1}
{"event":"task_completed","task_id":8438356,"earned":18.5,"timer_verified":true}
{"event":"task_failed","task_id":8438356,"reason":"..."}
{"event":"summary","ok":12,"failed":1,"earned":222.0,"balance_before":444.4,"balance_after":666.4,"requests":41,"bytes_in":943718,"bytes_out":24576}
```

Tidak ada token, signature, email lengkap, atau isi body di JSON.

---

## 6. Arsitektur Implementasi (mengikuti `src/vie` yang ada)

```
src/vie/
├── adapters/
│   ├── api/
│   │   ├── aviso.py            # klien Aviso (identify/available/start/...)
│   │   └── transport.py        # generalisasi fetch -> request(method,...)
│   └── storage/config.py       # tambah [youtube_views]
├── core/
│   ├── models.py               # CommandName.START + model task/attempt
│   └── telemetry.py            # RequestMetric.method sudah ada; pastikan dipakai
├── services/
│   ├── commands.py             # dispatch START
│   └── youtube_views.py        # orkestrasi loop
└── presentation/
    ├── progress.py             # method-aware + TaskCountdown + summary
    ├── text.py                 # render hasil START
    └── json.py                 # event JSON Lines
```

### 6.1 `adapters/api/aviso.py`

- `AvisoClient(config, session, usage, signature_provider)`.
- Origin tetap `https://aviso.bz`, path divalidasi (`/api/v1/...`, tanpa query
  liar). Query dibangun dengan `urllib.parse.urlencode`.
- Memakai `NetworkUsage` + `RequestMetric` yang sama agar IN/OUT dan elapsed
  tercatat seragam dengan request viefaucet.
- Metode: `identify`, `available`, `counters`, `start`, `timer_status`,
  `complete`, `cancel`, `hide`.
- Body dibatasi (`max_response_bytes`), JSON di-parse aman; bentuk tak dikenal
  → `AppError("aviso_contract", ..., ExitCode.API_CONTRACT)`.
- URL landing dari `start` divalidasi: scheme `http/https`, host tidak boleh
  loopback/private, tidak membawa kredensial. Touch memakai request terpisah
  (bukan `AvisoClient`) tetapi tetap tercatat di `NetworkUsage`.

### 6.2 `adapters/api/transport.py`

Saat ini `PersistentTransport.fetch` hardcode `GET`. Perlu:

- `request(method, path, headers, body=None, stop=..., metric=...)`.
- `fetch(...)` menjadi wrapper `request("GET", ...)` agar kode lama aman.
- `Content-Length`, body bytes dihitung ke `bytes_sent`.
- `HttpProgress` memakai `metric.method` untuk label.

### 6.3 `core/models.py`

- `CommandName.START = "start"`.
- `YoutubeViewTask`: `id`, `amount`, `duration`, `source_traffic`,
  `in_progress`, `seconds_left`.
- `YoutubeViewAttempt`: `task_id`, `attempt_id`, `video_id`, `url`, `token`,
  `duration`, `amount`.
- `YoutubeViewResult`: `ok`, `earned`, `timer_verified`, `reason`.

### 6.4 `services/youtube_views.py`

Fungsi utama `run_youtube_views(request, runtime) -> CommandResult`:

- Memuat config/session; fail fast bila belum login.
- Menyimpan `seen: set[int]`, `done`, `failed`, `earned`.
- Mengelola refresh signature (`signature_at` + 10 menit).
- Menangani `limit_reached`, `user_banned`, `429`, `5xx`, timeout.
- Menghentikan loop saat:
  - `--limit` tercapai,
  - daftar kosong dan `--wait-refresh=0`,
  - `--max-rounds` tercapai,
  - CTRL+C,
  - error fatal (auth/config).
- Mengembalikan `CommandResult` dengan data ringkasan dan `warnings`.

### 6.5 `presentation/progress.py`

- `HttpProgress`:
  - gunakan `row["method"]` (GET/POST),
  - tampilkan `elapsed_s`, `IN`, `OUT`,
  - tetap di stderr, satu baris final per request.
- `TaskCountdown(total_seconds, indent)`:
  - bar 24 blok, persen, sisa detik,
  - `\r\033[2K` saat TTY; fallback per 25% saat non-TTY,
  - bisa dihentikan dengan CTRL+C tanpa meninggalkan bar di layar.
- `format_summary(...)` untuk blok ringkasan.

### 6.6 Config baru

`DEFAULT_TOML` dan `Config` (field ditambahkan di akhir agar posisi lama tidak
bergeser):

```toml
[youtube_views]
delay = 2
max_rounds = 0
touch = true
request_timeout = 30
wait_refresh = 0
platform = ""            # kosong = turunkan dari UA
aviso_api_key = "ak_4478389f05751e426b10de293b4499894d3f707d"
```

Validasi: `delay` 0..300, `request_timeout` 5..120, `wait_refresh` 0..3600,
`max_rounds` 0..10000; `aviso_api_key` harus diawali `ak_` dan panjang wajar.
`--flag` menang atas config.

---

## 7. Penanganan Error

| Kondisi | Perilaku | Exit |
|---|---|---|
| Belum login / token 401 | Pesan `jalankan vie login` | 11 |
| Signature 403 `identity_signature_required` | Refresh signature, retry 1x; gagal → stop | 11/10 |
| `limit_reached` | Stop loop, tampilkan sisa counters | 0 |
| `user_banned` | Stop, tampilkan pesan server | 11 |
| `available` tanpa key `ads` | Anggap kosong, bukan error | 0 |
| 429 / 5xx | Backoff 2x, lalu stop dengan pesan | 10 |
| Timeout / jaringan putus | Retry sekali per request; gagal → stop | 10 |
| Bentuk JSON tak dikenal | Stop, sesi dipertahankan | 17 |
| `timer-status` `verified:false` | Warning, tetap `complete` sekali | 0 |
| `complete` `task_already_processed` | Hitung sukses tanpa nominal | 0 |
| CTRL+C | Stop rapi + ringkasan | 0 |
| CTRL+C saat ringkasan | Abort | 130 |

Tidak ada retry agresif: maksimum 2 percobaan per request, backoff 1s/2s.

---

## 8. Checkpoint Pengerjaan

### T0 — Plan (selesai)
- [x] Analisa endpoint & alur.
- [x] Verifikasi end-to-end dengan akun nyata.
- Acceptance: plan ini disetujui.

### T1 — Transport & telemetry
- [ ] `PersistentTransport.request(method, path, headers, body)` + wrapper GET.
- [ ] `RequestMetric.method` dipakai di `HttpProgress` (spinner & final line).
- [ ] Hitung `bytes_sent` termasuk body.
- [ ] Test: GET tetap sama; POST mengirim body & Content-Length; IN/OUT wajar.
- Acceptance: `vie dashboard` tidak berubah; mock POST tercatat dengan method.

### T2 — Klien Aviso
- [ ] `AvisoClient` + semua metode.
- [ ] Parsing aman, validasi origin/path, token extraction dari URL start.
- [ ] Fixture test dengan response nyata (disanitasi).
- Acceptance: unit test identify/available/start/timer/complete hijau.

### T3 — Model, config, command wiring
- [ ] `CommandName.START`, parser `vie start --youtube-views` + opsi.
- [ ] `[youtube_views]` di config + validasi.
- [ ] Dispatch di `services/commands.py`.
- [ ] `vie start` tanpa flag → exit 2.
- Acceptance: `vie start --help` benar; config invalid ditolak.

### T4 — Loop inti
- [ ] Identify → counters → loop available/start/touch/timer/complete.
- [ ] Resume task `inProgress`, dedupe `seen`.
- [ ] Refresh signature, backoff, penanganan limit/banned/kosong.
- [ ] `--dry-run`, `--limit`, `--max-rounds`, `--delay`.
- Acceptance: `--dry-run` menampilkan task; `--limit 2` menyelesaikan 2 task
  nyata dan saldo vie naik.

### T5 — Tampilan terminal
- [ ] Request line method + elapsed + IN/OUT.
- [ ] Task header, video_id, url.
- [ ] Progress bar timer (TTY & non-TTY).
- [ ] Ringkasan + `--quiet`/`--no-spinner`.
- [ ] JSON Lines.
- Acceptance: tidak ada bar tertinggal; CTRL+C rapi; output non-TTY tetap
  terbaca.

### T6 — Sentuhan akhir
- [ ] Balance vie sebelum/sesudah (kecuali `--no-balance`).
- [ ] Konfirmasi history `YoutubeWall` (opsional, 1 request).
- [ ] Logging `INFO` per task + `DEBUG` payload ter-redaksi.
- [ ] README bagian `vie start --youtube-views`.
- Acceptance: ringkasan cocok dengan history; tidak ada token/signature di log.

### T7 — E2E & regresi
- [ ] `pytest` penuh + test baru.
- [ ] E2E: `--dry-run`, `--limit 1`, `--limit 5`, CTRL+C di tengah timer,
      daftar kosong, signature kedaluwarsa (simulasi).
- [ ] Pastikan `vie login`, `dashboard`, `doctor`, `log`, `env` tidak berubah.
- Acceptance: semua hijau; saldo vie bertambah sesuai earned.

---

## 9. Risiko & Mitigasi

| Risiko | Dampak | Mitigasi |
|---|---|---|
| Aviso mengubah API/payload | Loop berhenti | Contract error 17, fixture test, pesan jelas |
| Signature kedaluwarsa saat loop | `start` 403 | Refresh otomatis + retry 1x |
| Kuota habis tanpa pesan | Loop sia-sia | Deteksi key `ads` hilang; stop + info refresh |
| Timer diverifikasi `false` | Warning | Kirim `watchedTime` benar; catat warning |
| Touch landing lambat/berat | Waktu & data boros | Batasi response 256 KiB, timeout request, `--no-touch` |
| Rate limit Aviso | 429 | Backoff 2x lalu stop; delay default 2s |
| Task `inProgress` tertinggal | Macet | Resume via `start` task yang sama |
| UA Android + `platform` aneh | Ditolak | Platform dari config/UA; sudah diuji tidak berpengaruh |
| CTRL+C saat request | Bar tertinggal | Handler menutup bar dan spinner |
| Token/signature bocor ke log | Keamanan | Redaksi; JSON tanpa rahasia |

---

## 10. Definition of Done

- `vie start --youtube-views` mengerjakan task `ads` berulang sampai habis
  atau CTRL+C.
- Setiap request menampilkan method, status, elapsed, IN/OUT.
- Timer tampil sebagai progress bar dan tidak pernah selesai lebih cepat.
- Task yang selesai menambah saldo viefaucet (terlihat di ringkasan/history).
- Tidak ada browser, tidak ada dependency pihak ketiga baru.
- `--dry-run`, `--limit`, `--json`, `--quiet` berfungsi.
- Exit code sesuai tabel; CTRL+C menghasilkan ringkasan dan exit 0.
