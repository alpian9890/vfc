"""Bounded, no-follow reads and private atomic writes on Linux."""

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import stat
import tempfile
import threading
from typing import Iterator

from vie.core.errors import AppError, ExitCode


def file_error(message: str) -> AppError:
    return AppError("unsafe_state", message, ExitCode.CONFIGURATION)


def kernel_identity() -> tuple[int, int, int] | None:
    """Effective UID, filesystem UID, and capabilities as seen by the kernel."""
    try:
        with open("/proc/self/status", encoding="ascii") as source:
            fields = dict(line.split(":", 1) for line in source.read(65536).splitlines() if ":" in line)
        uids = fields["Uid"].split()
        return int(uids[1]), int(uids[3]), int(fields["CapEff"].strip(), 16)
    except (OSError, ValueError, KeyError, IndexError):
        return None


@contextmanager
def owner_permissions(uid: int, gid: int):
    """Do user-state mutations with the owner's rights, even during sudo install."""
    current = os.geteuid()
    if current == uid:
        yield
        return
    if current != 0 or threading.current_thread() is not threading.main_thread():
        raise file_error("Operasi state harus dijalankan dengan hak owner yang sesuai.")
    previous_gid, previous_groups = os.getegid(), os.getgroups()
    try:
        os.setgroups([gid])
        os.setegid(gid)
        os.seteuid(uid)
        identity = kernel_identity()
        if os.geteuid() != uid or identity is None or identity != (uid, uid, 0):
            raise file_error("Environment tidak mendukung perpindahan hak owner secara aman.")
        yield
    finally:
        os.seteuid(current)
        os.setegid(previous_gid)
        os.setgroups(previous_groups)


def check_dir(path: Path, uid: int, *, private: bool = True) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid:
        raise file_error(f"Direktori tidak aman atau owner salah: {path}")
    if private and stat.S_IMODE(info.st_mode) != 0o700:
        raise file_error(f"Permission direktori harus 0700: {path}")
    return True


def ensure_dir(path: Path, uid: int, gid: int) -> None:
    with owner_permissions(uid, gid):
        _ensure_dir(path, uid, gid)


def _ensure_dir(path: Path, uid: int, gid: int) -> None:
    if check_dir(path, uid):
        return
    try:
        path.mkdir(mode=0o700)
        if os.geteuid() == 0:
            os.chown(path, uid, gid, follow_symlinks=False)
        check_dir(path, uid)
    except FileExistsError:
        check_dir(path, uid)


def read_bytes(path: Path, uid: int, *, limit: int = 131072, private: bool = True) -> bytes | None:
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError:
        raise file_error(f"File tidak dapat dibaca secara aman: {path}") from None
    with os.fdopen(descriptor, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != uid:
            raise file_error(f"File bukan regular file milik user: {path}")
        if private and stat.S_IMODE(info.st_mode) != 0o600:
            raise file_error(f"Permission file harus 0600: {path}")
        value = handle.read(limit + 1)
        if len(value) > limit:
            raise file_error(f"File melebihi batas ukuran: {path}")
        return value


def atomic_write(path: Path, value: bytes, uid: int, gid: int, *, mode: int = 0o600) -> None:
    with owner_permissions(uid, gid):
        _atomic_write(path, value, uid, gid, mode=mode)


def _atomic_write(path: Path, value: bytes, uid: int, gid: int, *, mode: int) -> None:
    # The parent must already be validated by the caller. Refuse foreign targets.
    if path.is_symlink():
        raise file_error(f"Target symlink ditolak: {path}")
    try:
        existing = path.lstat()
    except FileNotFoundError:
        existing = None
    if existing and (not stat.S_ISREG(existing.st_mode) or existing.st_uid != uid):
        raise file_error(f"Target bukan file milik owner: {path}")
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            os.fchmod(handle.fileno(), mode)
            if os.geteuid() == 0:
                os.fchown(handle.fileno(), uid, gid)
            handle.write(value)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


@contextmanager
def file_lock(path: Path, uid: int, gid: int, *, blocking: bool = True) -> Iterator[None]:
    with owner_permissions(uid, gid):
        try:
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        except FileExistsError:
            descriptor = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != uid:
            raise file_error(f"Lock tidak aman: {path}")
        os.fchmod(descriptor, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            raise AppError("resource_busy", "Sumber daya sedang digunakan proses vie lain.", ExitCode.CONFIGURATION) from None
        yield
    finally:
        os.close(descriptor)
