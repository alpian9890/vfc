"""SDK-only headless lifecycle. No browser download except explicit provisioning."""

from contextlib import contextmanager, redirect_stderr, redirect_stdout
from datetime import datetime, timezone
import hashlib
import importlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit

from vie.adapters.storage.config import Config
from vie.adapters.browser.binaries import validate_elf
from vie.adapters.storage.environment import Environment
from vie.adapters.storage.files import atomic_write, ensure_dir, file_error, file_lock, kernel_identity
from vie.adapters.storage.paths import StatePaths
from vie.adapters.storage.session import parse_expiry, validate_token
from vie.core.deadlines import deadline
from vie.core.errors import AppError, ExitCode
from vie.core.models import Session, UserIdentity
from vie.core.useragents import effective_user_agent
from vie.presentation.prompts import Terminal


def driver_binary() -> Path:
    # Distribution metadata can be synthetic under Nuitka. Resolve package
    # resources from its module spec, as Playwright resolves its own driver.
    # Looking up this top-level spec does not import or start the SDK.
    if globals().get("__compiled__") is not None:
        # Package files share the extraction root in standalone/onefile mode.
        return Path(__file__).resolve().parents[3] / "playwright" / "driver" / "node"
    spec = importlib.util.find_spec("playwright")
    if spec is None or not spec.origin:
        raise file_error("Lokasi package Playwright tidak tersedia.")
    return Path(spec.origin).parent / "driver" / "node"


@contextmanager
def quiet_sdk():
    # A real null descriptor also works when the driver inherits stderr.
    with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
        yield


def sdk_failure(error: Exception, *, provisioning: bool = False) -> AppError:
    name = type(error).__name__
    if any(text in str(error) for text in ("Running as root without --no-sandbox", "No usable sandbox", "Failed to move to new namespace")):
        return AppError("browser_sandbox_unavailable", "Chromium menolak sandbox di lingkungan ini. Gunakan Linux native sebagai user biasa, atau pilih --no-browser-sandbox secara eksplisit untuk kompatibilitas proses vie.", ExitCode.BROWSER)
    if name == "CloakBrowserLicenseError":
        text = str(error).lower()
        if any(word in text for word in ("unreachable", "could not be validated", "couldn't verify", "network")):
            return AppError("license_network", "Layanan license tidak dapat dijangkau; key tidak dianggap salah.", ExitCode.NETWORK)
        return AppError("license_rejected", "Vendor menolak key/entitlement atau batas sesi; periksa license Anda.", ExitCode.CONFIGURATION)
    if name == "BinaryVerificationError":
        return AppError("browser_verification", "Verifikasi keaslian/integritas browser gagal; unduhan tidak dipakai.", ExitCode.BROWSER)
    return AppError("browser_provision_failed" if provisioning else "browser_failed",
                    "Provisioning vendor gagal; periksa jaringan, key, dan disk." if provisioning else
                    "Browser/driver gagal; periksa library OS, sandbox, key, dan profil yang sedang dipakai melalui vie doctor --launch-browser.", ExitCode.BROWSER)


def trusted_auth_origin(url: str, host: str) -> bool:
    try:
        parsed = urlsplit(url)
        return (parsed.scheme == "https" and parsed.hostname == host and parsed.port in {None, 443}
                and parsed.username is None and parsed.password is None)
    except ValueError:
        return False


def google_consent_page(url: str, text: str) -> bool:
    # OAuth query parameters (including nested continue URLs) describe the
    # eventual request, not the page Google is currently displaying.
    path = urlsplit(url).path.lower().rstrip("/")
    if re.search(r"/(?:identifier|pwd|challenge|accountchooser)(?:/|$)", path):
        return False
    return (path in {"/signin/oauth/consent", "/o/oauth2/consent", "/o/oauth2/v2/consent"}
            or any(value in text for value in ("wants access to", "wants to access", "ingin mengakses")))


