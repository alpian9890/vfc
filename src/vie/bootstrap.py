"""Composition root; wiring is local and does not touch user state."""

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from vie.core.contracts import CommandHandler
from vie.core.errors import AppError, ExitCode
from vie.core.models import CommandName, CommandRequest, CommandResult


@dataclass(frozen=True, slots=True)
class Application:
    handlers: Mapping[CommandName, CommandHandler]

    def execute(self, request: CommandRequest) -> CommandResult:
        handler = self.handlers.get(request.command)
        if handler is None:
            raise AppError("unknown_command", "Command tidak dikenal.", ExitCode.USAGE)
        return handler(request)


def create_application(runtime=None) -> Application:
    """Wire real use cases; tests may inject a runtime rooted in a temporary home."""
    from functools import partial
    from vie.commands.router import run

    handlers = {command: partial(run, runtime=runtime) for command in CommandName}
    return Application(handlers=MappingProxyType(handlers))
