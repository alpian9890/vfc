# PRD — viefaucet-cli

- Status: Draft v0.8 — desain direvisi, menunggu validasi teknis
- Tanggal revisi: 2026-12-24
- Repo: `https://github.com/alpian9890/vfc` · branch `main`
- Executable: `vie` · paket Python: `vie`
- Target MVP: Ubuntu 24.04 LTS amd64 dan arm64, seluruh alur melalui CLI
- Distribusi: satu executable CLI per arsitektur, dibangun native di GitHub Actions

---

## 1. Tujuan, keputusan, dan batas MVP

`viefaucet-cli` menyediakan akses akun dan dashboard Vie Faucet dari terminal.
Prioritas produk adalah ringan, cepat, mudah didiagnosis, dan dapat dijalankan
di server Linux tanpa desktop. Browser hanya hidup ketika diperlukan untuk
login; pembacaan dashboard selanjutnya memakai HTTP client.

### 1.1 Keputusan v0.8

| Area | Keputusan |
|---|---|
| Platform | Ubuntu 24.04 LTS amd64 dan arm64 sebagai baseline pengujian |
| Android | Termux, PRoot, dan binary Android di luar cakupan MVP |
| Antarmuka | CLI; login headless; tanpa prasyarat XFCE, desktop, VNC, atau display server |
| Python | Python 3.12 sebagai baseline source dan build; patch version dikunci setelah validasi |
| Dependency | Stdlib diprioritaskan, bukan aturan mutlak; tambahan harus mempunyai manfaat terukur |
| Login | Adapter memakai SDK Python resmi `cloakbrowser` sebagai antarmuka langsung |
| Playwright | Dependency transitif SDK; bukan integrasi browser kedua dalam layanan aplikasi |
| HTTP dashboard | Stdlib `http.client`/`ssl`, koneksi persisten, IPv4-first/fallback IPv6, gzip/deflate, progres dan metrik transfer |
| Konfigurasi | `tomllib` untuk baca, `tomlkit` untuk perubahan yang mempertahankan isi konfigurasi |
| Packaging | Nuitka onefile; runtime Python dan kebutuhan SDK/driver yang diperlukan dibundel |
| Browser | CloakBrowser merupakan instalasi eksternal dari kanal resmi vendor |
| Install source | Development memakai editable install; installer source sistem ditunda ke P2 |
| Logging | INFO default, DEBUG opt-in; rotasi 2 MiB, kuota default 64 MiB |
| Kesiapan | Desain siap direview; kelayakan login dan packaging belum dianggap terbukti |

"Ringan" dinilai dari ukuran unduhan dan instalasi, waktu startup, RSS, serta
proses yang tetap hidup setelah command selesai. Jumlah library bukan satu-satunya
ukuran. Lazy import membantu startup Python, tetapi tidak menghilangkan biaya
ekstraksi payload onefile; keduanya harus diukur.

### 1.2 Command MVP

| Command | Fungsi |
|---|---|
| `vie install` | Memasang executable dan menyiapkan state; menyediakan provisioning browser yang eksplisit |
| `vie uninstall` | Menghapus instalasi yang dikenali dan, setelah konfirmasi, state user terkait |
| `vie login` | Login akun pengguna melalui CloakBrowser headless, termasuk input/verifikasi melalui terminal |
| `vie useragent` | Melihat atau mengubah kebijakan UA HTTP dan browser login |
| `vie dashboard` | Menampilkan profil dan ringkasan akun melalui HTTP |
| `vie log` | Membaca log terbatas, termasuk mode follow |
| `vie doctor` | Memeriksa runtime, konfigurasi, sesi, dan kesiapan browser |
| `vie env` | Menampilkan status environment dengan nilai tersamarkan |

`--help` dan `--version` tersedia di tingkat utama. MVP tidak mencakup pengerjaan
faucet/PTC/task, klaim reward, withdrawal, pembuatan akun otomatis, penjadwalan,
multi-account, penyimpanan TOTP secret, atau mekanisme pemecahan CAPTCHA.
Persetujuan dan pemeriksaan keamanan akun tetap melibatkan pemilik akun.

### 1.3 Arti single binary

- Rilis menyediakan `vie-amd64` dan `vie-arm64`; masing-masing satu executable.
- Mesin target tidak perlu memasang Python, pip, virtualenv, atau Node.js secara
  terpisah untuk menjalankan executable rilis. Pembuktian driver SDK yang ikut
  dibundel merupakan syarat C1, bukan asumsi keberhasilan Nuitka.
- Single binary adalah bentuk distribusi CLI, bukan janji satu proses, binary
  statis, atau tanpa shared library OS. Login menjalankan driver dan browser.
- Binary browser tidak dimasukkan ke executable atau asset rilis `vie`.
- Browser dan shared library Linux yang diperlukannya disiapkan terpisah.
  Headless tetap dapat membutuhkan library grafis, font, NSS, dan CA certificates;
  keberadaan library tersebut tidak berarti harus memasang desktop.
- Onefile dapat mengekstrak runtime ke cache privat yang writable dan executable.
  Ukuran cache, permission, cleanup, dan cold/warm startup harus diuji.

## 2. Riset, bukti, dan asumsi

### 2.1 Hasil pemeriksaan CloakBrowser

Sumber resmi diperiksa pada 2026-12-24. Hasil di bawah adalah pemeriksaan
dokumentasi dan manifest, bukan hasil uji login atau benchmark proyek `vie`.

| Temuan | Dasar dan implikasi |
|---|---|
| Vendor menyediakan headless serta Linux x64/ARM64 | Cocok menjadi kandidat browser server tanpa desktop; dukungan proyek tetap dibuktikan pada dua target MVP [R1], [R2] |
| Vendor mengklaim perubahan Chromium pada level C++ mengurangi sinyal otomasi | Dicatat sebagai klaim vendor; bukan jaminan penerimaan Google atau Vie Faucet [R1] |
| Dokumentasi mengakui sebagian situs masih mendeteksi headless | Keberhasilan deteksi umum tidak dijadikan acceptance login; kegagalan tidak otomatis memicu pemasangan GUI [R2] |
| SDK Python bergantung pada `playwright`, `httpx`, dan `cryptography` | SDK bukan implementasi bebas Playwright; dependency transitif dan driver perlu masuk evaluasi packaging [R3] |
| Browser SDK berbeda dari stock Chromium Playwright | Tidak merencanakan unduhan stock Chromium tambahan [R2] |
| Launch versi terkini memerlukan key, termasuk key gratis | Key menjadi prasyarat login pada versi tersebut; status key tidak disimpulkan dari file yang sekadar terisi [R2] |
| Wrapper dan compiled browser mempunyai lisensi berbeda | Distribusi CLI menyertakan attribution dependency; browser tetap diperoleh user dari kanal resmi [R3], [R4] |

Ketentuan paket, entitlement, dan versi browser dapat berubah. Catat versi wrapper,
Playwright, driver, browser, arsitektur, dan tanggal pengujian pada laporan C1/C2.
Jika informasi halaman produk berbeda dengan ketentuan versi yang dipakai,
selesaikan perbedaannya sebelum menetapkan prosedur distribusi. PRD tidak
menetapkan biaya vendor sebagai konstanta.

### 2.2 Status analisis Vie Faucet

Informasi endpoint berikut berasal dari analisis frontend dalam PRD v0.7.
Revisi dokumen ini tidak menjalankan login, mendaftarkan akun, atau memverifikasi
ulang kontrak API produksi.

| Informasi | Status |
|---|---|
| Frontend Vue SPA dan base URL `https://viefaucet.com` | Catatan analisis sebelumnya |
| Header `vie-version: 1.1.0`, Bearer, `tz`, dan header auth `token` | Kandidat kontrak; validasi kembali saat integrasi |
| Callback Google ditangani SPA Vie Faucet | Terlihat dalam analisis sebelumnya; alur lengkap belum dibuktikan |
| Halaman Google dapat dimuat headless | Laporan uji sebelumnya; bukan bukti login selesai |
| Token browser dapat dipakai HTTP client terpisah | Belum dibuktikan |
| Schema response dashboard dan satuan expiry | Belum dibuktikan dengan fixture autentikasi |
| Login pertama otomatis membuat akun Vie Faucet | Asumsi lama; bukan fitur atau acceptance MVP |

### 2.3 Kandidat alur autentikasi

1. Layanan Vie Faucet memulai login Google dan menyediakan redirect OAuth.
   Catatan endpoint: `GET /api/auth/login/google?redirectTo=<path>`.
2. Pemilik akun melakukan autentikasi dan memberikan persetujuan. Adapter
   headless menerjemahkan kebutuhan input/verifikasi ke terminal jika didukung.
3. Callback kembali ke origin Vie Faucet. Catatan path:
   `/login/callback/google`.
4. SPA menuntaskan pertukaran code ke backendnya. Catatan endpoint:
   `POST /api/auth/login/google`.
