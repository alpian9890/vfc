"""Public application errors and PRD exit codes."""

from enum import IntEnum


class ExitCode(IntEnum):
    OK = 0
    USAGE = 2
    NETWORK = 10
    AUTHENTICATION = 11
    VERIFICATION = 12
    BROWSER = 13
    CONFIGURATION = 14
    IO = 15
    DOCTOR_FAILED = 16
    API_CONTRACT = 17
    INTERRUPTED = 130


class AppError(Exception):
    """An error whose code/message are safe to expose at the CLI boundary.

    Adapters must supply a sanitized message, never a raw SDK/HTTP exception.
    Internal exceptions may be chained but are not part of public output.
    """

    def __init__(self, code: str, message: str, exit_code: ExitCode) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.exit_code = exit_code
