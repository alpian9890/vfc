# Snapshot verifikasi source — 2026-12-24

## Spinner dan timer — 0.1.0.dev7

Suite source menjalankan **173 tes, 171 lulus dan 2 skip**, tanpa kegagalan.
Regresi tambahan menguji warna pada batas 2/5 detik dan retry, dua request pada
satu baris sementara tanpa IN/OUT, ringkasan data setelah selesai, terminal
sempit dan path panjang, NO_COLOR, redirect output, quiet, Ctrl-C, pecahan
progres, serta deadline penuh saat animasi mati atau output gagal ditulis.

Timer task sekarang tetap menunggu sebelum verifikasi pada JSON dan quiet.
Fixture balance pada tes loop menggunakan adapter sintetis sehingga pengujian
tidak membaca API produksi. Pengujian task memakai respons sintetis.

Uji PTY nyata dengan lebar 32 kolom dan timer satu detik menghasilkan 41 frame,
40 persentase berbeda, 0% sampai 100%, tanpa newline atau pembungkusan baris.
Waktu proses sekitar 1,28 detik termasuk startup Python source.

Bukti CI pada 2026-12-25:

- [Run 51737751229](https://github.com/alpian9890/vfc/actions/runs/51737751229)
  **success** untuk Ubuntu native amd64 dan arm64.
- Commit artifact `6f37bf063981d0beac20defa4dac380f822d4e48`.
- Setiap arsitektur menjalankan 173 tes dengan 172 lulus dan satu skip root.
  Pemeriksaan pergantian UID lulus pada langkah root terpisah.
- Standalone, onefile, SDK/driver, self-install/uninstall, cache runtime dan
  container Ubuntu minimal tanpa Python/Node terpisah lulus di kedua arsitektur.
- ARM64 berukuran 49.089.296 byte dengan SHA-256
  `0544eb476f295ca7aa535064cbd9f69f35bda4d4929e4dba766fe58560f8cc7a`.
- AMD64 berukuran 50.789.264 byte dengan SHA-256
  `29899e42da2123fc8b44f5b60a672de059220ceeb7189acc865a4e8af9d31e4d`.

Hasil pemasangan lokal ARM64:

- Unduhan, metadata commit/run, ELF ARM64, checksum artifact dan manifest
  instalasi cocok. `/usr/local/bin/vie --version` menampilkan `vie 0.1.0.dev7`.
- Hash config/session, nilai env yang sudah ada, dan empat file utama profil
  browser tetap sama setelah upgrade.
- `doctor --check-driver --json` exit 0. SDK, driver, manifest dan sesi OK.
- Dashboard pada PTY 40 kolom exit 0 dan berstatus complete. Teramati 16 frame
  berwarna, tanpa newline atau wrapping di area spinner. Spinner tidak memuat
  IN/OUT. Setelah request selesai, satu ringkasan `[net]` menampilkan 4 request,
  IN sekitar 5,9 KiB, OUT 2,2 KiB dan total 8,1 KiB.
- Timer dan alur task memakai fixture sintetis dalam pengujian. Uji produksi
  YouTube berikutnya dilakukan pemilik akun.
- `dist/vie-arm64` menunjuk artifact dev7 terverifikasi. Build berlangsung
  sepenuhnya di GitHub Actions.

## HTTP, progres, dan startup — 0.1.0.dev6

Pemilik akun mengonfirmasi login dan dashboard produksi pada dev5 sebelum revisi
performa ini. Validasi source dev6 pada 2026-12-24 menjalankan **151 tes: 149
lulus, 2 skip**, tanpa kegagalan. Skip adalah UID privileged pada Ubuntu native
dan probe SDK yang memerlukan dependency distribusi; keduanya diperiksa di CI.

Tes tambahan memakai server TLS loopback dengan sertifikat sementara. Empat
request memakai satu koneksi, tiga berikutnya reuse. Cakupan meliputi kompresi,
verifikasi TLS, stale reconnect, respons parsial, batas dekompresi, redirect,
retry/counter, IPv4/IPv6, proxy, deadline dashboard, Ctrl-C, JSON/quiet, serta
retensi cache yang melewati direktori unmanaged/symlink/build aktif.

Sampel read-only memakai sesi yang sudah ada, tanpa browser atau login ulang:

| Sampel lokal | HTTP | Transmisi | Body encoded |
|---|---:|---:|---:|
| Baseline dev5 | 6,153 s | 4 koneksi IPv6 | 6.499 byte |
| Source dev6 | 1,627 s | 1 koneksi IPv4, 3 reuse | 2.006 byte |

Semua endpoint pada kedua sampel menghasilkan HTTP 200. Ukuran respons dinamis
sedikit berbeda. Ini masing-masing satu sampel jaringan, bukan jaminan speedup;
waktu proses mencakup overhead lain. Detail metrik ada di
[performance.md](performance.md). Bagian berikut menyimpan riwayat verifikasi.

Bukti CI dev6:

- [Run 51652314446](https://github.com/alpian9890/vfc/actions/runs/51652314446): **success**.
- Commit artifact: `9ec21eef282b098c7d42c0bccee37841c2e453ac`.
- Suite CI: 151 tes, 150 lulus, 1 skip root; pergantian UID lulus saat
  dijalankan terpisah dengan root pada Ubuntu ARM64 native.
- Standalone dan onefile, SDK/driver, self-install/uninstall, dan container
  Ubuntu minimal tanpa Python/Node terpisah semuanya lulus.
- Bootstrap cache native lulus penolakan symlink/direktori writable, payload
  reuse tanpa perubahan inode Node, permission privat, dan dua cold start
  bersamaan. Median startup hangat di runner: **0,0509 detik** (tiga sampel).
- Binary: **49.023.760 byte**; SHA-256
  `8f0472a15fe86b533f50fefd58dabafd6b8fde2869b6d022f00161ff43524b5b`.

Hasil runner tidak dianggap sebagai benchmark mesin lokal. Hasil unduhan,
pemasangan dan pemeriksaan lokal dev6:

- ZIP/TAR, commit, run ID, ELF ARM64, checksum artifact dan manifest terpasang
  cocok. `/usr/local/bin/vie --version` menghasilkan `vie 0.1.0.dev6`.
- Hash config/session, nilai env yang sudah ada, dan empat file utama profil
  browser tetap sama setelah upgrade. Login ulang tidak dilakukan.
- `doctor --check-driver --json`: exit 0; SDK, driver, manifest dan sesi OK.
- `doctor --launch-browser --no-browser-sandbox --json`: exit 0; headless
  `about:blank` berhasil memakai profil sementara, UA aktual identik dengan
  UA HTTP. Mode kompatibilitas dipilih eksplisit untuk PRoot lokal ini.
- Launch pertama cache kosong: 2,7816 s. Lima startup hangat: 0,4165;
  0,3331; 0,3167; 0,3286; 0,3692 s. Median **0,3331 s**, dibanding baseline
  dev5 3,492 s dari tiga percobaan di lingkungan yang sama.
- Dashboard JSON: empat HTTP 200, 1,3592 s HTTP / 2,2873 s proses; IN 5.943,
  OUT 2.272 byte estimasi HTTP, encoded body 1.984 dan decoded 6.242 byte.
  Semua memakai IPv4, tiga reuse, tidak ada retry, stderr JSON kosong.
- Dashboard melalui PTY: status complete, animasi teramati, empat baris hasil
  request dan ringkasan IN/OUT muncul. HTTP 0,69 s / proses 1,5573 s.
- Cache lokal bermode 0700, marker 0600, payload sekitar 203,7 MiB. Shortcut
  `dist/vie-arm64` menunjuk artifact dev6 terverifikasi.

Sampel jaringan hanya menunjukkan kondisi saat pengukuran. Tidak ada jaminan
latensi tetap, klaim total byte ISP, atau koneksi TCP bersama antar command.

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

## Revisi UA, env, dan kompatibilitas UID — 0.1.0.dev3

- [Run 51592662464](https://github.com/alpian9890/vfc/actions/runs/51592662464): **success**.
- Commit artifact: `3d0d7533182d0b6a2c261e353b1c07c2fd39002a`.
- Suite source: 81 tes, 80 lulus dan 1 skip yang memerlukan root; tes UID
  privileged dijalankan terpisah sebagai root pada runner native dan lulus.
- Standalone/onefile, driver SDK, self-install/uninstall dan Ubuntu minimal
  tanpa Python/Node terpisah lulus.
- Binary: 48.892.632 byte; SHA-256
  `00c8f5757c14e28ebbf9e414ff867f4e02ea1b9d5cd4fc329caf1c56b1597279`.

`auto` kini memakai satu UA Android 10/Chrome Stable 159.0.8154.112 untuk HTTP
dan context browser, bukan fallback `vie/<versi>` atau UA sesi lama. Snapshot
Stable umum diverifikasi pada 2026-12-24 lewat
[Version History Google](https://versionhistory.googleapis.com/v1/chrome/platforms/android/channels/stable/versions/all/releases?filter=endtime%3Dnone&orderBy=version%20desc&pageSize=3);
rollout awal terbatas 160 tidak dipilih sebagai default umum. Command read/reset
tetap tanpa jaringan. Custom UA dipertahankan persis dan hanya diberikan ke
request/context vie; executable dan konfigurasi global CloakBrowser tidak diubah.

Resolver browser disatukan untuk env/doctor/launch/installer. Cache vendor
terdeteksi tanpa SDK atau download. Installer mengisi path pada env privat yang
belum memiliki override, dengan lock/atomic write, tanpa menimpa license/key lain.

Pada pengujian lokal, kernel melaporkan UID non-root meski runtime terlihat UID
0. Guard aplikasi sudah membedakan keduanya. Uji nyata kemudian membuktikan
Chromium sendiri tetap melihat UID virtual 0 dan menolak sandbox. Opsi eksplisit
`--no-browser-sandbox` ditambahkan per launch; default tetap aktif, dan guard
filesystem/install/uninstall dipertahankan.

Hasil lokal setelah upgrade `/usr/local/bin/vie` ke 0.1.0.dev3:

- Checksum artifact dan manifest terpasang cocok.
- Config, session, dan nilai env yang sudah ada dipertahankan; path browser terisi.
- `vie useragent` menampilkan HTTP UA dan Browser UA custom yang identik.
- `vie env` menampilkan kedua key path browser terisi, sumber file, nilai masked.
- `vie doctor --launch-browser --no-browser-sandbox --json`: exit **0**, launch
  headless **OK**, UA aktual `navigator.userAgent` identik dengan HTTP UA.
- Probe hanya membuka `about:blank` dengan profil sementara, kemudian menutupnya.
  Mode tanpa sandbox ditandai WARN dan tidak disimpan sebagai default global.

Login Google dan kontrak API produksi belum dijalankan pada pengujian ini;
pengguna melanjutkan uji akun melalui `vie login --no-browser-sandbox` di
lingkungan UID virtual ini. Shortcut lokal `dist/vie-arm64` menunjuk artifact dev3.

## Regresi pengenalan tahap login Google — 0.1.0.dev4

Laporan uji pengguna menunjukkan halaman email Google dikenali sebagai consent.
Pencocokan substring `consent` pada seluruh URL OAuth dihapus; query dan nested
redirect tidak lagi menentukan tahap. Form identifier dan transisi setelah
submit diprioritaskan, sementara form dinamis yang belum siap ditunggu dalam
batas deadline. Consent memerlukan tombol Allow/Continue aktif dan teks yang
stabil sebelum pertanyaan persetujuan ditampilkan.

- Suite source lokal: 91 tes, 90 lulus, 1 skip pergantian UID pada kernel native.
- Sepuluh regresi baru mencakup form terlambat, identifier bertipe teks, URL
  consent, transisi submit, kesiapan tombol/teks, penolakan consent, serta timeout.
- Tiga kasus utama dijalankan terhadap implementasi sebelum revisi dan semuanya
  mendeteksi kegagalan; ketiganya lulus pada implementasi baru.
- Pemeriksaan whitespace serta help/version source lulus.

Pengujian ini memakai Page sintetis dan belum membuktikan login akun Google
hingga callback/API.

Hasil build dan upgrade:

- [Run 51627089495](https://github.com/alpian9890/vfc/actions/runs/51627089495): **success**.
- Commit artifact: `53aef51f26f2f8370318832452fa564947244cb9`.
- Suite CI menjalankan 91 tes; pemeriksaan pergantian UID juga lulus pada langkah
  root terpisah di Ubuntu native.
- Standalone, SDK/driver, onefile/self-install, dan Ubuntu minimal tanpa
  Python/Node terpisah lulus.
- Binary: 48.892.632 byte; SHA-256
  `f818e7d389a322953c21d90f13cdd9d3fccf0b75979a4605e733e2f4cbf07689`.
- Unduhan diverifikasi terhadap checksum, ELF ARM64, commit, run ID, dan versi
  pada build-info; `/usr/local/bin/vie` kini menampilkan `vie 0.1.0.dev4`.
- Hash config/session dan seluruh nilai env yang sudah ada tetap sama setelah
  upgrade. UA efektif saat pemeriksaan memakai auto Android/Chrome Stable;
  HTTP UA dan Browser UA identik.
- `doctor --check-driver --json`: exit **0**; manifest/checksum dan transport
  driver lulus.
- `doctor --launch-browser --no-browser-sandbox --json`: exit **0**; browser
  headless membuka `about:blank` memakai profil sementara dan ditutup. UA
  `navigator.userAgent` sama dengan HTTP UA.

Build hanya di GitHub Actions; mesin lokal mengunduh dan memasang hasilnya tanpa
toolchain build. Shortcut `dist/vie-arm64` menunjuk artifact dev4. Pengguna
melanjutkan uji login akun sendiri, termasuk callback serta verifikasi API.

## Transisi OAuth, akun tersimpan, dan diagnostik — 0.1.0.dev5

Laporan pengguna setelah memasukkan password menunjukkan `browser_failed`
meskipun profil sudah memperoleh cookie Google. Penanganan exception sebelumnya
menggabungkan kegagalan navigasi/operasi dengan launch browser, dan capture PNG
belum mencakup semua exception SDK.

- Alur halaman dipisahkan ke `adapters/browser/auth.py`; klasifikasi error serta
  penyimpanan metadata/PNG berada di `adapters/browser/diagnostics.py`.
- Timeout submit ditangani dengan mengamati halaman tanpa mengulang kredensial;
  popup, pemilih akun cached, akun lain, konfirmasi identitas, dan callback
  mempunyai penanganan tersendiri.
- Error menyertakan kode, sebab yang dikenali, tahap, operasi, lokasi halaman
  tanpa query/fragment/data dinamis, dan jenis exception. Error SDK mentah tidak
  dicetak. Screenshot gagal diberi alasan dan tidak mengganti error login.
- Suite lokal: **125 tes, 123 lulus, 2 skip**. Skip memerlukan UID native dan
  dependency SDK asli yang hanya dipasang di CI; simulasi memakai kelas error
  SDK yang terpisah dari `TimeoutError` Python.
- Regresi meliputi timeout setelah password sudah disubmit, larangan retry fill,
  navigasi/context berganti, popup dan callback ke tab asal, daftar akun yang
  berubah urutan, akun tersembunyi, akun yang diminta tidak tersedia, origin
  berubah selama input/konfirmasi, timeout callback, serta kegagalan cleanup/PNG.
- Help/version, parsing sintaks, dan whitespace source lulus. Tidak ada dependency
  baru atau toolchain build yang dipasang secara lokal.

Hasil build dan upgrade:

- [Run 51640007254](https://github.com/alpian9890/vfc/actions/runs/51640007254): **success**.
- Commit artifact: `cd9da7b29468e4b6dd7f5ebb1fc6f899d84e147c`.
- CI: 125 tes, 124 lulus dan 1 skip; tes UID native dijalankan lagi sebagai root
  dan lulus. Tes memakai kelas timeout SDK asli juga lulus.
- Standalone/SDK/driver, onefile/self-install, dan Ubuntu minimal tanpa
  Python/Node terpisah lulus.
- Binary ARM64: 48.892.632 byte; SHA-256
  `2e2bbd1a13386c849cf43398ba3e293cd349dbf6b5cc9badb693f4c763f1c05d`.
- Unduhan cocok dengan checksum, ELF ARM64, run ID, commit, dan versi build-info.
  `/usr/local/bin/vie` kini menampilkan `vie 0.1.0.dev5`.
- Hash config/session, nilai env yang sudah ada, dan hash file cookie/history/
  preferences pada profil Google dipertahankan selama upgrade.
- Probe kegagalan yang disengaja memakai override executable browser yang tidak
  ada menghasilkan exit 14 sebelum browser dibuka. Error binary terpasang
  menyertakan kode/tahap/operasi/halaman/jenis exception, metadata JSON tersimpan,
  dan status screenshot menjelaskan bahwa halaman belum tersedia. Probe ini
  meninggalkan satu catatan diagnostik untuk bukti pengujian.
- `doctor --check-driver --json`: exit **0**; SDK, manifest/checksum dan transport
  Node berhasil diperiksa.
- `doctor --launch-browser --no-browser-sandbox --json`: exit **0**; launch
  headless dengan profil sementara pada `about:blank` berhasil dan profil ditutup.
  UA browser aktual sama dengan HTTP UA.

Build hanya di GitHub Actions; shortcut lokal `dist/vie-arm64` menunjuk artifact
dev5. Login Google sampai callback dan verifikasi API masih menunggu percobaan
pemilik akun; probe lokal tidak menjalankan login Google baru.
