# viefaucet-cli

Implementasi source `vie` untuk Ubuntu 24.04 amd64/arm64. Versi development:
`0.1.0.dev7`. Spesifikasi produk tetap berada di [PRD.md](PRD.md).

## Status

Delapan command sudah mempunyai handler nyata. Pengujian otomatis menggunakan
filesystem sementara, API sintetis, serta SDK/Page browser simulasi. Packaging
Nuitka ARM64 sudah lulus CI, termasuk driver SDK dan Ubuntu minimal. Pemilik akun
telah mengonfirmasi login dan dashboard dasar bekerja. Variasi verifikasi Google
dan pemetaan seluruh field API masih memerlukan pengujian lanjutan.

| Command | Implementasi source |
|---|---|
| `install` | Preflight, dry-run, copy executable, manifest, rollback, state owner; provisioning browser eksplisit |
| `uninstall` | Validasi target/hash/manifest, konfirmasi, staging/recovery, keep-config |
| `login` | Sesi valid dapat dipakai kembali; login headless, verifikasi identitas API, penyimpanan atomik |
| `useragent` | Show/set/reset, UA auto Android/Chrome Stable untuk HTTP dan browser, edit TOML mempertahankan key/komentar |
| `dashboard` | HTTP terbatas, profil wajib, endpoint pelengkap, presisi desimal, text/JSON |
| `log` | Reverse tail, arsip, follow rotasi, JSON Lines, redaksi |
| `doctor` | Pemeriksaan offline, permission, metadata SDK/driver, sesi, env/license; online/launch opt-in |
| `env` | Precedence shell/file/vendor store, empty vs unset, seluruh nilai masked |
| `start` | `--youtube-views`: loop HTTP-only task Aviso (`ads`), touch landing, progress timer, balance vie |
| `wd` (`withdraw`) | Daftar wallet, validasi amount/address, captcha manual atau Codex, submit dengan `--submit yes` |

Browser hanya diperoleh lewat `install --browser-only`. Login memakai executable
lokal; tidak mengunduh browser diam-diam. SDK browser adalah dependency opsional
source dan disertakan bersama driver pada binary testing ARM64. Executable
browser vendor tetap diunduh terpisah oleh pemilik license.

`vie start --youtube-views` mengerjakan task YouTube views dari offerwall
viefaucet (Aviso) tanpa browser: `available` → `start` → touch landing →
timer → `timer-status` → `complete`, berulang sampai daftar habis atau CTRL+C.
Request memakai spinner berwarna dan elapsed pada satu baris sementara. Data
IN/OUT tampil setelah task selesai dan pada ringkasan command. Timer memakai
progress bar dengan refresh 25 ms dan tetap menunggu durasi penuh pada mode
`--quiet`/`--json`. Ringkasan menampilkan jumlah berhasil/gagal,
earned, saldo vie sebelum/sesudah, dan total data. Opsi: `--limit`,
`--max-rounds`, `--delay`, `--wait-refresh`, `--dry-run`, `--json`, `--quiet`,
`--no-spinner`, `--no-touch`, `--no-balance`.

Dashboard menampilkan progres tiap request dan estimasi data IN/OUT. Transport
memakai HTTPS keep-alive, gzip/deflate, dan IPv4-first dengan fallback IPv6.
`--no-spinner`, `--quiet`, `--ipv4`, `--ipv6`, serta metrik `--json` dijelaskan di
[panduan performa](docs/performance.md), termasuk cache runtime binary.

## Binary testing (amd64 + arm64)

