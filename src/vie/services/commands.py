"""Use cases; network/browser/storage remain behind adapters."""

from dataclasses import replace
from datetime import datetime, timezone
from importlib import metadata
import os
from pathlib import Path
import platform
import stat
import sys
import time

from vie.adapters.storage.config import validate_ua
from vie.adapters.storage.files import check_dir, file_error, kernel_identity
from vie.core.errors import AppError, ExitCode
from vie.core.models import CommandName, CommandRequest, CommandResult
from vie.core.deadlines import deadline
from vie.core.useragents import effective_user_agent
from vie.services.runtime import Runtime


def environment(request: CommandRequest, runtime: Runtime) -> CommandResult:
    data = runtime.environment().public()
    permission = oct(stat.S_IMODE(runtime.paths.env.lstat().st_mode)) if runtime.paths.env.exists() else None
    return CommandResult(request.command, {"variables": [{**row, "file_permission": permission if row["source"] == "file" else None} for row in data]})


def useragent(request: CommandRequest, runtime: Runtime) -> CommandResult:
    action = request.action or "show"
    if action in {"set", "reset"}:
        selected = "auto" if action == "reset" else validate_ua(request.options.get("value"))
        runtime.configs.set_user_agent(selected)
        runtime.log("useragent", "configuration_updated")
    config = runtime.configs.load()
    effective = effective_user_agent(config.user_agent)
    source = "config" if config.user_agent != "auto" else "default"
    return CommandResult(request.command, {"policy": config.user_agent, "effective": effective,
                                          "source": source, "browser_user_agent": effective})


def dashboard(request: CommandRequest, runtime: Runtime) -> CommandResult:
    session = runtime.sessions.load()
    if session is None:
        raise AppError("login_required", "Belum login; jalankan vie login.", ExitCode.AUTHENTICATION)
    runtime.log("dashboard", "request_started", level="DEBUG")
    data, warnings = runtime.api().dashboard(session)
    runtime.log("dashboard", "snapshot_partial" if warnings else "snapshot_complete")
    return CommandResult(request.command, data, warnings)


def logs(request: CommandRequest, runtime: Runtime) -> CommandResult:
    from vie.observability.logs import log_records
    iterator = log_records(runtime.paths, int(request.options.get("lines", 1000)), follow=bool(request.options.get("follow")))
    return CommandResult(request.command, stream=iterator)


def login(request: CommandRequest, runtime: Runtime) -> CommandResult:
    config = runtime.configs.load()
    timeout = request.options.get("timeout") or config.login_timeout
    if not 1 <= timeout <= 1800:
        raise AppError("timeout_invalid", "Timeout login harus 1..1800 detik.", ExitCode.USAGE)
    try:
        with deadline(timeout):
            return _login(request, runtime, timeout, config)
    except TimeoutError:
        raise AppError("login_timeout", "Deadline login terlampaui; sesi yang belum diverifikasi tidak dipublikasikan.", ExitCode.VERIFICATION) from None


def _login(request: CommandRequest, runtime: Runtime, timeout: int, config) -> CommandResult:
    existing = runtime.sessions.load()
    api = runtime.api(config)
    if existing is not None and not request.options.get("force"):
        try:
            identity = api.verify_session(existing)
        except AppError as error:
            if error.exit_code != ExitCode.AUTHENTICATION:
                raise
        else:
            requested_email = request.options.get("email_google")
            if not requested_email or (identity.email and requested_email.casefold() == identity.email.casefold()):
                return CommandResult(request.command, {"user": {"id": identity.user_id, "username": identity.username, "email": identity.email},
                                                       "expiry": existing.expires_at.isoformat() if existing.expires_at else None,
                                                       "reused": True})
    provider = runtime.browser(config)
    if request.options.get("no_browser_sandbox"):
        runtime.terminal.say("Mode kompatibilitas: sandbox Chromium nonaktif hanya untuk proses browser vie ini.")
    candidate = provider.login(timeout_seconds=timeout, email=request.options.get("email_google"),
                               password_stdin=bool(request.options.get("password_stdin")),
                               override=request.options.get("browser_binary"), profile=request.options.get("profile_dir"),
                               screenshot_on_fail=bool(request.options.get("screenshot_on_fail")),
                               debug=bool(request.options.get("debug")),
                               sandbox=not bool(request.options.get("no_browser_sandbox")))
    actual = api.verify_session(candidate)
    expected_email = request.options.get("email_google") or candidate.identity.email
    if expected_email and (not actual.email or actual.email.casefold() != expected_email.casefold()):
        raise AppError("identity_mismatch", "Identitas API tidak cocok dengan akun yang dipilih; kandidat sesi tidak disimpan.", ExitCode.AUTHENTICATION)
    verified = replace(candidate, identity=actual)
    runtime.configs.initialize()
    runtime.sessions.save(verified)
    runtime.log("login", "verified_session_saved", debug=bool(request.options.get("debug")))
    return CommandResult(request.command, {"user": {"id": actual.user_id, "username": actual.username, "email": actual.email},
                                           "expiry": verified.expires_at.isoformat() if verified.expires_at else None, "reused": False},
                         () if verified.expires_at else ("Expiry belum diketahui; sesi akan diperiksa online saat diperlukan.",))


