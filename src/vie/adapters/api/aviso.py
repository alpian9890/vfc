"""HTTP-only Aviso YouTube task client used by `vie start --youtube-views`.

Every method returns decoded JSON (or an empty dict for 204-style replies) and
raises `AppError` with a stable code. No browser, no third-party SDK.
"""

from dataclasses import dataclass
import errno
import http.client
import gzip
import json
import random
import ssl
import time
from urllib.error import URLError
from urllib.parse import urlencode

from vie.adapters.api.transport import PersistentTransport
from vie.adapters.storage.config import Config
from vie.core.deadlines import deadline
from vie.core.errors import AppError, ExitCode
from vie.core.telemetry import NetworkUsage
from vie.core.useragents import effective_user_agent

ORIGIN = "https://aviso.bz"
BASE_PATH = "/api/v1"
WIDGET_REFERER = "https://viecash.io/"

@dataclass(frozen=True, slots=True)
class Identity:
    user_id: int
    email: str | None = None
    hash: str | None = None
    signature: str | None = None

def _json(value: bytes, path: str) -> dict:
    if not value.strip():
        return {}
    try:
        decoded = json.loads(value)
    except (ValueError, UnicodeDecodeError):
        raise AppError("aviso_contract", f"Respons Aviso {path} bukan JSON.", ExitCode.API_CONTRACT) from None
    if not isinstance(decoded, dict):
        raise AppError("aviso_contract", f"Bentuk respons Aviso {path} tidak dikenali.", ExitCode.API_CONTRACT)
    return decoded

