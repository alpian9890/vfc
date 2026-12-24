"""Bounded HTTPS GET transport and conservative Vie Faucet response mapping."""

from dataclasses import replace
from decimal import Decimal, InvalidOperation
import json
import os
import random
import socket
import ssl
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from vie import __version__
from vie.adapters.storage.config import Config, validate_ua
from vie.adapters.storage.session import validate_token
from vie.core.errors import AppError, ExitCode
from vie.core.models import Session, UserIdentity
from vie.core.deadlines import OperationTimeout, deadline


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
    def __init__(self, config: Config, *, origin: str = "https://viefaucet.com", opener=None, clock=time.monotonic, sleep=time.sleep):
        if urlsplit(origin).scheme != "https" or urlsplit(origin).path:
            raise ValueError("API origin must be HTTPS without a path")
        self.config, self.origin, self.clock, self.sleep = config, origin, clock, sleep
        self.opener = opener or build_opener(SameOriginRedirect(origin), HTTPSHandler(context=ssl.create_default_context()))

    def get(self, path: str, session: Session | None = None) -> dict:
        try:
            with deadline(self.config.http_timeout):
                return self._get(path, session)
        except TimeoutError:
            raise AppError("network_timeout", "Deadline request API terlampaui; sesi dipertahankan.", ExitCode.NETWORK) from None

    def _get(self, path: str, session: Session | None = None) -> dict:
        if not path.startswith("/api/") or any(c in path for c in ("\r", "\n", "#", "?")):
            raise ValueError("Only fixed API paths are allowed")
        headers = {"Accept": "application/json", "User-Agent": self.config.user_agent if self.config.user_agent != "auto" else (session.user_agent if session and session.user_agent else f"vie/{__version__}"),
                   "vie-version": "1.1.0", "tz": self.config.timezone or local_timezone(), "Accept-Encoding": "identity"}
        validate_ua(headers["User-Agent"])
        if session:
            headers["Authorization"] = f"Bearer {validate_token(session.access_token)}"
        deadline = self.clock() + self.config.http_timeout
        for attempt in range(3):
            remaining = deadline - self.clock()
            if remaining <= 0:
                break
            retry_delay = min(0.25 * (2 ** attempt) + random.uniform(0, 0.1), remaining)
            try:
                with self.opener.open(Request(self.origin + path, headers=headers), timeout=remaining) as response:
                    chunks, size = [], 0
                    while True:
                        if self.clock() > deadline:
                            raise TimeoutError
                        chunk = response.read(min(65536, self.config.max_response_bytes + 1 - size))
                        if not chunk:
                            break
                        chunks.append(chunk)
                        size += len(chunk)
                        if size > self.config.max_response_bytes:
                            raise AppError("response_too_large", "Response API melebihi batas ukuran.", ExitCode.NETWORK)
                    raw = b"".join(chunks)
                    if raw.lstrip().startswith(b"<"):
                        raise AppError("service_challenge", "Layanan mengembalikan HTML/challenge. Tidak ada sesi yang dihapus.", ExitCode.NETWORK)
                    try:
                        value = json.loads(raw, parse_float=Decimal, parse_constant=lambda value: (_ for _ in ()).throw(ValueError()))
                    except (ValueError, UnicodeDecodeError):
                        raise contract_error() from None
                    return object_body(value)
            except OperationTimeout:
                raise
            except HTTPError as error:
                status = error.code
                retry_after = error.headers.get("Retry-After", "") if error.headers else ""
                error.close()
                if status == 401:
                    raise AppError("session_invalid", "Sesi tidak valid; jalankan vie login.", ExitCode.AUTHENTICATION) from None
                if status not in {429, 500, 502, 503, 504}:
                    raise AppError("http_error", f"API menolak request (HTTP {status}); sesi dipertahankan.", ExitCode.NETWORK) from None
                if retry_after.isdigit():
                    retry_delay = max(retry_delay, int(retry_after))
            except (URLError, TimeoutError, socket.timeout, ConnectionError, OSError):
                pass
            if attempt == 2 or retry_delay >= deadline - self.clock():
                break
            self.sleep(retry_delay)
        raise AppError("network_unavailable", "Request API gagal/timeout/rate-limited; sesi dipertahankan. Coba kembali nanti.", ExitCode.NETWORK)

    def verify_session(self, session: Session) -> UserIdentity:
        return identity_from(self.get("/api/user/me", session))

    def dashboard(self, session: Session) -> tuple[dict[str, object], tuple[str, ...]]:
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