5. Catatan key SPA adalah `localStorage.auth_token`,
   `localStorage.auth_token_expired_at`, dan `localStorage.userDetails`.
6. Kandidat sesi baru diuji melalui `GET /api/user/me` dari HTTP client CLI.
   Sesi hanya dipublikasikan setelah pemeriksaan berhasil.

Pertukaran code tetap menjadi tanggung jawab layanan dan SPA. CLI tidak
membutuhkan Google client secret dan tidak membangun OAuth client sendiri untuk
menggantikan client milik Vie Faucet. Cookie, redirect, dan state dalam proses
awal harus tetap berada dalam konteks browser yang benar; pengambilan URL melalui
HTTP client terpisah belum boleh dianggap ekuivalen.

Alur ini bergantung pada dukungan dan kebijakan penyedia autentikasi [R10].
Jika autentikasi ditolak, program berhenti dengan diagnosis dan mempertahankan
sesi/profil yang masih berguna. Perubahan yang bertujuan melewati penolakan
keamanan, penyamaran tambahan, dan retry agresif tidak menjadi solusi dalam MVP.

### 2.4 Kandidat endpoint dashboard

| Endpoint | Kegunaan | Peran |
|---|---|---|
| `GET /api/user/me` | Identitas, saldo, currencies, payment methods | Wajib untuk validasi akun |
| `GET /api/user/stats` | Statistik akun/challenge | Pelengkap |
| `GET /api/faucet/info` | Informasi reward/timer | Pelengkap |
| `GET /api/home` | Statistik publik | Pelengkap |

C2 menghasilkan fixture yang dibersihkan dari rahasia, tipe field, field wajib
dan opsional, satuan uang, serta format expiry. Field opsional hilang menjadi
`n/a`; response yang tidak lagi memuat identitas wajib menjadi error kontrak,
bukan dashboard sukses yang seluruhnya `n/a`.

## 3. Arsitektur dan struktur proyek

### 3.1 Batas modul

Satu aplikasi Python modular dengan alur sinkron sebagai pilihan awal.

```text
CLI -> command handler -> layanan aplikasi -> adapter API / browser / storage
                                  |
                             model hasil
                                  |
                         renderer terminal / JSON
```

- `cli` mengurus argumen dan pemetaan hasil ke exit code.
- `services` mengatur use case dan mengembalikan model hasil, tanpa mencetak
  output terminal atau bergantung pada object SDK browser.
- `adapters` menangani I/O, konversi response, dan lifecycle sumber daya.
- `core` memuat model, aturan validasi, dan error yang tidak bergantung SDK.
- `presentation` menerima model yang sama untuk output teks dan JSON.
- `bootstrap` menghubungkan dependency dengan parameter biasa serta menentukan
  izin efek samping per command.
- Kontrak minimal: `SessionStore`, `ApiClient`, `BrowserProvider`, dan
  `InstallPlan`. Implementasi awal boleh sederhana; framework DI tidak diperlukan.
- Error adapter diubah menjadi error aplikasi sebelum mencapai command handler.
  Detail exception tetap tunduk pada redaksi rahasia.

### 3.2 Keputusan dependency

| Kebutuhan | Pilihan awal | Alasan / batas |
|---|---|---|
| CLI | `argparse` | Kebutuhan MVP tercakup stdlib |
| Model, file, JSON, waktu, proses, log | Stdlib | Menekan dependency langsung |
| HTTP API | `http.client`, `ssl`, `socket`, `zlib`; helper proxy stdlib | Keep-alive, TLS hostname/SNI, kompresi terbatas, deadline/retry terukur |
| Baca konfigurasi | `tomllib` | Baseline Python 3.12 |
| Edit konfigurasi | `tomlkit` | Mempertahankan key lain dan format, menghindari serializer TOML parsial |
| Browser | SDK resmi `cloakbrowser` | Memakai lifecycle dan API vendor yang dipelihara |
| Driver | Playwright transitif SDK | Kode use case memakai adapter CloakBrowser; driver tetap masuk inventaris dependency |
| Pengujian | `pytest`; alat tambahan sesuai kebutuhan nyata | Dependency development |
| Build | Nuitka dan toolchain/patchelf yang diperlukan | Hanya di GitHub Actions |

SDK diimpor hanya pada jalur provisioning/login/pemeriksaan browser eksplisit.
Command umum tidak memulai driver/browser. GeoIP, server browser jarak jauh,
browser manager, dan paket opsional vendor tidak dimasukkan ke MVP.

Versi langsung dan transitif dikunci pada implementasi setelah C1. Pilihan SDK
ini adalah baseline desain, bukan hasil benchmark bahwa ia paling kecil.
Jika gagal memenuhi kebutuhan packaging atau kinerja, lakukan review arsitektur
berdasarkan hasil ukur. Jalur binary langsung + library WebSocket kecil dapat
dievaluasi kemudian bila integrasi dan lisensinya didukung; implementasi CDP
sendiri bukan pekerjaan default MVP.

### 3.3 Layout source yang direncanakan

```text
vfc/
├── PRD.md
├── README.md
├── LICENSE
├── THIRD_PARTY_NOTICES.md
├── pyproject.toml
├── requirements/
│   ├── dev.lock
│   └── build.lock
├── .github/workflows/
│   ├── ci.yml
│   └── release.yml
├── src/vie/
│   ├── __init__.py
│   ├── __main__.py
│   ├── cli.py
│   ├── bootstrap.py
│   ├── commands/              # handler delapan command
│   ├── core/                  # model, kontrak, error, aturan validasi
│   ├── services/              # orkestrasi login, dashboard, diagnosis
│   ├── adapters/
│   │   ├── api/               # HTTP, header, endpoint, pemetaan response
│   │   ├── browser/           # adapter SDK CloakBrowser, profil, klasifikasi halaman
│   │   └── storage/           # paths, config, env, session, locking
│   ├── installation/          # planner, manifest, executor, recovery
│   ├── observability/         # log, redaksi, rotasi, retention
│   └── presentation/          # teks terminal dan JSON
└── tests/
    ├── unit/
    ├── integration/
    └── fixtures/              # data sintetis atau hasil sanitasi
```

Ini peta tanggung jawab, bukan kewajiban membuat seluruh file sekaligus.
Bagian kecil boleh berawal dari satu modul dan dipecah ketika diperlukan.
Dependency runtime dicatat di `pyproject.toml`; lock development/build mencakup
closure yang dipakai masing-masing jalur agar resolusi tidak mengambang.

### 3.4 Bootstrap, identitas, dan efek samping

1. Parse argumen dasar terlebih dahulu. Help/version dapat keluar tanpa state,
   config, jaringan, atau import SDK browser.
2. Tentukan identitas pengguna dan mode command sebelum membuka file user.
3. Muat hanya konfigurasi/env yang diperlukan. Error konfigurasi tidak boleh
   menutupi hasil diagnosis yang masih dapat dilaporkan.
4. Aktifkan logger file hanya untuk command yang memang mengizinkan perubahan.
5. Jalankan layanan, render hasil, tutup sumber daya, dan kembalikan exit code.

| Command / mode | Efek samping yang diizinkan |
|---|---|
| Help/version, `env`, `useragent` show, `log` | Read-only; tanpa pembuatan file, audit log, atau pruning |
| `doctor` default | Read-only dan offline; tanpa download atau launch |
| Install/uninstall `--dry-run` | Validasi dan rencana saja; tanpa file sementara, logger file, atau proses kandidat |
| `doctor --online` | Request sesi yang eksplisit; tanpa penyimpanan atau login otomatis |
| `doctor --fix-perms` | Perbaikan permission pada state yang diizinkan |
| `doctor --launch-browser` | Launch/network yang eksplisit dengan profil sementara; cleanup wajib |
| `useragent set/reset`, `dashboard`, `login`, install/uninstall nyata | Hanya perubahan yang dinyatakan oleh command tersebut, termasuk log yang diperbolehkan |

Command runtime menggunakan home user yang menjalankannya. Untuk install/uninstall
melalui sudo/pkexec, owner state adalah pengguna penginisiasi yang tervalidasi.
Home didapat melalui database user (`pwd`), bukan `$HOME` mentah atau manifest
instalasi sistem. `SUDO_UID`/`SUDO_GID`, `SUDO_USER`, dan `PKEXEC_UID` hanya
dipercaya dalam konteks elevasi yang sesuai; ketidakcocokan ditolak (exit 14).
Root murni memiliki state `/root/.viefaucet`; browser login dijalankan sebagai
user biasa dan tidak memakai `--no-sandbox` sebagai default.

## 4. Kontrak data, konfigurasi, dan runtime

### 4.1 Layout runtime

