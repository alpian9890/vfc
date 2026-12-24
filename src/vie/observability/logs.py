"""Bounded private log writer and read-only reverse tail/follow."""

from datetime import datetime, timezone
import os
from pathlib import Path
import re
import stat
import sys
import time
from typing import Iterator

from vie.adapters.storage.config import Config
from vie.adapters.storage.files import check_dir, ensure_dir, file_lock, read_bytes, owner_permissions
from vie.adapters.storage.paths import StatePaths


def redact(text: str) -> str:
    text = re.sub(r"(?i)Bearer\s+[^\s\"',;]+", "Bearer ***", text)
    text = re.sub(r"(?i)((?:access[_-]?token|auth[_-]?token|\btoken|password|otp|license[_-]?key|authorization|cookie)[\"']?\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)", r"\1***", text)
    text = re.sub(r"https?://[^\s?]+\?[^\s]+", "<url-query-redacted>", text)
    return "".join(char if char.isprintable() or char == "\t" else "?" for char in text)


class SafeLogger:
    def __init__(self, paths: StatePaths, config: Config, level: str | None = None):
        self.paths, self.config, self.level = paths, config, level or config.log_level
        self.warned = False

    def event(self, level: str, component: str, message: str) -> None:
        try:
            with owner_permissions(self.paths.user.uid, self.paths.user.gid):
                self._event(level, component, message)
        except Exception:
            if not self.warned:
                print("vie: log tidak dapat ditulis dengan hak owner.", file=sys.stderr)
                self.warned = True

    def _event(self, level: str, component: str, message: str) -> None:
        levels = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40}
        if levels.get(level, 100) < levels.get(self.level, 20):
            return
        try:
            self.paths.ensure()
            user = self.paths.user
            ensure_dir(self.paths.logs, user.uid, user.gid)
            with file_lock(self.paths.locks / "log.lock", user.uid, user.gid):
                target = self.paths.logs / "vie.log"
                timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
                value = f"{timestamp} {level:7} {redact(component)}: {redact(message)}".encode()[:4095] + b"\n"
                current_size = 0
                if target.exists() or target.is_symlink():
                    descriptor = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                    try:
                        info = os.fstat(descriptor)
                        if not stat.S_ISREG(info.st_mode) or info.st_uid != user.uid:
                            raise OSError("unsafe log")
                        current_size = info.st_size
                    finally:
                        os.close(descriptor)
                if current_size + len(value) > self.config.file_max_bytes:
                    self._rotate(target)
                self._prune(len(value))
                descriptor = os.open(target, os.O_CREAT | os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
                try:
                    info = os.fstat(descriptor)
                    if not stat.S_ISREG(info.st_mode) or info.st_uid not in {user.uid, os.geteuid()}:
                        raise OSError("unsafe log")
                    os.fchmod(descriptor, 0o600)
                    if os.geteuid() == 0:
                        os.fchown(descriptor, user.uid, user.gid)
                    if os.write(descriptor, value) != len(value):
                        raise OSError("partial log write")
                finally:
                    os.close(descriptor)
        except Exception:
            # Logging must never turn an otherwise useful command into failure.
            if not self.warned:
                print("vie: log tidak dapat ditulis; operasi utama tetap berjalan.", file=sys.stderr)
                self.warned = True

    def _rotate(self, target: Path) -> None:
        count = self.config.backup_count
        for index in range(count, 0, -1):
            previous = target if index == 1 else target.with_name(f"vie.log.{index - 1}")
            destination = target.with_name(f"vie.log.{index}")
            if previous.exists():
                if previous.is_symlink() or destination.is_symlink():
                    raise OSError("unsafe archive")
                if previous.stat().st_uid != self.paths.user.uid or (destination.exists() and destination.stat().st_uid != self.paths.user.uid):
                    raise OSError("foreign archive")
                os.replace(previous, destination)
        if count == 0:
            target.unlink(missing_ok=True)

    def _prune(self, incoming: int) -> None:
        entries: list[tuple[float, Path, int]] = []
        total = 0
        for item in self.paths.logs.iterdir():
            if item.name == "diagnostics":
                if check_dir(item, self.paths.user.uid):
                    for diagnostic in item.iterdir():
                        info = diagnostic.lstat()
                        if stat.S_ISREG(info.st_mode) and info.st_uid == self.paths.user.uid:
                            total += info.st_size
                            entries.append((info.st_mtime, diagnostic, info.st_size))
                        else:
                            raise OSError("unsafe diagnostic")
                continue
            info = item.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != self.paths.user.uid:
                raise OSError("foreign log")
            total += info.st_size
            if re.fullmatch(r"vie\.log\.\d+", item.name):
                entries.append((info.st_mtime, item, info.st_size))
        expiry = time.time() - self.config.diagnostic_max_age_days * 86400
        for modified, item, size in sorted(entries):
            if total + incoming > self.config.total_max_bytes or (item.parent.name == "diagnostics" and modified < expiry):
                item.unlink()
                total -= size
        if total + incoming > self.config.total_max_bytes:
            raise OSError("quota cannot be met without deleting unmanaged files")


def _tail_file(path: Path, uid: int, lines: int, snapshot: dict | None = None) -> list[str]:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != uid or stat.S_IMODE(info.st_mode) != 0o600:
            raise OSError("unsafe log")
        if snapshot is not None:
            snapshot.update(inode=info.st_ino, size=info.st_size)
        position = info.st_size
        chunks: list[bytes] = []
        read = newlines = 0
        while position and newlines <= lines and read < 16777216:
            size = min(8192, position, 16777216 - read)
            position -= size
            handle.seek(position)
            block = handle.read(size)
            chunks.append(block)
            read += len(block)
            newlines += block.count(b"\n")
        text = b"".join(reversed(chunks)).decode("utf-8", "replace")
        if position and newlines <= lines:
            text = text[text.find("\n") + 1:] if "\n" in text else "[baris log terlalu panjang]"
        return [redact(line[:4096]) for line in text.splitlines()[-lines:]]


def log_records(paths: StatePaths, lines: int, *, follow: bool = False) -> Iterator[dict[str, object]]:
    if not paths.check() or not check_dir(paths.logs, paths.user.uid):
        return
    active = paths.logs / "vie.log"
    source = [active]
    archives = sorted((p for p in paths.logs.iterdir() if re.fullmatch(r"vie\.log\.\d+", p.name)), key=lambda p: int(p.name.rsplit(".", 1)[1]))
    source.extend(archives)
    selected: list[dict[str, object]] = []
    original_inode = None
    position = 0
    for path in source:
        if len(selected) >= lines:
            break
        try:
            snapshot = {}
            batch = [{"schema_version": 1, "path": str(path), "line": line} for line in _tail_file(path, paths.user.uid, lines - len(selected), snapshot)]
            if path == active:
                original_inode, position = snapshot["inode"], snapshot["size"]
        except FileNotFoundError:
            continue
        selected = batch + selected
    yield from selected
    partial = b""
    while follow:
        time.sleep(0.25)
        try:
            descriptor = os.open(active, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            continue
        with os.fdopen(descriptor, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != paths.user.uid:
                raise OSError("unsafe log")
            if info.st_ino != original_inode or info.st_size < position:
                original_inode, position, partial = info.st_ino, 0, b""
            handle.seek(position)
            data = handle.read(65536)
            position = handle.tell()
        partial += data
        complete = partial.split(b"\n")
        partial = complete.pop()[-65536:]
        for line in complete:
            yield {"schema_version": 1, "path": str(active), "line": redact(line[:4096].decode("utf-8", "replace"))}
