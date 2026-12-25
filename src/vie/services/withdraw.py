"""`vie wd` use case: list wallets, validate, captcha, submit."""

from dataclasses import dataclass
from datetime import UTC, datetime
import json
from pathlib import Path

from vie.adapters.api.withdraw import (TOKEN_SCALE, CaptchaChallenge, WithdrawAddress,
                                       WithdrawClient, WithdrawMethod, _masked_address)
from vie.adapters.captcha import images as captcha_images
from vie.core.errors import AppError, ExitCode
from vie.core.models import CommandName, CommandRequest, CommandResult
from vie.services.runtime import Runtime

MAX_CAPTCHA_ATTEMPTS = 3

@dataclass(frozen=True, slots=True)
class Selection:
    method: WithdrawMethod
    address: WithdrawAddress

def _now() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")

def _resolve_method(methods: list[WithdrawMethod], code: str, provider: str | None) -> WithdrawMethod:
    matches = [m for m in methods if m.key == code.upper()]
    if not matches:
        available = ", ".join(sorted({m.code.upper() for m in methods})) or "-"
        raise AppError("wallet_unknown", f"Wallet '{code}' tidak tersedia. Pilihan: {available}.", ExitCode.USAGE)
    if provider:
        narrowed = [m for m in matches if m.provider.lower() == provider.lower()]
        if not narrowed:
            choices = ", ".join(sorted({m.provider for m in matches}))
            raise AppError("wallet_provider_unknown", f"Provider '{provider}' tidak ada untuk {code.upper()}. Pilihan: {choices}.", ExitCode.USAGE)
        return narrowed[0]
    if len(matches) > 1:
        best = max(matches, key=lambda m: m.balance * max(m.price, 1e-9))
        others = ", ".join(sorted({m.provider for m in matches}))
        if best.balance <= 0:
            raise AppError("wallet_ambiguous", f"{code.upper()} tersedia di beberapa provider ({others}); pilih --provider.", ExitCode.USAGE)
        return best
    return matches[0]

def _resolve_address(addresses: list[WithdrawAddress], code: str) -> WithdrawAddress:
    candidates = [a for a in addresses if a.currency.upper() == code.upper()]
    if not candidates:
        raise AppError("address_missing", f"Belum ada address {code.upper()}. Tambahkan dan konfirmasi lewat web vie.", ExitCode.AUTHENTICATION)
    verified = [a for a in candidates if a.verified]
    if not verified:
        raise AppError("address_unverified", f"Address {code.upper()} belum dikonfirmasi lewat email. Cek inbox lalu konfirmasi.", ExitCode.AUTHENTICATION)
    return verified[0]

def _parse_amount(value, balance: float, minimum: int) -> float:
    if value is None or str(value).lower() == "max":
        amount = float(balance)
    else:
        try:
            amount = float(value)
        except (TypeError, ValueError):
            raise AppError("amount_invalid", "Amount harus 'max' atau angka token.", ExitCode.USAGE) from None
    if amount <= 0:
        raise AppError("amount_invalid", "Amount harus lebih besar dari nol.", ExitCode.USAGE)
    if amount > balance:
        raise AppError("amount_too_large", f"Amount {amount:g} melebihi saldo {balance:g} token.", ExitCode.USAGE)
    if minimum and amount < minimum:
        raise AppError("amount_too_small", f"Amount minimum untuk wallet ini {minimum} token.", ExitCode.USAGE)
    return amount

