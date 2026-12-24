"""OAuth transitions with realistic SDK exception types and persistent accounts."""

from contextlib import contextmanager, nullcontext
import json
from types import SimpleNamespace
from unittest.mock import patch

from tests.support import IsolatedTest
from tests.unit.test_browser import FakePage, Locator
from vie.adapters.browser.auth import LoginFlow
from vie.adapters.browser.diagnostics import BrowserDiagnostics, browser_failure, sdk_timeout
from vie.adapters.browser.provider import CloakBrowserProvider
from vie.adapters.storage.config import Config
from vie.adapters.storage.environment import Environment
from vie.core.errors import AppError


SdkError = type("Error", (Exception,), {"__module__": "playwright._impl._errors"})
SdkTimeout = type("TimeoutError", (SdkError,), {"__module__": "playwright._impl._errors"})
SdkClosed = type("TargetClosedError", (SdkError,), {"__module__": "playwright._impl._errors"})


class ScenarioLocator(Locator):
    def __init__(self, page, selector, index=0):
        super().__init__(page, selector)
        self.index = index

    def nth(self, index):
        return ScenarioLocator(self.page, self.selector, index)

    def rows(self):
        rows = [row for row in self.page.accounts if row.get("visible", True)]
        if self.selector.startswith(("email:", "email-attribute:")):
            rows = [row for row in rows if row["email"] == self.selector.partition(":")[2]]
        return rows

    def count(self):
        if self.selector == "accounts":
            return len(self.rows()) if self.page.phase == "chooser" and self.page.attribute_accounts else 0
        if self.selector.startswith(("email:", "email-attribute:")):
            return len(self.rows()) if self.page.phase == "chooser" else 0
        if self.selector == "another":
            return int(self.page.phase == "chooser" and self.page.has_another)
        return super().count()

    def get_attribute(self, name):
        if self.selector in {"accounts"} or self.selector.startswith("email-attribute:"):
            if name != "data-identifier":
                return None
            return self.rows()[self.index]["email"]
        return None

    def is_visible(self):
        return bool(self.count())

    def filter(self, **kwargs):
        return self

    def fill(self, value, **kwargs):
        if self.page.fill_hook is not None:
            self.page.fill_hook(self.selector)
        super().fill(value, **kwargs)

    def inner_text(self, **kwargs):
        if self.page.body_hook is not None:
            value = self.page.body_hook()
            if value is not None:
                return value
        if self.page.phase == "chooser":
            return "Choose an account\n" + "\n".join(row["email"] for row in self.rows())
        if self.page.phase == "confirmation":
            return "Sign in to Vie Faucet\n" + self.page.confirmed_email
        return super().inner_text(**kwargs)

    def click(self, **kwargs):
        self.page.clicks.append(self.selector)
        if self.page.click_hook is not None and self.page.click_hook(self.selector):
            return
        if self.selector == "accounts" or self.selector.startswith(("email:", "email-attribute:")):
            self.page.selected_email = self.rows()[self.index]["email"]
            self.page.phase = "consent"
        elif self.selector == "another":
            self.page.phase = "email"
            self.page.url = "https://accounts.google.com/v3/signin/identifier"
        elif self.page.phase == "confirmation":
            self.page.phase = "phone"
        else:
            super().click(**kwargs)
        routes = {"password": "/v3/signin/challenge/pwd", "consent": "/signin/oauth/consent", "phone": "/v3/signin/challenge/dp"}
        if self.page.phase in routes:
            self.page.url = "https://accounts.google.com" + routes[self.page.phase] + "?state=private-oauth-state"


