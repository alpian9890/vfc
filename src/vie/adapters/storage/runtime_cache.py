"""Bound cached payloads to current + one rollback; never delete active builds."""

import fcntl
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import stat


KEY = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:\.dev[0-9]+)?-[a-f0-9]{40}-(?:arm64|amd64)")


def _lock(path):
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    info = os.fstat(descriptor)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        os.close(descriptor)
        raise OSError("Unsafe cache lock")
    return descriptor


def _marker(directory):
    descriptor = os.open(directory / ".vie-runtime.json", os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(descriptor, "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise OSError("Unsafe cache marker")
        return json.loads(source.read(1024)) == {"schema_version": 1, "key": directory.name}


def maintain_cache(current: Path):
    expected = Path(pwd.getpwuid(os.geteuid()).pw_dir) / ".cache/viefaucet/runtime"
    if current.parent != expected or not KEY.fullmatch(current.name):
        return
    info = expected.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise OSError("Unsafe cache root")
    lifecycle = _lock(expected / ".lifecycle.lock")
    try:
        fcntl.flock(lifecycle, fcntl.LOCK_EX)
        marker = current / ".vie-runtime.json"
        try:
            if not _marker(current):
                raise OSError("Unexpected cache marker")
        except FileNotFoundError:
            descriptor = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(descriptor, "w") as output:
                json.dump({"schema_version": 1, "key": current.name}, output)
        candidates = []
        for directory in expected.iterdir():
            if directory == current or not KEY.fullmatch(directory.name):
                continue
            entry = directory.lstat()
            if not stat.S_ISDIR(entry.st_mode) or entry.st_uid != os.geteuid() or entry.st_mode & 0o077:
                continue
            try:
                if _marker(directory):
                    candidates.append((entry.st_mtime_ns, directory))
            except (OSError, ValueError):
                continue
        for _, directory in sorted(candidates, reverse=True)[1:]:
            lease = _lock(directory / ".use.lock")
            try:
                try:
                    fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                if not shutil.rmtree.avoids_symlink_attacks:
                    continue
                shutil.rmtree(directory)
            finally:
                os.close(lease)
    finally:
        os.close(lifecycle)


def maintain_runtime_cache():
    if globals().get("__compiled__") is None:
        return
    try:
        maintain_cache(Path(__file__).resolve().parents[3])
    except (OSError, ValueError):
        # Cleanup failure must not stop an otherwise valid executable.
        pass
