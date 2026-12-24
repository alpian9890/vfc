"""Only terminal interaction; no credentials in flags, logs, or exception messages."""

import getpass
import sys
import warnings

from vie.core.errors import AppError, ExitCode


class Terminal:
    def interactive(self) -> bool:
        return sys.stdin.isatty()

    def say(self, message: str) -> None:
        from vie.observability.logs import redact
        print(redact(message), file=sys.stderr, flush=True)

    def ask(self, message: str, *, secret: bool = False, verification: bool = False) -> str:
        if not self.interactive():
            raise AppError("input_required", "Input terminal diperlukan; jalankan secara interaktif.", ExitCode.VERIFICATION if verification else ExitCode.USAGE)
        try:
            if secret:
                with warnings.catch_warnings():
                    warnings.simplefilter("error", getpass.GetPassWarning)
                    return getpass.getpass(message)
            print(message, file=sys.stderr, end="", flush=True)
            return input().strip()
        except EOFError:
            raise AppError("input_closed", "Input terminal berakhir.", ExitCode.VERIFICATION if verification else ExitCode.USAGE) from None
        except getpass.GetPassWarning:
            raise AppError("secure_input_unavailable", "Terminal tidak dapat menyembunyikan input; rahasia tidak dibaca.", ExitCode.VERIFICATION if verification else ExitCode.USAGE) from None

    def confirm(self, message: str, *, verification: bool = False) -> bool:
        return self.ask(message + " [y/N] ", verification=verification).casefold() in {"y", "yes"}

    def password_stdin(self) -> str:
        value = sys.stdin.readline(16385)
        if not value or len(value) > 16384:
            raise AppError("password_input", "Password stdin kosong atau melebihi batas ukuran.", ExitCode.USAGE)
        return value.rstrip("\r\n")
