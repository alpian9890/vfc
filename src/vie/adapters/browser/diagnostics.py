"""Browser failure classification and bounded diagnostics without SDK secrets."""

from collections import deque
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

from vie.adapters.storage.files import atomic_write, ensure_dir, file_lock
from vie.core.errors import AppError, ExitCode
from vie.observability.logs import SafeLogger


def exception_name(error: BaseException) -> str:
    name = type(error).__name__
    return name if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,79}", name) else "Error"


def sdk_error(error: BaseException) -> bool:
    return any(cls.__module__.startswith(("playwright.", "cloakbrowser.")) for cls in type(error).__mro__)


def navigation_changed(error: BaseException) -> bool:
    text = str(error).lower()
    return sdk_error(error) and any(value in text for value in (
        "execution context was destroyed", "cannot find context with specified id",
        "frame was detached", "frame has been detached", "net::err_aborted",
        "element is not attached to the dom", "element was detached",
    ))


def sdk_timeout(error: BaseException) -> bool:
    return sdk_error(error) and any(cls.__name__ == "TimeoutError" for cls in type(error).__mro__)


def target_closed(error: BaseException) -> bool:
    return sdk_error(error) and (exception_name(error) == "TargetClosedError"
                                or "has been closed" in str(error).lower())


def page_location(page) -> str:
    """Only known origins and static route segments; never query/fragment/IDs."""
    try:
        parsed = urlsplit(page.url)
        if parsed.scheme == "about" and parsed.path == "blank":
            return "about:blank"
        if parsed.scheme != "https" or parsed.hostname not in {"viefaucet.com", "accounts.google.com"}:
            return "<origin-tidak-diizinkan>"
        segments = {"", "v2", "v3", "signin", "challenge", "identifier", "pwd", "selection", "dp", "ipp", "totp",
                    "oauth", "oauth2", "id", "consent", "AccountChooser", "accountchooser", "ServiceLogin",
                    "login", "callback", "google", "app", "dashboard", "auth", "denied", "error"}
        path = "/".join(part if part in segments else "<lain>" for part in parsed.path.split("/")[:12])
        return "https://" + parsed.hostname + path
    except Exception:
        return "<halaman-tidak-tersedia>"


def browser_failure(error: BaseException, *, launch: bool = False) -> AppError:
    """Interpret known SDK signals; raw exceptions may contain credentials/argv."""
    text = str(error).lower()
    if "crashed" in text:
        return AppError("browser_page_crashed", "Proses render halaman browser crash; periksa memori dan batas proses lingkungan.", ExitCode.BROWSER)
    if target_closed(error) or "connection closed" in text or "connection terminated" in text:
        return AppError("browser_target_closed", "Halaman, browser, atau koneksi driver tertutup sebelum operasi selesai.", ExitCode.BROWSER)
    if navigation_changed(error):
        return AppError("browser_navigation_changed", "Dokumen berubah saat navigasi; pembacaan halaman belum berhasil diselesaikan.", ExitCode.VERIFICATION)
    network = re.search(r"\bnet::(err_[a-z0-9_]{1,80})\b", text)
    if network:
        return AppError("browser_network", f"Navigasi browser gagal dengan {network.group(1).upper()}; periksa koneksi, DNS, atau sertifikat sesuai kode tersebut.", ExitCode.NETWORK)
    if sdk_timeout(error) or isinstance(error, TimeoutError):
        reason = "Batas waktu launch browser terlampaui." if launch else "Batas waktu operasi halaman terlampaui."
        if "not visible" in text or "hidden" in text:
            reason += " Elemen yang dituju belum terlihat."
        elif "not enabled" in text or "disabled" in text:
            reason += " Kontrol yang dituju masih nonaktif."
        elif "intercepts pointer events" in text:
            reason += " Kontrol tertutup elemen lain."
        elif "waiting for navigation" in text:
            reason += " Browser masih menunggu navigasi setelah aksi."
        return AppError("browser_launch_timeout" if launch else "browser_operation_timeout", reason,
                        ExitCode.BROWSER if launch else ExitCode.VERIFICATION)
    if "strict mode violation" in text:
        return AppError("browser_selector_ambiguous", "Selector adapter cocok dengan lebih dari satu kontrol; input dihentikan agar tidak memilih kontrol yang salah.", ExitCode.VERIFICATION)
    missing = re.search(r"error while loading shared libraries: ([a-z0-9_.+-]{1,100}):", text)
    if missing:
        return AppError("browser_library_missing", f"Browser gagal memuat library OS {missing.group(1)}.", ExitCode.BROWSER)
    if isinstance(error, (AttributeError, TypeError, ValueError)) and not sdk_error(error):
        return AppError("browser_adapter_error", "Operasi adapter login gagal karena kesalahan API/data internal; periksa jenis exception dan lokasi source pada --debug.", ExitCode.BROWSER)
    return AppError("browser_launch_failed" if launch else "browser_operation_failed",
                    "Launch browser gagal; penyebab SDK belum dikenali." if launch else
                    "Operasi halaman gagal; penyebab SDK belum dikenali. Tahap dan jenis exception tercantum untuk diagnosis.", ExitCode.BROWSER)


