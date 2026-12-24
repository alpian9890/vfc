# Dependency source dan lock

- `source.txt`: TOML Kit 0.13.2, dependency kecil untuk perubahan konfigurasi.
- `browser.txt`: menambahkan SDK CloakBrowser 0.8.1 beserta dependency transitif
  untuk login/provisioning. Stock Chromium tidak diperlukan.
- Pengujian otomatis memakai stdlib unittest; SDK nyata diganti fake dalam test.

`linux-runtime.lock` mematok closure runtime untuk CPython 3.12 pada Ubuntu
24.04. Playwright 1.65.3 dipilih mengikuti batas SDK `<1.66`.
`build.lock` mematok compiler Python dan dependency packaging khusus Actions.
Versi Python dan action dikunci pada workflow; versi GCC/OS aktual serta hash
kedua lock masuk build-info. Lock versi ini belum memuat hash seluruh wheel
dan tidak mengklaim hasil binary identik byte demi byte.

Panduan source menggunakan pip `--only-binary=:all:` dan `--no-compile` agar tidak
menjalankan build paket atau membuat cache bytecode. Tidak ada compiler/Nuitka
yang diperlukan untuk source. SDK dan browser mempunyai ukuran unduhan terpisah;
unduhan browser hanya dilakukan melalui command provisioning yang eksplisit.

Lihat [panduan uji](../docs/testing.md). Jangan memasang dependency build di lokal.
