# Snapshot verifikasi source — 2026-12-24

Versi source: `0.1.0.dev1`. Snapshot awal ini dibuat sebelum commit/build; HEAD saat itu
`d9d3398` (Initial commit), sedangkan implementasi berada pada perubahan lokal.

## Hasil otomatis

Command:

```bash
PYTHONPATH=src:/tmp/viefaucet-source-deps python3 -B -m unittest discover -s tests -q
```

- 63 pengujian dijalankan: 62 lulus, 1 dilewati, 0 gagal.
- Durasi suite terakhir sekitar 8.5 detik; bukan benchmark startup binary.
- Pengujian yang dilewati: pembuktian pergantian UID sudo pada Linux native.
  Runtime lokal melaporkan UID 0, sementara `/proc/self/status` menunjukkan UID
  kernel 10217. Guard pergantian owner menolak melanjutkan pada ketidakcocokan ini.
- Sintaks 47 file Python dan launcher source serta TOML proyek diperiksa.
- `./vie --version` menampilkan `vie 0.1.0.dev1`; help login dapat dijalankan
  tanpa SDK/browser terpasang.

## Cakupan bukti

| Area | Bukti source |
|---|---|
| CLI | Help/version tanpa write, network, subprocess browser, atau import SDK; dispatch dan error JSON |
| Config/env | Round-trip komentar/key tambahan, invalid/future schema, permission, symlink, empty precedence, masking, parser tanpa shell execution |
| Session | Atomic-write failure menjaga sesi lama, future schema tidak ditimpa, data privat tidak otomatis dirender |
| Login | SDK/Page simulasi untuk email/password/consent bertahap/phone/callback, OTP tanpa TTY, identity mismatch, akun cached vs akun diminta, timeout, reuse, cleanup |
| HTTP | Transport sintetis, presisi desimal, identitas wajib, partial dashboard, 401/429/503, HTML challenge, batas response, same-origin redirect, wall deadline |
| Install/uninstall | Filesystem sementara dan ELF sintetis; verifier diinjeksi. Dry-run, reinstall, rollback publikasi, manifest/target berubah, pembatalan, keep-config, idempotensi |
| Log | Reverse tail arsip, snapshot append race, follow rotasi, tiga proses writer, kuota, redaksi, kegagalan logging tidak menggagalkan operasi |

## Belum dibuktikan

- Login Google nyata dan seluruh variasi faktor verifikasi, bahasa, DOM, atau pop-up.
- Kecocokan schema/header/satuan response Vie Faucet produksi.
- Download browser, validasi license, launch, dan cleanup proses vendor sebenarnya.
- Perilaku sudo/ownership pada Ubuntu native dan kedua arsitektur target.
- Nuitka onefile, driver bundling, executable luar, runtime tanpa Python/Node,
  kompatibilitas libc, ukuran artifact, dan kinerja distribusi.

SDK CloakBrowser/Playwright dan browser tidak diunduh atau dipasang selama
pengerjaan ini. TOML Kit 0.13.2 disiapkan dari wheel 37 KB ke direktori sementara
untuk pengujian core; tidak ada compiler atau tool build yang dipasang.

Pada snapshot awal tersebut belum ada build, staging, commit, push, release,
atau workflow build aktif.
Checklist manual berikutnya berada di [testing.md](testing.md).

## Persiapan testing binary ARM64

Setelah izin push/build, ditambahkan `doctor --check-driver`, workflow native
ARM64, lock runtime/build dan pemeriksaan binary/SDK pada Ubuntu minimal.
Suite source terbaru: 65 tes, 64 lulus, 1 skip UID native pada mesin lokal.
Build dan uji runtime asli dijalankan di Actions; status run dan identitas
artifact tersedia pada build-info. Hasil login produksi tetap pending.

Run awal `51539290278` berhasil mengompilasi standalone, tetapi smoke test
menemukan WARN palsu pada path driver: metadata distribution pada Nuitka tidak
dapat dipakai untuk menemukan executable Node. Resolusi driver diperbaiki agar
mengikuti lokasi payload, tanpa mengubah pemeriksaan ELF/permission. Transport
SDK pada run tersebut sudah berhasil dijalankan; onefile belum diuji pada run itu.

## Hasil build ARM64 yang lulus

- [Run 51575585643](https://github.com/alpian9890/vfc/actions/runs/51575585643): **success**.
- Commit artifact: `6cb195aa16e255f46e142e63a17f3c74ed399929`.
- Versi: `0.1.0.dev1`; target Linux ARM64 / Ubuntu 24.04 native.
- Source: 66 tes, 65 lulus dan 1 skip yang memerlukan root; tes UID tersebut
  dijalankan lagi sebagai root pada runner native dan lulus.
- Standalone lulus: help semua command, metadata dependency, SDK dan driver Node.
- Onefile lulus: cwd berbeda, self-install, checksum executable hasil copy,
  doctor/driver, user-agent, env JSON, dashboard tanpa sesi, log dan uninstall.
- Container Ubuntu 24.04 minimal tanpa Python/Node terpisah dan dengan jaringan
  dinonaktifkan lulus uji driver serta self-install/uninstall.
- Binary: `vie-arm64`, **48.827.096 byte (46,57 MiB)**.
- SHA-256: `d4a6197225ac1007dc55dcd29ca04efa15e67da15873b849780f951b4a725a35`.
- Toolchain: Python 3.12.16, Nuitka 4.4.4, Clang 18.1.3; SDK CloakBrowser 0.8.1
  dan Playwright 1.65.3. Detail dependency dan lock hash ada di build-info artifact.

Perbaikan packaging mencakup resolusi path driver dari payload, pembundelan
`libatomic.so.1` ARM64, dan RUNPATH Node yang relatif terhadap root payload.
Guard ownership tetap aktif; fixture root pada container memakai salinan
executable yang memang dimiliki root.

Arsip membawa binary, checksum, build-info, lisensi dan notices. Browser vendor
tidak dibundel. Build hanya berjalan di GitHub Actions; mesin lokal dipakai untuk
edit, tes source, serta mengunduh dan memeriksa hasilnya.

Unduhan lokal diverifikasi sebagai ELF64 ARM64 dengan SHA-256 yang sama.
`--version` menghasilkan `vie 0.1.0.dev1` dengan exit 0, dan `login --help`
juga lulus. Shortcut lokal `dist/vie-arm64` menunjuk ke binary pada direktori
unduhan run ini; `./vie` di root repo tetap merupakan launcher source Python.

Hasil ini belum membuktikan login Google, download/launch browser vendor,
kecocokan API Vie Faucet produksi, atau arsitektur amd64. Gunakan checklist
[uji per fitur](testing.md) untuk uji akun/browser nyata.