class BrowserDiagnostics:
    def __init__(self, paths, config, terminal, *, debug=False, screenshot=False):
        self.paths, self.config, self.terminal = paths, config, terminal
        self.debug, self.screenshot = debug, screenshot
        self.phase, self.operation, self.page = "browser_launch", "launch_persistent_context", None
        self.steps = deque(maxlen=32)
        self._last = None
        self._phase_logged = None
        self.last_sdk_failure = None

    def at(self, phase: str, operation: str, page=None) -> None:
        self.phase, self.operation = phase, operation
        if page is not None:
            self.page = page
        value = self.context()
        if value != self._last:
            self.steps.append(value)
            self._last = value
        if self.debug and phase != self._phase_logged:
            self._phase_logged = phase
            SafeLogger(self.paths, self.config, "DEBUG").event("DEBUG", "login", json.dumps(value, sort_keys=True))

    def context(self) -> dict:
        return {"phase": self.phase, "operation": self.operation, "page": page_location(self.page)}

    def note(self, error: BaseException) -> None:
        failure = browser_failure(error)
        self.last_sdk_failure = {**self.context(), "exception": exception_name(error),
                                 "code": failure.code, "reason": failure.message}

    def annotate(self, error: BaseException) -> AppError:
        cause = error if isinstance(error, AppError) else browser_failure(error, launch=self.phase == "browser_launch")
        context = self.context()
        detail = f"kode={cause.code}; tahap={context['phase']}; operasi={context['operation']}; halaman={context['page']}; jenis={exception_name(error)}"
        return AppError(cause.code, f"{cause.message} [{detail}]", cause.exit_code)

    def record(self, error: BaseException, *, code: str | None = None) -> None:
        """Run before context.close; diagnostic errors never replace login errors."""
        try:
            data = {"schema_version": 1, **self.context(), "exception": exception_name(error),
                    "code": code or (error.code if isinstance(error, AppError) else browser_failure(error).code)}
            data["reason"] = error.message if isinstance(error, AppError) else browser_failure(error).message
            if self.last_sdk_failure is not None:
                data["last_sdk_failure"] = self.last_sdk_failure
            if self.debug:
                data["steps"] = list(self.steps)
                traceback = error.__traceback__
                while traceback:
                    frame = traceback.tb_frame
                    if str(frame.f_globals.get("__name__", "")).startswith("vie."):
                        name = Path(frame.f_code.co_filename).name
                        if re.fullmatch(r"[A-Za-z_]+\.py", name):
                            data["source"] = f"{name}:{traceback.tb_lineno}:{frame.f_code.co_name}"
                    traceback = traceback.tb_next
            SafeLogger(self.paths, self.config, "DEBUG" if self.debug else None).event("ERROR", "login", json.dumps(data, sort_keys=True))
            if self.screenshot or self.debug:
                self._save(data)
        except Exception:
            self.terminal.say("Diagnostik login tidak dapat disimpan; error utama tetap dipertahankan.")

    def _save(self, data: dict) -> None:
        image = None
        if self.screenshot:
            try:
                if self.page is None or self.page.is_closed():
                    data["screenshot"] = "page_closed_or_unavailable"
                else:
                    image = self.page.screenshot(timeout=2000, full_page=False)
                    if len(image) > min(self.config.total_max_bytes // 4, 4194304):
                        image = None
                        data["screenshot"] = "size_limit"
                    else:
                        data["screenshot"] = "saved"
            except Exception as error:
                data["screenshot"] = browser_failure(error).code
                data["screenshot_exception"] = exception_name(error)
        else:
            data["screenshot"] = "not_requested"
        user = self.paths.user
        directory = self.paths.logs / "diagnostics"
        self.paths.ensure()
        ensure_dir(self.paths.logs, user.uid, user.gid)
        ensure_dir(directory, user.uid, user.gid)
        base = directory / f"login-{time.time_ns()}"
        metadata = json.dumps(data, indent=2, sort_keys=True).encode()
        with file_lock(self.paths.locks / "log.lock", user.uid, user.gid):
            SafeLogger(self.paths, self.config)._prune(len(metadata) + (len(image) if image else 0))
            if image:
                atomic_write(base.with_suffix(".png"), image, user.uid, user.gid)
            atomic_write(base.with_suffix(".json"), metadata, user.uid, user.gid)
        self.terminal.say(f"Diagnostik login: {base.with_suffix('.json')}")
        if image:
            self.terminal.say(f"Screenshot login: {base.with_suffix('.png')}")
        elif self.screenshot:
            labels = {"page_closed_or_unavailable": "halaman sudah tertutup atau belum tersedia", "size_limit": "ukuran gambar melebihi batas diagnostik",
                      "browser_operation_timeout": "capture tidak selesai dalam batas waktu 2 detik", "browser_page_crashed": "proses render halaman crash",
                      "browser_target_closed": "target browser tertutup saat capture"}
            reason = labels.get(data["screenshot"], "capture gagal dengan kode " + data["screenshot"])
            self.terminal.say(f"Screenshot tidak tersedia: {reason}; metadata error tetap disimpan.")
