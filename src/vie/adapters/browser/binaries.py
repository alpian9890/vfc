"""Read-only executable discovery shared by env, installation and the SDK adapter."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import platform
import re
import stat
import struct
from typing import Mapping

from vie.adapters.storage.files import check_dir, file_error, read_bytes
from vie.adapters.storage.paths import StatePaths
from vie.core.errors import AppError


BINARY_KEYS = ("VIE_CLOAKBROWSER_BINARY", "CLOAKBROWSER_BINARY_PATH")


@dataclass(frozen=True)
class BrowserLocation:
    path: Path
    source: str


def validate_elf(path: Path, *, allowed_owner: int | None = None) -> str:
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as handle:
            info = os.fstat(handle.fileno())
            header = handle.read(64)
        if not stat.S_ISREG(info.st_mode) or not info.st_mode & 0o111:
            raise ValueError
        if len(header) < 64 or header[:6] != b"\x7fELF\x02\x01":
            raise ValueError
        machine = struct.unpack_from("<H", header, 18)[0]
        expected = {"x86_64": 62, "amd64": 62, "aarch64": 183, "arm64": 183}.get(platform.machine().lower())
        if machine != expected or expected is None:
            raise ValueError
        if info.st_mode & 0o022 or info.st_uid not in {0, os.getuid(), allowed_owner}:
            raise ValueError
    except (OSError, ValueError):
        raise file_error(f"Binary harus ELF executable milik user/root, tanpa group/world write, dan cocok arsitektur host: {path}") from None
    return "amd64" if machine == 62 else "arm64"


def resolve_browser(paths: StatePaths, variables: Mapping[str, tuple[str | None, str]],
                    *, configured: str = "", override: str | Path | None = None) -> BrowserLocation | None:
    selected, source = override, "argument"
    # An explicit shell override wins over values saved by a previous install.
    for layer in ("shell", "file"):
        for key in BINARY_KEYS:
            value, origin = variables.get(key, (None, "unset"))
            if selected is None and origin == layer and value is not None:
                if not value:
                    raise file_error(f"{key} diset kosong; perbaiki atau unset.")
                selected, source = value, layer
    if selected is None and configured:
        selected, source = configured, "config"
    if selected is None and paths.check():
        raw = read_bytes(paths.root / "browser.json", paths.user.uid)
        if raw:
            try:
                data = json.loads(raw)
                if type(data["schema_version"]) is not int or data["schema_version"] != 1 or not isinstance(data["path"], str):
                    raise ValueError
                selected, source = data["path"], "metadata"
            except (ValueError, TypeError, KeyError):
                raise file_error("Metadata browser.json tidak valid.") from None
    if selected is not None:
        path = Path(selected)
        if not path.is_absolute():
            raise file_error("Path browser harus absolut.")
        validate_elf(path, allowed_owner=paths.user.uid)
        return BrowserLocation(path, source)
    cache = paths.user.home / ".cloakbrowser"
    if not check_dir(cache, paths.user.uid, private=False):
        return None
    candidates = []
    for directory in cache.glob("chromium-*"):
        if not check_dir(directory, paths.user.uid, private=False):
            continue
        candidate = directory / "chrome"
        if candidate.exists():
            try:
                validate_elf(candidate, allowed_owner=paths.user.uid)
            except AppError:
                continue
            candidates.append(candidate)
    selected = max(candidates, key=lambda p: (tuple(int(n) for n in re.findall(r"\d+", p.parent.name)), p.parent.name), default=None)
    return BrowserLocation(selected, "cache") if selected else None
