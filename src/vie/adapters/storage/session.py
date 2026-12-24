"""Private versioned sessions, replaced only after caller verifies candidates."""

from datetime import datetime, timezone
import json

from vie.adapters.storage.files import atomic_write, file_error, file_lock, read_bytes
from vie.adapters.storage.paths import StatePaths
from vie.core.models import Session, UserIdentity


def parse_expiry(value: object) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("expiry must be ISO 8601")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timezone required")
    return parsed.astimezone(timezone.utc)


def validate_token(token: object) -> str:
    if not isinstance(token, str) or not token or len(token) > 16384 or any(ord(c) < 33 or ord(c) > 126 for c in token):
        raise file_error("Access token sesi tidak valid.")
    return token


class JsonSessionStore:
    def __init__(self, paths: StatePaths):
        self.paths = paths

    def load(self) -> Session | None:
        if not self.paths.check():
            return None
        raw = read_bytes(self.paths.session, self.paths.user.uid)
        if raw is None:
            return None
        try:
            data = json.loads(raw)
            if type(data.get("schema_version")) is not int or data["schema_version"] != 1:
                raise ValueError
            identity = data["identity"]
            if not isinstance(identity.get("user_id"), str) or not identity["user_id"]:
                raise ValueError
            if any(identity.get(key) is not None and not isinstance(identity[key], str) for key in ("username", "email")):
                raise ValueError
            ua = data.get("user_agent")
            if ua is not None:
                from vie.adapters.storage.config import validate_ua
                validate_ua(ua)
            return Session(validate_token(data["access_token"]),
                           UserIdentity(identity["user_id"], identity.get("username"), identity.get("email")),
                           parse_expiry(data.get("expires_at")), ua)
        except (ValueError, TypeError, KeyError, AttributeError, UnicodeDecodeError):
            raise file_error("session.json rusak atau schema belum didukung; file dipertahankan.") from None

    def save(self, session: Session) -> None:
        validate_token(session.access_token)
        if session.user_agent is not None:
            from vie.adapters.storage.config import validate_ua
            validate_ua(session.user_agent)
        if session.expires_at is not None and session.expires_at.tzinfo is None:
            raise file_error("Expiry sesi harus mempunyai timezone.")
        self.paths.ensure()
        user = self.paths.user
        with file_lock(self.paths.locks / "session.lock", user.uid, user.gid):
            self.load()  # refuse to overwrite a damaged or newer-schema store
            data = {"schema_version": 1, "access_token": session.access_token,
                    "identity": {"user_id": session.identity.user_id, "username": session.identity.username, "email": session.identity.email},
                    "expires_at": session.expires_at.astimezone(timezone.utc).isoformat() if session.expires_at else None,
                    "user_agent": session.user_agent}
            atomic_write(self.paths.session, json.dumps(data).encode(), user.uid, user.gid)
