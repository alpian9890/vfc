"""Internal application data, independent of wire formats and SDK objects."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Iterator, Mapping


class CommandName(StrEnum):
    INSTALL = "install"
    UNINSTALL = "uninstall"
    LOGIN = "login"
    USERAGENT = "useragent"
    DASHBOARD = "dashboard"
    LOG = "log"
    DOCTOR = "doctor"
    ENV = "env"
    START = "start"
    WITHDRAW = "withdraw"


class OutputFormat(StrEnum):
    TEXT = "text"
    JSON = "json"
    JSON_LINES = "json_lines"


@dataclass(frozen=True, slots=True)
class CommandRequest:
    command: CommandName
    action: str | None = None
    output_format: OutputFormat = OutputFormat.TEXT
    options: Mapping[str, object] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        # Snapshot argparse values without retaining a mutable Namespace.
        object.__setattr__(self, "options", MappingProxyType(dict(self.options)))


@dataclass(frozen=True, slots=True)
class CommandResult:
    """Public data only; session/SDK objects do not belong in this payload."""

    command: CommandName
    data: Mapping[str, object] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    exit_code: int = 0
    stream: Iterator[dict[str, object]] | None = field(default=None, repr=False, compare=False)

    @property
    def status(self) -> str:
        if self.exit_code:
            return "error"
        return "partial" if self.warnings else "complete"


@dataclass(frozen=True, slots=True)
class UserIdentity:
    """Normalized identity; API field mapping is deferred to contract validation."""

    user_id: str
    username: str | None = None
    email: str | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class Session:
    """Private session data. A browser candidate still needs API verification."""

    access_token: str = field(repr=False)
    identity: UserIdentity
    expires_at: datetime | None = None
    user_agent: str | None = None


@dataclass(frozen=True, slots=True)
class InstallPlan:
    """Plan data only; future planner/executor must validate all paths."""

    prefix: Path
    source: Path
    executable: Path
    manifest: Path


@dataclass(frozen=True, slots=True)
class YoutubeViewTask:
    task_id: int
    amount: float
    duration: int
    source_traffic: str | None = None
    in_progress: bool = False
    seconds_left: int | None = None


@dataclass(frozen=True, slots=True)
class YoutubeViewAttempt:
    task_id: int
    attempt_id: int
    video_id: str | None
    url: str | None
    token: str | None = field(default=None, repr=False)
    duration: int = 0
    amount: float | None = None


@dataclass(frozen=True, slots=True)
class YoutubeViewResult:
    ok: bool
    earned: float | None = None
    timer_verified: bool | None = None
    reason: str | None = None