def install(request: CommandRequest, runtime: Runtime) -> CommandResult:
    options = request.options
    if options.get("browser_only"):
        if options.get("dry_run"):
            return CommandResult(request.command, {"dry_run": True, "operation": "browser_provision", "cache": str(runtime.paths.user.home / ".cloakbrowser"), "key_source": runtime.environment().get("CLOAKBROWSER_LICENSE_KEY").source})
        result = runtime.browser().provision()
        runtime.configs.initialize()
    else:
        from vie.installation.manager import Installation
        result = Installation(runtime.paths, runtime.terminal).install(
            prefix=options.get("prefix"), binary=options.get("binary"), force=bool(options.get("force")),
            no_env=bool(options.get("no_env")), dry_run=bool(options.get("dry_run")), shell=runtime.shell)
    if not options.get("dry_run"):
        runtime.log("install", "operation_completed")
    warnings = ()
    if not options.get("browser_only") and str(Path(result["executable"]).parent) not in runtime.shell.get("PATH", "").split(os.pathsep):
        warnings = ("Direktori executable belum ada di PATH; tambahkan <prefix>/bin sesuai hasil.",)
    return CommandResult(request.command, result, warnings)


def uninstall(request: CommandRequest, runtime: Runtime) -> CommandResult:
    from vie.installation.manager import Installation
    result = Installation(runtime.paths, runtime.terminal).uninstall(
        prefix=request.options.get("prefix"), yes=bool(request.options.get("yes")),
        keep_config=bool(request.options.get("keep_config")), dry_run=bool(request.options.get("dry_run")))
    return CommandResult(request.command, result)


def fix_permissions(runtime: Runtime) -> list[str]:
    paths, uid = runtime.paths, runtime.paths.user.uid
    fixed = []
    if not check_dir(paths.root, uid, private=False):
        return fixed
    directories = [paths.root, paths.locks, paths.logs, paths.logs / "diagnostics", paths.profile]
    files = [paths.config, paths.env, paths.session, paths.root / "browser.json"]
    for directory in directories:
        if directory.exists() or directory.is_symlink():
            check_dir(directory, uid, private=False)
            os.chmod(directory, 0o700, follow_symlinks=False)
            fixed.append(str(directory))
    for directory in (paths.logs, paths.logs / "diagnostics", paths.locks):
        if directory.exists():
            files.extend(p for p in directory.iterdir() if p.name == "vie.log" or p.name.startswith("vie.log.") or directory != paths.logs)
    for path in files:
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_uid != uid:
            raise file_error(f"Perbaikan menolak symlink/file asing: {path}")
        os.chmod(path, 0o600, follow_symlinks=False)
        fixed.append(str(path))
    return fixed


