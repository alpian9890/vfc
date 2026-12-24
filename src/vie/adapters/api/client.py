"""Bounded HTTPS GET transport and conservative Vie Faucet response mapping."""

from decimal import Decimal, InvalidOperation
import errno
import http.client
import json
import os
import random
import socket
import ssl
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler

from vie.core.useragents import effective_user_agent
from vie.adapters.storage.config import Config, validate_ua
from vie.adapters.storage.session import validate_token
from vie.core.errors import AppError, ExitCode
from vie.core.models import Session, UserIdentity
from vie.core.deadlines import OperationTimeout, deadline
from vie.core.telemetry import NetworkUsage
from vie.adapters.api.transport import OpenerTransport, PersistentTransport


def contract_error() -> AppError:
    return AppError("api_contract", "Schema response layanan belum dikenali; sesi dipertahankan. Perlu fixture tersanitasi untuk menyesuaikan adapter.", ExitCode.API_CONTRACT)


def local_timezone() -> str:
    choices = [os.environ.get("TZ", "")]
    try:
        with open("/etc/timezone", encoding="utf-8") as source:
            choices.append(source.read(256).strip())
    except (OSError, UnicodeError):
        pass
    for value in choices:
        try:
            if value:
                ZoneInfo(value)
                return value
        except (ValueError, ZoneInfoNotFoundError):
            pass
    return "UTC"


class SameOriginRedirect(HTTPRedirectHandler):
    def __init__(self, origin: str):
        self.origin = urlsplit(origin)

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        selected = urlsplit(newurl)
        if (selected.scheme, selected.netloc) != (self.origin.scheme, self.origin.netloc):
            raise AppError("foreign_redirect", "Redirect API ke origin lain ditolak.", ExitCode.NETWORK)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def object_body(value: object) -> dict:
    if not isinstance(value, dict):
        raise contract_error()
    for key in ("data",):
        if isinstance(value.get(key), dict):
            return value[key]
    return value


def identity_from(value: object) -> UserIdentity:
    body = object_body(value)
    if isinstance(body.get("user"), dict):
        body = body["user"]
    identifier = body.get("id", body.get("_id"))
    if isinstance(identifier, bool) or not isinstance(identifier, (str, int)) or not str(identifier):
        raise contract_error()
    for key in ("username", "email"):
        if body.get(key) is not None and not isinstance(body[key], str):
            raise contract_error()
    return UserIdentity(str(identifier), body.get("username"), body.get("email"))


def money(value: object) -> str | None:
    if value is None or isinstance(value, (bool, dict, list)):
        return None
    try:
        amount = Decimal(str(value))
        return format(amount, "f") if amount.is_finite() else None
    except InvalidOperation:
        return None


