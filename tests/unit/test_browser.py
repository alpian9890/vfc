"""Browser lifecycle against a fake SDK/page; no installed browser or Google traffic."""

from contextlib import redirect_stdout, nullcontext
from dataclasses import replace
from io import StringIO
import os
from unittest.mock import Mock, patch

from tests.support import IsolatedTest
from vie.adapters.browser.provider import CloakBrowserProvider, google_consent_page, sdk_failure
from vie.adapters.storage.config import Config
from vie.adapters.storage.environment import Environment
from vie.core.errors import AppError, ExitCode
from vie.presentation.prompts import Terminal
from vie.core.useragents import DEFAULT_USER_AGENT


IDENTIFIER_TEXT = ("Loading\nSign in with Google\nSign in\nto continue to Vie Faucet\n"
                   "Email or phone\nForgot email?\nBefore using this app, you can review Vie Faucet's "
                   "privacy policy and terms of service.\nNext\nCreate account")


class Locator:
    def __init__(self, page, selector):
        self.page, self.selector = page, selector
        self.first = self.last = self

    def count(self):
        phase = self.page.phase.removesuffix("_pending")
        if self.selector == "body":
            return 1
        if self.selector == "google-control":
            return int(phase == "bootstrap")
        if phase == "email" and any(field + ":visible" in self.selector for field in self.page.identifier_fields):
            return 1
        if 'input[type="password"]' in self.selector:
            return int(phase == "password")
        if 'input[autocomplete="one-time-code"]' in self.selector:
            return int(phase == "otp")
        if self.selector in {"#identifierNext", "#passwordNext", "button"}:
            return 1
        return 0

    def is_enabled(self):
        return self.page.buttons_enabled

    def fill(self, value, **kwargs):
        self.page.inputs.append((self.page.phase, value))

    def click(self, **kwargs):
        if self.selector == "google-control":
            self.page.phase, self.page.url = "email", "https://accounts.google.com/fixture"
            return
        self.page.phase = {"email": "password", "password": "consent", "consent": "phone"}.get(self.page.phase, self.page.phase)

    def inner_text(self, **kwargs):
        if self.page.phase == "phone":
            self.page.phone_observed = True
        return {"email": IDENTIFIER_TEXT, "loading": IDENTIFIER_TEXT, "password": "Enter password", "consent": "Fixture service wants access to your profile",
                "phone": "Check your phone. Tap 42", "rejected": "Wrong password"}.get(self.page.phase, "An unknown verification method")


