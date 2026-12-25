"""Orchestrate `vie start --youtube-views` over HTTP only."""

from dataclasses import asdict
import sys
import time
from typing import Callable
from urllib.parse import urlsplit

from vie.adapters.api.aviso import AvisoClient, Identity
from vie.adapters.api.transport import Response
from vie.core.errors import AppError, ExitCode
from vie.core.models import (CommandName, CommandRequest, CommandResult, YoutubeViewAttempt,
                             YoutubeViewResult, YoutubeViewTask)
from vie.presentation.progress import TaskCountdown, format_network_usage, format_summary
from vie.services.runtime import Runtime

SIGNATURE_MAX_AGE = 600
TOUCH_LIMIT = 262144

def _task(row: dict) -> YoutubeViewTask | None:
    try:
        task_id = int(row["id"])
        amount = float(row.get("amount") or 0)
        duration = int(row.get("duration") or 0)
    except (KeyError, TypeError, ValueError):
        return None
    return YoutubeViewTask(task_id, amount, max(0, duration),
                           source_traffic=row.get("sourceTraffic"),
                           in_progress=bool(row.get("inProgress")),
                           seconds_left=row.get("secondsLeft"))

def _valid_touch_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    if parsed.username or parsed.password:
        return False
    host = parsed.hostname.lower()
    if host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local"):
        return False
    if host.startswith(("10.", "192.168.", "169.254.")):
        return False
    if host.startswith("172."):
        try:
            if 16 <= int(host.split(".")[1]) <= 31:
                return False
        except (IndexError, ValueError):
            return False
    return True

