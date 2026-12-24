"""Isolated users, synthetic tokens, and transports; never production credentials."""

from dataclasses import replace
from datetime import datetime, timezone
from io import BytesIO
import json
import os
from pathlib import Path
import platform
import struct
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.parse import urlsplit

from vie.adapters.storage.config import ConfigStore
from vie.adapters.storage.paths import StatePaths, UserContext
from vie.core.models import Session, UserIdentity
from vie.services.runtime import Runtime


IDENTITY = UserIdentity("fixture-id", "fixture-user", "fixture@example.invalid")
SESSION = Session("synthetic-session-token", IDENTITY, datetime(2030, 1, 1, tzinfo=timezone.utc), "FixtureBrowser/1.0")


class FakeTerminal:
    def __init__(self, answers=(), confirm=True):
        self.answers = iter(answers)
        self.agreed = confirm
        self.messages = []

    def say(self, message):
        self.messages.append(message)

    def interactive(self):
        return True

    def confirm(self, message, **kwargs):
        self.messages.append(message)
        return self.agreed

    def ask(self, message, **kwargs):
        self.messages.append(message)
        return next(self.answers)

    def password_stdin(self):
        return next(self.answers)


class IsolatedTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="vie-feature-test-")
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.paths = StatePaths(UserContext(os.getuid(), os.getgid(), self.directory, "fixture-user"))
        self.terminal = FakeTerminal()
        self.runtime = Runtime(self.paths, shell={}, terminal=self.terminal)

    def initialize(self):
        ConfigStore(self.paths).initialize()

    def elf(self, path=None, payload=b"fixture"):
        path = path or self.directory / "vie-fixture"
        data = bytearray(64)
        data[:6] = b"\x7fELF\x02\x01"
        struct.pack_into("<H", data, 18, 183 if platform.machine().lower() in {"arm64", "aarch64"} else 62)
        path.write_bytes(bytes(data) + payload)
        path.chmod(0o755)
        return path


class ScriptedOpener:
    def __init__(self, routes):
        self.routes = {key: list(value) for key, value in routes.items()}
        self.requests = []

    def open(self, request, timeout):
        self.requests.append(request)
        queue = self.routes[urlsplit(request.full_url).path]
        selected = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(selected, Exception):
            raise selected
        return BytesIO(selected if isinstance(selected, bytes) else json.dumps(selected).encode())


def http_error(status, *, headers=None):
    return HTTPError("https://viefaucet.com/api/fixture", status, "fixture", headers or {}, BytesIO(b"private error body"))