def doctor(request: CommandRequest, runtime: Runtime) -> CommandResult:
    checks: list[dict[str, object]] = []

    def report(name, capability, status, message, repair=None):
        checks.append({"name": name, "capability": capability, "status": status,
                       "message": message, "repair": repair, "evidence": "local"})

    def check(name, capability, operation, repair):
        try:
            status, message = operation()
            report(name, capability, status, message, repair if status != "OK" else None)
        except (AppError, OSError, ValueError):
            report(name, capability, "FAIL", "Pemeriksaan menemukan konfigurasi/permission/data yang tidak aman.", repair)

    fixed = fix_permissions(runtime) if request.options.get("fix_perms") else []
    supported = platform.system() == "Linux" and platform.machine().lower() in {"amd64", "x86_64", "arm64", "aarch64"}
    report("runtime", "core", "OK" if supported and sys.version_info >= (3, 12) else "FAIL",
           f"{platform.system()} {platform.machine()} / Python {platform.python_version()}", "Gunakan Ubuntu 24.04 amd64/arm64 dan Python >= 3.12.")
    identity = kernel_identity()
    if identity is not None and identity[0] != os.geteuid():
        report("kernel_identity", "installation", "WARN", "UID runtime diemulasi; perpindahan owner privileged untuk install/uninstall dibatasi kemampuan kernel.", "Login memakai UID/capability kernel secara terpisah; validasi sudo tetap memerlukan Linux native.")
    check("state", "core", lambda: ("OK", str(runtime.paths.root)) if runtime.paths.check() else ("FAIL", "State belum diinisialisasi."), "Source: vie useragent reset; artifact: vie install.")
    check("config", "core", lambda: (runtime.configs.load() and ("OK" if runtime.paths.config.exists() else "WARN"), "Konfigurasi valid."), "Periksa config.toml; jangan menimpa file rusak tanpa review.")
    check("env_file", "core", lambda: ("OK", "File env privat dapat dibaca.") if (runtime.environment() and runtime.paths.env.exists()) else ("WARN", "File env belum ada; shell/license store masih dapat dipakai."), "Gunakan file env milik user dengan permission 0600.")
    env = None
    try:
        env = runtime.environment()
        key = env.get("CLOAKBROWSER_LICENSE_KEY")
        report("license", "login", "OK" if key.value else "WARN", "Key terisi; validitas online not_checked." if key.value else "Key belum tersedia.", "Isi env privat / license store vendor.")
        if env.get("VIE_LOG_LEVEL").value not in {None, "DEBUG", "INFO", "WARNING", "ERROR"}:
            report("log_level", "core", "FAIL", "VIE_LOG_LEVEL tidak valid.", "Gunakan DEBUG/INFO/WARNING/ERROR atau unset.")
    except (AppError, OSError):
        report("environment", "core", "FAIL", "File env/license tidak aman atau tidak valid.", "Periksa ownership, format, dan mode 0600.")
    for package in ("tomlkit", "cloakbrowser", "playwright"):
        try:
            version = metadata.version(package)
            report(package, "core" if package == "tomlkit" else "login", "OK", version)
        except metadata.PackageNotFoundError:
            report(package, "core" if package == "tomlkit" else "login", "WARN", "Dependency belum terpasang.", "Pasang requirements/source.txt atau requirements/browser.txt sesuai kebutuhan.")
    try:
        from vie.adapters.browser.provider import driver_binary, validate_elf
        validate_elf(driver_binary())
        report("driver", "login", "OK", "Executable driver lokal tersedia; eksekusi not_checked.")
    except (metadata.PackageNotFoundError, AppError, OSError):
        report("driver", "login", "WARN", "Driver SDK belum lengkap atau arsitektur/permission tidak cocok.", "Pasang ulang dependency browser yang sesuai arsitektur.")
    check("profile", "login", lambda: ("OK", "Profil privat tersedia.") if check_dir(Path(runtime.configs.load().profile_dir or runtime.paths.profile), runtime.paths.user.uid) else ("WARN", "Profil dibuat saat login pertama."), "Periksa owner dan permission 0700 profil.")
    session = None
    try:
        session = runtime.sessions.load()
        if session is None:
            report("session", "session", "WARN", "Belum ada sesi.", "vie login")
        elif session.expires_at is None:
            report("session", "session", "WARN", "Expiry unknown; validitas online not_checked.", "vie doctor --online")
        elif session.expires_at <= datetime.now(timezone.utc):
            report("session", "session", "WARN", "Expiry tersimpan telah lewat; validitas online not_checked.", "vie login")
        else:
            report("session", "session", "OK", "Schema/expiry lokal valid; validitas online not_checked.")
    except (AppError, OSError):
        report("session", "session", "FAIL", "Session rusak/tidak aman; file dipertahankan.", "Periksa session.json, ownership, dan schema sebelum login ulang.")
    try:
        browser = runtime.browser()
        binary = browser.local_binary(request.options.get("browser_binary"))
        report("browser", "login", "OK" if binary else "WARN", str(binary) if binary else "Belum diprovision; launch not_checked.", "vie install --browser-only")
    except (AppError, OSError):
        report("browser", "login", "FAIL", "Browser/path/config tidak valid.", "Periksa browser.binary, override env, dan arsitektur ELF.")
    def log_status():
        if not check_dir(runtime.paths.logs, runtime.paths.user.uid):
            return "WARN", "Log belum dibuat."
        config = runtime.configs.load()
        total = 0
        for path in runtime.paths.logs.iterdir():
            candidates = [path]
            if path.name == "diagnostics":
                check_dir(path, runtime.paths.user.uid)
                candidates = list(path.iterdir())
            for candidate in candidates:
                info = candidate.lstat()
                if not stat.S_ISREG(info.st_mode) or info.st_uid != runtime.paths.user.uid or stat.S_IMODE(info.st_mode) != 0o600:
                    raise file_error("Log/diagnostik tidak aman.")
                total += info.st_size
        return ("WARN" if total > config.total_max_bytes else "OK"), f"Log {total} byte; kuota {config.total_max_bytes} byte."

    check("logs", "core", log_status, "Periksa owner/permission; hapus arsip lama milik sendiri jika kuota terlampaui.")
    from vie.installation.manager import Installation, digest, outer_executable
    if outer_executable() is None:
        report("manifest", "core", "not_checked", "Mode source; manifest executable terpasang belum relevan.")
    else:
        def installed_status():
            installation = Installation(runtime.paths, runtime.terminal)
            prefix = installation.prefix()
            record = installation.manifest(prefix, readonly=True)
            if record is None:
                return "WARN", "Executable belum dipasang dengan manifest."
            target, _ = installation.targets(prefix)
            if target.is_symlink() or digest(target) != record["binary_sha256"]:
                raise file_error("Checksum executable terpasang berbeda.")
            return "OK", "Manifest dan checksum executable cocok."
        check("manifest", "core", installed_status, "Periksa instalasi/manifest tanpa menimpa file asing.")
    triplet = "aarch64-linux-gnu" if platform.machine().lower() in {"arm64", "aarch64"} else "x86_64-linux-gnu"
    libraries = ("libnss3.so", "libnspr4.so", "libgbm.so.1", "libX11.so.6", "libasound.so.2")
    absent = [name for name in libraries if not any((Path(base) / triplet / name).exists() for base in ("/lib", "/usr/lib"))]
    report("os_libraries", "login", "WARN" if absent else "OK", "Belum ditemukan: " + ", ".join(absent) if absent else "Library umum tersedia; kebutuhan penuh dikonfirmasi saat launch.", "Ikuti panduan system dependencies vendor untuk Ubuntu; desktop tidak diperlukan.")
    if request.options.get("check_driver"):
        try:
            runtime.browser().check_driver()
            report("driver_runtime", "login", "OK", "Transport driver lokal berhasil dimulai dan ditutup; browser tidak dibuka.")
            checks[-1]["evidence"] = "explicit_driver"
        except AppError as error:
            report("driver_runtime", "login", "FAIL", error.message, "Periksa kelengkapan distribusi dan arsitektur driver.")
        except OSError:
            report("driver_runtime", "login", "FAIL", "SDK/driver lokal gagal dijalankan.", "Periksa kelengkapan distribusi dan arsitektur driver.")
    else:
        report("driver_runtime", "login", "not_checked", "Gunakan --check-driver untuk pemeriksaan lokal tanpa browser.")
    if request.options.get("online"):
        try:
            if session is None:
                raise ValueError
            runtime.api().verify_session(session)
            report("api", "session", "OK", "Identitas diverifikasi melalui API.")
            checks[-1]["evidence"] = "online"
        except (AppError, OSError, ValueError):
            report("api", "session", "FAIL", "Sesi/API tidak berhasil diverifikasi; sesi dipertahankan.", "Uji jaringan lalu vie login jika sesi memang ditolak.")
    else:
        report("api", "session", "not_checked", "Gunakan --online untuk verifikasi.")
    if request.options.get("launch_browser"):
        sandbox = not bool(request.options.get("no_browser_sandbox"))
        if not sandbox:
            report("browser_sandbox", "login", "WARN", "Sandbox Chromium dinonaktifkan secara eksplisit hanya untuk proses ini.", "Gunakan default sandbox pada lingkungan Linux native yang mendukungnya.")
        try:
            observed = runtime.browser().check_launch(request.options.get("browser_binary"), sandbox=sandbox)
            report("browser_launch", "login", "OK", "Launch headless berhasil; profil sementara ditutup.")
            checks[-1]["evidence"] = "explicit_launch"
            checks[-1]["user_agent"] = observed["user_agent"]
        except AppError as error:
            report("browser_launch", "login", "FAIL", error.message, "Periksa kebutuhan SDK/browser/key serta dukungan sandbox lingkungan.")
        except OSError:
            report("browser_launch", "login", "FAIL", "Launch/key/library OS/sandbox gagal; tidak ada download otomatis.", "Periksa kebutuhan SDK/browser/key serta dukungan sandbox lingkungan.")
    else:
        report("browser_launch", "login", "not_checked", "Gunakan --launch-browser untuk pemeriksaan nyata.")
    failed = sum(row["status"] == "FAIL" for row in checks)
    warnings = tuple(f'{row["name"]}: {row["message"]}' for row in checks if row["status"] == "WARN")
    return CommandResult(request.command, {"checks": checks, "failures": failed, "fixed": fixed}, warnings, int(ExitCode.DOCTOR_FAILED if failed else 0))


