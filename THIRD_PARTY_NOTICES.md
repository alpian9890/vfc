# Third-party notices

Kode proyek mengikuti [LICENSE](LICENSE). Source menggunakan dependency eksternal;
repo ini tidak memuat salinan source library atau executable browser vendor.

| Dependency langsung | Kandidat versi | Lisensi source / rujukan |
|---|---|---|
| TOML Kit | 0.13.2 | [MIT / source](https://github.com/python-poetry/tomlkit) |
| CloakBrowser Python SDK (opsional source) | 0.8.1 | [MIT / source](https://github.com/CloakHQ/CloakBrowser) |

SDK membawa dependency transitif, termasuk Playwright/driver, HTTPX, dan
cryptography. Versi runtime testing dipatok pada `requirements/linux-runtime.lock`.
Arsip binary menyertakan direktori `licenses/` dengan file lisensi/notices dari
distribution yang terpasang saat build, notices driver/Node, lisensi CPython,
dan Nuitka Runtime Library Exception. `licenses/inventory.json` serta build-info
mencatat versi yang dipakai; inventaris mencakup juga paket tool build.

Compiled browser CloakBrowser mempunyai
[lisensi tersendiri](https://github.com/CloakHQ/CloakBrowser/blob/main/BINARY-LICENSE.md).
Browser diperoleh user dari kanal resmi dengan key/entitlement miliknya dan tidak
menjadi asset rilis `vie`. Lisensi wrapper tidak dianggap hak redistribusi browser.