```text
<prefix>/bin/vie                       # executable 0755
<prefix>/share/viefaucet/install.json   # manifest program 0644

~/.viefaucet/                         # state user, 0700
├── config.toml                       # 0600
├── env                               # 0600
├── session.json                      # 0600
├── locks/                            # 0700, lock dimiliki user
├── browser-profile/                  # 0700, baru dibuat ketika login
└── logs/                             # 0700
    ├── vie.log                       # 0600
    ├── vie.log.N                     # 0600
    └── diagnostics/                  # 0700, artefak opt-in 0600

~/.cloakbrowser/                      # cache/key browser milik SDK/user
~/.cache/vie/<version>-<build-id>/     # hasil ekstraksi onefile bila mode cache dipakai
```

Manifest program dimiliki root untuk instalasi sistem, dan dimiliki user untuk
instalasi user-local. Seluruh parent yang menjadi batas kepercayaan manifest
harus mempunyai ownership/permission yang sesuai. Metadata program tidak
disimpan di state akun sebagai otoritas operasi privileged.

Instalasi sistem dipakai bersama; sesi dan profil tetap terpisah untuk setiap
user. Uninstall hanya membersihkan state pengguna terkait, bukan menelusuri
home user lain. Cache/lisensi `~/.cloakbrowser` tetap dikelola vendor/user.

### 4.2 Manifest instalasi program

Field minimal: `schema_version`, `app_version`, `commit_sha`, `mode`, `prefix`,
`executable`, `binary_sha256`, `installed_at`, dan `installed_by_uid`.
MVP hanya memakai `mode = binary`.

Path executable diturunkan ulang dari prefix yang tervalidasi. Nilai path atau
hash dari manifest user-writable tidak dipercaya untuk operasi root. ELF/marker
saja bukan bukti file milik `vie`. Instalasi tanpa manifest yang dapat dipercaya
tidak boleh otomatis mengambil alih atau menghapus executable yang masih ada.

### 4.3 Konfigurasi default

```toml
schema_version = 1
user_agent = "auto"

[http]
timezone = ""                 # IANA timezone; kosong = deteksi, fallback UTC
timeout = 30                  # deadline request, detik
max_response_bytes = 2097152  # 2 MiB per response API

[browser]
binary = ""                   # override path absolut; kosong = resolver SDK
profile_dir = ""              # kosong = ~/.viefaucet/browser-profile
launch_timeout = 30
login_timeout = 300

[logging]
level = "INFO"
file_max_bytes = 2097152      # 2 MiB
backup_count = 20
total_max_bytes = 67108864   # 64 MiB, termasuk diagnostics
diagnostic_max_age_days = 7
```

- Login MVP selalu headless; opsi headed/display bukan bagian konfigurasi MVP.
- Konfigurasi invalid menjadi exit 14 dengan key dan saran perbaikan. Tidak ada
  silent reset/fallback yang kemudian menimpa konfigurasi pengguna.
- `doctor` tetap melaporkan error parse dan pemeriksaan lain yang independen.
- Penulisan memakai `tomlkit`, lock, temporary file pada filesystem yang sama,
  permission sebelum publikasi, flush/fsync, dan atomic replace. Key dan komentar
  lain dipertahankan. Jika format tidak didukung, operasi menolak menulis.
- Schema config/session/manifest berversi. Versi lebih baru yang tidak dipahami
  ditolak tanpa ditulis ulang; migrasi harus eksplisit dan menjaga backup privat.
- Nilai timeout/ukuran mempunyai batas minimum/maksimum yang divalidasi. Nilai
  tak terbatas tidak diterima sebagai konfigurasi normal.

### 4.4 UA dan header HTTP

- `auto` memakai snapshot UA Android 10+ dengan Chrome Stable umum terbaru
  saat rilis vie, sama untuk HTTP dan context browser. Sesi lama tidak mengganti
  default. Command show/reset tidak membuka browser atau mengakses jaringan.
- Snapshot versi Chrome dan tanggal verifikasi dicatat di source/build-info.
  Default ini mengikuti revisi pengguna setelah v0.8 dan mengganti fallback
  `vie/<versi>`; nilai custom tetap dipertahankan persis setelah validasi.
- UA custom divalidasi: tidak kosong, tanpa karakter kontrol, panjang < 1024.
  Browser adapter hanya memakai opsi UA publik yang didukung SDK.
- Menyamakan string UA bukan jaminan kesamaan fingerprint, TLS, Client Hints,
  atau penerimaan layanan. Tidak ada patch fingerprint/device metrics buatan
  aplikasi sebagai syarat login.
- Client Hints tidak direkayasa dari tebakan UA. Header yang benar-benar wajib
  dipastikan melalui kontrak C2 dan dicatat sumbernya.
- Header `vie-version`, `tz`, dan Bearer dibangun terpusat oleh adapter API.
  Token hanya dikirim ke origin HTTPS Vie Faucet yang diizinkan. Redirect ke
  origin lain tidak boleh membawa kredensial.
- `visitor_id`/header `token` mengikuti material sesi/kontrak yang benar-benar
  diberikan frontend. Asumsi bahwa 32 hex acak setara fingerprint layanan dihapus.

### 4.5 Sesi dan perilaku HTTP

- `session.json` menyimpan schema, access token, identitas minimal, expiry UTC
  bila diketahui, UA efektif, serta metadata transport yang terbukti diperlukan.
  Cookie Google tetap hanya pada profil browser, bukan disalin ke session JSON.
- Satuan expiry dikonversi setelah schema aktual terbukti; tidak menebak epoch
  detik vs milidetik. Expiry tidak diketahui ditandai unknown, lalu diuji online
  ketika command membutuhkan autentikasi.
- Respons identitas yang valid menjadi sumber kebenaran validitas sesi.
  Decode token lokal tidak dianggap verifikasi autentikasi.
- 401 dari endpoint wajib berarti sesi tidak valid (11). Gangguan jaringan,
  429, 5xx, atau halaman challenge bukan alasan menghapus sesi atau menyimpulkan
  password salah.
- Retry otomatis hanya untuk GET yang aman, maksimal dua retry, exponential
  backoff dan jitter terbatas, serta menghormati `Retry-After` dalam deadline.
  Request login dan input kredensial tidak diulang otomatis.
- TLS diverifikasi. Response, redirect, ukuran, serta deadline dibatasi.
  Response HTML/challenge diklasifikasi sebagai hambatan jaringan/layanan;
  program tidak menjalankan mekanisme pemecahannya.
- Nilai saldo/reward diproses dengan presisi desimal. Jika backend memberi
  angka JSON, jalur parse menjaga presisi dan JSON publik memakai string desimal.

## 5. Spesifikasi command

### 5.1 `vie install`

```text
vie install [--prefix <dir>] [--binary <path>] [--force] [--no-env] [--dry-run]
vie install --browser-only [--dry-run]
```

Mode standar memasang executable secara offline. Default prefix `/usr/local`;
user-local melalui `--prefix "$HOME/.local"`. Tidak ada penyalinan paket source
atau launcher Python dalam MVP. Dari source, `--binary` menunjuk artifact rilis;
tanpa kandidat executable yang jelas, command menolak (exit 2).

Sumber default ketika berjalan sebagai binary adalah executable onefile asli,
ditentukan melalui resolver Nuitka yang tervalidasi. `sys.executable` dan lokasi
`__file__` tidak dipakai sebagai tebakan sumber artifact. Nuitka membedakan
executable luar dari runtime hasil ekstraksi [R5]. Symlink pemanggilan dan
pemanggilan melalui PATH harus mempunyai pengujian tersendiri.

Langkah mode standar:

1. Resolusi owner dan prefix; bangun rencana seluruh target dan kebutuhan izin.
2. Validasi kandidat regular executable, ELF/arsitektur, prefix, manifest lama,
   dan ownership. File asing ditolak kecuali pengambilalihan eksplisit `--force`.
   File kandidat asing tidak otomatis dieksekusi sebagai root untuk smoke test.
3. `--dry-run` mencetak rencana dan kendala yang ditemukan tanpa perubahan.
4. Ambil lock instalasi, lalu validasi ulang target. Buat kandidat dan backup
   pada filesystem tujuan; pasang executable 0755 dengan atomic replace.
5. Publikasikan manifest yang sesuai. Jika pembaruan executable/manifest gagal,
   pulihkan pasangan lama atau laporkan recovery yang konkret. Tidak mengklaim
   satu transaksi atomik melintasi seluruh filesystem.
6. Siapkan state owner 0700 dan konfigurasi/env 0600 jika belum ada. Jangan
   menimpa state lama. `--no-env` melewati pembuatan/perubahan env.
7. Bila ada license di env proses, file env baru boleh menyimpannya untuk owner;
   file yang sudah ada dipertahankan. Nilainya tidak dicetak.
8. Tampilkan prefix, executable, versi, manifest, state owner, dan kebutuhan
   PATH. State browser/profil tidak dibuat atau diluncurkan pada mode standar.

Preflight seluruh target dilakukan sebelum perubahan; symlink/path yang tidak
sesuai batas kepercayaan ditolak. Root hanya memperbaiki ownership file/direktori
yang dikelola `vie`, tanpa recursive chown ke path dari konfigurasi user.

