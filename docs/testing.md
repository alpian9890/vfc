# Panduan uji source per fitur

Status: implementasi development, belum rilis. Build binary testing ARM64
dilakukan hanya di GitHub Actions. Pemilik akun sudah mengonfirmasi login dan
dashboard pada dev5. Uji otomatis menggunakan data sintetis dan filesystem
sementara; checklist berikut tetap tersedia untuk pengulangan uji per fitur.

## Progres HTTP dan timer dev7

```bash
vie dashboard
vie dashboard --no-spinner
vie dashboard --ipv4
vie dashboard --json
time vie dashboard --quiet
time vie --version
```

Periksa spinner berwarna pada satu baris di terminal sempit. Setelah request
selesai, baris dibersihkan dan ringkasan `[net]` menampilkan IN/OUT terpisah.
IPv4 dan reuse setelah request pertama dapat diperiksa di JSON. JSON harus
bersih, tanpa spinner, dan memuat metrik pada `data.network`. `--quiet`
menyembunyikan progres HTTP.
Bandingkan median beberapa command dengan jeda, pisahkan waktu proses dan
HTTP, dan ukur startup hangat setelah satu launch awal. Detail cakupan byte,
deadline, proxy dan cache runtime ada di [performance.md](performance.md).

Pada task YouTube satu detik, periksa bahwa bar bergerak dari 0% melalui progres
antara hingga 100% pada baris yang sama. Refresh ditargetkan 25 ms. Mode quiet
dan JSON harus menunggu durasi penuh sebelum memanggil verifikasi timer. Uji
otomatis memakai API sintetis dan tidak menjalankan task produksi.

## Binary testing dari Actions

Ekstrak `vie-linux-arm64.tar.gz`, lalu dari direktori `vie-linux-arm64`:

```bash
sha256sum -c vie-arm64.sha256
./vie-arm64 --version
./vie-arm64 install --prefix "$HOME/.local"
export PATH="$HOME/.local/bin:$PATH"
vie doctor --check-driver
```

Binary membawa Python, SDK dan driver Node internal. Lewati instalasi dependency
Python pada bagian source di bawah. Untuk contoh berikutnya, gunakan `vie` dari
prefix tersebut sebagai pengganti `./vie`; file `./vie` pada root repo adalah
launcher source. Jangan memulai login/browser sebagai root. Library OS browser
dan key vendor tetap diperlukan. `doctor --check-driver` hanya menguji driver
lokal; keberhasilannya belum membuktikan browser atau login produksi.

## 1. Siapkan environment source

Gunakan Python 3.12+ dan user Linux biasa pada checkout yang dapat diakses user
tersebut. Jangan memulai browser/login dengan sudo. Ubuntu 24.04 amd64/arm64
merupakan target; UID emulasi Termux/PRoot bukan bukti dukungan rilis.

Help dapat dicoba langsung dari root repo:

```bash
./vie --help
./vie --version
```

Launcher tersebut adalah script Python. Ia tidak memasang program atau membuat
binary/cache bytecode proyek.

Jika belum mempunyai dependency core, wheel kecil dapat dipasang ke cache user
tanpa compiler, virtualenv, atau perubahan paket Python sistem:

```bash
python3 -m pip install --only-binary=:all: --no-compile --target ~/.cache/vie-source-deps -r requirements/source.txt
export PYTHONPATH="$HOME/.cache/vie-source-deps"
```

Saat pengerjaan, TOML Kit sudah disiapkan di `/tmp/viefaucet-source-deps` untuk
pengujian terisolasi. Pada sesi/user yang dapat membaca direktori tersebut,
alternatif sementara adalah `PYTHONPATH=/tmp/viefaucet-source-deps ./vie ...`.
Direktori `/tmp` tidak dianggap instalasi permanen dan bisa hilang saat reboot.

Tidak perlu memasang Nuitka, compiler, stock Chromium, atau desktop untuk tahap
source ini. SDK/browser nyata belum dipasang oleh proses pengerjaan proyek.

## 2. User-agent dan inisialisasi state

```bash
./vie useragent
./vie useragent reset
./vie useragent --json
./vie useragent set "vie-review/1.0"
./vie useragent
./vie useragent reset
```

