"""Small seams for dependency wiring; no backend or browser implementation."""

from typing import Protocol

from vie.core.models import CommandRequest, CommandResult, Session, UserIdentity


class CommandHandler(Protocol):
    def __call__(self, request: CommandRequest) -> CommandResult: ...


class SessionStore(Protocol):
    def load(self) -> Session | None: ...

    def save(self, session: Session) -> None: ...


class ApiClient(Protocol):
    def verify_session(self, session: Session) -> UserIdentity: ...


class BrowserProvider(Protocol):
    """Return a candidate; callers verify it before publishing a stored session."""

    def login(self, *, timeout_seconds: int, sandbox: bool = True) -> Session: ...
