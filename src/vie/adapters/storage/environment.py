"""Non-executing dotenv reader; distinguish empty from absent, never expose values."""

from dataclasses import dataclass, field
import re
from typing import Mapping

from vie.adapters.storage.files import atomic_write, file_error, file_lock, read_bytes
from vie.adapters.storage.paths import StatePaths
from vie.core.errors import AppError


PRIMARY_KEYS = ("CLOAKBROWSER_LICENSE_KEY", "CLOAKBROWSER_BINARY_PATH", "VIE_CLOAKBROWSER_BINARY", "VIE_LOG_LEVEL")


def parse_env(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for index, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, separator, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not separator or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise file_error(f"Format env tidak valid pada baris {index}; gunakan KEY=value.")
        if value.startswith(('"', "'")):
            if len(value) < 2 or value[-1] != value[0]:
                raise file_error(f"Quote env tidak lengkap pada baris {index}.")
            value = value[1:-1]
        if any(ord(char) < 32 for char in value):
            raise file_error(f"Karakter kontrol pada env baris {index}.")
        if key in values:
            raise file_error(f"Key env duplikat pada baris {index}.")
        values[key] = value
    return values


@dataclass(frozen=True)
class EffectiveValue:
    value: str | None = field(repr=False)
    source: str = "unset"

    def public(self, key: str) -> dict[str, object]:
        return {"key": key, "set": self.value is not None, "empty": self.value == "",
                "source": self.source, "masked": "***" if self.value else ("<empty>" if self.value == "" else "<unset>")}


class Environment:
    def __init__(self, paths: StatePaths, shell: Mapping[str, str]):
        self.paths, self.shell = paths, dict(shell)
        self.values: dict[str, str] = {}
        if paths.check():
            raw = read_bytes(paths.env, paths.user.uid)
            if raw is not None:
                try:
                    self.values = parse_env(raw.decode("utf-8"))
                except UnicodeDecodeError:
                    raise file_error("File env harus UTF-8.") from None

    def explicit(self, key: str) -> EffectiveValue:
        if key in self.shell:
            return EffectiveValue(self.shell[key], "shell")
        if key in self.values:
            return EffectiveValue(self.values[key], "file")
        return EffectiveValue(None)

    def browser_location(self, *, config=None, override=None):
        from vie.adapters.browser.binaries import BINARY_KEYS, resolve_browser
        from vie.adapters.storage.config import ConfigStore
        variables = {key: (self.explicit(key).value, self.explicit(key).source) for key in BINARY_KEYS}
        config = config if config is not None else ConfigStore(self.paths).load()
        return resolve_browser(self.paths, variables, configured=config.browser_binary, override=override)

    def get(self, key: str) -> EffectiveValue:
        value = self.explicit(key)
        if value.source != "unset":
            return value
        if key in {"VIE_CLOAKBROWSER_BINARY", "CLOAKBROWSER_BINARY_PATH"}:
            try:
                found = self.browser_location()
            except AppError:
                # env remains useful for inspecting an invalid explicit setting;
                # doctor and actual browser operations report validation errors.
                found = None
            if found is not None:
                return EffectiveValue(str(found.path), found.source)
        if key == "CLOAKBROWSER_LICENSE_KEY":
            cache = self.paths.user.home / ".cloakbrowser"
            # Do not require vendor directory mode 0700, but do require ownership/no symlink.
            from vie.adapters.storage.files import check_dir
            if check_dir(cache, self.paths.user.uid, private=False):
                raw = read_bytes(cache / "license.key", self.paths.user.uid, limit=8192)
                if raw is not None:
                    try:
                        return EffectiveValue(raw.decode("utf-8").strip(), "vendor_store")
                    except UnicodeDecodeError:
                        raise file_error("License store vendor bukan UTF-8.") from None
        return EffectiveValue(None)

    def initialize(self) -> None:
        """Set up vie's private env; preserve existing secrets and user overrides."""
        from vie.adapters.browser.binaries import BINARY_KEYS
        user = self.paths.user
        self.paths.ensure()
        with file_lock(self.paths.locks / "env.lock", user.uid, user.gid):
            current = Environment(self.paths, self.shell)
            raw = read_bytes(self.paths.env, user.uid)
            if raw is None:
                key = self.shell.get("CLOAKBROWSER_LICENSE_KEY")
                if key is not None and any(ord(c) < 32 or c == '"' for c in key):
                    raise file_error("License env tidak dapat disimpan dalam format yang didukung.")
                content = f'CLOAKBROWSER_LICENSE_KEY="{key}"\n' if key is not None else "# Environment privat vie; nilai shell menang.\n"
            else:
                content = raw.decode("utf-8")
            if all(current.explicit(key).source == "unset" for key in BINARY_KEYS):
                found = current.browser_location()
                if found is not None and found.source in {"cache", "metadata"}:
                    path = str(found.path)
                    if any(ord(c) < 32 or c == '"' for c in path):
                        raise file_error("Path browser tidak dapat disimpan dalam format env yang didukung.")
                    if content and not content.endswith("\n"):
                        content += "\n"
                    content += "# Browser ditemukan otomatis oleh vie; override shell tetap diprioritaskan.\n"
                    content += f'VIE_CLOAKBROWSER_BINARY="{path}"\nCLOAKBROWSER_BINARY_PATH="{path}"\n'
            if raw is None or content.encode() != raw:
                atomic_write(self.paths.env, content.encode(), user.uid, user.gid)

    def public(self) -> list[dict[str, object]]:
        keys = set(PRIMARY_KEYS) | {key for key in self.shell.keys() | self.values.keys()
                                   if key.startswith(("VIE_", "CLOAKBROWSER_"))}
        return [self.get(key).public(key) for key in sorted(keys)]
