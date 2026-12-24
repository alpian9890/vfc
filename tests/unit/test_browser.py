"""Browser lifecycle against a fake SDK/page; no installed browser or Google traffic."""

from contextlib import redirect_stdout, nullcontext
from dataclasses import replace
from io import StringIO
import os
from unittest.mock import Mock, patch

from tests.support import IsolatedTest
from vie.adapters.browser.provider import CloakBrowserProvider, sdk_failure
from vie.adapters.storage.config import Config
from vie.adapters.storage.environment import Environment
from vie.core.errors import AppError, ExitCode
from vie.presentation.prompts import Terminal
from vie.core.useragents import DEFAULT_USER_AGENT


class Locator:
    def __init__(self, page, selector):
        self.page, self.selector = page, selector
        self.first = self.last = self

    def count(self):
        phase = self.page.phase
        if self.selector == "body":
            return 1
        if self.selector == "google-control":
            return int(phase == "bootstrap")
        if 'input[type="email"]' in self.selector:
            return int(phase == "email")
        if 'input[type="password"]' in self.selector:
            return int(phase == "password")
        if 'input[autocomplete="one-time-code"]' in self.selector:
            return int(phase == "otp")
        if self.selector in {"#identifierNext", "#passwordNext", "button"}:
            return 1
        return 0

    def fill(self, value):
        self.page.inputs.append((self.page.phase, value))

    def click(self):
        if self.selector == "google-control":
            self.page.phase, self.page.url = "email", "https://accounts.google.com/fixture"
            return
        self.page.phase = {"email": "password", "password": "consent", "consent": "phone"}.get(self.page.phase, self.page.phase)

    def inner_text(self, **kwargs):
        if self.page.phase == "phone":
            self.page.phone_observed = True
        return {"email": "Sign in", "password": "Enter password", "consent": "Fixture service wants access to your profile",
                "phone": "Check your phone. Tap 42", "rejected": "Wrong password"}.get(self.page.phase, "An unknown verification method")


class FakePage:
    def __init__(self):
        self.phase = "bootstrap"
        self.url = "about:blank"
        self.inputs = []
        self.phone_observed = False

    def set_default_timeout(self, timeout):
        pass

    def goto(self, url, **kwargs):
        self.url = url
        if "accounts.google.com" in url:
            self.phase = "email"

    def evaluate(self, script):
        if "navigator.userAgent" in script:
            return "FixtureBrowser/1.0"
        if "localStorage" in script:
            return {"token": "synthetic-browser-token" if self.phase == "done" else None,
                    "expiry": "2030-01-01T00:00:00Z"}
        return {"redirectUrl": "https://accounts.google.com/o/oauth2/v2/auth?fixture=1"}

    def locator(self, selector):
        return Locator(self, selector)

    def get_by_role(self, role, **kwargs):
        if "google" in getattr(kwargs.get("name"), "pattern", "").lower():
            return Locator(self, "google-control" if getattr(self, "google_ui", False) else "no-google-control-in-this-fixture")
        return Locator(self, "button")

    def wait_for_timeout(self, milliseconds):
        if self.phase == "phone" and self.phone_observed:
            self.phase, self.url = "done", "https://viefaucet.com/app/dashboard"


