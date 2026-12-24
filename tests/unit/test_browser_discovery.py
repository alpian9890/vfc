"""Browser presence is shared across env, install and launch without SDK imports."""

from unittest.mock import patch

from tests.support import IsolatedTest
from vie.adapters.browser.provider import CloakBrowserProvider
from vie.adapters.storage.config import Config
from vie.adapters.storage.environment import Environment, parse_env
from vie.installation.manager import Installation


class DiscoveryTests(IsolatedTest):
    def cached(self, version="158.0.8127.36.1-pro"):
        directory = self.paths.user.home / ".cloakbrowser" / ("chromium-" + version)
        directory.mkdir(parents=True, exist_ok=True)
        return self.elf(directory / "chrome")

    def test_cache_is_shared_by_env_and_browser_without_writes(self):
        self.cached("99.0.0.1")
        latest = self.cached()
        env = Environment(self.paths, {})
        for key in ("VIE_CLOAKBROWSER_BINARY", "CLOAKBROWSER_BINARY_PATH"):
            self.assertEqual(env.get(key).value, str(latest))
            self.assertEqual(env.get(key).source, "cache")
        provider = CloakBrowserProvider(self.paths, Config(), env, self.terminal)
        self.assertEqual(provider.local_binary(), latest)
        self.assertFalse(self.paths.root.exists())

    def test_install_populates_existing_env_and_preserves_secrets(self):
        browser = self.cached()
        self.initialize()
        original = '# keep me\nCLOAKBROWSER_LICENSE_KEY="synthetic-existing-key"\nCUSTOM="retained"\n'
        self.paths.env.write_text(original)
        self.paths.env.chmod(0o600)
        manager = Installation(self.paths, self.terminal)
        with patch.object(manager, "verify_candidate", return_value="0.1.0.dev2"):
            manager.install(prefix=self.directory / "prefix", binary=self.elf(), shell={"CLOAKBROWSER_LICENSE_KEY": "synthetic-new-shell-key"})
        content = self.paths.env.read_text()
        self.assertTrue(content.startswith(original))
        values = parse_env(content)
        self.assertEqual(values["CLOAKBROWSER_LICENSE_KEY"], "synthetic-existing-key")
        self.assertEqual(values["VIE_CLOAKBROWSER_BINARY"], str(browser))
        self.assertEqual(values["CLOAKBROWSER_BINARY_PATH"], str(browser))
        self.assertEqual(self.paths.env.stat().st_mode & 0o777, 0o600)
        before = self.paths.env.read_bytes()
        Environment(self.paths, {}).initialize()
        self.assertEqual(before, self.paths.env.read_bytes())

    def test_shell_override_wins_over_detected_file_paths(self):
        cached = self.cached()
        self.initialize()
        Environment(self.paths, {}).initialize()
        selected = self.elf(self.directory / "selected-chrome")
        env = Environment(self.paths, {"CLOAKBROWSER_BINARY_PATH": str(selected)})
        provider = CloakBrowserProvider(self.paths, Config(), env, self.terminal)
        self.assertNotEqual(cached, selected)
        self.assertEqual(provider.local_binary(), selected)

    def test_explicit_empty_path_is_not_overwritten_by_install_setup(self):
        self.cached()
        self.initialize()
        self.paths.env.write_text('VIE_CLOAKBROWSER_BINARY=""\n')
        self.paths.env.chmod(0o600)
        original = self.paths.env.read_bytes()
        Environment(self.paths, {}).initialize()
        self.assertEqual(self.paths.env.read_bytes(), original)

    def test_setup_does_not_pin_a_browser_selected_by_config(self):
        selected = self.cached()
        self.initialize()
        content = self.paths.config.read_text().replace('binary = ""', f'binary = "{selected}"')
        self.paths.config.write_text(content)
        Environment(self.paths, {}).initialize()
        env = Environment(self.paths, {})
        self.assertNotIn("VIE_CLOAKBROWSER_BINARY", env.values)
        self.assertEqual(env.get("VIE_CLOAKBROWSER_BINARY").source, "config")