class CloakBrowserProvider:
    def __init__(self, paths: StatePaths, config: Config, env: Environment, terminal: Terminal):
        self.paths, self.config, self.env, self.terminal = paths, config, env, terminal

    def local_binary(self, override: str | Path | None = None) -> Path | None:
        found = self.env.browser_location(config=self.config, override=override)
        return found.path if found is not None else None

    def key(self) -> str:
        value = self.env.get("CLOAKBROWSER_LICENSE_KEY").value
        if not value:
            raise file_error("CLOAKBROWSER_LICENSE_KEY belum siap. Isi env privat atau license store vendor dengan key milik Anda.")
        if len(value) > 8192 or any(ord(c) < 33 or ord(c) > 126 for c in value):
            raise file_error("License key mengandung karakter/ukuran yang tidak valid.")
        return value

    def sdk(self):
        try:
            return importlib.import_module("cloakbrowser")
        except ImportError as error:
            missing = getattr(error, "name", None)
            module = f" ({missing})" if isinstance(missing, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]{0,120}", missing) else ""
            raise file_error(f"Dependency SDK CloakBrowser tidak dapat diimpor{module}. Pasang requirements/browser.txt untuk source atau periksa kelengkapan artifact.") from None

    @contextmanager
    def sdk_environment(self, binary: Path | None):
        for key in ("CLOAKBROWSER_DOWNLOAD_URL", "CLOAKBROWSER_SKIP_CHECKSUM"):
            if self.env.get(key).value is not None:
                raise file_error(f"Override {key} tidak didukung. Gunakan kanal resmi dan verifikasi vendor standar.")
        sentinel = object()
        old = os.environ.get("CLOAKBROWSER_BINARY_PATH", sentinel)
        old_update = os.environ.get("CLOAKBROWSER_AUTO_UPDATE", sentinel)
        try:
            os.environ["CLOAKBROWSER_AUTO_UPDATE"] = "false"
            if binary is not None:
                os.environ["CLOAKBROWSER_BINARY_PATH"] = str(binary)
            yield
        finally:
            if old is sentinel:
                os.environ.pop("CLOAKBROWSER_BINARY_PATH", None)
            else:
                os.environ["CLOAKBROWSER_BINARY_PATH"] = old
            if old_update is sentinel:
                os.environ.pop("CLOAKBROWSER_AUTO_UPDATE", None)
            else:
                os.environ["CLOAKBROWSER_AUTO_UPDATE"] = old_update

    def provision(self) -> dict[str, object]:
        self._browser_home()
        key = self.key()
        with quiet_sdk():
            sdk = self.sdk()
        if shutil.disk_usage(self.paths.user.home).free < 1073741824:
            raise file_error("Provisioning browser memerlukan setidaknya 1 GiB ruang bebas sementara.")
        self.paths.ensure()
        existing = self.local_binary()
        try:
            with deadline(300), self.sdk_environment(existing), quiet_sdk():
                binary = Path(sdk.ensure_binary(license_key=key, release_channel="stable"))
            validate_elf(binary)
        except AppError:
            raise
        except Exception as error:
            raise sdk_failure(error, provisioning=True) from None
        user = self.paths.user
        metadata = {"schema_version": 1, "path": str(binary), "provisioned_at": datetime.now(timezone.utc).isoformat()}
        atomic_write(self.paths.root / "browser.json", json.dumps(metadata).encode(), user.uid, user.gid)
        return {"browser": str(binary), "download": "explicit", "status": "ready"}

    def _browser_home(self) -> None:
        if Path.home() != self.paths.user.home:
            raise file_error("HOME proses tidak cocok dengan database user; perbaiki environment sebelum memakai SDK.")

    def _ordinary_user(self, *, sandbox: bool = True) -> None:
        identity = kernel_identity()
        privileged = (identity[0] == 0 or identity[2] != 0) if identity is not None else os.geteuid() == 0
        if sandbox and privileged:
            raise file_error("Browser dengan sandbox memerlukan proses tanpa hak root/capability kernel. Gunakan user biasa atau pilih --no-browser-sandbox secara eksplisit.")
        self._browser_home()

    @contextmanager
    def context(self, *, override=None, profile: Path | None = None, temporary: bool = False, sandbox: bool = True):
        self._ordinary_user(sandbox=sandbox)
        binary = self.local_binary(override)
        if binary is None:
            raise file_error("Browser belum tersedia; jalankan vie install --browser-only sebagai user biasa.")
        key = self.key()
        with quiet_sdk():
            sdk = self.sdk()
        self.paths.ensure()
        user = self.paths.user
        temporary_dir = tempfile.TemporaryDirectory(prefix="vie-browser-check-") if temporary else None
        selected = Path(temporary_dir.name) if temporary_dir else (profile or Path(self.config.profile_dir or self.paths.profile))
        context = None
        old_umask = os.umask(0o077)
        try:
            ensure_dir(selected, user.uid, user.gid)
            lock_id = hashlib.sha256(str(selected).encode()).hexdigest()[:24]
            with file_lock(self.paths.locks / f"profile-{lock_id}.lock", user.uid, user.gid, blocking=False):
                with self.sdk_environment(binary):
                    try:
                        with deadline(self.config.launch_timeout), quiet_sdk():
                            context = sdk.launch_persistent_context(
                                str(selected), headless=True, license_key=key,
                                user_agent=effective_user_agent(self.config.user_agent),
                                timeout=self.config.launch_timeout * 1000,
                                chromium_sandbox=sandbox, stealth_args=False, humanize=False,
                                locale="en-US", timezone=self.config.timezone or "UTC",
                            )
                        yield context
                    finally:
                        if context is not None:
                            already_failing = sys.exc_info()[0] is not None
                            try:
                                with deadline(5), quiet_sdk():
                                    context.close()
                            except Exception:
                                if not already_failing:
                                    raise
        except AppError:
            raise
        except TimeoutError:
            if context is not None:
                raise
            raise AppError("browser_timeout", "Launch browser melewati deadline.", ExitCode.BROWSER) from None
        except Exception as error:
            raise sdk_failure(error) from None
        finally:
            os.umask(old_umask)
            if temporary_dir:
                temporary_dir.cleanup()

    def check_driver(self) -> None:
        """Start the SDK's local Node transport; no browser or license is needed."""
        phase = "node"
        try:
            with quiet_sdk(), deadline(self.config.launch_timeout):
                node = driver_binary()
                validate_elf(node)
                probe = subprocess.run([str(node), "--version"], stdin=subprocess.DEVNULL,
                                       capture_output=True, timeout=min(10, self.config.launch_timeout), check=False)
                if probe.returncode:
                    missing = re.search(rb"error while loading shared libraries: ([A-Za-z0-9_.+-]{1,100}):", probe.stderr[:8192])
                    detail = f" Library OS belum tersedia: {missing.group(1).decode('ascii')}." if missing else ""
                    raise AppError("driver_start_failed", f"Executable Node gagal dimulai (exit {probe.returncode}).{detail}", ExitCode.BROWSER)
                phase = "sdk"
                self.sdk()
                phase = "transport"
                api = importlib.import_module("playwright.sync_api")
                with api.sync_playwright() as driver:
                    if driver.chromium.name != "chromium":
                        raise ValueError("Unexpected driver response")
        except AppError:
            raise
        except Exception as error:
            kind = type(error).__name__
            if not re.fullmatch(r"[A-Za-z_]{1,80}", kind):
                kind = "Error"
            missing = Path(error.filename).name if isinstance(error, FileNotFoundError) and error.filename else None
            detail = f" File runtime belum tersedia: {missing}." if missing in {"cacert.pem", "ca-certificates.crt", "openssl.cnf", "node", "cli.js"} else ""
            raise AppError("driver_probe_failed", f"Pemeriksaan driver gagal pada tahap {phase} ({kind}).{detail}", ExitCode.BROWSER) from None

    def check_launch(self, override=None, *, sandbox: bool = True) -> dict[str, object]:
        with self.context(override=override, temporary=True, sandbox=sandbox) as context:
            page = context.new_page()
            page.goto("about:blank", timeout=self.config.launch_timeout * 1000)
            ua = page.evaluate("navigator.userAgent")
        if ua != effective_user_agent(self.config.user_agent):
            raise AppError("browser_ua_mismatch", "UA yang dikembalikan browser berbeda dari UA efektif vie; periksa adapter/versi browser.", ExitCode.BROWSER)
        return {"headless": True, "user_agent": ua, "launch": "OK"}

    def login(self, *, timeout_seconds: int, email: str | None = None, password_stdin: bool = False,
              override=None, profile: Path | None = None, screenshot_on_fail: bool = False, sandbox: bool = True) -> Session:
        try:
            with deadline(timeout_seconds):
                with self.context(override=override, profile=profile, sandbox=sandbox) as context:
                    page = context.pages[0] if context.pages else context.new_page()
                    try:
                        return self._login_pages(page, timeout_seconds, email, password_stdin)
                    except (AppError, TimeoutError):
                        if screenshot_on_fail:
                            self._diagnostic(page)
                        raise
        except TimeoutError:
            raise AppError("verification_timeout", "Deadline login/verifikasi terlampaui; profil dan sesi lama dipertahankan.", ExitCode.VERIFICATION) from None

    def _login_pages(self, page, timeout_seconds: int, email: str | None, password_stdin: bool) -> Session:
        stop = time.monotonic() + timeout_seconds
        page.set_default_timeout(1000)
        page.goto("https://viefaucet.com/login", wait_until="domcontentloaded", timeout=min(timeout_seconds, 30) * 1000)
        if trusted_auth_origin(page.url, "viefaucet.com"):
            # This path is reached only when a fresh browser login is required.
            # Do not accept an old token left in the persistent SPA profile.
            page.evaluate("localStorage.removeItem('auth_token'); localStorage.removeItem('auth_token_expired_at');")
        email_sent = password_sent = started = False
        consent_view = None
        pending_consent_view = None
        bootstrap_waits = 0
        otp_count = 0
        otp_sent_at = 0.0
        last_status = ""
        last_status_at = 0.0
        unknown_since = None
        password = None
        while time.monotonic() < stop:
            host = urlsplit(page.url).hostname
            if not trusted_auth_origin(page.url, host) or host not in {"viefaucet.com", "accounts.google.com"}:
                raise AppError("auth_origin_unknown", "Origin autentikasi harus HTTPS pada host/port yang diizinkan; input tidak dikirim.", ExitCode.VERIFICATION)
            if host == "viefaucet.com":
                material = page.evaluate("({token: localStorage.getItem('auth_token'), expiry: localStorage.getItem('auth_token_expired_at')})")
                if started and isinstance(material, dict) and material.get("token"):
                    token = validate_token(material["token"])
                    try:
                        expiry = parse_expiry(material.get("expiry"))
                    except (ValueError, TypeError):
                        expiry = None  # numeric expiry unit is not guessed
                    return Session(token, UserIdentity("pending-verification", email=email), expiry, page.evaluate("navigator.userAgent"))
                if not started:
                    # Prefer the SPA control, so its own interceptors/fingerprint
                    # context participate in the normal login bootstrap.
                    google_control = page.get_by_role("button", name=re.compile("Google", re.I)).first
                    if not google_control.count():
                        google_control = page.get_by_role("link", name=re.compile("Google", re.I)).first
                    if google_control.count():
                        google_control.click()
                        started = True
                        continue
                    if bootstrap_waits < 2:
                        bootstrap_waits += 1
                        page.wait_for_timeout(1500)
                        continue
                    # Keep bootstrap request and cookies in the browser's own origin.
                    response = page.evaluate("""async () => {
                        try {
                            const r = await fetch('/api/auth/login/google?redirectTo=/app/dashboard', {credentials:'same-origin'});
                            if (!r.ok || !(r.headers.get('content-type') || '').includes('json')) return {blocked:true};
                            return await r.json();
                        } catch (_) { return {blocked:true}; }
                    }""")
                    if isinstance(response, dict) and response.get("blocked"):
                        raise AppError("auth_service_unavailable", "Bootstrap login gagal jaringan/challenge; profil dan sesi lama dipertahankan.", ExitCode.NETWORK)
                    redirect = response.get("redirectUrl") if isinstance(response, dict) else None
                    if not isinstance(redirect, str) or not trusted_auth_origin(redirect, "accounts.google.com"):
                        raise AppError("auth_redirect_unknown", "Redirect login resmi tidak dikenali; adapter perlu diverifikasi terhadap alur layanan.", ExitCode.API_CONTRACT)
                    page.goto(redirect, wait_until="domcontentloaded", timeout=min(timeout_seconds, 30) * 1000)
                    started = True
                page.wait_for_timeout(1500)
                continue
            if host != "accounts.google.com":
                raise AppError("auth_origin_unknown", "Origin autentikasi tidak dikenali; kredensial tidak dikirim.", ExitCode.VERIFICATION)
            text = page.locator("body").inner_text(timeout=1000).lower()
            if any(value in text for value in ("wrong password", "couldn't find your google account", "account has been disabled", "sandi salah", "password salah")):
                raise AppError("authentication_rejected", "Google menolak akun/password; tidak ada retry kredensial otomatis.", ExitCode.AUTHENTICATION)
            if any(value in text for value in ("browser or app may not be secure", "verify you're not a robot", "use your passkey", "insert your security key")):
                raise AppError("unsupported_verification", "Google meminta pemeriksaan yang tidak didukung headless CLI; login dihentikan.", ExitCode.VERIFICATION)
            email_box = page.locator('input[type="email"]:visible, input[name="identifier"]:visible, input[autocomplete="username"]:visible').first
            password_box = page.locator('input[type="password"]:visible').first
            code_box = page.locator('input[autocomplete="one-time-code"]:visible, input[name="totpPin"]:visible, input[name="idvPin"]:visible').first
            if not code_box.count() and any(value in text for value in ("enter the code", "verification code", "authenticator", "masukkan kode")):
                code_box = page.locator('input[type="tel"]:visible, input[inputmode="numeric"]:visible').first
            email_visible, password_visible = bool(email_box.count()), bool(password_box.count())
            consent = google_consent_page(page.url, text)
            if not consent or email_visible or password_visible:
                pending_consent_view = None
            handled = False
            if email_visible and not email_sent:
                email = email or self.terminal.ask("Email Google: ")
                if not email or "@" not in email:
                    raise AppError("email_required", "Email Google tidak valid.", ExitCode.USAGE)
                email_box.fill(email)
                page.locator("#identifierNext").click()
                email_sent = handled = True
            elif password_visible and not password_sent:
                password = self.terminal.password_stdin() if password_stdin else self.terminal.ask("Password Google: ", secret=True)
                if not password:
                    raise AppError("password_required", "Password tidak boleh kosong.", ExitCode.USAGE)
                password_box.fill(password)
                password = None
                page.locator("#passwordNext").click()
                password_sent = handled = True
            elif code_box.count():
                if time.monotonic() - otp_sent_at > 3:
                    if otp_count >= 3:
                        raise AppError("otp_attempts", "Batas tiga input OTP tercapai.", ExitCode.VERIFICATION)
                    code = self.terminal.ask("Kode verifikasi: ", secret=True, verification=True)
                    code_box.fill(code)
                    code = None
                    button = page.locator("#totpNext, #idvPreregisteredPhoneNext, #idvAnyPhonePinNext").first
                    if not button.count():
                        button = page.get_by_role("button", name=re.compile(r"^(Next|Berikutnya)$", re.I)).first
                    button.click()
                    otp_count += 1
                    otp_sent_at = time.monotonic()
                handled = True
            elif email_visible or password_visible:
                handled = True  # pending navigation; never resubmit credentials
            elif consent:
                view = (urlsplit(page.url).path, text)
                button = page.get_by_role("button", name=re.compile(r"^(Allow|Continue|Izinkan|Lanjutkan)$", re.I)).last
                if view == consent_view:
                    handled = True
                elif button.count() and button.is_enabled():
                    if len(text) > 12000:
                        raise AppError("consent_too_long", "Informasi consent terlalu panjang untuk ditinjau lengkap pada alur CLI ini.", ExitCode.VERIFICATION)
                    # Require the same view on consecutive polls so a partially
                    # rendered consent page is not presented for approval.
                    if pending_consent_view == view:
                        self.terminal.say("Permintaan persetujuan Google untuk layanan yang sedang dibuka; tinjau akun dan akses yang diminta.")
                        self.terminal.say(text)
                        if not self.terminal.confirm("Setujui akses ini?", verification=True):
                            raise AppError("consent_declined", "Persetujuan dibatalkan.", ExitCode.VERIFICATION)
                        consent_view = view
                        button.click()
                    pending_consent_view = view
                    handled = True
                else:
                    pending_consent_view = None
            elif "choose an account" in text or "accountchooser" in urlsplit(page.url).path.lower():
                email = email or self.terminal.ask("Email akun yang dipilih: ")
                account = page.get_by_text(email, exact=True).first
                if not account.count():
                    raise AppError("account_chooser", "Akun yang diminta tidak tersedia pada pemilih akun.", ExitCode.VERIFICATION)
                account.click()
                handled = True
            elif any(value in text for value in ("check your phone", "tap yes", "open the gmail app", "tap the number", "periksa ponsel", "ketuk ya", "ketuk angka")):
                match = re.search(r"(?:tap|number|ketuk angka)\s+(\d{1,3})\b", text)
                status = f"Ketuk angka {match.group(1)} di HP Anda." if match else "Selesaikan persetujuan pada HP Anda."
                if status != last_status or time.monotonic() - last_status_at >= 15:
                    self.terminal.say(status)
                    last_status = status
                    last_status_at = time.monotonic()
                handled = True
            elif "choose how you want to" in text or "pilih cara" in text:
                options = []
                for role in ("link", "button"):
                    choices = page.get_by_role(role, name=re.compile(r"code|phone|authenticator|notification|kode|ponsel", re.I))
                    for index in range(min(choices.count(), 8)):
                        choice = choices.nth(index)
                        options.append((choice, choice.inner_text(timeout=1000)))
                if not options:
                    raise AppError("verification_methods_unknown", "Daftar metode verifikasi belum dikenali.", ExitCode.VERIFICATION)
                for index, (_, label) in enumerate(options, 1):
                    self.terminal.say(f"{index}. {label[:200]}")
                selection = self.terminal.ask("Pilih metode verifikasi: ", verification=True)
                if not selection.isdigit() or not 1 <= int(selection) <= len(options):
                    raise AppError("verification_choice", "Pilihan metode tidak valid.", ExitCode.VERIFICATION)
                options[int(selection) - 1][0].click()
                handled = True
            if handled:
                unknown_since = None
            else:
                unknown_since = unknown_since or time.monotonic()
                # DOMContentLoaded does not guarantee Google's dynamic form is
                # visible. Poll briefly within the overall login deadline.
                if time.monotonic() - unknown_since > 15:
                    if consent:
                        raise AppError("consent_unknown", "Tombol persetujuan belum tersedia atau tidak dikenali; persetujuan tidak diminta.", ExitCode.VERIFICATION)
                    raise AppError("unknown_challenge", "Halaman/verifikasi Google belum dikenali; tidak ada input spekulatif.", ExitCode.VERIFICATION)
            page.wait_for_timeout(1500)
        raise TimeoutError

    def _diagnostic(self, page) -> None:
        # Screenshot is opt-in, private, and must not override the actual login error.
        try:
            from vie.adapters.storage.files import ensure_dir
            user = self.paths.user
            ensure_dir(self.paths.logs, user.uid, user.gid)
            directory = self.paths.logs / "diagnostics"
            ensure_dir(directory, user.uid, user.gid)
            image = page.screenshot(timeout=2000, full_page=False)
            if len(image) <= min(self.config.total_max_bytes // 4, 4194304):
                from vie.observability.logs import SafeLogger
                with file_lock(self.paths.locks / "log.lock", user.uid, user.gid):
                    SafeLogger(self.paths, self.config)._prune(len(image))
                    atomic_write(directory / f"login-{time.time_ns()}.png", image, user.uid, user.gid)
        except Exception:
            pass
