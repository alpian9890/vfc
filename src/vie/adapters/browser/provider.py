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

from vie.adapters.storage.config import Config
from vie.adapters.browser.auth import LoginFlow, google_consent_page, trusted_auth_origin
from vie.adapters.browser.binaries import validate_elf
from vie.adapters.browser.diagnostics import BrowserDiagnostics, browser_failure, exception_name
from vie.adapters.storage.environment import Environment
from vie.adapters.storage.files import atomic_write, ensure_dir, file_error, file_lock, kernel_identity
from vie.adapters.storage.paths import StatePaths
from vie.core.deadlines import deadline
from vie.core.errors import AppError, ExitCode
from vie.core.models import Session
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
    failure = browser_failure(error, launch=True)
    if provisioning:
        return AppError("browser_provision_failed", f"Provisioning browser gagal ({exception_name(error)}): {failure.message}", failure.exit_code)
    return AppError(failure.code, f"{failure.message} [jenis={exception_name(error)}]", failure.exit_code)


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
                            except Exception as error:
                                if not already_failing:
                                    failure = browser_failure(error)
                                    raise AppError("browser_close_failed", f"Penutupan context browser gagal ({exception_name(error)}): {failure.message}", ExitCode.BROWSER) from None
        except AppError:
            raise
        except TimeoutError:
            if context is not None:
                raise
            raise AppError("browser_timeout", "Launch browser melewati deadline.", ExitCode.BROWSER) from None
        except Exception as error:
            raise (sdk_failure(error) if context is None else browser_failure(error)) from None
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
              override=None, profile: Path | None = None, screenshot_on_fail: bool = False,
              sandbox: bool = True, debug: bool = False) -> Session:
        diagnostics = BrowserDiagnostics(self.paths, self.config, self.terminal, debug=debug, screenshot=screenshot_on_fail)
        reported = False
        try:
            with deadline(timeout_seconds):
                with self.context(override=override, profile=profile, sandbox=sandbox) as context:
                    page = context.pages[0] if context.pages else context.new_page()
                    diagnostics.at("viefaucet_login", "prepare_login_page", page)
                    try:
                        candidate = self._login_pages(page, timeout_seconds, email, password_stdin,
                                                      context=context, diagnostics=diagnostics)
                    except (Exception, KeyboardInterrupt) as error:
                        diagnostics.record(error)
                        reported = True
                        if isinstance(error, KeyboardInterrupt):
                            raise
                        if isinstance(error, TimeoutError):
                            failure = AppError("verification_timeout", "Deadline login/verifikasi terlampaui; sesi yang belum diverifikasi tidak disimpan.", ExitCode.VERIFICATION)
                            raise diagnostics.annotate(failure) from None
                        raise diagnostics.annotate(error) from None
                    diagnostics.at("browser_cleanup", "close_context")
                    return candidate
        except (Exception, KeyboardInterrupt) as error:
            if not reported:
                diagnostics.record(error)
                if not isinstance(error, KeyboardInterrupt):
                    raise diagnostics.annotate(error) from None
            raise

    def _login_pages(self, page, timeout_seconds: int, email: str | None, password_stdin: bool,
                     *, context=None, diagnostics=None) -> Session:
        diagnostics = diagnostics or BrowserDiagnostics(self.paths, self.config, self.terminal)
        return LoginFlow(page, self.terminal, timeout_seconds, email, password_stdin, diagnostics, context=context).run()
