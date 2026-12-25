# HTTP progress, usage, dan startup binary

`vie 0.1.0.dev7` mengambil snapshot dashboard lewat HTTP saja. Empat endpoint
tetap dipakai: `/api/user/me`, `/api/user/stats`, `/api/faucet/info`, `/api/home`.
Respons API tidak dicache dan command ini tidak menjalankan SDK/browser.

```bash
vie dashboard
vie dashboard --no-spinner
vie dashboard --ipv4
vie dashboard --ipv6
vie dashboard --json
time vie dashboard --quiet
```

Progres aktif ditampilkan di stderr pada TTY dengan spinner Braille dan elapsed
time monotonic pada satu baris sementara. Path dipendekkan sesuai lebar terminal
dan baris dibersihkan setelah request selesai. Tidak ada baris hasil permanen
per request. Warna mengikuti latensi seperti pada referensi seofast, hijau
untuk <2 detik, kuning untuk 2–<5 detik, dan merah untuk >=5 detik atau retry.
Ini indikator latensi HTTP yang juga dipengaruhi DNS dan server. `NO_COLOR`
menonaktifkan warna, sedangkan `TERM=dumb` menonaktifkan animasi.

IN/OUT tampil terpisah setelah task YouTube selesai dan pada ringkasan `[net]`
command. Terminal noninteraktif dan `--no-spinner` hanya mendapat ringkasan
statis. `--quiet` menyembunyikan progres/ringkasan HTTP. `--json` menghasilkan
JSON bersih tanpa spinner atau ringkasan stderr, dan menambahkan metrik di
`data.network`. Detail status, fase dan reuse koneksi tersedia pada metrik itu.

Progress bar `vie start --youtube-views` memakai deadline monotonic, waktu
pecahan dan refresh 25 ms (maksimum sekitar 40 frame per detik). Task satu detik
dimulai pada 0% dan melewati progres antara sebelum 100%. Terminal noninteraktif
tetap memakai checkpoint seperempat agar output terbatas. Durasi penuh tetap
ditunggu saat `--quiet`, `--json`, atau output terminal gagal ditulis.

Setiap transmisi dicatat, termasuk retry/reconnect/redirect dan byte parsial
sebelum error. Header, bearer token, body response, query/fragment URL, cookie,
dan kredensial proxy tidak dimasukkan ke metrik. `requests` memuat status,
kode error, fase, keluarga IP, reuse koneksi, ukuran, durasi, dan fase timing.

IN/OUT adalah estimasi data HTTP, bukan total tagihan ISP. Body dihitung dalam
bentuk terkompresi yang diterima; header respons diestimasi dari hasil parsing.
Overhead DNS/TLS/TCP/IP, framing chunked, dan retransmisi tidak dihitung. Ukuran
body setelah decode juga tersedia terpisah. `elapsed_s` menjumlahkan durasi
percobaan HTTP dan backoff; waktu browser/prompt login tidak dimasukkan.

Transport memakai koneksi HTTPS HTTP/1.1 persisten dengan SSL context yang sama
selama satu command. Respons dibaca sampai tuntas sebelum koneksi dipakai ulang.
Koneksi ditutup saat server meminta close, respons terputus/rusak, batas ukuran
terlampaui, deadline, atau Ctrl-C. Reconnect masuk anggaran tiga transmisi per
GET; 401 dan kegagalan verifikasi TLS tidak diulang. `Retry-After` numerik
dihormati jika masih muat dalam deadline.

Kebijakan `auto` melakukan lookup dan koneksi IPv4 terlebih dahulu, lalu IPv6
bila alamat/koneksi IPv4 gagal. Cache DNS bersifat lokal per client, 60 detik;
tidak ada monkeypatch socket global atau perubahan jaringan browser. Keluarga
IP pada koneksi melalui proxy menjelaskan koneksi ke proxy. Proxy HTTP CONNECT
dari environment dan `NO_PROXY` didukung. Scheme proxy yang belum didukung
ditolak secara eksplisit, tanpa fallback direct.

Field baru berikut mempunyai default kompatibel pada config lama:

```toml
[http]
timeout = 30
max_response_bytes = 2097152
address_family = "auto"        # auto, ipv4, ipv6
connect_timeout = 5            # anggaran koneksi TCP per keluarga alamat
dashboard_timeout = 30         # batas total snapshot, termasuk retry
```