`--browser-only` adalah provisioning yang eksplisit dan membutuhkan jaringan:

- Berjalan sebagai user biasa; tidak memasang executable sistem atau menjalankan
  pip/Node di mesin target. Ia memakai API SDK yang sudah dibundel.
- Memeriksa key efektif dan disk, lalu memperoleh binary melalui kanal resmi
  dengan verifikasi integritas/keaslian bawaan vendor yang tetap aktif.
- Memakai cache SDK milik user. Tidak mengunggah binary vendor ke GitHub Release.
- Melaporkan versi/path dan kebutuhan shared library OS. Pemasangan paket OS
  tidak dijalankan diam-diam; instruksi Ubuntu harus diverifikasi pada C1.
- Dry-run tidak mengimpor resolver yang memicu download atau validasi online.
- Tidak dikombinasikan dengan `--binary`, `--prefix`, atau `--force` (exit 2).

Install idempoten dan mempertahankan sesi/config/profil. Jika izin prefix kurang,
exit 14 dengan path konkret dan saran sudo atau prefix user-local. Kegagalan
inisialisasi state setelah pemasangan harus dilaporkan sebagai kegagalan tahap
tersebut beserta status program yang sudah terpasang, bukan sukses penuh.

### 5.2 `vie login`

```text
vie login [--email-google <email>] [--password-stdin] [--timeout <detik>]
          [--force] [--profile-dir <path>] [--browser-binary <path>]
          [--screenshot-on-fail] [--debug]
```

- Password memakai `getpass` pada TTY atau satu baris stdin bila diminta.
  Password dan OTP tidak diterima melalui argumen command line.
- Seluruh interaksi utama berada di terminal. Approve/number matching pada HP
  tetap merupakan aksi pemilik akun; CLI menampilkan instruksi dan menunggu.
- Tanpa TTY, input yang tidak tersedia harus gagal dengan jelas, tanpa hang.
- `--headed` tidak disediakan. Kegagalan headless tidak menginstal/membuka GUI.
- Screenshot kegagalan opt-in. Default hanya diagnosis yang telah disanitasi.
- Login menggunakan satu profil persisten privat dan lock eksklusif per profil.
  Login kedua ke profil yang sama ditolak dengan pesan sedang dipakai.
- Browser berjalan sebagai user biasa. Sudo dipakai untuk pemasangan program,
  bukan untuk memasukkan kredensial melalui browser privileged.

Alur:

1. Load sesi. Jika bukan `--force`, validasi online; sesi valid langsung dipakai.
   Gangguan jaringan dibedakan dari sesi tidak valid dan tidak memicu loop login.
2. Preflight browser, key, library OS, profil, ruang disk, dan konfigurasi.
   Browser yang belum diprovision meminta `vie install --browser-only`.
3. Ambil lock; buka persistent context CloakBrowser headless melalui SDK.
4. Ikuti login resmi layanan dalam konteks browser yang sama. Input dibatasi
   pada halaman dan origin yang telah dikenali; perubahan alur yang tidak
   dipahami menghasilkan diagnosis, bukan pengiriman kredensial secara spekulatif.
5. Sampaikan informasi akun/consent yang tersedia dan minta persetujuan melalui
   terminal bila alur meminta persetujuan baru. Jangan memberikan consent diam-diam.
6. Tangani verifikasi yang didukung (§6), tunggu callback origin yang tepat,
   dan ambil hanya material sesi Vie Faucet yang diperlukan.
7. Verifikasi kandidat sesi dari HTTP client CLI. Publikasikan session secara
   atomik setelah profil/identitas cocok dan response valid.
8. Tampilkan ringkasan akun dan expiry, tanpa token. Tutup context, driver,
   proses anak milik command, dan lock, termasuk pada timeout/Ctrl-C/error.

Kegagalan tidak menghapus profil atau menimpa sesi lama dengan kandidat yang
belum terbukti valid. Browser tidak dibiarkan berjalan sebagai daemon.

### 5.3 `vie useragent`

```text
vie useragent [--json]
vie useragent set "<UA>"
vie useragent reset
```

Show menampilkan kebijakan (`auto`/custom), UA HTTP efektif, sumbernya, dan UA
efektif yang diteruskan ke context browser vie. Keduanya memakai satu resolver;
tidak menjadi unknown hanya karena belum login. `auto` memakai UA Android 10+
dengan snapshot Chrome Stable umum terbaru saat rilis vie. Versi/sumber snapshot
dicatat dalam source/build-info; tidak ada lookup jaringan saat show/reset.
UA sesi lama tidak mengganti default. Override hanya diteruskan ke context vie,
tanpa mengubah executable atau konfigurasi global CloakBrowser.
Set/reset hanya mengubah key `user_agent`. Reset berarti kembali ke `auto`.
Perubahan UA tidak otomatis menghapus sesi; bila server menolak sesi, tampilkan
instruksi login ulang. Tidak ada janji bahwa override menyamakan seluruh atribut
browser. Nilai custom tunduk pada validasi §4.4.

### 5.4 `vie dashboard`

```text
vie dashboard [--json] [--ipv4 | --ipv6] [--no-spinner] [--quiet]
```

- Satu snapshot per pemanggilan; `--refresh` ditunda sampai ada kebutuhan polling
  atau cache yang terdefinisi.
- Belum ada sesi atau 401 endpoint wajib: exit 11 dan petunjuk `vie login`.
- Endpoint identitas wajib berhasil dan memenuhi schema. Endpoint pelengkap
  boleh gagal; hasil berstatus partial dan menyertakan warning per endpoint.
- Endpoint wajib gagal jaringan/challenge: exit 10. Kontrak response rusak atau
  berubah: exit 17. Sesi tidak dihapus karena kegagalan transport.
- Tampilan terminal ASCII, toleran terhadap terminal sempit dan field opsional.
- Tidak memulai browser/driver, login otomatis, atau mengambil ulang token.
- Menampilkan spinner dan elapsed time berwarna pada satu baris sementara di
  stderr, dengan label sesuai lebar terminal. Baris dibersihkan setelah request
  selesai. Estimasi IN/OUT tampil terpisah pada ringkasan command, serta setelah
  task pada mode start. JSON tetap bersih dan memuat `data.network`.
- IPv4-first berlaku lokal pada transport API, dengan fallback IPv6 bila gagal;
  flag keluarga IP merupakan override command, tanpa mengubah config/browser.
- Data usage mencakup estimasi header HTTP dan body encoded, termasuk kegagalan
  parsial/retry; overhead DNS/TLS/TCP/IP dan retransmisi tidak diklaim terhitung.
- Payload onefile boleh memakai cache runtime privat per user/build, dengan
  guard native sebelum eksekusi, lease proses, retensi build saat ini dan satu rollback,
  dan pengujian upgrade/concurrency di CI. Distribusi tetap satu binary.

Layout minimum:

```text
Vie Faucet — Dashboard
User      : <username> (<email>)
Balance   : <saldo> <currency>
Faucet    : <reward/status/timer atau n/a>
PTC/Task  : <statistik jika tersedia>
Expiry    : <UTC atau unknown>
Status    : <complete/partial; warning bila ada>
```

JSON publik memakai envelope `schema_version`, `command`, `status`, `data`, dan
`warnings`; error memakai `error.code` dan pesan yang disanitasi. Response API
mentah tidak langsung menjadi kontrak CLI. Token/cookie/license tidak masuk output.
Perubahan schema publik yang tidak kompatibel memerlukan versi baru. Output
mesin hanya ke stdout; progres/peringatan tambahan ke stderr.

### 5.5 `vie log`

```text
vie log [--lines <n>] [--follow | -f] [--raw | --json]
```

- Default 1000 baris, rentang 1..10000; nilai di luar rentang ditolak (exit 2).
- Ambil baris terakhir dari file aktif lalu arsip terbaru seperlunya. Hasil
  akhir tetap berurutan kronologis, tidak menggandakan baris.
- Pembacaan menggunakan blok dari akhir file dengan batas memori/ukuran baris.
  `deque` boleh menjadi buffer, tetapi bukan alasan mengklaim file tidak dipindai.
- Follow memantau pergantian inode/rotasi secara terbatas, polling 250 ms,
  berpindah ke file baru tanpa mengulang isi lama, dan Ctrl-C exit 0.
- `--raw` menghilangkan dekorasi; redaksi pada data tersimpan tetap berlaku.
  `--json` menghasilkan JSON Lines dengan schema version, path, dan baris.
- Command read-only: tidak menulis audit log untuk dirinya, tidak melakukan
  rotasi/pruning, tidak mengikuti symlink asing. Tidak ada log berarti exit 0
  dengan pesan `Belum ada log.` pada mode teks.

### 5.6 `vie doctor`

```text
vie doctor [--json] [--online] [--check-driver] [--launch-browser]
           [--browser-binary <path>] [--fix-perms]
```

