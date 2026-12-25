"""Per-command dependency wiring. Constructors do not create state or import SDKs."""

from dataclasses import dataclass, field, replace
import os
from typing import Callable, Mapping

from vie.adapters.storage.config import ConfigStore
from vie.adapters.storage.environment import Environment
from vie.adapters.storage.paths import StatePaths, resolve_user
from vie.adapters.storage.session import JsonSessionStore
from vie.core.models import CommandName, CommandRequest
from vie.presentation.prompts import Terminal


@dataclass
class Runtime:
    paths: StatePaths
    shell: Mapping[str, str] = field(default_factory=lambda: dict(os.environ), repr=False)
    terminal: Terminal = field(default_factory=Terminal)
    api_factory: Callable | None = field(default=None, repr=False)
    browser_factory: Callable | None = field(default=None, repr=False)
    _logger: object = field(default=None, init=False, repr=False)
    _usage: object = field(default=None, init=False, repr=False)
    _progress: object = field(default=None, init=False, repr=False)
    _api_clients: list = field(default_factory=list, init=False, repr=False)
    _family: str | None = field(default=None, init=False, repr=False)

    @classmethod
    def for_request(cls, request: CommandRequest):
        elevated = request.command in {CommandName.INSTALL, CommandName.UNINSTALL} and not request.options.get("browser_only")
        return cls(StatePaths(resolve_user(elevated_command=elevated)))

    @property
    def configs(self):
        return ConfigStore(self.paths)

    @property
    def sessions(self):
        return JsonSessionStore(self.paths)

    def environment(self):
        return Environment(self.paths, self.shell)

    def api(self, config=None):
        from vie.adapters.api.client import VieApiClient
        selected = config if config is not None else self.configs.load()
        if self._family is not None:
            selected = replace(selected, http_address_family=self._family)
        if self.api_factory is not None:
            return self.api_factory(selected)
        client = VieApiClient(selected, usage=self._usage, environ=self.shell)
        self._api_clients.append(client)
        return client

    def configure_network(self, request):
        from vie.core.models import OutputFormat
        from vie.core.telemetry import NetworkUsage
        from vie.presentation.progress import HttpProgress
        self._usage, self._progress = None, None
        self._family = "ipv4" if request.options.get("ipv4") else "ipv6" if request.options.get("ipv6") else None
        online = request.command in {CommandName.DASHBOARD, CommandName.LOGIN, CommandName.START} or (request.command is CommandName.DOCTOR and request.options.get("online"))
        if online:
            self._usage = NetworkUsage()
            self._progress = HttpProgress(self._usage,
                                          enabled=request.output_format is OutputFormat.TEXT and not request.options.get("quiet"),
                                          animate=not request.options.get("no_spinner"))
            self._usage.observer = self._progress.event

    def network_usage(self):
        if self._usage is None:
            from vie.core.telemetry import NetworkUsage
            self._usage = NetworkUsage()
        return self._usage

    def network_snapshot(self):
        return self._usage.snapshot() if self._usage is not None and self._usage.records else None

    def close_network(self):
        try:
            for client in self._api_clients:
                client.close()
        finally:
            self._api_clients.clear()
            if self._progress is not None:
                self._progress.close()
                self._progress = None

    def browser(self, config=None):
        from vie.adapters.browser.provider import CloakBrowserProvider
        return (self.browser_factory or CloakBrowserProvider)(self.paths, config if config is not None else self.configs.load(), self.environment(), self.terminal)

    def log(self, component: str, message: str, *, level: str = "INFO", debug: bool = False):
        from vie.observability.logs import SafeLogger
        try:
            if self._logger is None:
                config = self.configs.load()
                selected = self.environment().get("VIE_LOG_LEVEL").value
                if selected is not None and selected not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
                    raise ValueError
                self._logger = SafeLogger(self.paths, config, "DEBUG" if debug else selected)
            self._logger.event(level, component, message)
        except Exception:
            # A broken log configuration cannot undo a successful state operation.
            self.terminal.say("Log tidak tersedia; operasi utama tidak dibatalkan.")
