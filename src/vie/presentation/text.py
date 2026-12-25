"""Plain terminal layouts over sanitized public models."""

from vie.core.errors import AppError
from vie.core.models import CommandName, CommandResult
from vie.observability.logs import redact


def render_result(result: CommandResult) -> str:
    data = result.data
    lines = []
    if result.command is CommandName.ENV:
        lines = ["KEY                             SET    SOURCE        VALUE"]
        lines.extend(f'{row["key"]:32} {"empty" if row["empty"] else "yes" if row["set"] else "no":6} {row["source"]:13} {row["masked"]}' for row in data["variables"])
    elif result.command is CommandName.DOCTOR:
        for row in data["checks"]:
            lines.append(f'{row["status"]:11} {row["name"]:18} {row["message"]}')
            if row.get("repair") and row["status"] not in {"OK", "not_checked"}:
                lines.append(f'            Perbaikan: {row["repair"]}')
    elif result.command is CommandName.USERAGENT:
        lines = [f'Policy     : {data["policy"]}', f'HTTP UA    : {data["effective"]}',
                 f'Sumber     : {data["source"]}', f'Browser UA : {data["browser_user_agent"] or "unknown"}']
    elif result.command in {CommandName.DASHBOARD, CommandName.LOGIN}:
        user = data["user"]
        lines = ["Vie Faucet - Dashboard" if result.command is CommandName.DASHBOARD else "Vie Faucet - Login",
                 f'User      : {user["username"] or user["id"]} ({user["email"] or "n/a"})']
        if result.command is CommandName.DASHBOARD:
            lines += [f'Balance   : {data["balance"] if data["balance"] is not None else "n/a"} {data["currency"] or "?"}',
                      f'Faucet    : {data.get("faucet") or "n/a"}', f'PTC/Task  : {data.get("stats") or "n/a"}']
        else:
            lines.append(f'Sesi      : {"dipakai kembali" if data["reused"] else "terverifikasi dan tersimpan"}')
        lines += [f'Expiry    : {data.get("expiry") or "unknown"}', f'Status    : {result.status}']
    elif result.command is CommandName.START:
        return ""
    elif result.command is CommandName.WITHDRAW:
        return ""
    else:
        lines = [f"vie {result.command.value}: {result.status}"]
        lines.extend(f"{key}: {value}" for key, value in data.items())
    if result.command is not CommandName.DOCTOR:
        lines.extend(f"Peringatan: {warning}" for warning in result.warnings)
    return "\n".join(redact(line) for line in lines)


def render_error(error: AppError) -> str:
    return f"vie: {redact(error.message)}"
