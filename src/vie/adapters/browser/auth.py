"""Headless OAuth pages, explicit account/consent choices, and bounded transitions."""

import re
import time
from urllib.parse import urlsplit

from vie.adapters.browser.diagnostics import browser_failure, exception_name, navigation_changed, sdk_timeout, target_closed
from vie.adapters.storage.session import parse_expiry, validate_token
from vie.core.errors import AppError, ExitCode
from vie.core.models import Session, UserIdentity


def trusted_auth_origin(url: str, host: str) -> bool:
    try:
        parsed = urlsplit(url)
        return (parsed.scheme == "https" and parsed.hostname == host and parsed.port in {None, 443}
                and parsed.username is None and parsed.password is None)
    except ValueError:
        return False


def google_consent_page(url: str, text: str) -> bool:
    path = urlsplit(url).path.lower().rstrip("/")
    if re.search(r"/(?:identifier|pwd|challenge|accountchooser)(?:/|$)", path):
        return False
    return (path in {"/signin/oauth/consent", "/o/oauth2/consent", "/o/oauth2/v2/consent"}
            or any(value in text for value in ("wants access to", "wants to access", "ingin mengakses")))


EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,63}")


class LoginFlow:
    def __init__(self, page, terminal, timeout, email, password_stdin, diagnostics, *, context=None):
        self.page, self.root, self.context = page, page, context
        self.terminal, self.diag = terminal, diagnostics
        self.stop = time.monotonic() + timeout
        self.email, self.password_stdin = email, password_stdin
        self.pages = [page]
        self.initial_pages = set(id(p) for p in context.pages) if context is not None else {id(page)}
        self.new_pages = []
        self.started = self.cleared = False
        self.bootstrap_waits = self.otp_count = 0
        self.otp_sent_at = 0.0
        self.submitted = set()
        self.pending = None
        self.pending_consent = None
        self.unknown = None
        self.last_status, self.last_status_at = "", 0.0
        self.callback_since = None

    def at(self, phase, operation):
        self.diag.at(phase, operation, self.page)

    def milliseconds(self, maximum=10000):
        remaining = self.stop - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        return max(1, min(maximum, int(remaining * 1000)))

    def _new_page(self, page):
        self.new_pages.append(page)  # event callbacks never perform blocking SDK work

    def _select_page(self):
        if self.context is not None:
            for page in self.context.pages:
                if id(page) not in self.initial_pages and page not in self.pages and page not in self.new_pages:
                    self.new_pages.append(page)
        while self.new_pages:
            page = self.new_pages.pop(0)
            if page in self.pages or page.is_closed():
                continue
            opener = page.opener()
            if self.started and (opener is None or opener in self.pages):
                page.set_default_timeout(10000)
                self.pages.append(page)
                if len(self.pages) > 8:
                    raise AppError("auth_too_many_pages", "Alur OAuth membuka lebih dari delapan halaman; periksa popup yang muncul.", ExitCode.VERIFICATION)
        live = [page for page in self.pages if not page.is_closed()]
        if not live:
            raise AppError("browser_target_closed", "Semua halaman login sudah tertutup sebelum callback selesai.", ExitCode.BROWSER)
        # A popup initially about:blank is allowed to finish its first navigation.
        active = [page for page in live if page.url != "about:blank"]
        self.page = (active or live)[-1]

    def _goto(self, url):
        try:
            self.page.goto(url, wait_until="domcontentloaded", timeout=self.milliseconds(30000))
        except Exception as error:
            if not (sdk_timeout(error) or navigation_changed(error)):
                raise
            if not any(trusted_auth_origin(self.page.url, host) for host in ("viefaucet.com", "accounts.google.com")):
                raise
            self.diag.note(error)
            self.at("navigation", "observe_after_navigation_timeout")

    def run(self):
        listening = False
        try:
            if self.context is not None:
                self.context.on("page", self._new_page)
                listening = True
            self.page.set_default_timeout(10000)
            self.at("viefaucet_login", "open_login_page")
            self._goto("https://viefaucet.com/login")
            transient_since = None
            while time.monotonic() < self.stop:
                try:
                    self._select_page()
                    candidate = self._poll()
                    if candidate is not None:
                        return candidate
                    transient_since = None
                except Exception as error:
                    observing = self.diag.operation in {
                        "read_page_text", "inspect_visible_forms", "read_available_accounts", "inspect_approval_button",
                        "read_session_token", "read_login_controls", "clear_stale_spa_token",
                    }
                    recoverable = observing and (navigation_changed(error) or sdk_timeout(error))
                    if target_closed(error):
                        recoverable = observing and any(page is not self.page and not page.is_closed() for page in self.pages)
                    if not recoverable:
                        raise
                    self.diag.note(error)
                    transient_since = transient_since if transient_since is not None else time.monotonic()
                    if time.monotonic() - transient_since >= 30:
                        raise
                    self.diag.at(self.diag.phase, "wait_after_" + self.diag.operation.removeprefix("wait_after_"), self.page)
                self._wait()
            raise TimeoutError
        finally:
            if listening:
                try:
                    self.context.remove_listener("page", self._new_page)
                except Exception:
                    pass

    def _wait(self):
        self._select_page()
        try:
            self.page.wait_for_timeout(min(1000, self.milliseconds()))
        except Exception as error:
            if not target_closed(error) or not any(page is not self.page and not page.is_closed() for page in self.pages):
                raise
            self._select_page()

    def _submit(self, key, phase, locator):
        if key in self.submitted:
            self._pending_submit(key)
            return
        self.at(phase, "click_submit")
        self._require_origin("accounts.google.com" if phase.startswith("google_") else "viefaucet.com")
        self.submitted.add(key)  # before click: a timeout may occur AFTER submission
        self.pending = {"key": key, "at": time.monotonic(), "phase": phase, "exception": None}
        try:
            locator.click(timeout=self.milliseconds())
        except Exception as error:
            if not (sdk_timeout(error) or navigation_changed(error) or target_closed(error)):
                raise
            self.pending["exception"] = error
            self.diag.note(error)
            self.terminal.say("Aksi login belum terkonfirmasi; menunggu perpindahan halaman tanpa mengirim ulang input.")

    def _require_origin(self, host):
        if not trusted_auth_origin(self.page.url, host):
            raise AppError("auth_origin_changed", "Halaman berpindah origin saat menunggu input/konfirmasi; aksi dibatalkan sebelum data dikirim.", ExitCode.VERIFICATION)

    def _pending_submit(self, key):
        if self.pending is not None and self.pending["key"] == key:
            self.at(self.pending["phase"], "wait_after_submit")
            if time.monotonic() - self.pending["at"] >= 30:
                cause = self.pending["exception"]
                detail = (" SDK melaporkan " + exception_name(cause) + ": " + browser_failure(cause).message) if cause is not None else ""
                raise AppError("auth_submit_unconfirmed", "Halaman belum berubah dalam 30 detik setelah submit." + detail
                               + " Input tidak dikirim ulang; periksa screenshot dan diagnostik tahap ini.", ExitCode.VERIFICATION)

    def _unrecognized(self, kind, message):
        now = time.monotonic()
        if self.unknown is None or self.unknown[0] != kind:
            self.unknown = (kind, now)
        if now - self.unknown[1] > 15:
            raise AppError(kind, message, ExitCode.VERIFICATION)

    def _poll(self):
        if self.started and self.page.url == "about:blank":
            self.at("oauth_popup", "wait_for_popup_navigation")
            self._unrecognized("auth_popup_not_ready", "Popup OAuth masih kosong setelah 15 detik; periksa popup atau koneksi browser.")
            return None
        host = urlsplit(self.page.url).hostname
        if host not in {"viefaucet.com", "accounts.google.com"} or not trusted_auth_origin(self.page.url, host):
            raise AppError("auth_origin_unknown", "Origin halaman login bukan HTTPS Google/Vie Faucet yang diizinkan; input tidak dikirim.", ExitCode.VERIFICATION)
        # OAuth popups can deliver their result to the original SPA tab.
        if self.started:
            for page in reversed(self.pages):
                if not page.is_closed() and trusted_auth_origin(page.url, "viefaucet.com"):
                    self.diag.at("viefaucet_callback", "read_session_token", page)
                    material = page.evaluate("({token: localStorage.getItem('auth_token'), expiry: localStorage.getItem('auth_token_expired_at')})")
                    if isinstance(material, dict) and material.get("token"):
                        token = validate_token(material["token"])
                        try:
                            expiry = parse_expiry(material.get("expiry"))
                        except (ValueError, TypeError):
                            expiry = None
                        return Session(token, UserIdentity("pending-verification", email=self.email), expiry, page.evaluate("navigator.userAgent"))
        if host == "viefaucet.com":
            self._vie()
        else:
            self.callback_since = None
            self._google()
        return None

    def _vie(self):
        self.at("viefaucet_login" if not self.started else "viefaucet_callback", "read_login_controls")
        if not self.cleared:
            self.at("viefaucet_login", "clear_stale_spa_token")
            self.page.evaluate("localStorage.removeItem('auth_token'); localStorage.removeItem('auth_token_expired_at');")
            self.cleared = True
        if self.started:
            self.callback_since = self.callback_since if self.callback_since is not None else time.monotonic()
            if time.monotonic() - self.callback_since >= 60:
                raise AppError("auth_callback_incomplete", "Vie Faucet belum menyediakan token sesi dalam 60 detik setelah kembali dari OAuth; callback belum selesai atau gagal.", ExitCode.VERIFICATION)
            self._pending_submit("bootstrap")
            return
        control = self.page.get_by_role("button", name=re.compile("Google", re.I)).first
        if not control.count():
            control = self.page.get_by_role("link", name=re.compile("Google", re.I)).first
        if control.count():
            self.started = True
            self._submit("bootstrap", "viefaucet_login", control)
            return
        if self.bootstrap_waits < 2:
            self.bootstrap_waits += 1
            return
        self.at("viefaucet_bootstrap", "request_google_redirect")
        response = self.page.evaluate("""async () => {
            try {
                const r = await fetch('/api/auth/login/google?redirectTo=/app/dashboard', {credentials:'same-origin'});
                if (!r.ok) return {blocked:true, status:r.status, cause:'http_status'};
                if (!(r.headers.get('content-type') || '').includes('json')) return {blocked:true, status:r.status, cause:'non_json'};
                try { return await r.json(); }
                catch (_) { return {blocked:true, status:r.status, cause:'invalid_json'}; }
            } catch (_) { return {blocked:true, cause:'network'}; }
        }""")
        if isinstance(response, dict) and response.get("blocked"):
            status = response.get("status")
            status_text = f" HTTP {status}." if type(status) is int and 100 <= status <= 599 else ""
            reasons = {"http_status": "Endpoint menolak request bootstrap.", "non_json": "Response bukan JSON.",
                       "invalid_json": "Body JSON tidak dapat dibaca.", "network": "Fetch browser gagal jaringan sebelum response diterima."}
            cause = response.get("cause")
            reason = reasons.get(cause, "Endpoint tidak mengembalikan response bootstrap yang dikenali.") if isinstance(cause, str) else "Jenis kegagalan bootstrap tidak dikenali."
            raise AppError("auth_service_unavailable", "Bootstrap login Vie Faucet gagal." + status_text + " " + reason, ExitCode.NETWORK)
        redirect = response.get("redirectUrl") if isinstance(response, dict) else None
        if not isinstance(redirect, str) or not trusted_auth_origin(redirect, "accounts.google.com"):
            raise AppError("auth_redirect_unknown", "Response bootstrap Vie Faucet tidak berisi redirect HTTPS Google yang dikenali.", ExitCode.API_CONTRACT)
        self.started = True
        self.at("google_redirect", "open_google_oauth")
        self._goto(redirect)

    def _google(self):
        self.at("google_page", "read_page_text")
        raw_text = self.page.locator("body").inner_text(timeout=self.milliseconds(5000))
        text = raw_text.lower()
        if any(value in text for value in ("wrong password", "couldn't find your google account", "account has been disabled", "sandi salah", "password salah")):
            raise AppError("authentication_rejected", "Google menampilkan penolakan akun/password; kredensial tidak dicoba ulang otomatis.", ExitCode.AUTHENTICATION)
        if any(value in text for value in ("browser or app may not be secure", "verify you're not a robot", "use your passkey", "insert your security key")):
            raise AppError("unsupported_verification", "Google meminta pemeriksaan keamanan yang belum didukung CLI; lihat screenshot untuk jenis pemeriksaannya.", ExitCode.VERIFICATION)
        self.at("google_page", "inspect_visible_forms")
        email_box = self.page.locator('input[type="email"]:visible, input[name="identifier"]:visible, input[autocomplete="username"]:visible').first
        password_box = self.page.locator('input[type="password"]:visible').first
        code_box = self.page.locator('input[autocomplete="one-time-code"]:visible, input[name="totpPin"]:visible, input[name="idvPin"]:visible').first
        if not code_box.count() and any(value in text for value in ("enter the code", "verification code", "authenticator", "masukkan kode")):
            code_box = self.page.locator('input[type="tel"]:visible, input[inputmode="numeric"]:visible').first
        email_visible, password_visible = bool(email_box.count()), bool(password_box.count())
        consent_page = google_consent_page(self.page.url, text) or urlsplit(self.page.url).path.rstrip("/") == "/signin/oauth/id"
        if not consent_page or email_visible or password_visible:
            self.pending_consent = None
        if email_visible and "email" not in self.submitted:
            self.at("google_email", "fill_identifier")
            self.email = self.email or self.terminal.ask("Email Google: ")
            if not self.email or not EMAIL.fullmatch(self.email):
                raise AppError("email_required", "Email Google tidak valid.", ExitCode.USAGE)
            self._require_origin("accounts.google.com")
            email_box.fill(self.email, timeout=self.milliseconds())
            self._submit("email", "google_email", self.page.locator("#identifierNext"))
        elif password_visible and "password" not in self.submitted:
            self.at("google_password", "fill_password")
            password = self.terminal.password_stdin() if self.password_stdin else self.terminal.ask("Password Google: ", secret=True)
            if not password:
                raise AppError("password_required", "Password tidak boleh kosong.", ExitCode.USAGE)
            try:
                self._require_origin("accounts.google.com")
                password_box.fill(password, timeout=self.milliseconds())
            finally:
                password = None
            self._submit("password", "google_password", self.page.locator("#passwordNext"))
        elif code_box.count():
            self.at("google_otp", "read_verification_code")
            rejected = any(value in text for value in ("wrong code", "incorrect code", "kode salah"))
            if self.pending is not None and self.pending["phase"] == "google_otp" and not rejected:
                self._pending_submit(self.pending["key"])
                return
            if time.monotonic() - self.otp_sent_at > 3:
                if self.otp_count >= 3:
                    raise AppError("otp_attempts", "Batas tiga input OTP tercapai.", ExitCode.VERIFICATION)
                code = self.terminal.ask("Kode verifikasi: ", secret=True, verification=True)
                try:
                    self._require_origin("accounts.google.com")
                    code_box.fill(code, timeout=self.milliseconds())
                finally:
                    code = None
                button = self.page.locator("#totpNext, #idvPreregisteredPhoneNext, #idvAnyPhonePinNext").first
                if not button.count():
                    button = self.page.get_by_role("button", name=re.compile(r"^(Next|Berikutnya)$", re.I)).first
                self.otp_count += 1
                self._submit(("otp", self.otp_count), "google_otp", button)
                self.otp_sent_at = time.monotonic()
        elif email_visible or password_visible:
            self.pending_consent = None
            self._pending_submit("email" if email_visible else "password")
        elif "choose an account" in text or "pilih akun" in text or "accountchooser" in urlsplit(self.page.url).path.lower():
            if not self._choose_account(raw_text):
                return
        elif consent_page:
            if not self._consent(text, identity=urlsplit(self.page.url).path.rstrip("/") == "/signin/oauth/id"):
                return
        elif any(value in text for value in ("check your phone", "tap yes", "open the gmail app", "tap the number", "periksa ponsel", "ketuk ya", "ketuk angka")):
            self.at("google_phone", "wait_for_phone_approval")
            match = re.search(r"(?:tap|number|ketuk angka)\s+(\d{1,3})\b", text)
            status = f"Ketuk angka {match.group(1)} di HP Anda." if match else "Selesaikan persetujuan pada HP Anda."
            if status != self.last_status or time.monotonic() - self.last_status_at >= 15:
                self.terminal.say(status)
                self.last_status, self.last_status_at = status, time.monotonic()
        elif "choose how you want to" in text or "pilih cara" in text:
            self._verification_methods()
        else:
            self.at("google_loading_or_unknown", "wait_for_recognized_page")
            self._unrecognized("unknown_challenge", "Halaman Google belum dikenali setelah menunggu 15 detik; periksa screenshot dan tahap halaman pada diagnostik.")
            return
        if email_visible or password_visible:
            self.pending_consent = None
        self.unknown = None

    def _consent(self, text, *, identity=False):
        phase = "google_account_confirmation" if identity else "google_consent"
        self.at(phase, "inspect_approval_button")
        key = (phase, urlsplit(self.page.url).path, text)
        if key in self.submitted:
            self._pending_submit(key)
            return True
        button = self.page.get_by_role("button", name=re.compile(r"^(Allow|Continue|Izinkan|Lanjutkan)$", re.I)).last
        if not button.count() or not button.is_enabled():
            self.pending_consent = None
            self._unrecognized("consent_unknown", "Tombol persetujuan belum tersedia atau tidak dikenali setelah 15 detik; persetujuan tidak diminta.")
            return False
        if len(text) > 12000:
            raise AppError("consent_too_long", "Informasi consent terlalu panjang untuk ditinjau lengkap pada alur CLI ini.", ExitCode.VERIFICATION)
        if self.pending_consent != key:
            self.pending_consent = key
            return True
        self.at(phase, "confirm_account" if identity else "confirm_permissions")
        if identity:
            identities = set(EMAIL.findall(text))
            if len(identities) == 1:
                shown = identities.pop()
                if self.email and self.email.casefold() != shown.casefold():
                    raise AppError("identity_mismatch", "Akun pada halaman konfirmasi Google berbeda dari akun yang diminta; tombol Continue tidak ditekan.", ExitCode.AUTHENTICATION)
                self.email = self.email or shown
        self.terminal.say("Konfirmasi akun Google untuk masuk ke Vie Faucet:" if identity else
                          "Permintaan persetujuan Google; tinjau akun dan akses yang diminta:")
        self.terminal.say(text)
        if not self.terminal.confirm("Lanjutkan dengan akun ini?" if identity else "Setujui akses ini?", verification=True):
            raise AppError("consent_declined", "Persetujuan dibatalkan.", ExitCode.VERIFICATION)
        self._submit(key, phase, button)
        return True

    def _account_controls(self, text):
        choices = {}
        cards = self.page.locator('[data-identifier]:visible, [data-email]:visible')
        for index in range(min(cards.count(), 32)):
            card = cards.nth(index)
            identifier = card.get_attribute("data-identifier")
            attribute = "data-identifier" if identifier else "data-email"
            email = identifier or card.get_attribute("data-email")
            if isinstance(email, str) and len(email) <= 254 and EMAIL.fullmatch(email):
                # Bind to identity rather than row index: rendering can reorder
                # the list while the user is choosing at the terminal.
                control = self.page.locator(f'[{attribute}="{email}"]:visible').first
                choices.setdefault(email.casefold(), (email, control))
        if not choices:
            for email in dict.fromkeys(EMAIL.findall(text)):
                nodes = self.page.get_by_text(email, exact=True)
                visible = [nodes.nth(index) for index in range(min(nodes.count(), 32)) if nodes.nth(index).is_visible()]
                if len(visible) == 1:
                    choices[email.casefold()] = (email, nodes.filter(visible=True).first)
        return list(choices.values())

    def _another_account(self):
        pattern = re.compile(r"^(Use another account|Add another account|Gunakan akun lain|Tambahkan akun lain)$", re.I)
        for role in ("link", "button"):
            nodes = self.page.get_by_role(role, name=pattern)
            for index in range(min(nodes.count(), 16)):
                if nodes.nth(index).is_visible():
                    return nodes.nth(index)
        nodes = self.page.get_by_text(pattern, exact=True)
        for index in range(min(nodes.count(), 16)):
            if nodes.nth(index).is_visible():
                return nodes.nth(index)
        return None

    def _choose_account(self, text):
        self.at("google_account_chooser", "read_available_accounts")
        if self.pending is not None and self.pending["phase"] == "google_account_chooser":
            self._pending_submit(self.pending["key"])
            return True
        choices = self._account_controls(text)
        if not choices:
            self._unrecognized("account_chooser_unknown", "Pemilih akun Google terbuka tetapi daftar akun belum dapat dibaca; lihat screenshot.")
            return False
        another = self._another_account()
        selected = None
        if self.email:
            selected = next(((email, card) for email, card in choices if email.casefold() == self.email.casefold()), None)
            if selected is None and another is None:
                raise AppError("account_not_available", "Akun yang diminta tidak ada pada daftar Google dan kontrol akun lain tidak tersedia.", ExitCode.VERIFICATION)
        else:
            self.terminal.say("Akun Google yang tersedia pada profil vie:")
            for index, (email, _) in enumerate(choices, 1):
                self.terminal.say(f"{index}. {email}")
            if another is not None:
                self.terminal.say(f"{len(choices) + 1}. Gunakan akun Google lain")
            value = self.terminal.ask("Pilih akun Google: ", verification=True)
            maximum = len(choices) + int(another is not None)
            if not value.isdigit() or not 1 <= int(value) <= maximum:
                raise AppError("account_choice_invalid", "Nomor akun di luar pilihan yang ditampilkan.", ExitCode.VERIFICATION)
            if int(value) <= len(choices):
                selected = choices[int(value) - 1]
        if selected is not None:
            self.email, control = selected
            self._submit("choose_account", "google_account_chooser", control)
        else:
            self.submitted.discard("email")
            self.submitted.discard("password")
            self._submit("another_account", "google_account_chooser", another)
        return True

    def _verification_methods(self):
        self.at("google_verification_methods", "choose_verification_method")
        if "verification_method" in self.submitted:
            self._pending_submit("verification_method")
            return
        options = []
        for role in ("link", "button"):
            controls = self.page.get_by_role(role, name=re.compile(r"code|phone|authenticator|notification|kode|ponsel", re.I))
            for index in range(min(controls.count(), 8)):
                control = controls.nth(index)
                options.append((control, control.inner_text(timeout=self.milliseconds(1000))))
        if not options:
            raise AppError("verification_methods_unknown", "Google menampilkan pemilih metode, tetapi kontrol metode belum dikenali.", ExitCode.VERIFICATION)
        for index, (_, label) in enumerate(options, 1):
            self.terminal.say(f"{index}. {label[:200]}")
        value = self.terminal.ask("Pilih metode verifikasi: ", verification=True)
        if not value.isdigit() or not 1 <= int(value) <= len(options):
            raise AppError("verification_choice", "Nomor metode verifikasi tidak valid.", ExitCode.VERIFICATION)
        self._submit("verification_method", "google_verification_methods", options[int(value) - 1][0])
