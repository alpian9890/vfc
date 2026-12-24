# Arsitektur implementasi source

Status: `0.1.0.dev6` untuk uji manual. Packaging/driver binary C1 ARM64 sudah
lulus CI; pemilik akun sudah mengonfirmasi login dan dashboard pada dev5. Workflow
testing ARM64 berjalan di GitHub Actions; publikasi release dan amd64 menyusul.

## Alur

```text
__main__ / launcher source
  -> cli: parse argumen, output, exit code
  -> CommandRequest
  -> bootstrap: Application / registry
  -> commands.router
  -> services.commands + Runtime
  -> adapter API / browser / storage atau pengelola instalasi
  -> CommandResult / AppError
  -> presentation: text / JSON / JSON Lines streaming
```

Help/version berhenti sebelum bootstrap. Runtime diresolusi per command;
install/uninstall mengenali owner penginisiasi sudo/pkexec. Runtime dapat diinjeksi
ke test dengan home sementara dan API/browser sintetis. Tidak ada global singleton
sesi, SDK browser, atau konfigurasi pengguna.

## Batas modul

| Bagian | Tanggung jawab |
|---|---|
| `core` | DTO, Protocol, error/exit code, deadline Linux; tanpa SDK |
| `adapters/storage` | Identitas/home, private dirs, lock, no-follow read, atomic write, config/env/session |
| `adapters/api` | HTTPS, same-origin redirect, batas ukuran/deadline/retry GET, pemetaan identitas dan data publik |
| `adapters/browser` | SDK CloakBrowser lazy, provisioning terpisah, persistent context, state machine login, cleanup |
| `services` | Validasi kandidat sesi lewat API, pemilihan akun, dashboard, diagnosis, orkestrasi command |
| `installation` | Kandidat ELF, manifest prefix, preflight, staging/rollback, uninstall |
| `observability` | Log privat terkoordinasi lintas proses, redaksi, kuota/retention, reverse tail/follow |
| `presentation` | Formatter publik dan interaksi terminal; tanpa interpretasi raw exception SDK |

Kontrak API/DOM terisolasi pada adapter. Login dan dashboard produksi sudah
berhasil diuji pemilik akun; variasi challenge dan field opsional tetap memerlukan
validasi lanjutan. Response yang tidak dikenali menghasilkan error 17.

HTTP dipisahkan menjadi `client.py` untuk endpoint/kontrak dan `transport.py`
untuk koneksi HTTPS persisten, resolver per-client, proxy, pembacaan terukur,
dan kompresi. `core.telemetry` menyimpan counter/event per command tanpa header
atau body privat. `presentation.progress` merender stderr; Runtime menutup semua
client dan spinner pada sukses, exception, atau Ctrl-C. JSON mendapat metrik
tambahan di `data.network`; empat endpoint dashboard tetap dipanggil.

Onefile memakai cache runtime per user/build dengan guard native sebelum payload
dimuat. Patch compiler dipin dan dibatasi ke CI. Lock ekstraksi dan lease proses
melindungi concurrency; retensi hanya menghapus cache vie yang sedang tidak
aktif. Detail kontrak/perintah ada di [performance.md](performance.md).

## Efek samping

- Help/version, env, useragent show, log, dan doctor default tidak membuat state,
  mengunduh browser, atau menjalankan login. Doctor default melaporkan pemeriksaan
  online/launch sebagai `not_checked`.
- Dry-run hanya memeriksa/menggambarkan target. Kandidat binary tidak dieksekusi,
  lock baru tidak dibuat, dan logger file tidak diaktifkan.
- Mutasi config/session memakai lock dan atomic replace. Logger hanya digunakan
  pada command yang mengizinkan perubahan; uninstall tidak membuat ulang log
  setelah state dihapus.
- Log reader mengikuti snapshot inode/offset dari file yang benar-benar dibaca.
  Batas output dan memori tetap diterapkan pada file yang tidak normal.
- Browser SDK diimpor hanya pada operasi browser eksplisit. Path lokal diteruskan
  melalui mekanisme SDK yang didukung, auto-update dinonaktifkan selama operasi,
  dan override yang menonaktifkan pemeriksaan unduhan vendor ditolak.
- `doctor --check-driver` mengimpor SDK dan menjalankan transport Node lokal
  tanpa browser/license/jaringan. Flag ini membedakan verifikasi driver dari
  `--launch-browser`; doctor default tetap tidak menjalankan driver.
- Integrasi memakai headless dengan sandbox, tanpa humanization atau penambahan
  patch fingerprint aplikasi. Kebijakan penyedia autentikasi tetap berlaku.
- `core.useragents` menetapkan satu UA efektif untuk HTTP dan context browser.
  `auto` memakai snapshot Android/Chrome Stable, terpisah dari metadata sesi lama.
- `adapters.browser.binaries` menjadi resolver bersama env/installer/doctor/login;
  pendeteksian cache tidak mengimpor SDK. Installer hanya mengisi env privat yang
  belum memiliki override path dan mempertahankan license/komentar/key lainnya.
