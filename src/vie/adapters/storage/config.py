"""Validated config reads and style-preserving atomic updates."""

from dataclasses import dataclass
import tomllib
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from vie.adapters.storage.files import atomic_write, file_error, file_lock, read_bytes
from vie.adapters.storage.paths import StatePaths


DEFAULT_TOML = '''schema_version = 1
user_agent = "auto"

[http]
timezone = ""
timeout = 30
max_response_bytes = 2097152
address_family = "auto"
connect_timeout = 5
dashboard_timeout = 30

[browser]
binary = ""
profile_dir = ""
launch_timeout = 30
login_timeout = 300

[logging]
level = "INFO"
file_max_bytes = 2097152
backup_count = 20
total_max_bytes = 67108864
diagnostic_max_age_days = 7

[youtube_views]
delay = 2
max_rounds = 0
touch = true
request_timeout = 30
wait_refresh = 0
platform = ""
aviso_api_key = "ak_4478389f05751e426b10de293b4499894d3f707d"
'''



@dataclass(frozen=True)
class Config:
    user_agent: str = "auto"
    timezone: str = ""
    http_timeout: int = 30
    max_response_bytes: int = 2097152
    browser_binary: str = ""
    profile_dir: str = ""
    launch_timeout: int = 30
    login_timeout: int = 300
    log_level: str = "INFO"
    file_max_bytes: int = 2097152
    backup_count: int = 20
    total_max_bytes: int = 67108864
    diagnostic_max_age_days: int = 7
    http_address_family: str = "auto"
    http_connect_timeout: int = 5
    dashboard_timeout: int = 30
    youtube_delay: int = 2
    youtube_max_rounds: int = 0
    youtube_touch: bool = True
    youtube_request_timeout: int = 30
    youtube_wait_refresh: int = 0
    youtube_platform: str = ""
    aviso_api_key: str = "ak_4478389f05751e426b10de293b4499894d3f707d"


def validate_ua(value: object) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) >= 1024:
        raise file_error("user_agent harus string non-kosong dengan panjang < 1024.")
    if any(ord(char) < 32 or ord(char) >= 127 for char in value):
        raise file_error("user_agent harus ASCII tanpa karakter kontrol.")
    return value


def parse_config(text: str) -> Config:
    try:
        data = tomllib.loads(text)
        if type(data.get("schema_version")) is not int or data["schema_version"] != 1:
            raise ValueError("schema_version harus 1")
        ua = validate_ua(data.get("user_agent", "auto"))

        def setting(section: str, key: str, default: object) -> object:
            table = data.get(section, {})
            if not isinstance(table, dict):
                raise ValueError(f"{section} harus table")
            value = table.get(key, default)
            if type(value) is not type(default):
                raise ValueError(f"{section}.{key}: tipe tidak valid")
            return value

        def number(section: str, key: str, default: int, minimum: int, maximum: int) -> int:
            value = setting(section, key, default)
            if not minimum <= value <= maximum:
                raise ValueError(f"{section}.{key}: rentang {minimum}..{maximum}")
            return value

        timezone = setting("http", "timezone", "")
        if timezone:
            ZoneInfo(timezone)
        binary = setting("browser", "binary", "")
        profile = setting("browser", "profile_dir", "")
        if any(value and not value.startswith("/") for value in (binary, profile)):
            raise ValueError("browser.binary/profile_dir harus path absolut")
        level = setting("logging", "level", "INFO")
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
            raise ValueError("logging.level tidak valid")
        family = setting("http", "address_family", "auto")
        if family not in {"auto", "ipv4", "ipv6"}:
            raise ValueError("http.address_family harus auto/ipv4/ipv6")
        touch = setting("youtube_views", "touch", True)
        platform = setting("youtube_views", "platform", "")
        if len(platform) > 120 or any(ord(char) < 32 for char in platform):
            raise ValueError("youtube_views.platform tidak valid")
        api_key = setting("youtube_views", "aviso_api_key", "ak_4478389f05751e426b10de293b4499894d3f707d")
        if not api_key.startswith("ak_") or len(api_key) > 128:
            raise ValueError("youtube_views.aviso_api_key tidak valid")
        config = Config(
            ua, timezone, number("http", "timeout", 30, 1, 300),
            number("http", "max_response_bytes", 2097152, 1024, 16777216),
            binary, profile, number("browser", "launch_timeout", 30, 1, 120),
            number("browser", "login_timeout", 300, 1, 1800), level,
            number("logging", "file_max_bytes", 2097152, 1024, 16777216),
            number("logging", "backup_count", 20, 0, 1000),
            number("logging", "total_max_bytes", 67108864, 2048, 1073741824),
            number("logging", "diagnostic_max_age_days", 7, 1, 365),
            http_address_family=family,
            http_connect_timeout=number("http", "connect_timeout", 5, 1, 60),
            dashboard_timeout=number("http", "dashboard_timeout", 30, 1, 300),
            youtube_delay=number("youtube_views", "delay", 2, 0, 300),
            youtube_max_rounds=number("youtube_views", "max_rounds", 0, 0, 10000),
            youtube_touch=touch,
            youtube_request_timeout=number("youtube_views", "request_timeout", 30, 5, 120),
            youtube_wait_refresh=number("youtube_views", "wait_refresh", 0, 0, 3600),
            youtube_platform=platform,
            aviso_api_key=api_key,
        )
        if config.total_max_bytes < config.file_max_bytes:
            raise ValueError("logging.total_max_bytes harus >= file_max_bytes")
        return config
    except (tomllib.TOMLDecodeError, ValueError, ZoneInfoNotFoundError) as error:
        # Never echo arbitrary TOML content or parser excerpts.
        message = str(error) if type(error) is ValueError else "TOML/timezone tidak valid"
        raise file_error(f"Konfigurasi tidak valid: {message}. Periksa config.toml.") from None


class ConfigStore:
    def __init__(self, paths: StatePaths):
        self.paths = paths

    def text(self) -> str:
        if not self.paths.check():
            return DEFAULT_TOML
        raw = read_bytes(self.paths.config, self.paths.user.uid)
        try:
            return DEFAULT_TOML if raw is None else raw.decode("utf-8")
        except UnicodeDecodeError:
            raise file_error("config.toml harus UTF-8.") from None

    def load(self) -> Config:
        return parse_config(self.text())

    def initialize(self) -> None:
        self.paths.ensure()
        user = self.paths.user
        with file_lock(self.paths.locks / "config.lock", user.uid, user.gid):
            if not self.paths.config.exists() and not self.paths.config.is_symlink():
                atomic_write(self.paths.config, DEFAULT_TOML.encode(), user.uid, user.gid)
            self.load()

    def set_user_agent(self, value: str) -> None:
        validate_ua(value)
        try:
            import tomlkit
        except ImportError:
            raise file_error("Dependency tomlkit belum tersedia. Pasang requirements/source.txt tanpa tool build.") from None
        self.paths.ensure()
        user = self.paths.user
        with file_lock(self.paths.locks / "config.lock", user.uid, user.gid):
            original = self.text()
            parse_config(original)
            try:
                document = tomlkit.parse(original)
                document["user_agent"] = value
                updated = tomlkit.dumps(document)
                parse_config(updated)
            except (ValueError, TypeError):
                raise file_error("Konfigurasi tidak dapat diubah tanpa merusak isi lain.") from None
            atomic_write(self.paths.config, updated.encode(), user.uid, user.gid)