Gzip/deflate diproses memakai stdlib dengan batas body terkompresi dan hasil
dekompresi. Endpoint pelengkap yang tidak sempat dikirim karena deadline total
menjadi warning/partial; identitas wajib tetap harus berhasil. TLS hostname/SNI,
UA efektif, same-origin redirect, Decimal, dan penyimpanan sesi tetap berlaku.

## Cache runtime onefile

Distribusi tetap satu binary. Payload diekstrak ke home database user proses:
`~/.cache/viefaucet/runtime/<versi>-<commit>-<arsitektur>/`. Ini cache runtime,
bukan compiler atau SDK yang dipasang ke Python sistem. Launch pertama dapat
lebih lambat; launch berikutnya memakai payload yang sudah ada.

Bootstrap native memeriksa rantai owner/permission dan menolak symlink sebelum
mengeksekusi payload. Cache aplikasi memakai direktori 0700 dan file privat.
Lock ekstraksi melindungi cold start bersamaan; lease bertahan selama proses
berjalan. Perawatan mempertahankan build saat ini dan satu rollback, menghapus
build lama yang bertanda milik vie dan sedang tidak aktif. Cache build aktif
dapat bertahan sementara melewati retensi sampai command selesai.

Cache tetap ada setelah program ditutup/uninstall. Manifest program dan state
akun tetap terpisah. Help/version tetap tidak mengubah `~/.viefaucet`, tetapi
first launch binary membuat cache runtime. Source tidak membuat cache ini.

Build dan perubahan bootstrap compiler hanya dijalankan di GitHub Actions.
Compiler dipin ke Nuitka 4.4.4; upgrade compiler mewajibkan review guard native.
CI menguji payload hangat, permission, penolakan symlink, cold start bersamaan,
SDK/driver, self-install, dan container Ubuntu tanpa Python/Node terpisah.

## Membandingkan performa

Bandingkan median beberapa `vie --version` untuk startup hangat, lalu waktu
command dashboard dengan `data.network.elapsed_s`. Sampel HTTP dapat berubah
karena DNS, TLS, server, dan koneksi internet. Gunakan jeda antar percobaan.
Pengujian command terpisah tidak memakai koneksi TCP dari command sebelumnya.
Jangan menyamakan waktu HTTP dengan total waktu proses.

Baseline sebelum tuning: binary dev5 `--version` median 3,49 detik dari tiga
percobaan; source 0,36 detik. Satu snapshot baseline HTTP memakai empat koneksi
IPv6, total 6,15 detik, body 6.499 byte. Ini sampel lingkungan lokal, bukan SLA.

Hasil binary dev6 dari [run 51652314446](https://github.com/alpian9890/vfc/actions/runs/51652314446),
setelah dipasang di `/usr/local/bin/vie` pada mesin lokal yang sama:

| Pengukuran | Hasil |
|---|---:|
| Launch pertama `--version` dengan cache kosong | 2,782 s |
| Median lima startup hangat `--version` | 0,333 s |
| Dashboard JSON: total proses / HTTP | 2,287 s / 1,359 s |
| Dashboard terminal: total proses / HTTP | 1,557 s / 0,69 s |
| JSON: estimasi IN / OUT | 5.943 / 2.272 byte |
| JSON: body encoded / decoded | 1.984 / 6.242 byte |

Kedua snapshot mendapat empat HTTP 200, tanpa retry, memakai IPv4 dan tiga
reuse koneksi. Terminal benar-benar diuji melalui PTY dengan animasi aktif;
JSON tidak menulis progres ke stderr. Dua snapshot ini bukan benchmark
statistik server. Startup hangat dibandingkan dengan baseline lingkungan yang
sama; waktu cold start mencakup ekstraksi payload.

Cache payload build ini memakai sekitar 203,7 MiB di disk, terpisah dari
binary 46,75 MiB dan cache browser vendor. Retensi di atas membatasi payload
build lama; tidak ada compiler atau toolchain yang dipasang di mesin lokal.
SDK/driver serta launch browser `about:blank` lulus setelah upgrade. Config,
session, nilai env yang sudah ada, dan empat file profil yang diperiksa tetap
sama. Rincian bukti ada di [test-results.md](test-results.md).