class FakePage:
    def __init__(self):
        self.phase = "bootstrap"
        self.url = "about:blank"
        self.inputs = []
        self.phone_observed = False
        self.identifier_fields = ('input[type="email"]',)
        self.buttons_enabled = True
        self.button_labels = {"email": ("Next",), "password": ("Next",), "otp": ("Next",),
                              "consent": ("Allow",), "consent_second": ("Continue",)}

    def set_default_timeout(self, timeout):
        pass

    def is_closed(self):
        return False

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
        return {"redirectUrl": "https://accounts.google.com/fixture?prompt=consent&continue=https%3A%2F%2Faccounts.google.com%2Fsignin%2Foauth%2Fconsent"}

    def locator(self, selector):
        return Locator(self, selector)

    def get_by_role(self, role, **kwargs):
        if "google" in getattr(kwargs.get("name"), "pattern", "").lower():
            return Locator(self, "google-control" if getattr(self, "google_ui", False) else "no-google-control-in-this-fixture")
        pattern = kwargs.get("name")
        labels = self.button_labels.get(self.phase.removesuffix("_pending"), ())
        matched = role == "button" and any(pattern.search(label) for label in labels)
        return Locator(self, "button" if matched else "unmatched-control")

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

    def login_with_clock(self, page, email="fixture@example.invalid", timeout=90):
        clock = [1000.0]
        wait = page.wait_for_timeout

        def advance(milliseconds):
            clock[0] += milliseconds / 1000
            wait(milliseconds)

        with patch.object(page, "wait_for_timeout", side_effect=advance), patch("vie.adapters.browser.auth.time.monotonic", side_effect=lambda: clock[0]):
            return self.provider()._login_pages(page, timeout, email, False)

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

    def test_delayed_identifier_with_consent_query_prompts_for_email_first(self):
        class LoadingPage(FakePage):
            polls = 0

            def goto(self, url, **kwargs):
                super().goto(url, **kwargs)
                if "accounts.google.com" in url:
                    self.phase = "loading"

            def wait_for_timeout(self, milliseconds):
                if self.phase == "loading":
                    self.polls += 1
                    if self.polls >= 6:
                        self.phase = "email"
                super().wait_for_timeout(milliseconds)

        page = LoadingPage()
        self.terminal.answers = iter(["fixture@example.invalid", "synthetic-password"])
        result = self.login_with_clock(page, email=None)
        self.assertEqual(result.access_token, "synthetic-browser-token")
        self.assertEqual(page.inputs, [("email", "fixture@example.invalid"), ("password", "synthetic-password")])
        self.assertEqual(self.terminal.messages[0], "Email Google: ")
        self.assertEqual(sum("Setujui akses ini?" in value for value in self.terminal.messages), 1)

    def test_identifier_text_input_is_recognized_by_name_or_autocomplete(self):
        for field in ('input[name="identifier"]', 'input[autocomplete="username"]'):
            with self.subTest(field=field):
                page = FakePage()
                page.identifier_fields = (field,)
                self.terminal.answers = iter(["synthetic-password"])
                self.assertEqual(self.login_with_clock(page).access_token, "synthetic-browser-token")
                self.assertEqual(page.inputs[0], ("email", "fixture@example.invalid"))

    def test_pending_credential_navigation_does_not_trigger_consent_or_resubmit(self):
        class PendingLocator(Locator):
            def click(self, **kwargs):
                if self.page.phase in {"email", "password"}:
                    self.page.phase += "_pending"
                    self.page.polls = 0
                else:
                    super().click(**kwargs)

        class PendingPage(FakePage):
            def locator(self, selector):
                return PendingLocator(self, selector)

            def wait_for_timeout(self, milliseconds):
                if self.phase.endswith("_pending"):
                    self.polls += 1
                    if self.polls >= 3:
                        self.phase = {"email_pending": "password", "password_pending": "consent"}[self.phase]
                super().wait_for_timeout(milliseconds)

        page = PendingPage()
        self.terminal.answers = iter(["synthetic-password"])
        self.login_with_clock(page)
        self.assertEqual(page.inputs, [("email", "fixture@example.invalid"), ("password", "synthetic-password")])
        self.assertEqual(sum("Setujui akses ini?" in value for value in self.terminal.messages), 1)

    def test_consent_waits_for_recognized_enabled_button_before_prompt(self):
        class LoadingConsentPage(FakePage):
            polls = 0

            def wait_for_timeout(self, milliseconds):
                if self.phase == "consent":
                    self.polls += 1
                    if self.polls >= 3:
                        self.button_labels["consent"] = ("Allow",)
                        self.buttons_enabled = True
                super().wait_for_timeout(milliseconds)

        for missing in (True, False):
            with self.subTest(missing=missing):
                page = LoadingConsentPage()
                page.button_labels["consent"] = ("Next",) if missing else ("Allow",)
                page.buttons_enabled = missing
                self.terminal.answers = iter(["synthetic-password"])
                with patch.object(self.terminal, "confirm", side_effect=lambda *a, **kw: page.polls >= 3) as confirm:
                    self.login_with_clock(page)
                confirm.assert_called_once()

    def test_consent_with_only_next_button_does_not_request_approval(self):
        page = FakePage()
        page.button_labels["consent"] = ("Next",)
        self.terminal.answers = iter(["synthetic-password"])
        with self.assertRaises(AppError) as error:
            self.login_with_clock(page)
        self.assertEqual(error.exception.code, "consent_unknown")
        self.assertFalse(any("Setujui akses ini?" in value for value in self.terminal.messages))
        self.assertEqual(page.phase, "consent")

    def test_consent_text_must_stabilize_before_approval(self):
        class RenderingLocator(Locator):
            def inner_text(self, **kwargs):
                if self.page.phase == "consent":
                    scope = str(self.page.polls) if self.page.polls < 2 else "profile and email"
                    return "Fixture service wants access to " + scope
                return super().inner_text(**kwargs)

        class RenderingPage(FakePage):
            polls = 0

            def locator(self, selector):
                return RenderingLocator(self, selector)

            def wait_for_timeout(self, milliseconds):
                if self.phase == "consent":
                    self.polls += 1
                super().wait_for_timeout(milliseconds)

        page = RenderingPage()
        self.terminal.answers = iter(["synthetic-password"])
        self.login_with_clock(page)
        self.assertGreaterEqual(page.polls, 3)
        self.assertIn("fixture service wants access to profile and email", self.terminal.messages)
        self.assertFalse(any(value.endswith(("to 0", "to 1")) for value in self.terminal.messages))

    def test_loading_form_remains_bounded_by_overall_login_deadline(self):
        page = FakePage()
        real_goto = page.goto

        def goto(url, **kwargs):
            real_goto(url, **kwargs)
            if "accounts.google.com" in url:
                page.phase = "loading"

        page.goto = goto
        with self.assertRaises(TimeoutError):
            self.login_with_clock(page, timeout=10)
        self.assertEqual(self.terminal.messages, [])
        self.assertEqual(page.inputs, [])

    def test_declined_consent_does_not_click_approval(self):
        page = FakePage()
        self.terminal.answers = iter(["synthetic-password"])
        self.terminal.agreed = False
        with self.assertRaises(AppError) as error:
            self.login_with_clock(page)
        self.assertEqual(error.exception.code, "consent_declined")
        self.assertEqual(page.phase, "consent")

    def test_unknown_page_with_consent_query_is_not_presented_for_approval(self):
        page = FakePage()
        real_goto = page.goto

        def goto(url, **kwargs):
            real_goto(url, **kwargs)
            if "accounts.google.com" in url:
                page.phase = "unknown"

        page.goto = goto
        with self.assertRaises(AppError) as error:
            self.login_with_clock(page)
        self.assertEqual(error.exception.code, "unknown_challenge")
        self.assertEqual(self.terminal.messages, [])
        self.assertEqual(page.inputs, [])

    def test_consent_detection_uses_actual_path_or_permission_text(self):
        for path in ("/v3/signin/identifier", "/v3/signin/challenge/pwd", "/AccountChooser", "/fixture"):
            with self.subTest(path=path):
                url = "https://accounts.google.com" + path + "?prompt=consent&continue=%2Fsignin%2Foauth%2Fconsent"
                self.assertFalse(google_consent_page(url, IDENTIFIER_TEXT.lower()))
        self.assertFalse(google_consent_page("https://accounts.google.com/v3/signin/identifier", "service wants access to your profile"))
        self.assertTrue(google_consent_page("https://accounts.google.com/signin/oauth/consent?fixture=1", "review access"))
        self.assertTrue(google_consent_page("https://accounts.google.com/fixture", "service wants access to your profile"))

    def test_each_new_consent_view_requires_user_confirmation(self):
        class ConsentLocator(Locator):
            def inner_text(self, **kwargs):
                if self.page.phase == "consent_second":
                    return "Fixture service wants access to your email"
                return super().inner_text(**kwargs)

            def click(self, **kwargs):
                if self.page.phase == "consent":
                    self.page.phase = "consent_second"
                elif self.page.phase == "consent_second":
                    self.page.phase = "phone"
                else:
                    super().click(**kwargs)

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