class YoutubeViews:
    def __init__(self, request: CommandRequest, runtime: Runtime, *, client: AvisoClient,
                 signature: Callable[[], str], sleep=time.sleep, clock=time.monotonic,
                 emit: Callable[[str], None] | None = None):
        config = runtime.configs.load()
        self.request, self.runtime, self.client = request, runtime, client
        self.signature_provider = signature
        self.sleep, self.clock = sleep, clock
        self.emit = emit if emit is not None else runtime.terminal.say
        options = request.options
        self.limit = int(options.get("limit") or 0)
        self.max_rounds = int(options.get("max_rounds") if options.get("max_rounds") is not None else config.youtube_max_rounds)
        self.delay = float(options.get("delay") if options.get("delay") is not None else config.youtube_delay)
        self.wait_refresh = int(options.get("wait_refresh") if options.get("wait_refresh") is not None else config.youtube_wait_refresh)
        self.touch = bool(options.get("no_touch") is not True and config.youtube_touch)
        self.dry_run = bool(options.get("dry_run"))
        self.quiet = bool(options.get("quiet"))
        self.json = request.output_format.value != "text"
        self.platform = config.youtube_platform or None
        self.signature: str | None = None
        self.signature_at = 0.0
        self.session = runtime.sessions.load()

    # ---- helpers ---------------------------------------------------------

    def _log(self, component, message, level="INFO"):
        try:
            self.runtime.log(component, message, level=level)
        except Exception:
            pass

    def _say(self, message):
        if not self.json:
            print(message, flush=True)

    def _print_task_usage(self, before):
        if self.json or self.quiet or not isinstance(before, dict):
            return
        after = self.client.usage.snapshot()
        if not isinstance(after, dict):
            return
        delta = {key: max(0, after.get(key, 0) - before.get(key, 0))
                 for key in ("attempts", "bytes_received", "bytes_sent", "elapsed_s")}
        if delta["attempts"]:
            self._say(format_network_usage(delta, stream=sys.stdout, indent="      "))

    def _ensure_signature(self, *, force=False) -> str:
        now = self.clock()
        if not force and self.signature and now - self.signature_at < SIGNATURE_MAX_AGE:
            return self.signature
        self.signature = self.signature_provider()
        self.signature_at = now
        return self.signature

    def _identity(self) -> Identity:
        email = self.session.identity.email if self.session else None
        if not email:
            raise AppError("identity_missing", "Sesi vie tidak memuat email; jalankan vie login ulang.", ExitCode.AUTHENTICATION)
        aviso = self.client.identify(email)
        if not aviso.hash:
            raise AppError("identity_missing", "Aviso tidak mengembalikan hash pengguna.", ExitCode.API_CONTRACT)
        return Identity(aviso.user_id, aviso.email, aviso.hash)

    def _start(self, task, signature):
        return self.client.start(task_id=task.task_id, email=self.session.identity.email,
                                 user_id=self.vie_user_id, signature=signature,
                                 platform=self.platform)

    @property
    def vie_user_id(self):
        return self.session.identity.user_id

    def _touch(self, url: str) -> None:
        if not self.touch or not _valid_touch_url(url):
            return
        usage = self.client.usage
        parsed = urlsplit(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        stop = self.clock() + min(self.client.config.youtube_request_timeout or 30, 20)
        headers = {"Accept": "text/html", "User-Agent": self.client.user_agent,
                   "Referer": "https://viecash.io/", "Accept-Encoding": "identity"}
        from vie.adapters.api.transport import PersistentTransport
        transport = None
        usage.logical()
        metric = usage.begin(parsed.path or "/", 1)
        try:
            transport = PersistentTransport(origin, self.client.config, usage,
                                            environ=None, clock=self.clock)
            response: Response = transport.request("GET", path, headers, None, stop, metric)
            metric.status = response.status
        except Exception as error:  # touch is best-effort
            self.usage_error = str(error)
            self._log("youtube_views", f"touch_failed task_url_host={parsed.netloc}", "WARNING")
        finally:
            usage.finish(metric)
            if transport is not None:
                transport.close()

    def _sleep(self, seconds: float, message: str | None = None):
        if seconds <= 0:
            return
        if message and not self.json:
            self._say(f"      {message}")
        remaining = float(seconds)
        while remaining > 0:
            step = min(1.0, remaining)
            self.sleep(step)
            remaining -= step

    # ---- balance ---------------------------------------------------------

    def _balance(self) -> str | None:
        if self.request.options.get("no_balance") or self.session is None:
            return None
        try:
            body = self.runtime.api().get("/api/user/me", self.session)
        except AppError:
            return None
        user = body.get("user") if isinstance(body, dict) else None
        if isinstance(user, dict) and user.get("balance") is not None:
            return str(user["balance"])
        return None

    # ---- one task --------------------------------------------------------

    def _execute(self, task: YoutubeViewTask, identity: Identity, index: int) -> YoutubeViewResult:
        prefix = f"[{index}/{self.limit or '∞'}] "
        indent = " " * len(prefix)
        self._say(f"{prefix}YT/VIEW · duration {task.duration}s · +{task.amount:g} tokens")
        if not self.json:
            self._emit_task_started(task)
        try:
            signature = self._ensure_signature()
            try:
                data = self._start(task, signature)
            except AppError as error:
                if error.code not in {"aviso_signature_required", "aviso_forbidden"}:
                    raise
                signature = self._ensure_signature(force=True)
                data = self._start(task, signature)
            attempt = YoutubeViewAttempt(
                task_id=task.task_id, attempt_id=int(data["attemptId"]),
                video_id=data.get("videoId"), url=data.get("url"),
                token=_token_from_url(data.get("url")), duration=int(data.get("duration") or task.duration),
                amount=float(data.get("amount") or task.amount))
        except AppError as error:
            self._say(f"{indent}✘ gagal · {error.message}")
            self._emit_task_failed(task, error.message)
            return YoutubeViewResult(False, reason=error.message)

        if not self.json:
            if attempt.video_id:
                self._say(f"{indent}video_id: {attempt.video_id}")
            if attempt.url:
                self._say(f"{indent}url: {attempt.url[:110]}")
        self._emit_started(attempt)

        if attempt.url:
            self._touch(attempt.url)

        try:
            with TaskCountdown(attempt.duration, indent=indent,
                               enabled=not self.json and not self.quiet, clock=self.clock) as countdown:
                countdown.wait(self.sleep)
        except KeyboardInterrupt:
            self._say(f"{indent}! timer dihentikan")
            raise

        verified = None
        try:
            status = self.client.timer_status(attempt.attempt_id, token=attempt.token, watched=attempt.duration)
            verified = bool(status.get("verified"))
            if not verified:
                self._say(f"{indent}! timer belum terverifikasi (status={status.get('status')})")
        except AppError as error:
            self._say(f"{indent}! timer-status gagal: {error.message}")

        try:
            completed = self.client.complete(attempt.attempt_id, token=attempt.token)
        except AppError as error:
            if error.code == "aviso_limit":
                raise
            self._say(f"{indent}✘ complete gagal · {error.message}")
            self._emit_task_failed(task, error.message)
            return YoutubeViewResult(False, timer_verified=verified, reason=error.message)

        earned = completed.get("earned")
        if isinstance(earned, (int, float)):
            earned_value = float(earned)
        else:
            earned_value = attempt.amount
        self._say(f"{indent}✔ paid · +{earned_value:g} tokens")
        self._emit_completed(task, earned_value, verified)
        self._log("youtube_views", f"task_completed task_id={task.task_id} earned={earned_value:g}")
        return YoutubeViewResult(True, earned=earned_value, timer_verified=verified)

    # ---- JSON emitters ---------------------------------------------------

    def _emit(self, event: dict):
        if self.json:
            print(__import__("json").dumps(event, ensure_ascii=True), flush=True)

    def _emit_task_started(self, task):
        self._emit({"event": "task_started", "task_id": task.task_id, "amount": task.amount,
                    "duration": task.duration, "source": task.source_traffic})

    def _emit_started(self, attempt):
        self._emit({"event": "attempt_started", "task_id": attempt.task_id,
                    "attempt_id": attempt.attempt_id, "video_id": attempt.video_id,
                    "duration": attempt.duration, "amount": attempt.amount})

    def _emit_completed(self, task, earned, verified):
        self._emit({"event": "task_completed", "task_id": task.task_id, "earned": earned,
                    "timer_verified": verified})

    def _emit_task_failed(self, task, reason):
        self._emit({"event": "task_failed", "task_id": task.task_id, "reason": reason[:160]})

    def _print_empty(self, counters):
        self._say("[i] Tidak ada task views tersedia saat ini.")
        if counters:
            self._say(f"    counters: ads={counters.get('ads', '?')} "
                      f"like={counters.get('like', '?')} sub={counters.get('sub', '?')}")
        self._say("    Task baru biasanya muncul tiap 30-60 menit; reset harian 21:00 UTC.")
        self._say("    Gunakan --wait-refresh <detik> untuk menunggu otomatis.")

    # ---- main loop -------------------------------------------------------

    def run(self) -> CommandResult:
        if self.session is None:
            raise AppError("login_required", "Belum login; jalankan vie login.", ExitCode.AUTHENTICATION)
        started = self.clock()
        identity = self._identity()
        counters = self.client.counters(self.session.identity.email, platform=self.platform)
        balance_before = self._balance()
        if not self.json:
            self._say(f"[i] Sesi: {self.session.identity.username or self.session.identity.user_id}"
                      f" <{self.session.identity.email}>")
            if counters:
                self._say(f"[i] Kuota Aviso: ads={counters.get('ads', '?')} "
                          f"like={counters.get('like', '?')} sub={counters.get('sub', '?')}")
            self._say("[i] Mulai loop YouTube views. Tekan CTRL+C untuk berhenti.")

        ok = failed = 0
        earned_total = 0.0
        seen: set[int] = set()
        rounds = 0
        status = "complete"

        try:
            while True:
                if self.limit and ok >= self.limit:
                    self._say(f"\n[i] Batas {self.limit} task sukses tercapai.")
                    break
                if self.max_rounds and rounds >= self.max_rounds:
                    self._say(f"\n[i] Batas {self.max_rounds} putaran tercapai.")
                    break
                rounds += 1
                tasks = [t for raw in self.client.available(self.session.identity.email, platform=self.platform)
                         if (t := _task(raw)) is not None]
                pending = [t for t in tasks if t.task_id not in seen]
                if not pending:
                    if self.dry_run:
                        self._say("[i] Tidak ada task views untuk ditampilkan.")
                        break
                    if tasks and not any(t.in_progress for t in tasks):
                        self._say("[i] Semua task pada daftar ini sudah dicoba.")
                        break
                    if self.wait_refresh <= 0:
                        self._print_empty(counters)
                        break
                    self._say(f"[i] Menunggu {self.wait_refresh}s lalu cek ulang...")
                    self._sleep(self.wait_refresh)
                    counters = self.client.counters(self.session.identity.email, platform=self.platform)
                    continue

                if self.dry_run:
                    for task in pending:
                        self._say(f"  {task.task_id} · {task.duration}s · +{task.amount:g} tokens")
                    break


                task = pending[0]

                seen.add(task.task_id)
                before_task = self.client.usage.snapshot()
                try:
                    result = self._execute(task, identity, ok + failed + 1)
                except AppError as error:
                    if error.code == "aviso_limit":
                        self._say("\n[i] Kuota task Aviso habis untuk saat ini.")
                        status = "complete"
                        break
                    if error.code in {"aviso_banned", "aviso_signature_required", "identity_missing"}:
                        raise
                    failed += 1
                    self._emit_task_failed(task, error.message)
                    self._say(f"      ! {error.message}")
                    if error.exit_code in {ExitCode.NETWORK, ExitCode.API_CONTRACT}:
                        status = "partial"
                        self._sleep(min(10, max(2, self.delay * 2)))
                    continue
                finally:
                    self._print_task_usage(before_task)
                if result.ok:
                    ok += 1
                    earned_total += result.earned or 0.0
                else:
                    failed += 1
                if self.delay > 0 and not (self.limit and ok >= self.limit):
                    self.sleep(self.delay)
        except KeyboardInterrupt:
            self._say("\n[!] Dihentikan oleh pengguna (CTRL+C).")
        except AppError as error:
            if error.exit_code in {ExitCode.AUTHENTICATION}:
                raise
            status = "partial"
            self._say(f"[X] {error.message}")
            self._emit({"event": "stopped", "reason": error.message[:160]})

        balance_after = self._balance()
        snapshot = self.client.usage.snapshot()
        if not isinstance(snapshot, dict):
            snapshot = {}
        summary = {"ok": ok, "failed": failed, "total": ok + failed, "earned": round(earned_total, 2),
                   "balance_before": balance_before, "balance_after": balance_after,
                   "duration_s": int(self.clock() - started),
                   "requests": snapshot.get("attempts", 0),
                   "bytes_in": snapshot.get("bytes_received", 0), "bytes_out": snapshot.get("bytes_sent", 0)}
        self._emit({"event": "summary", **summary})
        if not self.json:
            print()
            print(format_summary(summary))
        warnings = ()
        if status == "partial":
            warnings = ("Sebagian task gagal; lihat log vie.",)
        return CommandResult(CommandName.START, summary, warnings,
                             int(ExitCode.OK if status == "complete" else 0))

def _token_from_url(url: str | None) -> str | None:
    if not url:
        return None
    try:
        query = urlsplit(url).query
    except ValueError:
        return None
    for pair in query.split("&"):
        key, _, value = pair.partition("=")
        if key == "token" and value:
            return value
    return None
