"""Non-executing dotenv reader; distinguish empty from absent, never expose values."""

from dataclasses import dataclass, field
import re
from typing import Mapping

from vie.adapters.storage.files import file_error, read_bytes
from vie.adapters.storage.paths import StatePaths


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

    def get(self, key: str) -> EffectiveValue:
        if key in self.shell:
            return EffectiveValue(self.shell[key], "shell")
        if key in self.values:
            return EffectiveValue(self.values[key], "file")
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

    def public(self) -> list[dict[str, object]]:
        keys = set(PRIMARY_KEYS) | {key for key in self.shell.keys() | self.values.keys()
                                   if key.startswith(("VIE_", "CLOAKBROWSER_"))}
        return [self.get(key).public(key) for key in sorted(keys)]