class Withdraw:
    def __init__(self, request: CommandRequest, runtime: Runtime, *, client: WithdrawClient,
                 solver=None, clock=None):
        self.request, self.runtime, self.client = request, runtime, client
        self.options = request.options
        self.solver = solver
        self.json = request.output_format.value != "text"
        self.config = runtime.configs.load()

    # ---- output helpers --------------------------------------------------

    def _say(self, message: str) -> None:
        if not self.json:
            print(message, flush=True)

    def _emit(self, event: dict) -> None:
        if self.json:
            print(json.dumps(event, ensure_ascii=True), flush=True)

    # ---- data ------------------------------------------------------------

    def _balance(self) -> float:
        try:
            body = self.runtime.api(self.config).get("/api/user/me", self.runtime.sessions.load())
        except AppError:
            return 0.0
        user = body.get("user") if isinstance(body, dict) else None
        try:
            return float((user or {}).get("balance") or 0)
        except (TypeError, ValueError):
            return 0.0

    def _table(self, methods: list[WithdrawMethod], addresses: list[WithdrawAddress], balance: float) -> list[dict]:
        by_currency = {}
        for address in addresses:
            by_currency.setdefault(address.currency.upper(), address)
        rows = []
        for method in sorted(methods, key=lambda m: (m.key, m.provider)):
            address = by_currency.get(method.key)
            rows.append({
                "code": method.key, "provider": method.provider, "min": method.min_amount,
                "pool": method.balance, "price": method.price,
                "address": _masked_address(address.address) if address else None,
                "verified": bool(address and address.verified),
            })
        if not self.json:
            self._say(f"Wallet vie (saldo {balance:g} tokens)")
            self._say(f"{'CODE':5} {'PROVIDER':16} {'MIN':>7} {'POOL':>14} {'TOKEN/COIN':>11}  ADDRESS")
            for row in rows:
                address = row["address"] or "-"
                if row["address"] and not row["verified"]:
                    address += " (unverified)"
                elif row["address"]:
                    address += " (verified)"
                self._say(f"{row['code']:5} {row['provider']:16} {row['min']:7d} {row['pool']:14.8g} "
                          f"{row['price']:11.6g}  {address}")
        return rows

    # ---- captcha ---------------------------------------------------------

    def _artifact_dir(self) -> Path:
        directory = self.runtime.paths.logs / "diagnostics"
        self.runtime.paths.ensure()
        from vie.adapters.storage.files import ensure_dir
        ensure_dir(self.runtime.paths.logs, self.runtime.paths.user.uid, self.runtime.paths.user.gid)
        ensure_dir(directory, self.runtime.paths.user.uid, self.runtime.paths.user.gid)
        return directory

    def _captcha_coords(self, challenge: CaptchaChallenge, directory: Path, stamp: str,
                        method: WithdrawMethod, amount: float):
        solver_choice = str(self.options.get("solver") or "manual").lower()
        explicit = self.options.get("captcha_coords")
        if self.options.get("captcha_none"):
            return 0, 0, "none", None

        sheet_path = None
        if captcha_images.available():
            sheet = captcha_images.grid_sheet(challenge.image, challenge.width, challenge.height)
            if sheet:
                sheet_path = directory / f"withdraw-{stamp}-sheet.jpg"
                captcha_images.write_artifact(sheet_path, sheet)

        if explicit:
            coords = captcha_images.parse_coords(str(explicit), challenge.width, challenge.height)
            if coords is None:
                raise AppError("captcha_coords_invalid", "Format koordinat harus 'x,y' di dalam gambar.", ExitCode.USAGE)
            return coords[0], coords[1], "manual", None

        if solver_choice == "codex":
            if sheet_path is None:
                raise AppError("captcha_render", "Solver codex memerlukan Pillow untuk menyiapkan gambar.", ExitCode.CONFIGURATION)
            timeout = int(self.options.get("captcha_timeout") or 120)
            answer = self.solver(sheet_path) if self.solver else None
            if answer is None:
                from vie.adapters.captcha import codex
                answer = codex.solve(sheet_path, timeout=timeout)
            if not (0 <= answer.x < challenge.width and 0 <= answer.y < challenge.height):
                raise AppError("captcha_coords_invalid", f"Codex memberi koordinat di luar gambar ({answer.x},{answer.y}).", ExitCode.VERIFICATION)
            if answer.summary and not self.json:
                self._say(f"[i] Codex: {answer.summary}")
            return answer.x, answer.y, "codex", answer

        if not self.runtime.terminal.interactive():
            raise AppError("captcha_manual_required", "Captcha manual memerlukan terminal interaktif; gunakan --captcha-coords atau --captcha none.", ExitCode.USAGE)
        if sheet_path is not None:
            self._say(f"[i] Buka gambar bergrid: {sheet_path}")
        else:
            self._say("[i] Pillow tidak tersedia; buka halaman withdraw di web untuk melihat gambar.")
        raw = self.runtime.terminal.ask("Koordinat pusat gambar terbalik (x,y) atau 'none':")
        coords = captcha_images.parse_coords(raw, challenge.width, challenge.height)
        if coords is None:
            raise AppError("captcha_coords_invalid", "Koordinat tidak valid; ulangi dengan format 'x,y'.", ExitCode.USAGE)
        return coords[0], coords[1], "manual", None

    def _record(self, directory: Path, stamp: str, challenge: CaptchaChallenge, coords: tuple[int, int],
                solver_name: str, method: WithdrawMethod, amount: float, submitted: bool,
                status: int | None, answer=None) -> Path:
        x, y = coords
        marked_path = None
        if captcha_images.available() and not (x == 0 and y == 0):
            image = captcha_images.marked(challenge.image, challenge.width, challenge.height, x, y)
            if image:
                marked_path = directory / f"withdraw-{stamp}-marked.jpg"
                captcha_images.write_artifact(marked_path, image)
        metadata = {
            "timestamp": stamp, "method_id": method.method_id, "code": method.key,
            "provider": method.provider, "amount": amount,
            "captcha_id": challenge.challenge_id, "width": challenge.width, "height": challenge.height,
            "coords": {"x": x, "y": y}, "solver": solver_name, "submitted": submitted,
            "response_status": status, "sheet": str(directory / f"withdraw-{stamp}-sheet.jpg"),
            "marked": str(marked_path) if marked_path else None,
        }
        if answer is not None:
            metadata["answer_summary"] = answer.summary
            metadata["answer_raw"] = answer.raw
        path = directory / f"withdraw-{stamp}.json"
        captcha_images.write_artifact(path, json.dumps(metadata, indent=2, sort_keys=True).encode())
        return path

    # ---- main ------------------------------------------------------------

    def run(self) -> CommandResult:
        session = self.runtime.sessions.load()
        if session is None:
            raise AppError("login_required", "Belum login; jalankan vie login.", ExitCode.AUTHENTICATION)
        methods = self.client.methods()
        addresses = self.client.addresses()
        balance = self._balance()

        if self.options.get("history"):
            data = self.client.history()
            return CommandResult(CommandName.WITHDRAW, {"history": data, "balance": balance})

        wallet = self.options.get("wallet")
        if not wallet:
            rows = self._table(methods, addresses, balance)
            return CommandResult(CommandName.WITHDRAW, {"wallets": rows, "balance": balance})

        method = _resolve_method(methods, str(wallet), self.options.get("provider"))
        address = _resolve_address(addresses, method.key)
        if method.require_memo and not self.options.get("memo"):
            raise AppError("memo_required", f"Wallet {method.key} memerlukan --memo.", ExitCode.USAGE)
        amount = _parse_amount(self.options.get("amount"), balance, method.min_amount)
        coin_amount = amount / TOKEN_SCALE

        fee_note = None
        if method.provider.startswith("ccpayment-direct"):
            try:
                fee = self.client.fee(method.method_id)
                fee_note = fee
            except AppError:
                fee_note = None

        submit = str(self.options.get("submit") or "").lower() == "yes"
        if self.options.get("submit") is not None and not submit:
            raise AppError("submit_not_confirmed", "--submit harus bernilai 'yes' untuk mengirim withdraw.", ExitCode.USAGE)

        if not self.json:
            self._say(f"Wallet   : {method.name}")
            self._say(f"Method   : {method.method_id}")
            self._say(f"Rate     : 1 token = {method.price / TOKEN_SCALE:.8f} {method.key}")
            self._say(f"Address  : {_masked_address(address.address)} (verified)")
            self._say(f"Amount   : {amount:g} token = {coin_amount:.8f} {method.key}")
            self._say(f"Minimum  : {method.min_amount} token")
            self._say(f"Fee      : {method.estimated_fee:g}" + (" (live)" if fee_note else ""))
            if not submit:
                self._say("Status   : DRY-RUN — tambahkan --submit yes untuk mengirim")

        summary = {
            "wallet": method.key, "provider": method.provider, "method_id": method.method_id,
            "amount": amount, "coin_amount": round(coin_amount, 8), "min": method.min_amount,
            "balance": balance, "address": _masked_address(address.address),
            "submit": submit, "fee": fee_note,
        }

        if not submit:
            preview = None
            wants_preview = (str(self.options.get("solver") or "manual").lower() == "codex"
                             or self.options.get("captcha_coords") or self.options.get("captcha_none"))
            if wants_preview:
                challenge = self.client.captcha()
                stamp = f"{_now()}-preview"
                x, y, solver_name, answer = self._captcha_coords(challenge, self._artifact_dir(), stamp, method, amount)
                artifact = self._record(self._artifact_dir(), stamp, challenge, (x, y), solver_name,
                                        method, amount, submitted=False, status=None, answer=answer)
                preview = {"x": x, "y": y, "solver": solver_name, "artifact": str(artifact)}
                if not self.json:
                    self._say(f"Captcha  : id {challenge.challenge_id} koordinat {x},{y} (solver {solver_name})")
                    self._say(f"Simpan   : {artifact}")
                    marked = artifact.with_name(f"withdraw-{stamp}-marked.jpg")
                    if marked.exists():
                        self._say(f"           {marked}")
                    self._say("Periksa marked.jpg; jalankan ulang dengan --submit yes bila sudah yakin.")
                summary["captcha_preview"] = preview
            self._emit({"event": "dry_run", **summary})
            return CommandResult(CommandName.WITHDRAW, summary)

        directory = self._artifact_dir()
        last_error: AppError | None = None
        for attempt in range(1, MAX_CAPTCHA_ATTEMPTS + 1):
            challenge = self.client.captcha()
            stamp = f"{_now()}-{attempt}"
            x, y, solver_name, answer = self._captcha_coords(challenge, directory, stamp, method, amount)
            artifact = self._record(directory, stamp, challenge, (x, y), solver_name, method, amount,
                                    submitted=False, status=None, answer=answer)
            if not self.json:
                self._say(f"Captcha  : id {challenge.challenge_id} koordinat {x},{y} (solver {solver_name})")
                self._say(f"Simpan   : {artifact}")
                marked = artifact.with_name(f"withdraw-{stamp}-marked.jpg")
                if marked.exists():
                    self._say(f"           {marked}")
            payload = captcha_images.captcha_object(challenge.challenge_id, x, y, challenge.width, challenge.height)
            try:
                response = self.client.submit(method.method_id, address=address.address, amount=amount,
                                              captcha=payload, memo=self.options.get("memo"))
            except AppError as error:
                last_error = error
                if error.code == "withdraw_forbidden":
                    self._record(directory, stamp, challenge, (x, y), solver_name, method, amount,
                                 submitted=True, status=403, answer=answer)
                    if not self.json and attempt < MAX_CAPTCHA_ATTEMPTS:
                        self._say("[!] Captcha ditolak; mengambil captcha baru.")
                    continue
                raise
            self._record(directory, stamp, challenge, (x, y), solver_name, method, amount,
                         submitted=True, status=200, answer=answer)
            after = self._balance()
            summary.update({"status": "submitted", "response": response, "balance_after": after,
                            "artifact": str(artifact)})
            self._emit({"event": "submitted", **summary})
            if not self.json:
                self._say("Status   : request diterima")
                self._say(f"Saldo    : {balance:g} -> {after:g}")
            result = CommandResult(CommandName.WITHDRAW, summary)
            return result
        raise AppError("captcha_failed", f"Captcha ditolak {MAX_CAPTCHA_ATTEMPTS}x; withdraw tidak dikirim. "
                                         f"Periksa gambar di {directory}.", ExitCode.VERIFICATION) from last_error