Setiap pemeriksaan menghasilkan nama, capability (`core`, `session`, `login`),
status `OK`/`WARN`/`FAIL`, pesan, sumber bukti, dan saran konkret. Pemeriksaan
yang belum dijalankan ditandai `not_checked`, bukan dilaporkan sukses.

| Komponen | Default offline | Pemeriksaan eksplisit |
|---|---|---|
| OS/arch/runtime | Target OS, arsitektur, mode source/binary | — |
| State/config | Ada, ownership, izin, schema, TOML, write capability | `--fix-perms` terbatas |
| Env/license | Sumber dan keberadaan, tanpa mencetak nilai | Validitas key nyata saat launch |
| SDK/driver | Metadata bundling/path lokal, tanpa download | Import/eksekusi dalam `--launch-browser` |
| Browser | Resolusi path lokal, ELF, executable, metadata yang tersedia | Launch headless berdeadline |
| Library OS | Dependency yang dapat diperiksa offline | Konfirmasi melalui launch |
| Profil | Ownership/izin/lock bila ada | Profil sementara terpisah untuk tes launch |
| Session | Parse/schema/expiry yang diketahui | `--online` memanggil `/api/user/me` |
| Logs/cache | Izin, penggunaan disk, kuota, tanpa pruning | — |
| Manifest | Ownership, batas prefix, file/hash bila dapat dibaca | — |

Sesi/browser/key yang belum disiapkan menjadi WARN pada diagnosis dasar jika
core tetap siap. Konfigurasi/permission rusak menjadi FAIL. Dengan `--online`,
pemeriksaan sesi menjadi wajib; dengan `--launch-browser`, capability login
menjadi wajib dan memerlukan jaringan/key/browser yang telah disiapkan.

`--launch-browser` tidak mengunduh browser, login Google, atau membuka profil
utama. Ia memakai profil sementara privat dan menutup seluruh proses yang
dibuatnya. `--version` browser saja tidak membuktikan pemeriksaan license online
atau launch berhasil. `--fix-perms` tidak menjalankan recursive chown mengikuti
symlink atau mengubah file milik user lain.

Contoh perbaikan yang sah: `vie install`, `vie install --browser-only`,
`vie login`, atau edit `[browser].binary` dalam `config.toml`. Saran paket
Ubuntu yang diperlukan harus diuji pada baseline target; tidak menyarankan
command `vie config` yang belum tersedia. Exit 0 jika tidak ada FAIL, 16 jika
ada FAIL, dan 2 jika argumen salah.

### 5.7 `vie env`

```text
vie env [--json] [--show-source]
```

Key utama: `CLOAKBROWSER_LICENSE_KEY`, `CLOAKBROWSER_BINARY_PATH`,
`VIE_CLOAKBROWSER_BINARY`, dan `VIE_LOG_LEVEL`. Key berawalan
`VIE_`/`CLOAKBROWSER_` lain boleh ditampilkan sebagai informasi, tanpa jaminan
semuanya merupakan setting yang didukung `vie`.

- Semua nilai dimask. Secret terisi ditampilkan `***`; nilai kosong ditandai
  empty/unset secara berbeda agar precedence dapat didiagnosis.
- Sumber: `shell`, `file`, `vendor_store`, `config`, `metadata`, `cache`, atau `unset`.
- Env proses menang atas file untuk key yang sama. Nilai kosong yang secara
  eksplisit diset tetap menang dan dilaporkan tidak siap; tidak silent fallback.
- Path browser memakai resolver yang sama dengan doctor/login: override argumen,
  shell, file env, config, metadata, lalu cache `~/.cloakbrowser/chromium-*/chrome`.
  `install` menambahkan path yang ditemukan ke env privat vie jika belum ada
  override path; komentar, key lain, license tersimpan dan permission dipertahankan.
- License file vendor ditampilkan sebagai sumber fallback license, bukan
  dimasukkan ke environment global untuk semua command.
- JSON memuat key, status set/empty, source, masked, dan status permission file.
  Tidak ada field nilai mentah atau flag pembuka rahasia.
- Read-only, tanpa logger file, import SDK, validasi key online, atau download.

### 5.8 `vie uninstall`

```text
vie uninstall [--prefix <dir>] [--yes] [--keep-config] [--dry-run]
```

Resolusi prefix: flag eksplisit, lalu lokasi executable terpasang yang dapat
divalidasi, lalu `/usr/local`. Manifest program dibaca dari prefix tersebut;
path dari `~/.viefaucet` tidak menjadi otoritas penghapusan privileged.

1. Tentukan owner state dan seluruh target. Periksa manifest, batas prefix,
   ownership, file/hash, symlink, izin, serta lock profil/instalasi sebelum hapus.
2. Jika target executable masih ada tetapi kepemilikannya tidak dapat dibuktikan,
   tolak (14). Manifest yang hilang tidak mengizinkan penghapusan ELF sembarang.
3. Tampilkan program dan state yang akan dihapus/dipertahankan. Prompt default
   No: `Do you want to uninstall this app? [y/N]`. Non-TTY tanpa `--yes`: exit 2.
4. Dry-run berhenti pada rencana; jawaban batal exit 0 tanpa perubahan.
5. Setelah lock, validasi ulang dan lakukan penghapusan/staging dengan status
   tahap yang jelas. Gagal di tengah operasi menghasilkan exit 15 dan petunjuk
   recovery; tidak mengklaim uninstall atomik lintas direktori.
6. Hapus executable dan manifest yang dikelola. State user terkait dihapus
   kecuali `--keep-config`; user lain tidak disentuh.

`--yes` hanya menggantikan konfirmasi, bukan validasi keselamatan. Target yang
sudah hilang bukan error; bila semua target program hilang, state sendiri tetap
boleh dibersihkan setelah konfirmasi yang sesuai. `~/.cloakbrowser` tidak
dihapus. Cache ekstraksi `vie` yang dikenali dapat dibersihkan hanya jika aman
terhadap proses aktif; cache aktif boleh tersisa sampai proses selesai dan
dilaporkan. Uninstall sistem oleh non-root yang tidak berizin ditolak sebelum
state dihapus, dengan saran sudo.

### 5.9 Exit code

| Code | Arti |
|---|---|
| 0 | Sukses, dashboard partial yang masih berguna, atau pembatalan uninstall |
| 2 | Argumen/input noninteraktif yang wajib tidak tersedia |
| 10 | Jaringan, rate limit, layanan gagal, atau response challenge |
| 11 | Sesi tidak valid atau autentikasi ditolak |
| 12 | Verifikasi memerlukan aksi yang tidak didukung, dibatalkan, atau timeout |
| 13 | Browser/driver gagal launch, protokol/lifecycle browser gagal |
| 14 | Konfigurasi, key prasyarat, ownership, atau izin tidak valid |
| 15 | I/O state atau install/uninstall gagal |
| 16 | Doctor menemukan minimal satu pemeriksaan FAIL |
| 17 | Kontrak/schema response layanan tidak dikenali |
| 130 | Ctrl-C pada command biasa; sumber daya ditutup |

`vie log --follow` memakai exit 0 saat Ctrl-C. Tantangan yang memerlukan OTP
tanpa TTY menghasilkan 12; input awal password yang tidak tersedia menghasilkan
2. Penolakan key yang diketahui berbeda dari network timeout pemeriksaannya;
diagnosis mempertahankan alasan spesifik, tanpa menafsirkan semua gagal launch
sebagai key salah.

## 6. Login headless dan verifikasi pengguna

### 6.1 Resolusi browser dan license

Sandbox aktif secara default. Chromium dapat tetap melihat UID virtual 0 meski
kernel menjalankan proses non-root. Untuk lingkungan tersebut, login dan doctor
launch menerima `--no-browser-sandbox` sebagai pilihan eksplisit per proses.
Opsi tidak disimpan ke konfigurasi global vendor, tidak memengaruhi command
install/uninstall, dan doctor menampilkan status sandbox serta UA browser aktual.

Urutan browser: `--browser-binary` -> path dari shell -> path dari file env ->
`[browser].binary` -> metadata vie -> cache vendor. Dalam satu lapisan env,
`VIE_CLOAKBROWSER_BINARY` diprioritaskan terhadap `CLOAKBROWSER_BINARY_PATH`.
Env efektif memakai aturan §5.7. Override harus path absolut regular executable
dengan arsitektur benar. Versi dipilih deterministik melalui SDK/metadata,
bukan mengurutkan nama direktori versi secara leksikografis.

License: environment proses -> `~/.viefaucet/env` -> license store vendor.
Adapter meneruskan key melalui mekanisme SDK yang didukung, tanpa mencatatnya.
Download hanya pada provisioning eksplisit. Login tidak diam-diam meng-upgrade
browser yang sudah dipakai; jika SDK tidak dapat mengendalikan perilaku ini,
kendala tersebut harus diselesaikan pada C1 sebelum kontrak ini dikunci.
Catat versi browser aktual pada setiap laporan integrasi; update browser vendor
tidak dianggap build CLI yang reproducible.