class BrowserTests(IsolatedTest):
    def test_privileged_browser_requires_explicit_compatibility_mode(self):
        provider = self.provider()
        with patch("vie.adapters.browser.provider.kernel_identity", return_value=(0, 0, 1)), patch("vie.adapters.browser.provider.Path.home", return_value=self.paths.user.home):
            with self.assertRaises(AppError):
                provider._ordinary_user()
            provider._ordinary_user(sandbox=False)

    def test_compatibility_mode_is_scoped_to_context(self):
        provider = self.provider()
        sdk = Mock()
        with patch.object(provider, "_ordinary_user") as identity, patch.object(provider, "local_binary", return_value=self.elf()), patch.object(provider, "sdk", return_value=sdk):
            with provider.context(sandbox=False):
                self.assertFalse(sdk.launch_persistent_context.call_args.kwargs["chromium_sandbox"])
        identity.assert_called_once_with(sandbox=False)
        sdk.launch_persistent_context.return_value.close.assert_called_once()

    def test_launch_probe_checks_observed_ua_and_rejects_mismatch(self):
        provider = self.provider()
        context = Mock()
        context.new_page.return_value.evaluate.return_value = DEFAULT_USER_AGENT
        with patch.object(provider, "context", return_value=nullcontext(context)):
            self.assertEqual(provider.check_launch(sandbox=False)["user_agent"], DEFAULT_USER_AGENT)
        context.new_page.return_value.evaluate.return_value = "Unapplied-UA/1"
        with patch.object(provider, "context", return_value=nullcontext(context)):
            with self.assertRaises(AppError) as error:
                provider.check_launch()
        self.assertEqual(error.exception.code, "browser_ua_mismatch")

    def test_sandbox_error_explains_compatibility_without_raw_arguments(self):
        error = sdk_failure(RuntimeError("private-license-argument Running as root without --no-sandbox"))
        self.assertEqual(error.code, "browser_sandbox_unavailable")
        self.assertIn("--no-browser-sandbox", error.message)
        self.assertNotIn("private-license", error.message)

    def test_emulated_root_uses_kernel_identity_and_still_checks_home(self):
        provider = self.provider()
        with patch("vie.adapters.browser.provider.os.geteuid", return_value=0), patch("vie.adapters.browser.provider.kernel_identity", return_value=(10217, 10217, 0)), patch("vie.adapters.browser.provider.Path.home", return_value=self.paths.user.home):
            provider._ordinary_user()
        for identity in ((0, 0, 0), (10217, 10217, 1), None):
            with self.subTest(identity=identity), patch("vie.adapters.browser.provider.os.geteuid", return_value=0), patch("vie.adapters.browser.provider.kernel_identity", return_value=identity):
                with self.assertRaises(AppError):
                    provider._ordinary_user()

    def test_application_ua_is_passed_only_to_each_context(self):
        for policy, expected in (("auto", DEFAULT_USER_AGENT), ("Fixture-Android/4", "Fixture-Android/4")):
            with self.subTest(policy=policy):
                provider = self.provider()
                provider.config = replace(provider.config, user_agent=policy)
                sdk = Mock()
                binary = self.elf()
                before = binary.read_bytes()
                with patch.object(provider, "_ordinary_user"), patch.object(provider, "local_binary", return_value=binary), patch.object(provider, "sdk", return_value=sdk):
                    with provider.context():
                        self.assertEqual(sdk.launch_persistent_context.call_args.kwargs["user_agent"], expected)
                self.assertEqual(binary.read_bytes(), before)
                self.assertNotIn("user_agent", provider.env.shell)

    def test_driver_probe_starts_and_closes_transport_without_browser(self):
        provider = self.provider()
        api = Mock()
        manager = api.sync_playwright.return_value
        manager.__enter__ = Mock()
        manager.__exit__ = Mock(return_value=False)
        driver = manager.__enter__.return_value
        driver.chromium.name = "chromium"
        with (
            patch.object(provider, "sdk") as sdk,
            patch("vie.adapters.browser.provider.driver_binary", return_value=self.elf()),
            patch("vie.adapters.browser.provider.subprocess.run", return_value=Mock(returncode=0)),
            patch("vie.adapters.browser.provider.importlib.import_module", return_value=api),
        ):
            provider.check_driver()
        sdk.assert_called_once()
        manager.__exit__.assert_called_once()
        driver.chromium.launch.assert_not_called()

    def test_driver_probe_reports_missing_library_without_private_path(self):
        provider = self.provider()
        result = Mock(returncode=127, stderr=b"/private/synthetic-key/node: error while loading shared libraries: libatomic.so.1: cannot open shared object file")
        with patch("vie.adapters.browser.provider.driver_binary", return_value=self.elf()), patch("vie.adapters.browser.provider.subprocess.run", return_value=result), patch.object(provider, "sdk") as sdk:
            with self.assertRaises(AppError) as raised:
                provider.check_driver()
        self.assertEqual(raised.exception.code, "driver_start_failed")
        self.assertIn("libatomic.so.1", raised.exception.message)
        self.assertNotIn("synthetic-key", raised.exception.message)
        sdk.assert_not_called()

    def test_license_network_failure_is_distinct_from_rejected_key(self):
        error_type = type("CloakBrowserLicenseError", (Exception,), {})
        self.assertEqual(sdk_failure(error_type("server unreachable; private-fixture-key")).exit_code, ExitCode.NETWORK)
        rejected = sdk_failure(error_type("key invalid; private-fixture-key"))
        self.assertEqual(rejected.exit_code, ExitCode.CONFIGURATION)
        self.assertNotIn("private-fixture-key", rejected.message)

    def test_vendor_verification_overrides_are_rejected(self):
        provider = self.provider()
        provider.env = Environment(self.paths, {"CLOAKBROWSER_DOWNLOAD_URL": "https://foreign.invalid"})
        with self.assertRaises(AppError):
            with provider.sdk_environment(None):
                self.fail("unsupported download route")

    def provider(self):
        return CloakBrowserProvider(self.paths, Config(), Environment(self.paths, {"CLOAKBROWSER_LICENSE_KEY": "synthetic-license"}), self.terminal)

    def test_sdk_scope_keeps_user_interaction_visible_and_restores_environment(self):
        provider = self.provider()
        binary = self.elf()
        context = Mock()
        sdk = Mock()

        def launch(*args, **kwargs):
            self.assertTrue(kwargs["headless"])
            self.assertTrue(kwargs["chromium_sandbox"])
            self.assertEqual(os.environ["CLOAKBROWSER_BINARY_PATH"], str(binary))
            print("SDK output must be captured")
            return context

        sdk.launch_persistent_context.side_effect = launch
        output = StringIO()
        original = os.environ.get("CLOAKBROWSER_BINARY_PATH")
        with patch.object(provider, "_ordinary_user"), patch.object(provider, "local_binary", return_value=binary), patch.object(provider, "sdk", return_value=sdk):
            with redirect_stdout(output):
                with provider.context():
                    print("user interaction remains visible")
        self.assertEqual(output.getvalue().strip(), "user interaction remains visible")
        self.assertEqual(os.environ.get("CLOAKBROWSER_BINARY_PATH"), original)
        context.close.assert_called_once()
        sdk.ensure_binary.assert_not_called()

    def test_context_closes_on_verification_failure(self):
        provider = self.provider()
        context, sdk = Mock(), Mock()
        sdk.launch_persistent_context.return_value = context
        with patch.object(provider, "_ordinary_user"), patch.object(provider, "local_binary", return_value=self.elf()), patch.object(provider, "sdk", return_value=sdk):
            with self.assertRaises(AppError) as error:
                with provider.context():
                    raise AppError("fixture_challenge", "Fixture challenge.", ExitCode.VERIFICATION)
        self.assertEqual(error.exception.exit_code, ExitCode.VERIFICATION)
        context.close.assert_called_once()

    def test_headless_page_flow_email_password_consent_phone_callback(self):
        self.terminal.answers = iter(["synthetic-password"])
        candidate = self.provider()._login_pages(FakePage(), 10, "fixture@example.invalid", False)
        self.assertEqual(candidate.access_token, "synthetic-browser-token")
        self.assertEqual(candidate.identity.email, "fixture@example.invalid")
        self.assertTrue(any("42" in value for value in self.terminal.messages))
        self.assertFalse(any("synthetic-password" in value for value in self.terminal.messages))

    def test_spa_google_control_is_preferred_over_manual_bootstrap(self):
        page = FakePage()
        page.google_ui = True
        real_evaluate = page.evaluate

        def evaluate(script):
            if "fetch(" in script:
                raise AssertionError("SPA control should have handled bootstrap")
            return real_evaluate(script)

        page.evaluate = evaluate
        self.terminal.answers = iter(["synthetic-password"])
        result = self.provider()._login_pages(page, 10, "fixture@example.invalid", False)
        self.assertEqual(result.access_token, "synthetic-browser-token")

    def test_each_new_consent_view_requires_user_confirmation(self):
        class ConsentLocator(Locator):
            def inner_text(self, **kwargs):
                if self.page.phase == "consent_second":
                    return "Fixture service wants access to your email"
                return super().inner_text(**kwargs)

            def click(self):
                if self.page.phase == "consent":
                    self.page.phase = "consent_second"
                elif self.page.phase == "consent_second":
                    self.page.phase = "phone"
                else:
                    super().click()

        class TwoConsentPage(FakePage):
            def locator(self, selector):
                return ConsentLocator(self, selector)

            def get_by_role(self, role, **kwargs):
                if self.phase.startswith("consent"):
                    return ConsentLocator(self, "button")
                return super().get_by_role(role, **kwargs)

        self.terminal.answers = iter(["synthetic-password"])
        candidate = self.provider()._login_pages(TwoConsentPage(), 10, "fixture@example.invalid", False)
        self.assertEqual(candidate.access_token, "synthetic-browser-token")
        self.assertEqual(sum("Setujui akses ini?" in message for message in self.terminal.messages), 2)

    def test_unknown_redirect_does_not_receive_credentials(self):
        page = FakePage()
        real_evaluate = page.evaluate
        page.evaluate = lambda script: {"redirectUrl": "https://foreign.invalid/"} if "fetch(" in script else real_evaluate(script)
        with self.assertRaises(AppError) as error:
            self.provider()._login_pages(page, 5, "fixture@example.invalid", False)
        self.assertEqual(error.exception.exit_code, ExitCode.API_CONTRACT)
        self.assertEqual(page.inputs, [])

    def test_insecure_google_navigation_does_not_receive_credentials(self):
        page = FakePage()
        real_goto = page.goto

        def goto(url, **kwargs):
            real_goto(url, **kwargs)
            if "accounts.google.com" in url:
                page.url = "http://accounts.google.com/fixture"

        page.goto = goto
        with self.assertRaises(AppError) as error:
            self.provider()._login_pages(page, 5, "fixture@example.invalid", False)
        self.assertEqual(error.exception.exit_code, ExitCode.VERIFICATION)
        self.assertEqual(page.inputs, [])

    def test_wrong_password_is_not_retried(self):
        page = FakePage()
        real_goto = page.goto

        def goto(url, **kwargs):
            real_goto(url, **kwargs)
            if "accounts.google.com" in url:
                page.phase = "rejected"

        page.goto = goto
        with self.assertRaises(AppError) as error:
            self.provider()._login_pages(page, 5, "fixture@example.invalid", False)
        self.assertEqual(error.exception.exit_code, ExitCode.AUTHENTICATION)
        self.assertEqual(page.inputs, [])

    def test_otp_without_tty_exits_without_reading_or_hanging(self):
        page = FakePage()
        real_goto = page.goto

        def goto(url, **kwargs):
            real_goto(url, **kwargs)
            if "accounts.google.com" in url:
                page.phase = "otp"

        page.goto = goto
        provider = self.provider()
        provider.terminal = Terminal()
        with patch("sys.stdin", StringIO("")), self.assertRaises(AppError) as error:
            provider._login_pages(page, 5, "fixture@example.invalid", False)
        self.assertEqual(error.exception.exit_code, ExitCode.VERIFICATION)
        self.assertEqual(page.inputs, [])

    def test_missing_browser_does_not_import_sdk(self):
        provider = self.provider()
        with patch.object(provider, "_ordinary_user"), patch.object(provider, "sdk", side_effect=AssertionError("unexpected SDK")):
            with self.assertRaises(AppError):
                with provider.context():
                    self.fail("context must not open")