Pemanggilan show pertama tidak membuat state. Reset/set membuat state milik user
jika belum ada, menyimpan perubahan atomik, dan menulis log yang diizinkan.
Reset mengembalikan kebijakan `auto`: UA Android 10 dengan snapshot Chrome
Stable yang tercantum di build-info. HTTP UA dan Browser UA harus identik,
termasuk sebelum login dan setelah set/reset. UA ini hanya untuk request/context
vie; executable, konfigurasi global dan cache CloakBrowser tidak diubah.

- [ ] Show tidak membuka browser atau mengubah file.
- [ ] Set/reset mempertahankan key dan komentar konfigurasi lain.
- [ ] HTTP UA dan Browser UA identik pada auto/custom/reset tanpa memerlukan sesi.
- [ ] `~/.viefaucet` bermode 0700; config, session/env/log yang ada bermode 0600.

## 3. Env dan doctor offline

```bash
./vie env --show-source
./vie env --json
./vie doctor
./vie doctor --json
```

Semua nilai env tersamarkan. Nilai kosong yang diset secara eksplisit tidak
berarti unset dan tidak diam-diam memakai fallback. Shell menang atas file;
license store vendor adalah fallback key.

State yang belum diinisialisasi menghasilkan FAIL core. Sesi, key, atau SDK yang
belum tersedia dapat menjadi WARN. `not_checked` untuk jaringan/launch bukan
berarti komponen telah diuji. Exit doctor 0 berarti tidak ada FAIL; WARN tetap
harus dibaca sebelum menguji fitur yang memerlukannya.

Jika hanya mode file state sendiri yang keliru:

```bash
./vie doctor --fix-perms
```

Flag ini eksplisit mengubah permission. Ia tidak mengikuti symlink, memperbaiki
owner asing, mengunduh browser, atau mengubah state user lain.

Browser yang sudah ada di `~/.cloakbrowser` terdeteksi oleh `vie env` tanpa
launch/download. Saat install/upgrade, path tersebut ditambahkan ke env privat
vie bila kedua key path belum diset. Override shell tetap mengalahkan file.
Nilai yang ditampilkan tetap masked. UID emulasi 0 tidak lagi otomatis dianggap
root kernel untuk login; pembatasan pergantian owner pada install/uninstall tetap
berlaku. Sandbox browser tetap aktif dan memerlukan dukungan dari lingkungan.

- [ ] Env tidak menampilkan nilai key, token, atau rahasia lain.
- [ ] Doctor offline tidak membuat file atau memulai driver/browser.
- [ ] Doctor menjelaskan SDK, key, state, atau permission yang belum siap.

### Kompatibilitas root/PRoot

Jika Chromium melaporkan penolakan sandbox karena UID virtual 0, pilih mode
kompatibilitas secara eksplisit untuk proses vie:

```bash
vie doctor --launch-browser --no-browser-sandbox
vie login --no-browser-sandbox
```

Flag ini menonaktifkan sandbox Chromium hanya untuk launch tersebut. Default
tetap aktif dan tidak ada perubahan pada executable/config global CloakBrowser.
Doctor juga memeriksa UA browser aktual terhadap UA efektif vie. Pemeriksaan
ownership/private state untuk install/uninstall tetap berlaku.

## 4. SDK dan provisioning browser

Langkah ini memerlukan unduhan dependency runtime, termasuk driver SDK. Jalankan
hanya ketika akan menguji browser nyata; ini bukan build executable:

```bash
python3 -m pip install --only-binary=:all: --no-compile --upgrade --target ~/.cache/vie-source-deps -r requirements/browser.txt
```

Flag `--only-binary` sengaja dipakai: jika wheel untuk platform tidak tersedia,
berhenti dan review kebutuhan platform, jangan menggantinya dengan build lokal.
Dependency transitif SDK masih kandidat; validasi/lock distribusi menunggu C1.

Siapkan key vendor milik Anda melalui salah satu sumber yang didukung. Untuk
file env, edit `~/.viefaucet/env`, pertahankan key lain, dan gunakan mode 0600:

```text
CLOAKBROWSER_LICENSE_KEY=cb_ISI_KEY_MILIK_ANDA
```

Contoh itu hanya placeholder, bukan key. Jangan menaruh nilai rahasia dalam
argumen, commit, screenshot publik, atau chat. File env dibaca sebagai data,
bukan shell script.

```bash
chmod 600 ~/.viefaucet/env
./vie env --show-source
./vie install --browser-only --dry-run
./vie install --browser-only
./vie doctor --launch-browser
```