### 6.2 Matriks verifikasi

| Kondisi | Perilaku |
|---|---|
| Pemilihan akun | Pilih akun yang telah ditentukan user; bila ambigu, minta pilihan terminal |
| Consent | Tampilkan informasi yang tersedia dan minta persetujuan terminal |
| Number matching | Tampilkan angka/instruksi yang benar-benar diberikan layanan, lalu tunggu aksi user |
| Approve di HP | Instruksi terminal dan polling berdeadline |
| OTP SMS/email/authenticator | Input tersembunyi melalui TTY; maksimal tiga input user, tanpa menyimpan secret |
| Pilihan metode alternatif | Tampilkan hanya metode yang dikenali dan didukung; user memilih |
| Password salah / akun ditolak | Exit 11; tidak mengulang password otomatis |
| CAPTCHA, browser ditolak, passkey/metode yang tidak didukung | Diagnosis tersanitasi dan exit 12; tanpa loop atau fallback GUI |
| Halaman/alur tidak dikenal | Exit 12; jangan mengirim input ke halaman yang belum dikenali |

Pengguna tetap mengerjakan faktor autentikasinya sendiri. Matriks adalah target
dukungan yang harus diuji, bukan janji semua akun Google mempunyai alur yang sama.
Pendaftaran akun baru tidak dijalankan sebagai tes acceptance otomatis.

### 6.3 Deadline dan cleanup

- Launch mempunyai deadline tersendiri; keseluruhan login default 300 detik.
  Polling tidak boleh memperpanjang total deadline setiap kali halaman berubah.
- Interval observasi sekitar 1.5 detik dan status terminal paling sering setiap
  15 detik; event/timeout SDK dipakai agar driver tetap responsif.
- Tanpa TTY, approve di HP dapat ditunggu; kebutuhan input baru langsung
  menghasilkan exit 12. Tidak memblokir pipe menunggu prompt yang tak terlihat.
- Ctrl-C, timeout, dan kegagalan browser menutup context/driver serta hanya
  proses anak milik invocation tersebut; tidak memakai kill berdasarkan nama.
- Profil dipertahankan. Stale lock dibedakan dari profil yang masih dipakai;
  profile lock Chromium tidak dihapus secara spekulatif.
- Artefak opt-in disimpan 0600 dalam direktori diagnostik privat. URL query,
  teks halaman, screenshot, dan exception dianggap berpotensi sensitif.

## 7. Keamanan state, concurrency, dan logging

### 7.1 State dan batas hak akses

- Password/OTP hanya berada di memori selama diperlukan dan tidak dipersistenkan
  oleh aplikasi. Python tidak memberikan jaminan penghapusan memori sempurna.
- Token dan cookie memang tersimpan pada session/profil. Keduanya diperlakukan
  sebagai kredensial sensitif; permission bukan perlindungan terhadap root atau
  proses lain yang sudah menguasai user yang sama.
- Env parser hanya membaca pasangan key/value yang formatnya didukung, tanpa
  shell sourcing, eval, command substitution, atau ekspansi perintah.
- File state ditulis atomik dalam direktori privat pada filesystem yang sama;
  permission ditetapkan sebelum file dapat dibaca sebagai hasil final.
- Lock terpisah untuk session/config, profil browser, dan instalasi. Race yang
  dapat merusak sesi/manifest harus mempunyai integration test.
- Command tidak memuat konfigurasi user untuk menentukan path privileged
  sebelum owner dan batas prefix divalidasi.
- Semua akses driver/CDP lokal dibatasi ke proses/loopback yang diperlukan.
  Endpoint debugging tidak dipublikasikan sebagai layanan jaringan.
- TLS, pemeriksaan keaslian unduhan vendor, dan sandbox browser tetap aktif
  pada jalur dukungan normal; kendala lingkungan dilaporkan sebagai diagnosis.

### 7.2 Kebijakan log

- INFO default; `--debug` pada login atau `VIE_LOG_LEVEL=DEBUG` dapat menaikkan
  detail yang aman. File maksimum 2 MiB, 20 arsip, kuota direktori 64 MiB.
- Semua writer dan rotasi menggunakan koordinasi lintas proses. Handler rotasi
  standar saja tidak dianggap aman untuk beberapa invocation [R9].
- Rahasia tidak dikirim ke logger sejak awal. Header Authorization, cookie,
  token, password, OTP, license, body login, script input, dan URL OAuth query
  tidak dicatat. Filter redaksi adalah lapisan tambahan, bukan satu-satunya.
- DEBUG mencatat jenis operasi, durasi, kategori error, dan nama endpoint aman;
  tidak merekam seluruh protokol browser atau response mentah.
- Retention mencakup arsip dan diagnostik. Artefak melebihi umur tujuh hari atau
  kuota dihapus hanya pada operasi mutasi yang diizinkan, dengan lock.
- Kuota diperiksa sebelum penulisan besar; jika tidak dapat dipenuhi, penulisan
  diagnostik dilewati. Kuota adalah target batas terkelola dengan toleransi satu
  record yang dibatasi; bukan janji transaksi byte lintas proses tanpa pengecualian.
- Penulisan log gagal tidak menggagalkan operasi utama; satu peringatan stderr
  yang disanitasi cukup. Error I/O session/config tetap menggagalkan operasi.
- Format timestamp UTC. Output JSON/log reader tidak boleh tercampur banner
  atau progres dari SDK; output SDK ditangani adapter dan tunduk pada redaksi.

## 8. Development, build, dan distribusi

### 8.1 Workflow source

- Lokal dipakai untuk edit dan test source. Tidak membangun binary di lokal,
  VPS, QEMU, chroot, atau cross-compiler.
- Development environment terisolasi boleh dipakai. Pasang dependency lock dan
  proyek secara editable sebelum `python -m vie` / `pytest`, karena source
  memakai layout `src` [R8].
- Build backend/entry point harus memastikan import paket bekerja dari direktori
  kerja mana pun; mengeksekusi `src/vie/__main__.py` sebagai script tanpa
  menyiapkan konteks paket bukan kontrak build yang dianggap valid.
- Repo merupakan source of truth setelah commit/push. Jangan commit `.venv`,
  `dist`, build cache, log, env, key, sesi, atau profil browser. Commit/push/tag
  dilakukan sebagai langkah pengembangan tersendiri, bukan efek revisi PRD.

### 8.2 Matrix dan pipeline CI

| Arsitektur | Runner native | Baseline runtime yang diuji |
|---|---|---|
| amd64 | `ubuntu-24.04` | Ubuntu 24.04 LTS amd64 |
| arm64 | `ubuntu-24.04-arm` | Ubuntu 24.04 LTS arm64 |

Ketersediaan dan kuota runner mengikuti GitHub [R7]. Distro/versi lain baru
ditambahkan setelah uji kompatibilitas. Nuitka onefile tidak menghapus batas
glibc; dukungan OS lebih tua memerlukan lingkungan build dan validasi yang
sesuai [R5].

`ci.yml` direncanakan untuk pull request, push ke main/tag, dan manual dispatch:

1. Checkout dan setup Python patch version yang dikunci.
2. Pasang lock build/development/runtime dan proyek; jangan mengandalkan
   `pytest` atau dependency yang kebetulan tersedia di runner.
3. Jalankan unit/integration test offline dengan fixture dan prefix sementara.
4. Pada masing-masing runner, bangun Nuitka native. Validasi standalone lebih
   dahulu pada C1 untuk diagnosis, lalu onefile sebagai format rilis [R5].
5. Pastikan package data, native library, dan executable driver Playwright yang
   diperlukan masuk payload; stock Chromium dan browser vendor tidak dibundel.
6. Uji binary dari direktori kerja berbeda, termasuk help/version, JSON, serta
   instalasi user-local/uninstall pada direktori sementara.
7. Jalankan tes runtime pada lingkungan Ubuntu minimal tanpa Python dan Node
   terpasang terpisah. Selain help/version, jalur driver SDK harus benar-benar
   dieksekusi terhadap fixture lokal agar ketidaklengkapan bundling terdeteksi.
8. Buat metadata, checksum, dan arsip transport; upload seluruh output yang
   disyaratkan dengan nama unik per arsitektur.

Tes CI reguler tidak memerlukan akun Google, token akun, atau license browser
produksi. Tes driver lokal berbeda dari tes browser vendor sebenarnya. Tes
browser/login nyata dilakukan terpisah oleh pemilik akun, dengan laporan versi
dan lingkungan; test yang belum dijalankan dilaporkan pending.

Tahap testing pertama memakai `build-arm64.yml` khusus ARM64, sesuai izin build
pengguna. Pipeline memvalidasi standalone sebelum onefile. `doctor --check-driver`
menjalankan transport SDK lokal tanpa browser/license; container Ubuntu minimal
diuji tanpa jaringan dan tanpa Python/Node terpisah. Build amd64 dan workflow
release tetap diperlukan sebelum mengklaim dukungan rilis MVP dua arsitektur.

