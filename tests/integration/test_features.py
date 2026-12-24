"""Real source command dispatch with isolated state and injected network/browser."""

from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
import json
from unittest.mock import Mock, patch

from tests.support import IsolatedTest, SESSION, IDENTITY
from vie.bootstrap import create_application
from vie.cli import main
from vie.core.errors import AppError, ExitCode
from vie.core.models import CommandName, CommandRequest
from vie.services.commands import dispatch
from vie.core.useragents import DEFAULT_USER_AGENT


class FeatureTests(IsolatedTest):
    def test_login_compatibility_mode_reaches_browser_only_when_requested(self):
        browser, api = Mock(), Mock()
        browser.login.return_value = SESSION
        api.verify_session.return_value = IDENTITY
        self.runtime.browser_factory = lambda *args: browser
        self.runtime.api_factory = lambda *args: api
        self.assertEqual(self.cli("login", "--no-browser-sandbox")[0], 0)
        self.assertFalse(browser.login.call_args.kwargs["sandbox"])

    def test_doctor_compatibility_mode_requires_launch_and_reports_observed_ua(self):
        with self.assertRaises(SystemExit) as error:
            self.cli("doctor", "--no-browser-sandbox")
        self.assertEqual(error.exception.code, 2)
        self.initialize()
        browser = Mock()
        browser.check_launch.return_value = {"user_agent": DEFAULT_USER_AGENT}
        self.runtime.browser_factory = lambda *args: browser
        status, output, _ = self.cli("doctor", "--launch-browser", "--no-browser-sandbox", "--json")
        self.assertEqual(status, 0)
        browser.check_launch.assert_called_once_with(None, sandbox=False)
        checks = {row["name"]: row for row in json.loads(output)["data"]["checks"]}
        self.assertEqual(checks["browser_sandbox"]["status"], "WARN")
        self.assertEqual(checks["browser_launch"]["user_agent"], DEFAULT_USER_AGENT)

    def cli(self, *arguments):
        output, errors = StringIO(), StringIO()
        with patch("vie.bootstrap.create_application", return_value=create_application(self.runtime)), redirect_stdout(output), redirect_stderr(errors):
            status = main(arguments)
        return status, output.getvalue(), errors.getvalue()

    def test_ua_set_show_reset_and_json(self):
        self.assertEqual(self.cli("useragent", "set", "Fixture/2.0")[0], 0)
        status, output, _ = self.cli("useragent", "--json")
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(output)["data"]["effective"], "Fixture/2.0")
        self.assertEqual(json.loads(output)["data"]["browser_user_agent"], "Fixture/2.0")
        self.assertEqual(self.cli("useragent", "reset")[0], 0)
        self.assertEqual(self.runtime.configs.load().user_agent, "auto")

    def test_default_ua_is_shared_without_session_or_state(self):
        status, output, _ = self.cli("useragent", "--json")
        data = json.loads(output)["data"]
        self.assertEqual(status, 0)
        self.assertEqual(data["source"], "default")
        self.assertEqual(data["effective"], DEFAULT_USER_AGENT)
        self.assertEqual(data["browser_user_agent"], DEFAULT_USER_AGENT)
        self.assertIn("Android 10", DEFAULT_USER_AGENT)
        self.assertFalse(self.paths.root.exists())
        self.initialize()
        self.runtime.sessions.save(SESSION)
        data = json.loads(self.cli("useragent", "--json")[1])["data"]
        self.assertEqual(data["effective"], DEFAULT_USER_AGENT)
        self.assertNotEqual(data["effective"], SESSION.user_agent)

    def test_env_is_masked_and_does_not_create_state(self):
        self.runtime.shell = {"CLOAKBROWSER_LICENSE_KEY": "synthetic-shell-key"}
        status, output, _ = self.cli("env", "--json")
        self.assertEqual(status, 0)
        self.assertNotIn("synthetic-shell-key", output)
        self.assertFalse(self.paths.root.exists())

    def test_offline_doctor_does_not_import_sdk_or_create_files(self):
        with patch("vie.adapters.browser.provider.CloakBrowserProvider.sdk", side_effect=AssertionError("SDK import forbidden")):
            status, output, _ = self.cli("doctor", "--json")
        self.assertEqual(status, 16)  # missing core state, not a pretend OK
        self.assertEqual(json.loads(output)["error"]["code"], "doctor_failed")
        self.assertIn("not_checked", output)
        self.assertFalse(self.paths.root.exists())

    def test_doctor_fix_permissions_is_explicit(self):
        self.initialize()
        self.paths.config.chmod(0o644)
        self.assertEqual(self.cli("doctor", "--json")[0], 16)
        self.assertEqual(self.paths.config.stat().st_mode & 0o777, 0o644)
        status, _, _ = self.cli("doctor", "--fix-perms", "--json")
        self.assertEqual(status, 0)
        self.assertEqual(self.paths.config.stat().st_mode & 0o777, 0o600)

    def test_doctor_driver_probe_is_explicit_and_reports_failure(self):
        self.initialize()
        browser = Mock()
        self.runtime.browser_factory = lambda *args: browser
        self.assertEqual(self.cli("doctor", "--json")[0], 0)
        browser.check_driver.assert_not_called()
        status, output, _ = self.cli("doctor", "--check-driver", "--json")
        self.assertEqual(status, 0)
        browser.check_driver.assert_called_once()
        checks = {row["name"]: row for row in json.loads(output)["data"]["checks"]}
        self.assertEqual(checks["driver_runtime"]["status"], "OK")
        browser.check_driver.side_effect = AppError("driver_failed", "Fixture failure", ExitCode.BROWSER)
        status, output, _ = self.cli("doctor", "--check-driver", "--json")
        self.assertEqual(status, 16)
        checks = {row["name"]: row for row in json.loads(output)["data"]["checks"]}
        self.assertEqual(checks["driver_runtime"]["status"], "FAIL")

    def test_dashboard_without_session_stays_offline(self):
        self.runtime.api_factory = Mock(side_effect=AssertionError("unexpected API"))
        status, output, _ = self.cli("dashboard", "--json")
        self.assertEqual(status, 11)
        self.assertEqual(json.loads(output)["error"]["code"], "login_required")

    def test_successful_login_verifies_then_saves_candidate(self):
        browser = Mock()
        browser.login.return_value = SESSION
        api = Mock()
        api.verify_session.return_value = IDENTITY
        self.runtime.browser_factory = lambda *args: browser
        self.runtime.api_factory = lambda config: api
        status, output, _ = self.cli("login", "--email-google", IDENTITY.email)
        self.assertEqual(status, 0, output)
        self.assertEqual(self.runtime.sessions.load(), SESSION)
        api.verify_session.assert_called_once_with(SESSION)
        self.assertNotIn(SESSION.access_token, output)

    def test_login_reuses_valid_session_without_browser(self):
        self.initialize()
        self.runtime.sessions.save(SESSION)
        api = Mock()
        api.verify_session.return_value = IDENTITY
        self.runtime.api_factory = lambda config: api
        self.runtime.browser_factory = Mock(side_effect=AssertionError("unexpected browser"))
        self.assertEqual(self.cli("login")[0], 0)

    def test_requested_account_is_not_silently_replaced_by_cached_account(self):
        self.initialize()
        self.runtime.sessions.save(SESSION)
        requested_identity = replace(IDENTITY, user_id="another-fixture", email="requested@example.invalid")
        requested_session = replace(SESSION, access_token="requested-fixture-token", identity=requested_identity)
        api, browser = Mock(), Mock()
        api.verify_session.side_effect = [IDENTITY, requested_identity]
        browser.login.return_value = requested_session
        self.runtime.api_factory = lambda config: api
        self.runtime.browser_factory = lambda *args: browser
        self.assertEqual(self.cli("login", "--email-google", requested_identity.email)[0], 0)
        browser.login.assert_called_once()
        self.assertEqual(self.runtime.sessions.load().identity.email, requested_identity.email)

    def test_login_timeout_preserves_old_session(self):
        self.initialize()
        self.runtime.sessions.save(SESSION)
        original = self.paths.session.read_bytes()
        browser = Mock()
        browser.login.side_effect = TimeoutError
        self.runtime.browser_factory = lambda *args: browser
        self.runtime.api_factory = lambda config: Mock()
        self.assertEqual(self.cli("login", "--force")[0], 12)
        self.assertEqual(self.paths.session.read_bytes(), original)

    def test_force_login_failure_preserves_previous_session(self):
        self.initialize()
        self.runtime.sessions.save(SESSION)
        original = self.paths.session.read_bytes()
        browser = Mock()
        browser.login.return_value = replace(SESSION, access_token="synthetic-new-token")
        api = Mock()
        api.verify_session.side_effect = AppError("network_unavailable", "Fixture network failure.", ExitCode.NETWORK)
        self.runtime.api_factory = lambda config: api
        self.runtime.browser_factory = lambda *args: browser
        self.assertEqual(self.cli("login", "--force")[0], 10)
        self.assertEqual(self.paths.session.read_bytes(), original)

    def test_wrong_account_does_not_publish_session(self):
        browser, api = Mock(), Mock()
        browser.login.return_value = SESSION
        api.verify_session.return_value = replace(IDENTITY, email="another@example.invalid")
        self.runtime.browser_factory = lambda *args: browser
        self.runtime.api_factory = lambda config: api
        self.assertEqual(self.cli("login", "--email-google", IDENTITY.email)[0], 11)
        self.assertFalse(self.paths.session.exists())

    def test_provision_dry_run_never_imports_or_launches_sdk(self):
        self.runtime.browser_factory = Mock(side_effect=AssertionError("unexpected browser"))
        status, output, _ = self.cli("install", "--browser-only", "--dry-run")
        self.assertEqual(status, 0, output)
        self.assertFalse(self.paths.root.exists())

    def test_log_empty_is_success_without_creating_state(self):
        status, output, _ = self.cli("log")
        self.assertEqual(status, 0)
        self.assertIn("Belum ada log", output)
        self.assertFalse(self.paths.root.exists())