Dry-run tidak memvalidasi key online dan tidak mengunduh apa pun. Command nyata
memerlukan jaringan, entitlement vendor, dan ruang bebas setidaknya 1 GiB untuk
unduhan/ekstraksi sementara. Browser disimpan di cache vendor; metadata path
yang dipilih disimpan privat dalam `~/.viefaucet/browser.json`.

Launch check memakai profil sementara dan `about:blank`, bukan login Google.
Shared library Linux/font/CA yang diperlukan browser tetap perlu tersedia;
XFCE, desktop, dan Xvfb tidak menjadi prasyarat. Sandbox tetap aktif. Override
yang menonaktifkan verifikasi unduhan atau mengganti kanal download ditolak.

- [ ] Provisioning memperoleh binary resmi untuk arsitektur yang benar.
- [ ] Launch berhasil tanpa display server.
- [ ] Tidak ada driver/browser tertinggal sesudah check selesai.
- [ ] Sesi/profil utama tidak berubah oleh launch check.

## 5. Login end-to-end

Gunakan akun sendiri yang sudah ada:

```bash
./vie login --email-google akun-anda@gmail.com
./vie doctor --online
./vie dashboard
```

Password dimasukkan melalui prompt tersembunyi. `--password-stdin` tersedia bagi
pengelolaan input privat; jangan memakai password literal di history/argv. OTP
yang dikenali diminta melalui TTY. Number matching/persetujuan HP tetap dikerjakan
pemilik akun; CLI menampilkan instruksi dan menunggu dengan deadline.

Consent baru harus dikonfirmasi melalui terminal. Unknown challenge, CAPTCHA,
penolakan browser, dan metode yang belum didukung menghentikan alur. Tidak ada
pemecahan CAPTCHA, retry password otomatis, atau fallback GUI.

Untuk mencoba reuse sesi dan login ulang:

```bash
./vie login
./vie login --force --email-google akun-anda@gmail.com
```

Reuse harus memverifikasi sesi melalui API tanpa membuka browser. Email yang
diminta secara eksplisit tidak boleh diganti diam-diam dengan akun cached.
Kandidat dari browser baru disimpan setelah verifikasi HTTP dan kecocokan akun
berhasil. Jika verifikasi gagal, session file lama dipertahankan.

Diagnostik tambahan opt-in:

```bash
./vie login --debug --screenshot-on-fail --email-google akun-anda@gmail.com
./vie log --lines 100
```

Debug aplikasi mencatat operasi/kode/durasi yang aman, bukan protokol atau isi
kredensial. Screenshot privat dapat memuat informasi akun dan disimpan dalam
`~/.viefaucet/logs/diagnostics`; review sendiri sebelum membagikannya.

Mulai `0.1.0.dev5`, cookie Google yang masih berlaku dapat membawa alur langsung
ke menu akun atau konfirmasi akun tanpa password. Pilih nomor akun pada menu;
opsi akun lain hanya ditampilkan jika kontrolnya tersedia pada halaman Google.
`--email-google` memilih email yang cocok, atau membuka kontrol akun lain bila
akun tersebut belum tersedia. Akun cached yang berbeda tidak dipilih diam-diam.
`--force` mengulang login Vie Faucet dan tetap mempertahankan cookie Google.

Error browser mencantumkan penyebab yang dikenali, tahap, operasi, lokasi halaman
tanpa query/fragment, dan jenis exception. Metadata aman tersimpan sebagai
`login-<id>.json` pada mode debug. Screenshot memakai ID yang sama jika berhasil;
jika halaman tertutup/crash atau capture gagal, CLI menyatakan screenshot tidak
tersedia beserta kategorinya. Penangkapan ini berlangsung selama alur browser;
verifikasi API dilanjutkan setelah browser ditutup.

Uji retry login, pemilihan akun, dan navigasi lambat harus memastikan prompt
password, klik submit, serta persetujuan tidak diulang otomatis ketika hasil
aksi belum pasti. Kandidat sesi tetap harus lolos verifikasi API sebelum disimpan.

- [ ] Login akun yang dimaksud selesai sampai callback dan verifikasi API.
- [ ] Reuse sesi tidak membuka browser.
- [ ] Force login benar-benar mengikuti alur browser.
- [ ] Consent, OTP, dan approval yang benar-benar diminta akun ini bekerja.
- [ ] Ctrl-C/timeout berhenti dengan cleanup; sesi lama tidak rusak.