class VieApiClient:
    def __init__(self, config: Config, *, origin: str = "https://viefaucet.com", opener=None,
                 transport=None, usage=None, environ=None, clock=time.monotonic, sleep=time.sleep):
        parsed = urlsplit(origin)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.path or parsed.query
                or parsed.fragment or parsed.username is not None or parsed.password is not None):
            raise ValueError("API origin must be HTTPS without credentials or a path")
        self.config, self.origin, self.clock, self.sleep = config, origin, clock, sleep
        self.usage = usage if usage is not None else NetworkUsage(clock=clock)
        self.opener = opener
        self.transport = transport or (OpenerTransport(origin, config, self.usage, opener, clock=clock) if opener is not None else
                                       PersistentTransport(origin, config, self.usage, environ=environ, clock=clock))
        self._dashboard_stop = None
        self._timezone = config.timezone or local_timezone()

    def close(self):
        self.transport.close()

    def get(self, path: str, session: Session | None = None) -> dict:
        if not path.startswith("/api/") or any(c in path for c in ("\r", "\n", "#", "?")) or any(ord(c) < 33 or ord(c) > 126 for c in path):
            raise ValueError("Only fixed API paths are allowed")
        if isinstance(self.transport, (PersistentTransport, OpenerTransport)):
            self.transport.config = self.config
            if isinstance(self.transport, PersistentTransport):
                self.transport.resolver.config = self.config
        stop = self.clock() + self.config.http_timeout
        if self._dashboard_stop is not None:
            stop = min(stop, self._dashboard_stop)
        remaining = stop - self.clock()
        if remaining <= 0:
            raise AppError("dashboard_timeout", "Deadline total dashboard habis; endpoint berikutnya tidak dikirim.", ExitCode.NETWORK)
        try:
            with deadline(remaining):
                return self._get(path, session, stop)
        except TimeoutError:
            raise AppError("network_timeout", f"Deadline GET {path} terlampaui; sesi dipertahankan.", ExitCode.NETWORK) from None

    def _get(self, path, session, stop):
        headers = {"Accept": "application/json", "User-Agent": effective_user_agent(self.config.user_agent),
                   "vie-version": "1.1.0", "tz": self._timezone, "Accept-Encoding": "gzip, deflate"}
        validate_ua(headers["User-Agent"])
        if session:
            headers["Authorization"] = f"Bearer {validate_token(session.access_token)}"
        self.usage.logical()
        target = path
        last_error = None
        for attempt in range(1, 4):
            if self.clock() >= stop:
                break
            metric = self.usage.begin(urlsplit(target).path, attempt)
            retry_delay = 0.0
            failure_code = None
            redirect = False
            try:
                response = self.transport.fetch(target, headers, stop, metric)
                status = response.status
                if status in {301, 302, 303, 307, 308}:
                    location = response.headers.get("Location", "")
                    try:
                        selected = urlsplit(urljoin(self.origin + target, location))
                        selected_port = selected.port or 443
                    except ValueError:
                        raise AppError("foreign_redirect", "Redirect API memuat URL/port yang tidak valid.", ExitCode.NETWORK) from None
                    expected = urlsplit(self.origin)
                    if (not location or selected.scheme != "https" or selected.hostname != expected.hostname
                            or selected_port != (expected.port or 443) or selected.username is not None
                            or selected.password is not None or not selected.path.startswith("/api/") or selected.fragment):
                        raise AppError("foreign_redirect", "Redirect API di luar origin/path HTTPS yang diizinkan ditolak sebelum token diteruskan.", ExitCode.NETWORK)
                    target = selected.path + ("?" + selected.query if selected.query else "")
                    if any(ord(c) < 33 or ord(c) > 126 for c in target):
                        raise AppError("foreign_redirect", "Redirect API memuat karakter URL yang tidak valid.", ExitCode.NETWORK)
                    redirect = True
                elif status == 401:
                    raise AppError("session_invalid", "Sesi ditolak API (HTTP 401); jalankan vie login.", ExitCode.AUTHENTICATION)
                elif status in {429, 500, 502, 503, 504}:
                    failure_code = "http_rate_limited" if status == 429 else "http_unavailable"
                    last_error = AppError(failure_code, f"GET {path} menerima HTTP {status}; batas retry/deadline tercapai, sesi dipertahankan.", ExitCode.NETWORK)
                    retry_delay = min(0.25 * 2 ** (attempt - 1) + random.uniform(0, 0.1), max(0.0, stop - self.clock()))
                    retry_after = response.headers.get("Retry-After", "")
                    if retry_after.isdigit():
                        retry_delay = max(retry_delay, int(retry_after))
                elif not 200 <= status < 300:
                    raise AppError("http_error", f"GET {path} ditolak API (HTTP {status}); sesi dipertahankan.", ExitCode.NETWORK)
                else:
                    raw = response.body
                    if raw.lstrip().startswith(b"<"):
                        raise AppError("service_challenge", "API mengembalikan HTML/challenge; sesi dipertahankan.", ExitCode.NETWORK)
                    try:
                        value = json.loads(raw, parse_float=Decimal, parse_constant=lambda value: (_ for _ in ()).throw(ValueError()))
                    except (ValueError, UnicodeDecodeError):
                        raise contract_error() from None
                    result = object_body(value)
                    metric.phase = "complete"
                    return result
            except KeyboardInterrupt:
                failure_code = "interrupted"
                raise
            except OperationTimeout:
                failure_code = "network_timeout"
                raise
            except AppError as error:
                failure_code = error.code
                raise
            except ssl.SSLCertVerificationError:
                failure_code = "tls_verification_failed"
                raise AppError(failure_code, f"Verifikasi sertifikat/hostname TLS untuk GET {path} gagal; koneksi dihentikan.", ExitCode.NETWORK) from None
            except ssl.SSLError:
                failure_code = "tls_handshake_failed"
                raise AppError(failure_code, f"Handshake/protokol TLS untuk GET {path} gagal pada tahap {metric.phase}; verifikasi TLS tetap aktif.", ExitCode.NETWORK) from None
            except (URLError, TimeoutError, ConnectionError, OSError, http.client.HTTPException) as error:
                if isinstance(error, socket.gaierror):
                    failure_code, cause = "network_dns", "resolusi DNS gagal"
                elif isinstance(error, TimeoutError):
                    failure_code, cause = "network_timeout", "operasi melewati batas waktu"
                elif isinstance(error, http.client.HTTPException):
                    failure_code, cause = "network_protocol", "koneksi ditutup atau respons HTTP tidak lengkap/valid"
                else:
                    number = getattr(error, "errno", None)
                    symbol = errno.errorcode.get(number, "network_error")
                    failure_code, cause = "network_connection", symbol
                last_error = AppError(failure_code, f"GET {path} gagal pada tahap {metric.phase}: {cause}; sesi dipertahankan.", ExitCode.NETWORK)
                if not (metric.reused and isinstance(error, (http.client.RemoteDisconnected, ConnectionResetError, BrokenPipeError))):
                    retry_delay = 0.25 * 2 ** (attempt - 1) + random.uniform(0, 0.1)
            finally:
                self.usage.finish(metric, failure_code)
            if redirect:
                if attempt == 3:
                    raise AppError("redirect_limit", "Batas tiga transmisi/redirect GET tercapai.", ExitCode.NETWORK)
                continue
            if attempt == 3 or retry_delay >= stop - self.clock():
                break
            self.usage.retry(metric, retry_delay, self.sleep)
        raise last_error or AppError("network_timeout", f"Deadline GET {path} habis sebelum respons selesai.", ExitCode.NETWORK)

    def verify_session(self, session: Session) -> UserIdentity:
        return identity_from(self.get("/api/user/me", session))

    def dashboard(self, session: Session) -> tuple[dict[str, object], tuple[str, ...]]:
        self._dashboard_stop = self.clock() + self.config.dashboard_timeout
        try:
            return self._dashboard(session)
        finally:
            self._dashboard_stop = None

    def _dashboard(self, session: Session) -> tuple[dict[str, object], tuple[str, ...]]:
        profile = self.get("/api/user/me", session)
        identity = identity_from(profile)
        body = profile.get("user", profile)
        extra: dict[str, object] = {}
        warnings: list[str] = []
        for name, path, fields in (
            ("stats", "/api/user/stats", ("completed", "total", "tasks", "ptc")),
            ("faucet", "/api/faucet/info", ("reward", "timer", "status", "interval")),
            ("home", "/api/home", ("totalEarned", "totalUsers")),
        ):
            try:
                data = self.get(path, session)
                # Explicit allowlist; never return a server's entire user/auth object.
                extra[name] = {key: str(data[key])[:256] for key in fields if isinstance(data.get(key), (str, int, Decimal)) and not isinstance(data[key], bool)}
            except AppError as error:
                extra[name] = None
                warnings.append(f"{name}: {error.code}")
        return {"user": {"id": identity.user_id, "username": identity.username, "email": identity.email},
                "balance": money(body.get("balance")),
                "currency": body.get("currency") if isinstance(body.get("currency"), str) else None,
                "expiry": session.expires_at.isoformat() if session.expires_at else None, **extra}, tuple(warnings)
