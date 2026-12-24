"""Translate command dispatch into use cases without initializing infrastructure."""

from vie.core.models import CommandRequest, CommandResult


def run(request: CommandRequest, *, runtime=None) -> CommandResult:
    from vie.services.commands import dispatch
    return dispatch(request, runtime)