Alur Google saat ini diuji memakai Page simulasi, bukan DOM produksi. Variasi
bahasa, tampilan, pop-up, atau challenge yang berbeda mungkin memerlukan revisi
adapter. Tidak ada klaim semua akun/metode 2FA sudah didukung end-to-end.

Regresi login pada `0.1.0.dev4` mencakup halaman identifier yang terlambat
dirender saat URL sudah memuat `prompt=consent` atau nested redirect consent,
identifier bertipe teks, transisi setelah submit, dan consent yang tombolnya
belum siap. Halaman email/password harus meminta input yang sesuai dan tidak
menampilkan `Setujui akses ini?`. Prompt tersebut hanya untuk consent sebenarnya,
setelah teks stabil dan tombol Allow/Continue siap. Tombol Next pada form login
tidak diperlakukan sebagai tombol persetujuan.

## 6. Dashboard dan log

```bash
./vie dashboard
./vie dashboard --json
./vie log --lines 100
./vie log --json --lines 10
./vie log --follow
```

Dashboard tidak membuka browser. Identitas wajib valid; endpoint pelengkap
boleh menghasilkan status partial. Field opsional yang belum tersedia menjadi
`n/a`. Ketidakcocokan schema identitas adalah error 17, bukan dashboard kosong
yang dinyatakan sukses. Periksa juga unit/currency dan ketepatan nilai akun.

Log JSON memakai satu object per baris. Follow berpindah pada rotasi; Ctrl-C
keluar 0. Operasi membaca log tidak menulis log baru untuk dirinya. Retention
berlaku pada arsip/diagnostik dengan kuota default 64 MiB.

- [ ] Data akun dan unit cocok dengan akun yang diketahui.
- [ ] JSON valid dan tidak membawa token/cookie/license.
- [ ] Error jaringan/401/partial dapat dibedakan.
- [ ] Tail/follow responsif dan tidak menampilkan rahasia atau kontrol terminal.

## 7. Install/uninstall program

Mode installer program MVP adalah binary-only. Sebelum ada artifact:

```bash
./vie install --dry-run
```

Exit 2 `binary_required` pada mode source adalah perilaku yang diharapkan.
Tidak ada binary yang disiapkan diam-diam dan source tidak disalin sebagai
instalasi sistem. Uji otomatis memakai ELF sintetis untuk filesystem/rollback;
itu tidak membuktikan self-install Nuitka.

Sesudah artifact tersedia dan build telah diizinkan, barulah lakukan uji nyata
install/upgrade user-local, sudo, checksum/manifest, source executable luar,
serta uninstall pada prefix pengujian. Jangan menjalankan build untuk melewati
gerbang review ini.

Rencana uninstall dapat ditinjau tanpa menghapus apa pun:

```bash
./vie uninstall --prefix "$HOME/.local" --keep-config --dry-run
```

Uninstall nyata dilakukan terakhir setelah semua pengujian yang memerlukan sesi.
Baca daftar target dan prompt default No; `--yes` menghapus konfirmasi, bukan
validasi. Prefix terpisah tidak memindahkan lokasi state akun. Gunakan
`--keep-config` untuk mempertahankan sesi/profil/log. Cache browser vendor tidak
dihapus oleh uninstaller.

- [ ] Artifact nyata lulus self-install, upgrade, dan uninstall — pending build.
- [ ] Kepemilikan state sudo benar pada Ubuntu native — pending environment native.

## 8. Mencatat hasil dan gerbang berikutnya

Untuk setiap percobaan, catat command tanpa rahasia, OS/arch, versi source/SDK/
browser, exit code, hasil yang diharapkan, dan hasil aktual. Jangan membagikan
session.json, env mentah, cookie, password, OTP, atau query callback OAuth.
Output env masked, doctor JSON, dan cuplikan log yang sudah direview cukup untuk
triage awal.

Semua checkbox produksi di panduan ini menunggu uji pengguna. Setelah hasilnya
direview dan revisi yang diperlukan selesai, baru pertimbangkan build GitHub
Actions. Commit, push, build, dan release tetap memerlukan instruksi berikutnya;
kelulusan mock test tidak memicu salah satunya.