### 8.3 Artifact dan release

- Binary: `vie-amd64`, `vie-arm64`.
- Checksum: `vie-amd64.sha256`, `vie-arm64.sha256`; path di dalam checksum
  relatif terhadap direktori asset rilis, tanpa prefix build seperti `dist/`.
- Metadata: `build-info-amd64.json`, `build-info-arm64.json`; memuat versi app,
  commit/tag, OS/arch, Python/Nuitka/compiler, dependency lock hash, versi SDK dan
  Playwright, serta waktu build. Tidak memuat env atau key.
- Arsip CI per arsitektur boleh memakai tar untuk menjaga executable permission;
  permission dapat hilang pada artifact ZIP [R6]. Arsip transport tetap membawa
  satu executable CLI, checksum, metadata, dan notices yang diperlukan.
- `release.yml` mempublikasikan asset dari build yang lulus pada commit tag `v*`
  yang sama. Jika workflow terpisah, validasi run/commit asal; jangan mengambil
  artifact "terbaru" tanpa identitas. Izin tulis dibatasi pada job release.
- Kedua arsitektur wajib lulus untuk rilis MVP yang mengklaim keduanya. Partial
  release tidak boleh diam-diam diberi label dukungan lengkap.
- Build publik tidak mengunggah browser vendor, license, sesi, profil, atau
  screenshot login. Notices dependency yang benar-benar dibundel disertakan.

Tujuan awal adalah build yang dapat diulang dengan dependency terkunci dan
dapat ditelusuri ke commit. Binary identik byte demi byte belum menjadi klaim
MVP; runner image, toolchain, timestamp, dan format onefile perlu evaluasi
tersendiri bila reproducible build ketat diminta.

### 8.4 Pengukuran ringan dan cepat

Laporan C1/C8 mencantumkan ukuran binary terkompresi, payload ekstraksi, cache
browser, cold/warm startup, serta peak RSS CLI/driver/browser secara terpisah.
Catat CPU/RAM, kernel, filesystem, versi, dan apakah cache sudah hangat.

Target awal desain pada VM referensi minimal 2 vCPU/2 GiB RAM:

- Warm `--help`/`--version` <= 1 detik, tanpa jaringan dan tanpa proses browser.
- Cold startup onefile <= 3 detik; jika terlampaui, review payload/cache sebelum
  membekukan pilihan packaging.
- Browser siap pada cache hangat <= 15 detik; network download dan waktu user
  melakukan autentikasi dilaporkan terpisah dari waktu launch.
- Semua proses milik command selesai setelah command keluar.

Angka tersebut adalah target yang belum diukur. Jika SDK/driver membuat target
tidak tercapai, catat penyebab dan review alternatif secara eksplisit; jangan
menyebut solusi ringan hanya karena core memakai stdlib.

## 9. Checkpoint dan acceptance

### C0 — Revisi desain dan keputusan produk

- [x] Target Ubuntu amd64/arm64; Termux/PRoot dikeluarkan dari MVP.
- [x] CLI/headless tanpa desktop ditetapkan sebagai arah produk.
- [x] Stdlib menjadi preferensi; dependency tambahan dapat dipakai secara selektif.
- [x] Dokumentasi/manifest resmi CloakBrowser diperiksa dan sumber dicatat.
- [x] Kontrak command, batas modul, state, dan jalur distribusi direvisi.
- [ ] Review v0.8 dan selesaikan keputusan yang tersisa sebelum desain dibekukan.

Acceptance: keputusan dibedakan dari hipotesis; checkpoint berikut belum
dianggap selesai hanya karena tercantum dalam PRD.

### C1 — Spike packaging dan runtime headless

- [ ] Kunci kandidat versi Python, Nuitka, SDK, dan dependency transitif.
- [ ] Bangun program minimal melalui Actions pada dua arsitektur, dengan jalur
      import/driver SDK yang sama seperti rencana aplikasi.
- [ ] Uji onefile tanpa Python/Node terpisah, driver, resource packaging,
      executable luar, cache, startup, serta ukuran payload.
- [ ] Uji provisioning dan launch browser vendor pada Ubuntu minimal sebagai
      user biasa tanpa DISPLAY, XFCE, Xvfb, atau desktop; catat key/versi tanpa rahasia.
- [ ] Pastikan versi browser dapat dikendalikan sesuai kontrak provisioning
      dan login, atau revisi kontrak sebelum mengerjakan fitur lebih jauh.
- [ ] Catat library OS minimum dan prosedur persiapan CLI yang sudah diuji.

Acceptance: bukti packaging dan launch tersedia untuk amd64 dan arm64. Kelulusan
driver fixture tidak menggantikan kelulusan browser nyata. Jika gagal, lakukan
review dependency sebelum memperluas implementasi.

### C2 — Spike autentikasi dan kontrak API

- [ ] Login end-to-end dengan akun sendiri yang sudah ada, melalui CLI headless.
- [ ] Buktikan cookie/redirect/callback dalam konteks yang benar.
- [ ] Verifikasi token hasil login melalui HTTP client terpisah.
- [ ] Ambil fixture tersanitasi untuk identitas dan endpoint pelengkap.
- [ ] Tetapkan field wajib, presisi uang, expiry, error, dan header yang terbukti perlu.
- [ ] Uji login ulang dengan profil persisten dan penolakan yang berhenti bersih.

Acceptance: hasil berupa bukti yang dapat diulang pada lingkungan target.
Jika login headless tidak dapat diterima penyedia, status fitur tetap terblokir
secara teknis dan desain ditinjau; jangan mengganti requirement dengan GUI
secara diam-diam atau melanjutkan implementasi berdasarkan klaim vendor.

### C3 — Fondasi aplikasi dan state

- [ ] Paket/CLI/entry point, bootstrap tanpa efek samping, model dan error.
- [ ] Identitas user/sudo/pkexec, paths, config dan migrasi schema.
- [ ] Env precedence/masking, session atomic, permission, dan locking.
- [ ] Logging/redaksi/retention lintas proses sejak awal pengembangan.
- [ ] Fixture dan test konfigurasi rusak, symlink, race, I/O gagal, dan home owner.

Acceptance: fondasi dapat diuji offline; help/env/dry-run tidak mengubah file;
konfigurasi dan sesi tidak rusak akibat penulisan bersamaan.

### C4 — Adapter login dan verifikasi

- [ ] Browser provider terisolasi dan lazy, lifecycle/profil/lock lengkap.
- [ ] Prompt akun, password stdin/TTY, consent, phone approval, number matching,
      dan OTP sesuai alur yang benar-benar didukung.
- [ ] Batas deadline, unknown challenge, Ctrl-C, proses mati, dan cleanup.
- [ ] Kandidat sesi tidak menimpa sesi lama sebelum verifikasi HTTP lulus.

Acceptance: skenario akun uji yang didukung berhasil melalui CLI; skenario lain
berhenti dengan exit code/pesan yang tepat tanpa kebocoran atau proses tertinggal.

### C5 — UA, HTTP, dan dashboard

- [ ] UA auto/custom/reset, sumber metadata, dan update config aman.
- [ ] Header, TLS, batas response, deadline/retry, 401/429/5xx, serta schema error.
- [ ] Dashboard complete/partial, field opsional, presisi desimal, dan JSON v1.
- [ ] Pastikan dashboard tidak mengimpor/memulai SDK browser atau login otomatis.

Acceptance: fixture contract/renderer lulus dan dashboard nyata berhasil memakai
sesi hasil C4; kegagalan endpoint pelengkap tidak menyembunyikan kegagalan identitas.

### C6 — Install, provisioning, dan uninstall

- [ ] Resolver executable onefile asli, manifest prefix, preflight/lock/recovery.
- [ ] Install/upgrade user-local dan sudo dengan ownership yang tepat.
- [ ] Provisioning browser eksplisit sebagai user tanpa mengubah instalasi sistem.
- [ ] Uninstall default No, `--yes`, `--keep-config`, dry-run, izin, dan target asing.
- [ ] Test kandidat/hash/path/manifest dimanipulasi, gagal di tengah operasi,
      reinstall, serta binary setelah proses/cache sumber awal sudah berakhir.

Acceptance: instalasi independen folder repo dan runtime sementara; upgrade
menjaga state; uninstall hanya menghapus target yang dapat dibuktikan dikelola.

### C7 — Doctor, env, dan log reader

- [ ] Capability diagnosis, not_checked, offline/online/launch yang berbeda.
- [ ] Masking dan sumber license/env; shared library dan driver yang hilang.
- [ ] Perbaikan permission terbatas dan petunjuk CLI yang benar-benar tersedia.
- [ ] Tail/follow, rotasi konkuren, batas output, urutan arsip, dan retention.

Acceptance: diagnosis tanpa download/launch implisit, rahasia tidak tercetak,
log reader read-only dan responsif.

### C8 — Hardening dan rilis