class AvisoClient:
    def __init__(self, config: Config, *, usage: NetworkUsage | None = None, environ=None,
                 clock=time.monotonic, sleep=time.sleep):
        self.config = config
        self.usage = usage if usage is not None else NetworkUsage(clock=clock)
        self.clock, self.sleep = clock, sleep
        self.user_agent = effective_user_agent(config.user_agent)
        self.transport = PersistentTransport(ORIGIN, config, self.usage, environ=environ, clock=clock)
        self.api_key = config.aviso_api_key

    def close(self):
        self.transport.close()

    def _headers(self, *, token: str | None = None, json_body: bool = False) -> dict:
        headers = {
            "Accept": "application/json",
            "Accept-Language": "en",
            "User-Agent": self.user_agent,
            "X-API-Key": self.api_key,
            "Origin": WIDGET_REFERER.rstrip("/"),
            "Referer": WIDGET_REFERER,
            "Accept-Encoding": "gzip, deflate",
        }
        if json_body:
            headers["Content-Type"] = "application/json"
        if token:
            headers["X-Attempt-Token"] = token
        return headers

    def _call(self, method: str, path: str, *, params: dict | None = None,
              body: dict | None = None, token: str | None = None, timeout: int | None = None):
        query = urlencode({key: value for key, value in (params or {}).items() if value is not None})
        target = f"{BASE_PATH}{path}" + (f"?{query}" if query else "")
        payload = json.dumps(body, separators=(",", ":")).encode() if body is not None else None
        headers = self._headers(token=token, json_body=body is not None)
        if payload is not None:
            headers["Content-Length"] = str(len(payload))
        stop = self.clock() + (timeout or self.config.youtube_request_timeout or self.config.http_timeout)
        self.usage.logical()
        last_error = None
        for attempt in range(1, 3):
            if self.clock() >= stop:
                break
            metric = self.usage.begin(path, attempt)
            failure = None
            retry_delay = 0.0
            try:
                with deadline(max(0.05, stop - self.clock())):
                    response = self.transport.request(method, target, headers, payload, stop, metric)
                status, raw = response.status, response.body
                if raw[:2] == b"\x1f\x8b":
                    try:
                        raw = gzip.decompress(raw)
                    except OSError:
                        raw = b""
                metric.status = status
                data = _json(raw, path)
                if status in {401, 403}:
                    code = str(data.get("code") or "")
                    if code == "identity_signature_required":
                        raise AppError("aviso_signature_required", "Signature identitas ditolak Aviso.", ExitCode.AUTHENTICATION)
                    if code == "invalid_identity_signature":
                        raise AppError("aviso_signature_required", "Signature identitas tidak valid.", ExitCode.AUTHENTICATION)
                    if code == "user_banned":
                        raise AppError("aviso_banned", "Aviso menandai akun diblokir.", ExitCode.AUTHENTICATION)
                    if code == "limit_reached":
                        raise AppError("aviso_limit", "Batas task Aviso tercapai.", ExitCode.OK)
                    message = str(data.get("error") or f"Aviso menolak permintaan (HTTP {status}).")
                    raise AppError("aviso_forbidden", message[:160], ExitCode.AUTHENTICATION)
                if status in {429, 500, 502, 503, 504}:
                    failure = AppError("aviso_unavailable", f"Aviso HTTP {status}; batas retry tercapai.", ExitCode.NETWORK)
                    retry_delay = min(0.5 * attempt + random.uniform(0, 0.2), max(0.0, stop - self.clock()))
                elif not 200 <= status < 300:
                    raise AppError("aviso_http", f"Aviso menolak {method} {path} (HTTP {status}).", ExitCode.NETWORK)
                else:
                    metric.phase = "complete"
                    return data
            except AppError:
                raise
            except TimeoutError:
                failure = AppError("aviso_timeout", f"Deadline {method} {path} terlampaui.", ExitCode.NETWORK)
            except ssl.SSLError:
                raise AppError("aviso_tls", f"TLS Aviso gagal pada {method} {path}.", ExitCode.NETWORK) from None
            except (URLError, ConnectionError, OSError, http.client.HTTPException) as error:
                number = getattr(error, "errno", None)
                symbol = errno.errorcode.get(number, "network_error")
                failure = AppError("aviso_network", f"{method} {path} gagal: {symbol}.", ExitCode.NETWORK)
            finally:
                self.usage.finish(metric, failure.code if failure else None)
            last_error = failure
            if attempt == 2 or retry_delay >= stop - self.clock():
                break
            self.usage.retry(metric, retry_delay, self.sleep)
        raise last_error or AppError("aviso_timeout", f"{method} {path} tidak selesai.", ExitCode.NETWORK)

    # ---- endpoints -------------------------------------------------------

    def identify(self, email: str) -> Identity:
        data = self._call("POST", "/youtube/tasks/identify", body={
            "email": email, "ip": None, "userAgent": self.user_agent, "fingerprint": None,
        })
        user_id = data.get("id")
        if not isinstance(user_id, int):
            raise AppError("aviso_contract", "identify tidak mengembalikan id pengguna.", ExitCode.API_CONTRACT)
        return Identity(user_id, data.get("email"), data.get("hash"))

    def available(self, email: str, *, platform: str | None = None) -> list[dict]:
        data = self._call("GET", "/youtube/tasks/available", params={
            "email": email, "type": "ads", "platform": platform or self.default_platform(),
        })
        tasks = data.get("ads")
        if tasks is None:
            return []
        if not isinstance(tasks, list):
            raise AppError("aviso_contract", "available.ads bukan daftar.", ExitCode.API_CONTRACT)
        return [task for task in tasks if isinstance(task, dict)]

    def counters(self, email: str, *, platform: str | None = None) -> dict:
        data = self._call("GET", "/youtube/tasks/counters", params={
            "email": email, "platform": platform or self.default_platform(),
        })
        counters = data.get("counters")
        return counters if isinstance(counters, dict) else {}

    def start(self, *, task_id: int, email: str, user_id: int, signature: str,
              platform: str | None = None) -> dict:
        data = self._call("POST", "/youtube/tasks/start", body={
            "taskId": task_id, "email": email, "type": "ads",
            "platform": platform or self.default_platform(),
            "userId": str(user_id), "userSig": signature,
        })
        if not data.get("attemptId"):
            raise AppError("aviso_contract", "start tidak mengembalikan attemptId.", ExitCode.API_CONTRACT)
        return data

    def timer_status(self, attempt_id: int, *, token: str | None, watched: int) -> dict:
        return self._call("POST", "/youtube/tasks/timer-status", body={
            "attemptId": attempt_id, "action": "complete", "watchedTime": int(watched),
        }, token=token)

    def complete(self, attempt_id: int, *, token: str | None) -> dict:
        return self._call("POST", "/youtube/tasks/complete", body={"attemptId": attempt_id}, token=token)

    def cancel(self, *, email: str, task_id: int) -> None:
        self._call("POST", "/youtube/tasks/cancel", body={"email": email, "taskId": task_id})

    def hide(self, *, email: str, task_id: int) -> None:
        self._call("POST", "/youtube/tasks/hide", body={"taskId": task_id, "type": "ads", "email": email})

    def default_platform(self) -> str:
        if self.config.youtube_platform:
            return self.config.youtube_platform
        return "Linux x86_64" if "Android" not in self.user_agent else "Linux armv8l"
