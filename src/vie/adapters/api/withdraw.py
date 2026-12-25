"""Vie Faucet withdraw endpoints (read-only helpers and one submit call)."""

from dataclasses import dataclass
import base64
import json
import time
from urllib.parse import urlencode

from vie.adapters.api.transport import PersistentTransport
from vie.adapters.storage.config import Config
from vie.core.deadlines import deadline
from vie.core.errors import AppError, ExitCode
from vie.core.telemetry import NetworkUsage
from vie.core.useragents import effective_user_agent

ORIGIN = "https://viefaucet.com"
TOKEN_SCALE = 100000

@dataclass(frozen=True, slots=True)
class WithdrawMethod:
    method_id: str
    code: str
    name: str
    provider: str
    price: float
    balance: float
    min_amount: int
    require_memo: bool
    estimated_fee: float

    @property
    def key(self) -> str:
        return self.code.upper()

@dataclass(frozen=True, slots=True)
class WithdrawAddress:
    address_id: str
    name: str
    address: str
    currency: str
    verified: bool

@dataclass(frozen=True, slots=True)
class CaptchaChallenge:
    challenge_id: str
    width: int
    height: int
    image: bytes

def _number(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default

def _masked_address(value: str) -> str:
    if "@" in value:
        local, _, domain = value.partition("@")
        return f"{local[:4]}…@{domain}" if len(local) > 4 else f"{local[0]}…@{domain}"
    if len(value) > 12:
        return f"{value[:6]}…{value[-4:]}"
    return "***"

class WithdrawClient:
    def __init__(self, config: Config, *, session_token: str, usage: NetworkUsage | None = None,
                 environ=None, clock=time.monotonic, sleep=time.sleep):
        self.config = config
        self.token = session_token
        self.usage = usage if usage is not None else NetworkUsage(clock=clock)
        self.clock, self.sleep = clock, sleep
        self.transport = PersistentTransport(ORIGIN, config, self.usage, environ=environ, clock=clock)

    def close(self):
        self.transport.close()

    def _headers(self) -> dict:
        return {
            "Accept": "application/json",
            "Accept-Encoding": "gzip, deflate",
            "User-Agent": effective_user_agent(self.config.user_agent),
            "vie-version": "1.1.0",
            "tz": self.config.timezone or "UTC",
            "Authorization": f"Bearer {self.token}",
        }

    def _call(self, method: str, path: str, *, body: dict | None = None, query: dict | None = None):
        target = path + (f"?{urlencode(query)}" if query else "")
        payload = json.dumps(body, separators=(",", ":")).encode() if body is not None else None
        headers = self._headers()
        if payload is not None:
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(payload))
        stop = self.clock() + self.config.http_timeout
        self.usage.logical()
        last_error = None
        for attempt in range(1, 3):
            if self.clock() >= stop:
                break
            metric = self.usage.begin(path, attempt)
            failure = None
            try:
                with deadline(max(0.05, stop - self.clock())):
                    response = self.transport.request(method, target, headers, payload, stop, metric)
                status, raw = response.status, response.body
                metric.status = status
                data = self._decode(raw, path) if raw.strip() else {}
                if status == 401:
                    raise AppError("session_invalid", "Sesi ditolak API (HTTP 401); jalankan vie login.", ExitCode.AUTHENTICATION)
                if status == 403:
                    message = str(data.get("msg") or data.get("error") or "Captcha atau izin ditolak.")
                    raise AppError("withdraw_forbidden", message[:160], ExitCode.VERIFICATION)
                if status == 429 or status >= 500:
                    failure = AppError("withdraw_unavailable", f"API withdraw HTTP {status}; batas retry tercapai.", ExitCode.NETWORK)
                elif not 200 <= status < 300:
                    message = str(data.get("msg") or data.get("error") or f"HTTP {status}")
                    raise AppError("withdraw_rejected", message[:180], ExitCode.USAGE)
                else:
                    metric.phase = "complete"
                    return data
            except AppError:
                raise
            except TimeoutError:
                failure = AppError("withdraw_timeout", f"Deadline {method} {path} terlampaui.", ExitCode.NETWORK)
            except OSError:
                failure = AppError("withdraw_network", f"{method} {path} gagal.", ExitCode.NETWORK)
            finally:
                self.usage.finish(metric, failure.code if failure else None)
            last_error = failure
            if attempt == 2:
                break
            self.usage.retry(metric, 0.3, self.sleep)
        raise last_error or AppError("withdraw_timeout", f"{method} {path} tidak selesai.", ExitCode.NETWORK)

    @staticmethod
    def _decode(raw: bytes, path: str) -> dict:
        try:
            value = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            raise AppError("withdraw_contract", f"Respons {path} bukan JSON.", ExitCode.API_CONTRACT) from None
        if not isinstance(value, dict):
            raise AppError("withdraw_contract", f"Bentuk respons {path} tidak dikenali.", ExitCode.API_CONTRACT)
        return value

    # ---- endpoints -------------------------------------------------------

    def methods(self) -> list[WithdrawMethod]:
        data = self._call("GET", "/api/withdraw")
        rows = data.get("currencies")
        if not isinstance(rows, list):
            raise AppError("withdraw_contract", "Daftar metode withdraw tidak dikenali.", ExitCode.API_CONTRACT)
        result = []
        for row in rows:
            if not isinstance(row, dict) or not row.get("_id") or not row.get("code"):
                continue
            result.append(WithdrawMethod(
                method_id=str(row["_id"]), code=str(row["code"]), name=str(row.get("name") or row["code"]),
                provider=str(row.get("provider") or "unknown"), price=_number(row.get("price")),
                balance=_number(row.get("balance")), min_amount=int(_number(row.get("minAmount"))),
                require_memo=bool(row.get("requireMemo")), estimated_fee=_number(row.get("estimatedFee")),
            ))
        return result

    def addresses(self, code: str | None = None) -> list[WithdrawAddress]:
        data = self._call("GET", "/api/user/address", query={"page": 1, "limit": 100, **({"currency": code} if code else {})})
        rows = data.get("items")
        if not isinstance(rows, list):
            raise AppError("withdraw_contract", "Daftar address tidak dikenali.", ExitCode.API_CONTRACT)
        result = []
        for row in rows:
            if not isinstance(row, dict) or not row.get("address"):
                continue
            result.append(WithdrawAddress(
                address_id=str(row.get("_id") or ""), name=str(row.get("name") or ""),
                address=str(row["address"]), currency=str(row.get("currency") or ""),
                verified=bool(row.get("verified")),
            ))
        return result

    def history(self, *, page: int = 1, limit: int = 20) -> dict:
        return self._call("GET", "/api/withdraw/history", query={"page": page, "limit": limit})

    def fee(self, method_id: str) -> dict:
        return self._call("GET", f"/api/withdraw/{method_id}/fee")

    def submit(self, method_id: str, *, address: str, amount: float,
               captcha: dict, memo: str | None = None, agree_later: bool = False) -> dict:
        body = {"address": address, "amount": amount, "captcha": captcha}
        if memo:
            body["memo"] = memo
        if agree_later:
            body["agreeToProcessLater"] = True
        return self._call("POST", f"/api/withdraw/{method_id}", body=body)

    def captcha(self) -> CaptchaChallenge:
        data = self._call("GET", "/api/ct")
        image = str(data.get("captcha") or "")
        if "," in image:
            image = image.split(",", 1)[1]
        try:
            raw = base64.b64decode(image, validate=False)
        except (ValueError, TypeError):
            raise AppError("captcha_invalid", "Gambar captcha tidak dapat dibaca.", ExitCode.API_CONTRACT) from None
        return CaptchaChallenge(str(data.get("id") or ""), int(data.get("width") or 300),
                                int(data.get("height") or 300), raw)