class ScenarioPage(FakePage):
    def __init__(self, clock):
        super().__init__()
        self.clock = clock
        self.closed = False
        self.parent = None
        self.accounts = [{"email": "one@example.invalid"}, {"email": "two@example.invalid"}]
        self.attribute_accounts = True
        self.has_another = True
        self.confirmed_email = "one@example.invalid"
        self.selected_email = None
        self.clicks = []
        self.click_hook = self.body_hook = self.wait_hook = self.fill_hook = None
        self.google_phase = "email"
        self.screenshots = 0
        self.screenshot_error = None
        self.button_labels["confirmation"] = ("Continue",)

    def locator(self, selector):
        if selector.startswith(('[data-identifier="', '[data-email="')):
            return ScenarioLocator(self, "email-attribute:" + selector.split('"')[1])
        return ScenarioLocator(self, "accounts" if selector.startswith("[data-identifier]") else selector)

    def get_by_role(self, role, **kwargs):
        name = kwargs.get("name")
        if role in {"link", "button"} and name.search("Use another account"):
            return ScenarioLocator(self, "another")
        node = super().get_by_role(role, **kwargs)
        return ScenarioLocator(self, node.selector)

    def get_by_text(self, value, **kwargs):
        return ScenarioLocator(self, "email:" + value) if isinstance(value, str) else ScenarioLocator(self, "another")

    def goto(self, url, **kwargs):
        super().goto(url, **kwargs)
        if "accounts.google.com" in url:
            self.phase = self.google_phase
            if self.phase == "confirmation":
                self.url = "https://accounts.google.com/signin/oauth/id?state=private-oauth-state"

    def wait_for_timeout(self, milliseconds):
        self.clock[0] += milliseconds / 1000
        if self.wait_hook is not None:
            self.wait_hook()
        super().wait_for_timeout(milliseconds)

    def is_closed(self):
        return self.closed

    def opener(self):
        return self.parent

    def screenshot(self, **kwargs):
        self.screenshots += 1
        if self.screenshot_error is not None:
            raise self.screenshot_error
        return b"synthetic-private-image"


class ScenarioContext:
    def __init__(self, page):
        self.pages = [page]
        self.handler = None
        self.close_error = None

    def on(self, event, handler):
        self.handler = handler

    def remove_listener(self, event, handler):
        self.handler = None

    def open(self, page):
        self.pages.append(page)
        if self.handler:
            self.handler(page)

    def close(self):
        for page in self.pages:
            page.closed = True
        if self.close_error:
            raise self.close_error


class BrowserAuthTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.clock = [1000.0]
        timer = patch("vie.adapters.browser.auth.time.monotonic", side_effect=lambda: self.clock[0])
        timer.start()
        self.addCleanup(timer.stop)
        self.page = ScenarioPage(self.clock)

    def run_flow(self, email="one@example.invalid", context=None):
        diagnostic = BrowserDiagnostics(self.paths, Config(), self.terminal)
        return LoginFlow(self.page, self.terminal, 90, email, False, diagnostic, context=context).run()

    def provider(self):
        return CloakBrowserProvider(self.paths, Config(), Environment(self.paths, {"CLOAKBROWSER_LICENSE_KEY": "synthetic-key"}), self.terminal)

    def test_sdk_timeout_after_password_submission_is_observed_without_replay(self):
        polls = [0]
        def click(selector):
            if selector == "#passwordNext":
                self.page.phase = "password_pending"
                raise SdkTimeout("Timeout waiting for navigation; password=private-password")
        def wait():
            if self.page.phase == "password_pending":
                polls[0] += 1
                if polls[0] >= 2:
                    self.page.phase = "consent"
                    self.page.url = "https://accounts.google.com/signin/oauth/consent"
        self.page.click_hook = click
        self.page.wait_hook = wait
        self.terminal.answers = iter(["synthetic-password"])
        result = self.run_flow()
        self.assertEqual(result.access_token, "synthetic-browser-token")
        self.assertEqual(self.page.clicks.count("#passwordNext"), 1)
        self.assertEqual(sum("Password Google" in message for message in self.terminal.messages), 1)
        self.assertFalse(any("private-password" in message for message in self.terminal.messages))

    def test_navigation_context_destruction_after_password_is_recoverable(self):
        failures = [0]
        def body():
            if self.page.phase == "consent" and failures[0] < 2:
                failures[0] += 1
                raise SdkError("Execution context was destroyed, most likely because of a navigation")
        self.page.body_hook = body
        self.terminal.answers = iter(["synthetic-password"])
        self.assertEqual(self.run_flow().access_token, "synthetic-browser-token")
        self.assertEqual(failures[0], 2)
        self.assertEqual(self.page.clicks.count("#passwordNext"), 1)

    def test_unconfirmed_password_submit_is_bounded_and_diagnosed(self):
        def click(selector):
            if selector == "#passwordNext":
                raise SdkTimeout("element is not enabled; private-password")
        self.page.click_hook = click
        self.terminal.answers = iter(["synthetic-password"])
        with self.assertRaises(AppError) as error:
            self.run_flow()
        self.assertEqual(error.exception.code, "auth_submit_unconfirmed")
        self.assertIn("nonaktif", error.exception.message)
        self.assertNotIn("private-password", error.exception.message)
        self.assertEqual(self.page.clicks.count("#passwordNext"), 1)
        self.assertLess(self.clock[0], 1050)

    def test_password_fill_timeout_is_not_retried_or_prompted_again(self):
        attempts = [0]
        def fill(selector):
            if 'input[type="password"]' in selector:
                attempts[0] += 1
                raise SdkTimeout("Timeout while filling private-password")
        self.page.fill_hook = fill
        self.terminal.answers = iter(["synthetic-password"])
        with self.assertRaises(SdkTimeout):
            self.run_flow()
        self.assertEqual(attempts[0], 1)
        self.assertEqual(sum("Password Google" in value for value in self.terminal.messages), 1)
        self.assertNotIn("#passwordNext", self.page.clicks)

    def test_origin_is_rechecked_after_the_user_enters_a_password(self):
        def answer(*args, **kwargs):
            self.page.url = "https://untrusted.invalid/login"
            return "synthetic-password"
        with patch.object(self.terminal, "ask", side_effect=answer):
            with self.assertRaises(AppError) as error:
                self.run_flow()
        self.assertEqual(error.exception.code, "auth_origin_changed")
        self.assertEqual(self.page.inputs, [("email", "one@example.invalid")])
        self.assertNotIn("#passwordNext", self.page.clicks)

    def test_origin_is_rechecked_after_the_user_confirms_consent(self):
        self.page.google_phase = "confirmation"
        def confirm(*args, **kwargs):
            self.page.url = "https://untrusted.invalid/continue"
            return True
        with patch.object(self.terminal, "confirm", side_effect=confirm):
            with self.assertRaises(AppError) as error:
                self.run_flow()
        self.assertEqual(error.exception.code, "auth_origin_changed")
        self.assertNotIn("button", self.page.clicks)

    def test_cached_account_menu_selects_requested_number_without_password(self):
        self.page.google_phase = "chooser"
        self.terminal.answers = iter(["2"])
        result = self.run_flow(email=None)
        self.assertEqual(result.identity.email, "two@example.invalid")
        self.assertEqual(self.page.inputs, [])
        self.assertEqual(self.page.selected_email, "two@example.invalid")
        self.assertIn("2. two@example.invalid", self.terminal.messages)
        self.assertEqual(sum("Pilih akun Google" in value for value in self.terminal.messages), 1)

    def test_explicit_account_is_selected_exactly_without_account_prompt(self):
        self.page.google_phase = "chooser"
        self.assertEqual(self.run_flow(email="TWO@example.invalid").identity.email, "two@example.invalid")
        self.assertFalse(any("Pilih akun Google" in value for value in self.terminal.messages))
        self.assertEqual(self.page.inputs, [])

    def test_account_not_present_uses_visible_add_account_control(self):
        self.page.google_phase = "chooser"
        self.terminal.answers = iter(["synthetic-password"])
        result = self.run_flow(email="new@example.invalid")
        self.assertEqual(result.identity.email, "new@example.invalid")
        self.assertIn("another", self.page.clicks)
        self.assertEqual(self.page.inputs[0], ("email", "new@example.invalid"))

    def test_menu_can_explicitly_choose_another_account(self):
        self.page.google_phase = "chooser"
        self.terminal.answers = iter(["3", "new@example.invalid", "synthetic-password"])
        self.assertEqual(self.run_flow(email=None).identity.email, "new@example.invalid")
        self.assertEqual(self.page.selected_email, None)

    def test_missing_requested_account_never_falls_back_to_other_cached_account(self):
        self.page.google_phase = "chooser"
        self.page.has_another = False
        with self.assertRaises(AppError) as error:
            self.run_flow(email="missing@example.invalid")
        self.assertEqual(error.exception.code, "account_not_available")
        self.assertEqual(self.page.inputs, [])
        self.assertIsNone(self.page.selected_email)

    def test_invalid_account_choice_does_not_click_an_account(self):
        self.page.google_phase = "chooser"
        self.terminal.answers = iter(["99"])
        with self.assertRaises(AppError) as error:
            self.run_flow(email=None)
        self.assertEqual(error.exception.code, "account_choice_invalid")
        self.assertIsNone(self.page.selected_email)

    def test_account_list_can_load_late_without_duplicate_prompts(self):
        self.page.google_phase = "chooser"
        saved, self.page.accounts = self.page.accounts, []
        polls = [0]
        def wait():
            if self.page.phase == "chooser":
                polls[0] += 1
                if polls[0] >= 3:
                    self.page.accounts = saved
        self.page.wait_hook = wait
        self.terminal.answers = iter(["1"])
        self.assertEqual(self.run_flow(email=None).identity.email, "one@example.invalid")
        self.assertEqual(sum("Pilih akun Google" in value for value in self.terminal.messages), 1)

    def test_visible_text_fallback_preserves_email_case(self):
        self.page.google_phase = "chooser"
        self.page.attribute_accounts = False
        self.page.accounts = [{"email": "User.Name@Example.invalid"}]
        self.terminal.answers = iter(["1"])
        self.assertEqual(self.run_flow(email=None).identity.email, "User.Name@Example.invalid")

    def test_hidden_account_is_not_in_the_menu(self):
        self.page.google_phase = "chooser"
        self.page.accounts[0]["visible"] = False
        self.terminal.answers = iter(["1"])
        self.assertEqual(self.run_flow(email=None).identity.email, "two@example.invalid")
        self.assertNotIn("1. one@example.invalid", self.terminal.messages)

    def test_reordered_account_rows_still_select_the_email_user_chose(self):
        self.page.google_phase = "chooser"
        def choose(*args, **kwargs):
            self.page.accounts.reverse()
            return "2"
        with patch.object(self.terminal, "ask", side_effect=choose):
            self.assertEqual(self.run_flow(email=None).identity.email, "two@example.invalid")

    def test_still_visible_chooser_does_not_repeat_account_prompt_or_click(self):
        self.page.google_phase = "chooser"
        polls = [0]
        def click(selector):
            return selector.startswith("email-attribute:")
        def wait():
            if any(value.startswith("email-attribute:") for value in self.page.clicks) and self.page.phase == "chooser":
                polls[0] += 1
                if polls[0] >= 3:
                    self.page.phase, self.page.url = "consent", "https://accounts.google.com/signin/oauth/consent"
        self.page.click_hook, self.page.wait_hook = click, wait
        self.terminal.answers = iter(["1"])
        self.run_flow(email=None)
        self.assertEqual(sum(value.startswith("email-attribute:") for value in self.page.clicks), 1)
        self.assertEqual(sum("Pilih akun Google" in value for value in self.terminal.messages), 1)

    def test_oauth_identity_confirmation_for_cached_account(self):
        self.page.google_phase = "confirmation"
        result = self.run_flow(email=None)
        self.assertEqual(result.identity.email, "one@example.invalid")
        self.assertIn("Lanjutkan dengan akun ini?", self.terminal.messages)
        self.assertEqual(self.page.inputs, [])

    def test_identity_confirmation_cannot_switch_requested_account(self):
        self.page.google_phase = "confirmation"
        with self.assertRaises(AppError) as error:
            self.run_flow(email="two@example.invalid")
        self.assertEqual(error.exception.code, "identity_mismatch")
        self.assertNotIn("button", self.page.clicks)

    def test_popup_opens_during_timed_out_spa_click_and_is_followed(self):
        context = ScenarioContext(self.page)
        popup = ScenarioPage(self.clock)
        popup.parent = self.page
        popup.phase = "chooser"
        popup.url = "https://accounts.google.com/AccountChooser?state=private-state"
        self.page.google_ui = True
        def click(selector):
            if selector == "google-control":
                context.open(popup)
                raise SdkTimeout("Timeout waiting for navigation")
        self.page.click_hook = click
        self.terminal.answers = iter(["2"])
        result = self.run_flow(email=None, context=context)
        self.assertEqual(result.identity.email, "two@example.invalid")
        self.assertEqual(popup.inputs, [])
        self.assertIsNone(context.handler)

    def test_popup_can_close_after_delivering_callback_to_original_tab(self):
        context = ScenarioContext(self.page)
        popup = ScenarioPage(self.clock)
        popup.parent, popup.phase = self.page, "chooser"
        popup.url = "https://accounts.google.com/AccountChooser"
        self.page.google_ui = True
        def click(selector):
            if selector == "google-control":
                context.open(popup)
                return True
        def wait():
            if popup.phase == "phone":
                popup.closed = True
                self.page.phase, self.page.url = "done", "https://viefaucet.com/app/dashboard"
        self.page.click_hook, popup.wait_hook = click, wait
        self.terminal.answers = iter(["1"])
        self.assertEqual(self.run_flow(email=None, context=context).access_token, "synthetic-browser-token")

    def test_popup_waits_for_initial_navigation_when_original_tab_closes(self):
        context = ScenarioContext(self.page)
        popup = ScenarioPage(self.clock)
        popup.parent = self.page
        self.page.google_ui = True
        polls = [0]
        def click(selector):
            if selector == "google-control":
                context.open(popup)
                self.page.closed = True
                return True
        def wait():
            if popup.url == "about:blank":
                polls[0] += 1
                if polls[0] >= 2:
                    popup.url, popup.phase = "https://accounts.google.com/AccountChooser", "chooser"
        self.page.click_hook, popup.wait_hook = click, wait
        self.terminal.answers = iter(["1"])
        self.assertEqual(self.run_flow(email=None, context=context).identity.email, "one@example.invalid")

    def test_untrusted_oauth_popup_does_not_receive_credentials(self):
        context = ScenarioContext(self.page)
        popup = ScenarioPage(self.clock)
        popup.parent = self.page
        popup.url = "https://untrusted.invalid/login"
        self.page.google_ui = True
        def click(selector):
            if selector == "google-control":
                context.open(popup)
                return True
        self.page.click_hook = click
        with self.assertRaises(AppError) as error:
            self.run_flow(context=context)
        self.assertEqual(error.exception.code, "auth_origin_unknown")
        self.assertEqual(popup.inputs, [])
        self.assertEqual(self.page.inputs, [])

    def test_unrelated_startup_tab_cannot_supply_a_stale_session(self):
        context = ScenarioContext(self.page)
        stale = ScenarioPage(self.clock)
        stale.phase, stale.url = "done", "https://viefaucet.com/app/dashboard"
        context.pages.append(stale)
        self.terminal.answers = iter(["synthetic-password"])
        self.run_flow(context=context)
        self.assertEqual(self.page.clicks.count("#passwordNext"), 1)

    def test_bootstrap_failure_reports_http_status_without_response_body(self):
        evaluate = self.page.evaluate
        def response(script):
            return {"blocked": True, "status": 403, "cause": "http_status", "body": "private-server-body"} if "fetch(" in script else evaluate(script)
        self.page.evaluate = response
        with self.assertRaises(AppError) as error:
            self.run_flow()
        self.assertEqual(error.exception.code, "auth_service_unavailable")
        self.assertIn("HTTP 403", error.exception.message)
        self.assertNotIn("private-server-body", error.exception.message)

    def test_callback_without_token_has_a_specific_bounded_failure(self):
        def wait():
            if self.page.phase == "phone":
                self.page.phase, self.page.url = "callback", "https://viefaucet.com/login/callback/google?code=private-code"
        self.page.wait_hook = wait
        self.terminal.answers = iter(["synthetic-password"])
        with self.assertRaises(AppError) as error:
            self.run_flow()
        self.assertEqual(error.exception.code, "auth_callback_incomplete")
        self.assertNotIn("private-code", error.exception.message)
        self.assertLess(self.clock[0], 1090)

    def test_sdk_failure_captures_diagnostics_before_context_exit(self):
        self.page.url = "https://accounts.google.com/fixture?token=private-token#private-fragment"
        def body():
            self.page.url = "https://accounts.google.com/v3/signin/identifier?token=private-token#private-fragment"
            raise SdkError("net::ERR_NAME_NOT_RESOLVED https://accounts.google.com/?token=private-token password=private-password")
        self.page.body_hook = body
        self.terminal.answers = iter(["synthetic-password"])
        provider = self.provider()
        context = ScenarioContext(self.page)
        @contextmanager
        def closing_context():
            try:
                yield context
            finally:
                self.assertEqual(self.page.screenshots, 1)
                self.page.closed = True
        with patch.object(provider, "context", return_value=closing_context()):
            with self.assertRaises(AppError) as error:
                provider.login(timeout_seconds=90, screenshot_on_fail=True, debug=True)
        self.assertEqual(error.exception.code, "browser_network")
        self.assertIn("ERR_NAME_NOT_RESOLVED", error.exception.message)
        self.assertIn("operasi=read_page_text", error.exception.message)
        self.assertEqual(self.page.screenshots, 1)
        reports = list((self.paths.logs / "diagnostics").glob("*.json"))
        self.assertEqual(len(reports), 1)
        report = json.loads(reports[0].read_text())
        self.assertEqual(report["screenshot"], "saved")
        text = self.paths.logs.joinpath("vie.log").read_text() + reports[0].read_text() + error.exception.message
        for secret in ("private-token", "private-password", "private-fragment", "synthetic-key"):
            self.assertNotIn(secret, text)

    def test_screenshot_failure_is_reported_without_replacing_login_error(self):
        def body():
            raise ValueError("private-callback-value")
        self.page.body_hook = body
        self.page.screenshot_error = SdkTimeout("private-screen-error")
        provider = self.provider()
        with patch.object(provider, "context", return_value=nullcontext(ScenarioContext(self.page))):
            with self.assertRaises(AppError) as error:
                provider.login(timeout_seconds=90, screenshot_on_fail=True, debug=True)
        self.assertEqual(error.exception.code, "browser_adapter_error")
        reports = list((self.paths.logs / "diagnostics").glob("*.json"))
        report = json.loads(reports[0].read_text())
        self.assertEqual(report["screenshot"], "browser_operation_timeout")
        self.assertEqual(report["screenshot_exception"], "TimeoutError")
        self.assertTrue(any("Screenshot tidak tersedia" in message for message in self.terminal.messages))
        self.assertNotIn("private-screen-error", reports[0].read_text())
        self.assertNotIn("private-callback-value", reports[0].read_text())

    def test_closed_page_still_saves_error_metadata(self):
        def body():
            self.page.closed = True
            raise SdkClosed("Target page, context or browser has been closed private-argv")
        self.page.body_hook = body
        provider = self.provider()
        with patch.object(provider, "context", return_value=nullcontext(ScenarioContext(self.page))):
            with self.assertRaises(AppError) as error:
                provider.login(timeout_seconds=90, screenshot_on_fail=True)
        self.assertEqual(error.exception.code, "browser_target_closed")
        report = json.loads(next((self.paths.logs / "diagnostics").glob("*.json")).read_text())
        self.assertEqual(report["screenshot"], "page_closed_or_unavailable")
        self.assertEqual(self.page.screenshots, 0)

    def test_debug_without_screenshot_does_not_capture_an_image(self):
        def body():
            raise SdkError("Page crashed; private-license")
        self.page.body_hook = body
        provider = self.provider()
        with patch.object(provider, "context", return_value=nullcontext(ScenarioContext(self.page))):
            with self.assertRaises(AppError) as error:
                provider.login(timeout_seconds=90, debug=True)
        self.assertEqual(error.exception.code, "browser_page_crashed")
        self.assertEqual(self.page.screenshots, 0)
        self.assertEqual(list((self.paths.logs / "diagnostics").glob("*.png")), [])

    def test_cleanup_failure_is_identified_as_cleanup_and_preserves_context(self):
        provider = self.provider()
        context = ScenarioContext(self.page)
        context.close_error = SdkError("Connection terminated private-argv")
        sdk = SimpleNamespace(launch_persistent_context=lambda *args, **kwargs: context)
        self.terminal.answers = iter(["synthetic-password"])
        with patch.object(provider, "_ordinary_user"), patch.object(provider, "local_binary", return_value=self.elf()), patch.object(provider, "sdk", return_value=sdk):
            with self.assertRaises(AppError) as error:
                provider.login(timeout_seconds=90, email="one@example.invalid", screenshot_on_fail=True, debug=True)
        self.assertEqual(error.exception.code, "browser_close_failed")
        self.assertIn("tahap=browser_cleanup", error.exception.message)
        self.assertNotIn("private-argv", error.exception.message)

    def test_cleanup_failure_does_not_replace_original_page_error(self):
        provider = self.provider()
        context = ScenarioContext(self.page)
        context.close_error = SdkError("Connection terminated private-cleanup")
        sdk = SimpleNamespace(launch_persistent_context=lambda *args, **kwargs: context)
        def body():
            raise SdkError("net::ERR_CERT_AUTHORITY_INVALID private-page-error")
        self.page.body_hook = body
        with patch.object(provider, "_ordinary_user"), patch.object(provider, "local_binary", return_value=self.elf()), patch.object(provider, "sdk", return_value=sdk):
            with self.assertRaises(AppError) as error:
                provider.login(timeout_seconds=90, screenshot_on_fail=True)
        self.assertEqual(error.exception.code, "browser_network")
        self.assertIn("ERR_CERT_AUTHORITY_INVALID", error.exception.message)
        self.assertEqual(self.page.screenshots, 1)

    def test_sdk_timeout_is_distinct_from_python_deadline(self):
        error = SdkTimeout("Timeout waiting for navigation private-argv")
        self.assertFalse(isinstance(error, TimeoutError))
        self.assertTrue(sdk_timeout(error))
        self.assertEqual(browser_failure(error).code, "browser_operation_timeout")

    def test_actual_sdk_timeout_type_when_runtime_dependency_is_installed(self):
        try:
            from playwright.sync_api import TimeoutError as ActualTimeout
        except ImportError:
            self.skipTest("SDK runtime is bundled/tested in CI; not installed for local source tests")
        self.assertTrue(sdk_timeout(ActualTimeout("Timeout waiting for navigation")))