- [ ] Pengujian seluruh exit code, JSON, redaksi, permission, dan recovery.
- [ ] Laporan ukuran, startup, memori, cache, serta cleanup dua arsitektur.
- [ ] Pipeline CI source/binary, metadata/checksum/permission, dan release tag.
- [ ] README instalasi program/browser, kebutuhan OS, license, keamanan, dan
      keterbatasan login; third-party notices sesuai dependency aktual.

Acceptance: kedua artifact diuji pada Ubuntu target tanpa runtime development;
bukti login dan dashboard terpisah dari hasil unit test, dan seluruh keterbatasan
yang belum terbukti dinyatakan secara eksplisit.

## 10. Risiko dan mitigasi

| Risiko | Dampak | Penanganan |
|---|---|---|
| Headless ditolak Google/Vie Faucet | Login inti tidak tersedia | Validasi C2 lebih awal; berhenti dengan diagnosis; review kelayakan tanpa asumsi bypass |
| Klaim vendor dianggap jaminan | Rencana produk keliru | Pisahkan klaim, dokumentasi, dan bukti proyek |
| SDK/driver besar atau tidak cocok Nuitka | Startup lambat/build gagal | C1 dua arsitektur sebelum fitur luas, lazy import, ukur cache/payload |
| Key/layanan vendor tidak tersedia | Browser tidak launch | Diagnosis prasyarat dan jaringan terpisah; dashboard dengan sesi valid tetap dapat digunakan |
| Versi browser berubah di luar rilis CLI | Hasil login berubah | Catat versi aktual dan kelola provisioning; review kompatibilitas tiap perubahan |
| Shared library OS hilang | Binary CLI hidup tetapi browser gagal | Tes Ubuntu minimal dan diagnosis dependency spesifik |
| Build pada OS baru tidak cocok OS lama | Distribusi gagal | Batasi baseline; jangan menjanjikan seluruh distro Linux |
| DOM/response layanan berubah | Input salah atau dashboard rusak | Adapter terpisah, schema wajib, fixture sanitasi, fail dengan pesan yang jelas |
| Callback berhasil tetapi token HTTP gagal | Dashboard tidak bisa dipakai | C2 memverifikasi perpindahan konteks sebelum desain auth dibekukan |
| Race sesi/profil/log/manifest | Data rusak atau proses tertinggal | Lock sesuai sumber daya, atomic write, test concurrency dan cleanup |
| Manifest user dipakai root | File asing terhapus/tertindih | Manifest prefix dengan ownership tepercaya, path diturunkan ulang, preflight penuh |
| Password/OTP/token masuk log/artefak | Kebocoran akun | Minimalkan data sejak sumber, redaksi berlapis, diagnostik opt-in privat |
| Kuota log/cache membesar | Disk penuh | Batas output, retention menyeluruh, ukur cache dan laporkan ruang disk |
| Salah menyalin runtime onefile | Instalasi tidak mandiri | Resolver executable luar serta uji setelah runtime awal berakhir |
| Browser ikut dibundel tanpa hak distribusi | Rilis bermasalah | Browser dari kanal vendor, notices dependency, cek ketentuan rilis yang dipakai |

## 11. Keputusan yang masih perlu dituntaskan

1. Kombinasi versi Python/Nuitka/CloakBrowser/Playwright yang lulus C1. Jangan
   membekukan nomor versi hanya karena paling baru di dokumentasi.
2. Anggaran ukuran binary dan memori yang diterima setelah ada baseline terukur.
3. Schema API/expiry/header yang benar-benar dibuktikan pada C2.
4. Apakah impor sesi milik pengguna diperlukan di P2; jika ada, gunakan input
   privat, verifikasi origin/identitas, dan hindari token di argv/log.
5. Tambahan distro/versi Ubuntu setelah baseline MVP lulus. Dukungan distro
   lama tidak disimpulkan dari kecocokan arsitektur saja.

Keputusan untuk menunda: `vie config get/set`, installer source sistem,
`--user` sebagai alias prefix, TOTP secret otomatis, polling dashboard, dan
mode GUI. `--prefix "$HOME/.local"` mencukupi instalasi user-local MVP.

## 12. Definisi selesai MVP

- Delapan command bekerja sesuai kontrak pada Ubuntu 24.04 amd64 dan arm64.
- Executable rilis tidak membutuhkan instalasi Python/Node terpisah; driver
  yang dibundel benar-benar teruji, browser tetap diprovision terpisah.
- Login pada skenario akun yang dinyatakan didukung selesai melalui CLI
  headless tanpa desktop/display server; penolakan/challenge di luar dukungan
  berakhir secara terkendali, bukan dinyatakan sukses.
- Token hasil login terverifikasi dan dashboard menampilkan identitas/saldo
  dengan presisi serta status partial/error yang benar tanpa browser berjalan.
- Install/upgrade/uninstall aman untuk user-local dan sudo; state user tepat,
  config/profil terjaga saat upgrade, dan file asing tidak dihapus otomatis.
- Permission, atomic write, locking, masking, redaksi, retention, read-only,
  serta cleanup proses lulus pengujian yang relevan.
- Build native Actions menghasilkan kedua executable, checksum, metadata, dan
  notices dari commit yang dapat ditelusuri; release tag memakai hasil yang lulus.
- Ukuran dan kinerja dilaporkan sebagai hasil ukur. Batas platform, license,
  kebutuhan OS/browser, dan keterbatasan autentikasi terdokumentasi.

Status v0.8 belum memenuhi definisi selesai tersebut. Dokumen ini menetapkan
arah dan gerbang validasi; belum ada klaim build atau login proyek yang lulus.

## 13. Referensi dan riwayat revisi

Sumber diperiksa 2026-12-24. Nomor versi pada situs upstream dapat berubah;
laporan implementasi perlu mencatat commit/tag dependency yang benar-benar diuji.

- [R1] [CloakBrowser: produk, platform, dan klaim vendor](https://cloakbrowser.dev/).
- [R2] [README resmi: SDK, headless, provisioning, license, dan batasan](https://github.com/CloakHQ/CloakBrowser/blob/e8e1c3f49ff336a28bc6016e55fa1d6f45ced80b/README.md).
- [R3] [Manifest dependency Python CloakBrowser](https://github.com/CloakHQ/CloakBrowser/blob/e8e1c3f49ff336a28bc6016e55fa1d6f45ced80b/pyproject.toml).
- [R4] [Lisensi compiled browser](https://github.com/CloakHQ/CloakBrowser/blob/e8e1c3f49ff336a28bc6016e55fa1d6f45ced80b/BINARY-LICENSE.md).
- [R5] [Nuitka: onefile, lokasi file, dan portabilitas Linux](https://nuitka.net/user-documentation/common-issue-solutions.html).
- [R6] [GitHub upload-artifact: executable permission](https://github.com/actions/upload-artifact#permission-loss).
- [R7] [GitHub-hosted runners](https://docs.github.com/en/actions/reference/runners/github-hosted-runners).
- [R8] [Python Packaging: src layout](https://packaging.python.org/en/latest/discussions/src-layout-vs-flat-layout/).
- [R9] [Python: logging lintas proses](https://docs.python.org/3.12/howto/logging-cookbook.html#logging-to-a-single-file-from-multiple-processes).
- [R10] [Google OAuth: kebijakan browser dan autentikasi](https://developers.google.com/identity/protocols/oauth2/policies).

Perubahan v0.7 -> v0.8: fokus Ubuntu; CLI headless tanpa GUI; dependency
selektif; SDK CloakBrowser sebagai integrasi langsung dan Playwright transitif;
gate packaging/auth lebih awal; UA auto; JSON/schema/expiry yang eksplisit;
manifest program terpisah dari state akun; installer binary dan provisioning
browser terpisah; logging INFO berkuota lebih kecil; read-only dan locking
lintas proses; distribusi browser vendor tidak digabungkan ke artifact CLI.

[R1]: https://cloakbrowser.dev/
[R2]: https://github.com/CloakHQ/CloakBrowser/blob/e8e1c3f49ff336a28bc6016e55fa1d6f45ced80b/README.md
[R3]: https://github.com/CloakHQ/CloakBrowser/blob/e8e1c3f49ff336a28bc6016e55fa1d6f45ced80b/pyproject.toml
[R4]: https://github.com/CloakHQ/CloakBrowser/blob/e8e1c3f49ff336a28bc6016e55fa1d6f45ced80b/BINARY-LICENSE.md
[R5]: https://nuitka.net/user-documentation/common-issue-solutions.html
[R6]: https://github.com/actions/upload-artifact#permission-loss
[R7]: https://docs.github.com/en/actions/reference/runners/github-hosted-runners
[R8]: https://packaging.python.org/en/latest/discussions/src-layout-vs-flat-layout/
[R9]: https://docs.python.org/3.12/howto/logging-cookbook.html#logging-to-a-single-file-from-multiple-processes
[R10]: https://developers.google.com/identity/protocols/oauth2/policies
