"""Ask the Codex CLI for a click coordinate on a rendered captcha sheet."""

from dataclasses import dataclass
import re
import shutil
import subprocess

from vie.core.errors import AppError, ExitCode

PROMPT = (
    "Attached: a JPEG of nine small photos in a 3x3 layout, enlarged 4x with thin "
    "green gridlines. Green labels are coordinates in the original pixel space. "
    "One photo may be rotated 180 degrees. Reply with exactly two short lines: "
    "line 1 = x=<int>,y=<int> at the center of the rotated photo (or the word none), "
    "line 2 = one short sentence naming the object. Do not use tools."
)

_COORDS = re.compile(r"x\s*=\s*(\d{1,5})\s*,\s*y\s*=\s*(\d{1,5})", re.IGNORECASE)
_NONE = re.compile(r"\bnone\b", re.IGNORECASE)

@dataclass(frozen=True, slots=True)
class CodexAnswer:
    x: int
    y: int
    summary: str
    raw: str

def binary() -> str | None:
    return shutil.which("codex")

def require_binary() -> str:
    selected = binary()
    if selected is None:
        raise AppError(
            "codex_missing",
            "Solver codex tidak tersedia: `codex` tidak ditemukan di PATH. "
            "Perbaikan: (1) pasang Codex CLI lalu jalankan `codex login`, atau "
            "(2) jalankan tanpa --solver codex untuk mode manual.",
            ExitCode.CONFIGURATION,
        )
    return selected

def solve(image_path, *, timeout: int = 120, executable: str | None = None,
          runner=subprocess.run) -> CodexAnswer:
    """Run codex non-interactively and parse a coordinate from its first lines."""
    command = executable or require_binary()
    argv = [command, "--no-daemon", "exec", "--dangerously-bypass-approvals-and-sandbox",
            PROMPT, "-i", str(image_path)]
    try:
        completed = runner(argv, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise AppError("codex_timeout", f"Solver codex melebihi {timeout} detik; naikkan --captcha-timeout atau pakai mode manual.", ExitCode.VERIFICATION) from None
    except OSError:
        raise AppError("codex_failed", "Solver codex tidak dapat dijalankan; gunakan mode manual.", ExitCode.CONFIGURATION) from None

    output = (completed.stdout or "") + (("\n" + completed.stderr) if completed.stderr else "")
    return parse(output, completed.returncode)

def parse(output: str, returncode: int = 0) -> CodexAnswer:
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    # Ignore CLI noise such as timestamped error logs and session banners.
    meaningful = [line for line in lines if not re.match(r"^\d{4}-\d{2}-\d{2}T", line)
                  and not line.startswith(("codex", "session id:", "sandbox:", "reasoning", "exec ", "user", "tokens used"))
                  and not line.startswith("---")]
    for index, line in enumerate(meaningful):
        found = _COORDS.search(line)
        if found:
            summary = meaningful[index + 1][:200] if index + 1 < len(meaningful) else ""
            return CodexAnswer(int(found.group(1)), int(found.group(2)), summary,
                               "\n".join(meaningful[:6])[:2000])
    for line in meaningful:
        if _NONE.fullmatch(line) or _NONE.search(line):
            return CodexAnswer(0, 0, "none", "\n".join(meaningful[:6])[:2000])
    detail = " | ".join(meaningful[-3:])[:200] or "output kosong"
    raise AppError(
        "codex_parse",
        f"Solver codex tidak memberikan koordinat yang bisa dibaca (exit {returncode}): {detail}. "
        "Gunakan mode manual.",
        ExitCode.VERIFICATION,
    )
