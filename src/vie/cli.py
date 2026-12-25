"""Argument parsing and output boundary; no HTTP, browser, or filesystem work."""

import argparse
import sys
from pathlib import Path
from typing import Sequence

from vie import __version__
from vie.core.errors import AppError, ExitCode
from vie.core.models import CommandName, CommandRequest, OutputFormat


_STAGE_NOTICE = (
    "Browser hanya untuk login. Unduhan browser melalui install --browser-only. "
    "Help dan pemeriksaan offline tidak membuka browser."
)
_SECRET_OPTIONS = frozenset(
    {
        "--password",
        "--password-google",
        "--otp",
        "--totp-secret",
        "--token",
        "--auth-token",
        "--license-key",
    }
)


def _positive_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("harus berupa bilangan bulat positif") from None
    if parsed < 1:
        raise argparse.ArgumentTypeError("harus lebih besar dari nol")
    return parsed


def _line_count(value: str) -> int:
    parsed = _positive_int(value)
    if parsed > 10000:
        raise argparse.ArgumentTypeError("jumlah baris harus 1..10000")
    return parsed


def _json_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", dest="json_output", help="Output JSON.")


def _network_options(parser: argparse.ArgumentParser) -> None:
    family = parser.add_mutually_exclusive_group()
    family.add_argument("--ipv4", action="store_true", help="Gunakan IPv4 untuk koneksi API vie.")
    family.add_argument("--ipv6", action="store_true", help="Gunakan IPv6 untuk koneksi API vie.")
    parser.add_argument("--no-spinner", action="store_true", help="Nonaktifkan animasi request; ringkasan data tetap tampil.")
    parser.add_argument("--quiet", action="store_true", help="Sembunyikan progres/ringkasan HTTP; hasil dan error tetap tampil.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vie",
        description="CLI akun dan dashboard Vie Faucet.",
        epilog=_STAGE_NOTICE,
        allow_abbrev=False,
    )
    parser.add_argument("--version", action="version", version=f"vie {__version__}")
    commands = parser.add_subparsers(dest="command", required=True, title="command")

    def command(name: CommandName, description: str, *, aliases=()) -> argparse.ArgumentParser:
        return commands.add_parser(
            name.value,
            help=description,
            description=description,
            epilog=_STAGE_NOTICE,
            allow_abbrev=False,
            aliases=list(aliases),
        )

    install = command(CommandName.INSTALL, "Memasang executable atau menyiapkan browser.")
    install.add_argument("--prefix", type=Path, metavar="DIR", help="Prefix program (default: /usr/local).")
    install.add_argument("--binary", type=Path, metavar="PATH", help="Sumber executable rilis.")
    install.add_argument("--browser-only", action="store_true", help="Hanya provisioning browser milik user.")
    install.add_argument("--force", action="store_true", help="Pengambilalihan target program secara eksplisit.")
    install.add_argument("--no-env", action="store_true", help="Lewati pembuatan/perubahan file env.")
    install.add_argument("--dry-run", action="store_true", help="Rencana tanpa perubahan.")

    uninstall = command(CommandName.UNINSTALL, "Menghapus program dan state user terkait.")
    uninstall.add_argument("--prefix", type=Path, metavar="DIR", help="Prefix instalasi yang dipilih.")
    uninstall.add_argument("--yes", action="store_true", help="Gantikan prompt konfirmasi.")
    uninstall.add_argument("--keep-config", action="store_true", help="Pertahankan seluruh state user.")
    uninstall.add_argument("--dry-run", action="store_true", help="Rencana tanpa perubahan.")

    login = command(CommandName.LOGIN, "Login akun melalui CloakBrowser headless.")
    _network_options(login)
    login.add_argument("--email-google", metavar="EMAIL", help="Akun yang dipilih pengguna.")
    login.add_argument("--password-stdin", action="store_true", help="Baca password dari stdin saat login.")
    login.add_argument("--timeout", type=_positive_int, metavar="DETIK", help="Deadline login (default: config/300).")
    login.add_argument("--force", action="store_true", help="Login ulang meski sesi masih valid.")
    login.add_argument("--profile-dir", type=Path, metavar="DIR", help="Lokasi profil persisten.")
    login.add_argument("--browser-binary", type=Path, metavar="PATH", help="Override executable CloakBrowser.")
    login.add_argument("--screenshot-on-fail", action="store_true", help="Izinkan diagnostik screenshot privat.")
    login.add_argument("--debug", action="store_true", help="Detail diagnostik yang disanitasi.")
    login.add_argument("--no-browser-sandbox", action="store_true", help="Kompatibilitas root/PRoot: nonaktifkan sandbox Chromium hanya untuk proses ini.")

    useragent = command(CommandName.USERAGENT, "Melihat atau mengganti kebijakan user-agent.")
    _json_option(useragent)
    ua_commands = useragent.add_subparsers(dest="action")
    ua_set = ua_commands.add_parser("set", help="Simpan UA custom.", allow_abbrev=False, epilog=_STAGE_NOTICE)
    ua_set.add_argument("value", metavar="UA", help="Nilai user-agent custom.")
    ua_commands.add_parser("reset", help="Kembali ke kebijakan auto.", allow_abbrev=False, epilog=_STAGE_NOTICE)
    useragent.set_defaults(action="show")

    dashboard = command(CommandName.DASHBOARD, "Mengambil satu snapshot dashboard melalui HTTP.")
    _json_option(dashboard)
    _network_options(dashboard)

    log = command(CommandName.LOG, "Membaca log secara terbatas.")
    log.add_argument("--lines", type=_line_count, default=1000, metavar="N", help="Baris terakhir (1..10000; default: 1000).")
    log.add_argument("--follow", "-f", action="store_true", help="Ikuti pertambahan log.")
    log_format = log.add_mutually_exclusive_group()
    log_format.add_argument("--raw", action="store_true", help="Teks tanpa dekorasi.")
    log_format.add_argument("--json", action="store_true", dest="json_output", help="Output JSON Lines.")

    doctor = command(CommandName.DOCTOR, "Memeriksa kesiapan runtime, state, dan browser.")
    _json_option(doctor)
    _network_options(doctor)
    doctor.add_argument("--online", action="store_true", help="Pemeriksaan sesi melalui API secara eksplisit.")
    doctor.add_argument("--check-driver", action="store_true", help="Uji driver lokal tanpa membuka atau mengunduh browser.")
    doctor.add_argument("--launch-browser", action="store_true", help="Pemeriksaan launch browser secara eksplisit.")
    doctor.add_argument("--browser-binary", type=Path, metavar="PATH", help="Override browser yang diperiksa.")
    doctor.add_argument("--fix-perms", action="store_true", help="Perbaikan permission state yang terbatas.")
    doctor.add_argument("--no-browser-sandbox", action="store_true", help="Mode kompatibilitas tanpa sandbox; memerlukan --launch-browser.")

    env = command(CommandName.ENV, "Menampilkan status environment dengan nilai tersamarkan.")
    _json_option(env)
    env.add_argument("--show-source", action="store_true", help="Tampilkan sumber nilai efektif.")

    start = command(CommandName.START, "Menjalankan task berulang (HTTP-only).")
    _network_options(start)
    start.add_argument("--youtube-views", action="store_true", help="Kerjakan task YouTube views dari Aviso (ads) secara berulang.")
    _json_option(start)
    start.add_argument("--limit", type=_positive_int, metavar="N", help="Maksimum task sukses (default: tanpa batas).")
    start.add_argument("--max-rounds", type=_positive_int, metavar="N", help="Maksimum putaran ambil daftar.")
    start.add_argument("--delay", type=int, metavar="DETIK", help="Jeda antar task (0..300).")
    start.add_argument("--wait-refresh", type=int, metavar="DETIK", help="Tunggu saat daftar kosong, lalu cek ulang (0..3600).")
    start.add_argument("--request-timeout", type=_positive_int, metavar="DETIK", help="Timeout per request Aviso (5..120).")
    start.add_argument("--no-touch", action="store_true", help="Lewati GET landing page task.")
    start.add_argument("--no-balance", action="store_true", help="Jangan membaca balance vie sebelum/sesudah.")
    start.add_argument("--dry-run", action="store_true", help="Tampilkan task yang tersedia tanpa menjalankannya.")

    withdraw = command(CommandName.WITHDRAW, "Menampilkan wallet dan mengirim withdraw vie.", aliases=("wd",))
    withdraw.add_argument("--wallet", metavar="CODE", help="Kode wallet, mis. usdt.")
    withdraw.add_argument("--provider", metavar="NAME", help="Provider bila kode wallet tersedia di beberapa provider.")
    withdraw.add_argument("--amount", metavar="MAX|ANGKA", help="Jumlah token (default: max).")
    withdraw.add_argument("--submit", metavar="YES", help="Harus 'yes' untuk benar-benar mengirim withdraw.")
    withdraw.add_argument("--solver", choices=("manual", "codex"), default="manual",
                          help="Sumber koordinat captcha (default: manual).")
    withdraw.add_argument("--captcha-timeout", type=_positive_int, metavar="DETIK",
                          help="Batas waktu solver codex (default 120).")
    withdraw.add_argument("--captcha-coords", metavar="X,Y", help="Koordinat manual non-interaktif.")
    withdraw.add_argument("--captcha-none", action="store_true", help="Kirim 0,0 (tidak ada gambar terbalik).")
    withdraw.add_argument("--memo", metavar="TEKS", help="Memo untuk wallet yang memerlukannya.")
    withdraw.add_argument("--history", action="store_true", help="Tampilkan riwayat withdraw.")
    _json_option(withdraw)
    _network_options(withdraw)
    return parser


