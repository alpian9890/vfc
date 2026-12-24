"""Resolve user identity before resolving private state; no mkdir on import/read."""

from dataclasses import dataclass
import os
from pathlib import Path
import pwd
from typing import Mapping

from vie.adapters.storage.files import check_dir, ensure_dir, file_error


@dataclass(frozen=True)
class UserContext:
    uid: int
    gid: int
    home: Path
    name: str


def resolve_user(*, elevated_command: bool = False, environ: Mapping[str, str] | None = None) -> UserContext:
    env = os.environ if environ is None else environ
    uid = os.getuid()
    if elevated_command and os.geteuid() == 0:
        selected = env.get("PKEXEC_UID", env.get("SUDO_UID"))
        try:
            if selected is not None:
                uid = int(selected)
                if uid < 0:
                    raise ValueError
            record = pwd.getpwuid(uid)
            if "SUDO_USER" in env:
                if "SUDO_UID" not in env or int(env["SUDO_UID"]) != uid or record.pw_name != env["SUDO_USER"]:
                    raise ValueError
                if "SUDO_GID" in env and int(env["SUDO_GID"]) != record.pw_gid:
                    raise ValueError
        except (ValueError, KeyError):
            raise file_error("Identitas sudo/pkexec tidak konsisten; owner tidak ditebak.") from None
    try:
        record = pwd.getpwuid(uid)
    except KeyError:
        raise file_error("Identitas user tidak ditemukan.") from None
    home = Path(record.pw_dir)
    if not home.is_absolute() or not home.is_dir():
        raise file_error("Home user harus direktori absolut yang tersedia.")
    return UserContext(uid, record.pw_gid, home, record.pw_name)


@dataclass(frozen=True)
class StatePaths:
    user: UserContext

    @property
    def root(self) -> Path:
        return self.user.home / ".viefaucet"

    @property
    def config(self) -> Path:
        return self.root / "config.toml"

    @property
    def env(self) -> Path:
        return self.root / "env"

    @property
    def session(self) -> Path:
        return self.root / "session.json"

    @property
    def locks(self) -> Path:
        return self.root / "locks"

    @property
    def logs(self) -> Path:
        return self.root / "logs"

    @property
    def profile(self) -> Path:
        return self.root / "browser-profile"

    def check(self) -> bool:
        return check_dir(self.root, self.user.uid)

    def ensure(self) -> None:
        ensure_dir(self.root, self.user.uid, self.user.gid)
        ensure_dir(self.locks, self.user.uid, self.user.gid)
