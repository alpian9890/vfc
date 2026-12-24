"""Versioned public JSON without automatic serialization of private models."""

import json

from vie.core.errors import AppError
from vie.core.models import CommandName, CommandResult


def render_result(result: CommandResult) -> str:
    payload = {
            "schema_version": 1,
            "command": result.command.value,
            "status": result.status,
            "data": dict(result.data),
            "warnings": list(result.warnings),
        }
    if result.exit_code:
        payload["error"] = {"code": "doctor_failed" if result.command is CommandName.DOCTOR else "command_failed",
                            "message": "Pemeriksaan menemukan kegagalan; lihat data untuk rinciannya."}
    return json.dumps(
        payload,
        ensure_ascii=True,
        allow_nan=False,
    )


def render_error(command: CommandName, error: AppError) -> str:
    return json.dumps(
        {
            "schema_version": 1,
            "command": command.value,
            "status": "error",
            "data": None,
            "warnings": [],
            "error": {"code": error.code, "message": error.message},
        },
        ensure_ascii=True,
        allow_nan=False,
    )
