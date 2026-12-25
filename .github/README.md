# GitHub Actions

`workflows/build.yml` membangun binary testing pada runner native amd64 dan
`ubuntu-24.04-arm`, melalui push kode ke main atau manual dispatch. Permission
workflow hanya `contents: read`; PAT pengguna tidak disimpan pada workflow.

Pipeline menjalankan suite source, tes owner native privileged, build standalone
dan uji driver, lalu onefile dan self-install/uninstall. Container Ubuntu 24.04
minimal tanpa Python/Node terpisah menjalankan driver lokal dengan jaringan
dinonaktifkan. SDK tidak mengunduh atau membuka browser saat tes ini. Backend C
memakai Clang; cache kompilasi disimpan lintas run, termasuk jika smoke test
gagal setelah kompilasi berhasil.

Konfigurasi Nuitka pada `tools/nuitka-package.config.yml` mengizinkan penelusuran
dependency sistem Node agar `libatomic.so.1` pada ARM64 ikut dalam payload.
RUNPATH driver disiapkan relatif terhadap direktori payload, sehingga Node
menemukan library tersebut setelah ekstraksi onefile. User tetap tidak perlu
memasang Node/Python terpisah.

Artifact memakai tar agar permission executable terjaga. Isinya satu binary,
SHA-256, build-info dengan commit/run/versi dependency, dan notices dependency.
Build toolchain hanya dipasang pada runner Actions. Tidak ada workflow release,
tag, atau build amd64 pada tahap testing ARM64 ini.