def youtube_views(request: CommandRequest, runtime: Runtime) -> CommandResult:
    from vie.adapters.api.aviso import AvisoClient
    from vie.services.youtube_views import YoutubeViews

    config = runtime.configs.load()
    usage = runtime.network_usage()
    session = runtime.sessions.load()
    if session is None:
        raise AppError("login_required", "Belum login; jalankan vie login.", ExitCode.AUTHENTICATION)

    def signature() -> str:
        body = runtime.api(config).get("/api/offerwall/aviso-user-signature", session)
        value = body.get("signature") if isinstance(body, dict) else None
        if not isinstance(value, str) or len(value) < 32:
            raise AppError("aviso_signature_missing", "Signature Aviso tidak tersedia dari API vie.", ExitCode.API_CONTRACT)
        return value

    timeout = request.options.get("request_timeout")
    if timeout is not None:
        config = replace(config, youtube_request_timeout=int(timeout))
    client = AvisoClient(config, usage=usage, environ=runtime.shell)
    try:
        return YoutubeViews(request, runtime, client=client, signature=signature).run()
    finally:
        client.close()


def withdraw(request: CommandRequest, runtime: Runtime) -> CommandResult:
    from vie.adapters.api.withdraw import WithdrawClient
    from vie.services.withdraw import Withdraw

    session = runtime.sessions.load()
    if session is None:
        raise AppError("login_required", "Belum login; jalankan vie login.", ExitCode.AUTHENTICATION)
    client = WithdrawClient(runtime.configs.load(), session_token=session.access_token,
                            usage=runtime.network_usage(), environ=runtime.shell)
    try:
        return Withdraw(request, runtime, client=client).run()
    finally:
        client.close()