- Guard browser membaca UID/capability kernel sehingga UID 0 yang diemulasi tidak
  dianggap root kernel. Guard filesystem dan perpindahan owner tidak dilonggarkan.
- Chromium dapat tetap melihat UID virtual 0. Mode `--no-browser-sandbox` hanya
  aktif bila dipilih pada login/launch doctor, tanpa mengubah default atau vendor
  binary. Doctor menandai mode ini dan memeriksa UA hasil `navigator.userAgent`.

## Login

Sesi yang masih valid dipakai kembali hanya jika cocok dengan akun yang diminta.
Jika perlu login baru, adapter memakai profil privat, mengutamakan kontrol Google
pada SPA, dan menyediakan fallback bootstrap historis dalam origin browser.
Token profil lama dibersihkan dari key auth SPA sebelum alur baru; cookie Google
persisten tetap dipertahankan.

Email/password, consent, OTP yang dikenali, pilihan metode, dan persetujuan HP
melibatkan pemilik akun. Unknown challenge/browser rejection tidak memicu loop
kredensial atau fallback GUI. Kandidat sesi belum menjadi sesi aktif sampai
identitas berhasil diverifikasi dari HTTP client dan cocok dengan pilihan user.
Kegagalan verifikasi mempertahankan sesi lama.

Pengenalan consent memakai teks permintaan akses atau path halaman consent yang
dikenali; parameter query OAuth tidak menentukan tahap halaman. Form identifier
yang terlihat dikenali lewat tipe email, nama identifier, atau autocomplete
username. Form yang masih terlihat setelah submit ditunggu tanpa mengirim ulang
kredensial. Halaman dinamis yang belum dikenali diberi waktu hingga 15 detik,
tetap dibatasi deadline login keseluruhan. Prompt consent hanya muncul setelah
tombol Allow/Continue yang dikenali aktif dan teks halaman stabil pada dua poll.

`adapters/browser/auth.py` menangani alur halaman dan popup OAuth. Cookie Google
pada profil persisten dapat dipakai kembali; pemilih akun menampilkan menu CLI,
sementara `--email-google` mengikat pilihan pada email yang cocok. Kontrol akun
diikat ke identitas, bukan indeks baris yang bisa berubah saat rendering. Halaman
konfirmasi akun `/signin/oauth/id` ditangani terpisah dari input kredensial.

Timeout aksi menjadi 10 detik, selalu dibatasi sisa deadline login. Submit yang
timeout diamati tanpa mengirim ulang input; bila halaman tetap sama 30 detik,
login berhenti dengan `auth_submit_unconfirmed`. Pembacaan yang terganggu oleh
navigasi boleh diulang; fill kredensial tidak diulang otomatis. Callback tanpa
token dibatasi 60 detik dalam deadline keseluruhan.

`adapters/browser/diagnostics.py` memetakan exception menjadi penyebab yang
dikenali dan menyertakan tahap/operasi/halaman/jenis exception. Query, fragment,
path dinamis, argumen proses, dan exception mentah tidak direkam. Kegagalan SDK
ditangkap sebelum penutupan context. `--debug` menyimpan metadata JSON privat;
`--screenshot-on-fail` mencoba PNG dan menjelaskan jika halaman sudah tertutup
atau screenshot gagal. Semua file memakai permission dan kuota log yang sama.

Penutupan context juga menghentikan driver melalui lifecycle SDK. Deadline,
exception, dan Ctrl-C mempunyai cleanup. Perilaku ini diuji dengan SDK simulasi;
cleanup proses native dan seluruh variasi Google masih harus diuji secara nyata.

## Operasi privileged

Manifest program berada di prefix, terpisah dari state akun. Identitas ELF saja
bukan bukti kepemilikan target; perubahan/penghapusan memeriksa manifest, ownership,
path, dan checksum. Kandidat asing tidak dieksekusi otomatis sebagai root.

Penulisan state pengguna dari proses sudo menurunkan effective UID/GID terlebih
dahulu, memverifikasi UID/filesystem UID kernel serta tidak adanya effective
capabilities, lalu memulihkan identitas proses. Jika environment hanya mengemulasi
UID atau tidak mendukung pergantian hak yang benar, operasi tersebut menolak
melanjutkan. Ini tidak sama dengan memvalidasi sudo pada Linux native.

## Bukti dan pekerjaan berikutnya

Suite source memakai file sementara, fake transport, dan SDK/Page simulasi.
Ia memeriksa preservation sesi/config, masking, retry, unknown schema, account
mismatch, deadline, rollback, redaksi, concurrency, dan rotasi. Tidak ada akun
Google atau key vendor produksi dalam test.

Uji manual mengikuti [testing.md](testing.md). Self-install onefile, resource
bundling driver, libc, Linux native sudo, dan amd64/arm64 harus dibuktikan pada
fase berikutnya. Build tetap hanya melalui GitHub Actions setelah diizinkan.