Workflow [Build Linux binaries](https://github.com/alpian9890/vfc/actions/workflows/build.yml)
membangun di runner native `ubuntu-24.04` (amd64) dan `ubuntu-24.04-arm` (arm64), tanpa build di mesin lokal.
Artifact `vie-linux-<arch>-<commit>` berisi arsip `vie-linux-<arch>.tar.gz`: binary,
checksum SHA-256, build-info, dan notices. Ini artifact development untuk uji
manual, belum merupakan rilis MVP yang teruji di dua arsitektur.

Setelah arsip diekstrak, jalankan dari folder `vie-linux-<arch>`:

```bash
sha256sum -c vie-<arch>.sha256
./vie-<arch> --version
./vie-<arch> install --prefix "$HOME/.local"
"$HOME/.local/bin/vie" doctor --check-driver
"$HOME/.local/bin/vie" login --help
```

Python/Node terpisah tidak diperlukan oleh artifact. Browser memerlukan library
OS serta key vendor dan dijalankan sebagai user biasa. Urutan provisioning dan
uji setiap fitur ada di [docs/testing.md](docs/testing.md).

## Menjalankan source

Dari direktori repo, tanpa instalasi program atau build:

```bash
./vie --help
./vie --version
./vie login --help
```

Launcher `vie` merupakan file Python, bukan executable hasil kompilasi. Jalur
alternatif tetap tersedia:

```bash
PYTHONPATH=src python3 -B -m vie --help
```

Help/version dan command read-only tidak memerlukan SDK browser. Perubahan
konfigurasi memerlukan `tomlkit`; login/provisioning memerlukan SDK CloakBrowser.
Petunjuk menyiapkan dependency source dan urutan mencoba setiap command ada di
[docs/testing.md](docs/testing.md). Login/browser dijalankan sebagai user biasa,
dengan checkout yang dapat diakses user tersebut; sudo hanya untuk instalasi program.

## Pengujian otomatis

Gunakan environment source yang mempunyai `tomlkit==0.13.2`:

```bash
PYTHONPATH=src python3 -B -m unittest discover -s tests -v
```

Untuk dependency kecil yang disiapkan selama pengerjaan di `/tmp`:

```bash
PYTHONPATH=src:/tmp/viefaucet-source-deps python3 -B -m unittest discover -s tests -v
```

SDK besar, browser, compiler, dan akses akun tidak diperlukan oleh suite ini.
Pengujian sudo dengan perpindahan UID tidak dianggap terbukti pada environment
UID emulasi; tes tersebut dijalankan terpisah dan lulus pada runner Ubuntu native.
Suite source installer memakai ELF sintetis dan verifier yang diinjeksi.
Workflow ARM64 juga menguji self-install/uninstall memakai artifact Nuitka asli.

## Arsitektur

`cli` -> `commands` -> `services` -> `adapters` dengan model/error/kontrak pada
`core`. `bootstrap` menyambungkan dependency. Output text/JSON berada di
`presentation`, instalasi pada `installation`, log/retention pada `observability`.

Lihat [docs/architecture.md](docs/architecture.md) untuk batas modul dan
[docs/testing.md](docs/testing.md) untuk batas bukti serta checklist uji manual.
Snapshot verifikasi source terakhir ada di [docs/test-results.md](docs/test-results.md).

## Batas tahap ini

- Build binary hanya di GitHub Actions. Workflow saat ini khusus testing ARM64;
  build amd64 dan publikasi release masih menyusul.
- Mesin lokal dipakai untuk edit, tes source, serta uji binary hasil CI;
  toolchain build tidak dipasang. Dependency source kecil TOML Kit disiapkan
  dari wheel di `/tmp`, tanpa build paket.
- Unit/integration test tidak membuktikan seluruh variasi DOM Google atau schema
  backend produksi; kegagalan yang belum dikenali berhenti dengan exit code jelas.
- Workflow menguji driver tanpa membuka browser dan tanpa akun/key produksi.
  Hasil run tercatat pada build-info artifact; login Google nyata tetap diuji user.

## YouTube views (`vie start --youtube-views`)

```bash
vie start --youtube-views                 # loop sampai daftar habis / CTRL+C
vie start --youtube-views --dry-run       # hanya tampilkan task
vie start --youtube-views --limit 5       # berhenti setelah 5 sukses
vie start --youtube-views --json          # event JSON Lines
```

Alur per task: `available(ads)` → `start` → touch URL landing → timer progres
→ `timer-status` → `complete`. Tidak memakai browser. Kuota/penolakan Aviso
ditampilkan apa adanya; bila daftar kosong, gunakan `--wait-refresh` untuk
menunggu task baru (muncul tiap 30–60 menit, reset 21:00 UTC).

## Withdraw (`vie wd`)

```bash
vie wd                                            # daftar wallet + saldo
vie wd --wallet usdt                              # detail + estimasi
vie wd --wallet usdt --amount max                 # dry-run
vie wd --wallet usdt --amount max --submit yes    # kirim (captcha manual)
vie wd --wallet usdt --amount max --solver codex  # dry-run + preview captcha
vie wd --wallet usdt --amount max --submit yes --solver codex
vie wd --history
```

- Tanpa `--submit yes` tidak ada POST withdraw; perintah hanya memvalidasi.
- Captcha wajib. Dua solver:
  - `manual` (default): gambar bergrid disimpan, koordinat diketik.
  - `codex`: memanggil `codex --no-daemon exec ... -i <sheet>`; bila `codex`
    tidak ada, perintah berhenti dengan pesan perbaikan (tanpa fallback diam).
- Setiap captcha menyimpan `withdraw-<timestamp>-sheet.jpg`,
  `withdraw-<timestamp>-marked.jpg`, dan `.json` di
  `~/.viefaucet/logs/diagnostics/` (mode 0600, ikut pruning diagnostik).
- `--captcha-coords X,Y` dan `--captcha-none` untuk non-interaktif.
- Token, bearer, dan token captcha tidak pernah disimpan atau dicetak.