HANDLERS = {CommandName.ENV: environment, CommandName.USERAGENT: useragent,
            CommandName.DASHBOARD: dashboard, CommandName.LOG: logs, CommandName.LOGIN: login,
            CommandName.INSTALL: install, CommandName.UNINSTALL: uninstall, CommandName.DOCTOR: doctor,
            CommandName.START: youtube_views, CommandName.WITHDRAW: withdraw}


def dispatch(request: CommandRequest, runtime: Runtime | None = None) -> CommandResult:
    selected = runtime or Runtime.for_request(request)
    started = time.monotonic()
    selected.configure_network(request)

    def event(message, level):
        writable = request.command in {CommandName.LOGIN, CommandName.DASHBOARD, CommandName.INSTALL} or (request.command is CommandName.USERAGENT and request.action in {"set", "reset"})
        if not writable or request.options.get("dry_run"):
            return
        try:
            if selected.paths.check():
                elapsed = int((time.monotonic() - started) * 1000)
                selected.log(request.command.value, f"{message} elapsed_ms={elapsed}", level=level, debug=bool(request.options.get("debug")))
        except (AppError, OSError):
            pass

    try:
        result = HANDLERS[request.command](request, selected)
        network = selected.network_snapshot()
        if network is not None:
            result = replace(result, data={**result.data, "network": network})
        event("completed", "DEBUG")
        return result
    except AppError as error:
        event(f"failed code={error.code}", "ERROR")
        raise
    except PermissionError:
        event("failed code=permission", "ERROR")
        raise file_error("Izin file/direktori tidak cukup; periksa owner/prefix dan vie doctor.") from None
    except OSError:
        event("failed code=io", "ERROR")
        raise AppError("io_failed", "Operasi file/proses gagal; state lama dipertahankan bila belum dipublikasikan. Periksa disk/permission.", ExitCode.IO) from None
    finally:
        selected.close_network()