_ALIASES = {"wd": CommandName.WITHDRAW}


def _to_request(args: argparse.Namespace) -> CommandRequest:
    values = vars(args).copy()
    selected = values.pop("command")
    command = _ALIASES.get(selected) or CommandName(selected)
    action = values.pop("action", None)
    json_output = values.pop("json_output", False)
    output_format = OutputFormat.TEXT
    if json_output:
        output_format = OutputFormat.JSON_LINES if command is CommandName.LOG else OutputFormat.JSON
    return CommandRequest(command, action, output_format, values)


def _print_error(request: CommandRequest, error: AppError) -> None:
    if request.output_format is OutputFormat.TEXT:
        from vie.presentation.text import render_error

        print(render_error(error), file=sys.stderr)
    else:
        from vie.presentation.json import render_error

        print(render_error(request.command, error))


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    arguments = list(sys.argv[1:] if argv is None else argv)
    # Do not let argparse echo secrets supplied using legacy/unsupported flags.
    if any(arg.partition("=")[0] in _SECRET_OPTIONS for arg in arguments):
        parser.error("Rahasia tidak diterima melalui argumen; gunakan prompt/stdin atau env privat sesuai command.")
    args = parser.parse_args(arguments)
    if args.command == CommandName.DOCTOR and args.no_browser_sandbox and not args.launch_browser:
        parser.error("--no-browser-sandbox memerlukan --launch-browser.")
    if args.command == CommandName.INSTALL and args.browser_only:
        if args.prefix is not None or args.binary is not None or args.force:
            parser.error("--browser-only tidak dapat digabung dengan --prefix, --binary, atau --force.")
    if args.command == CommandName.WITHDRAW:
        if args.captcha_timeout is not None and not 10 <= args.captcha_timeout <= 600:
            parser.error("--captcha-timeout harus 10..600 detik.")
        if args.captcha_coords and args.captcha_none:
            parser.error("--captcha-coords tidak dapat digabung dengan --captcha-none.")
        if args.solver == "codex" and args.captcha_none:
            parser.error("--solver codex tidak dapat digabung dengan --captcha-none.")
        if args.submit is not None and args.submit.lower() != "yes":
            parser.error("--submit harus 'yes' (literal) untuk mengirim withdraw.")
    if args.command == CommandName.START and not args.youtube_views:
        parser.error("vie start memerlukan --youtube-views (satu-satunya mode saat ini).")
    if args.command == CommandName.START:
        for name, minimum, maximum in (("delay", 0, 300), ("wait_refresh", 0, 3600),
                                       ("request_timeout", 5, 120), ("max_rounds", 1, 10000)):
            value = getattr(args, name, None)
            if value is not None and not minimum <= value <= maximum:
                parser.error(f"--{name.replace('_', '-')} harus {minimum}..{maximum}.")
    request = _to_request(args)


    from vie.bootstrap import create_application

    try:
        result = create_application().execute(request)
        if result.stream is not None:
            import json
            printed = False
            try:
                for record in result.stream:
                    print(record["line"] if request.output_format is OutputFormat.TEXT else json.dumps(record, ensure_ascii=True), flush=True)
                    printed = True
            finally:
                close = getattr(result.stream, "close", None)
                if close is not None:
                    close()
            if not printed and request.output_format is OutputFormat.TEXT:
                print("Belum ada log.")
        else:
            if request.output_format is OutputFormat.TEXT:
                from vie.presentation.text import render_result
            else:
                from vie.presentation.json import render_result
            rendered = render_result(result)
            if rendered:
                print(rendered)
        return int(result.exit_code)
    except AppError as error:
        _print_error(request, error)
        return int(error.exit_code)
    except OSError:
        error = AppError("io_failed", "I/O gagal; periksa permission dan ruang disk.", ExitCode.IO)
        _print_error(request, error)
        return int(error.exit_code)
    except KeyboardInterrupt:
        if request.command is CommandName.LOG and request.options.get("follow"):
            return int(ExitCode.OK)
        error = AppError("interrupted", "Dibatalkan oleh pengguna.", ExitCode.INTERRUPTED)
        _print_error(request, error)
        return int(error.exit_code)
