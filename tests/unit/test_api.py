"""Synthetic transport/contract checks; not validation of production schemas."""

from dataclasses import replace
from urllib.request import Request

from tests.support import IsolatedTest, ScriptedOpener, SESSION, http_error
from vie.adapters.api.client import VieApiClient, SameOriginRedirect
from vie.adapters.storage.config import Config
from vie.core.errors import AppError, ExitCode
from vie.core.deadlines import OperationTimeout, deadline
from vie.core.useragents import DEFAULT_USER_AGENT
import time


class ApiTests(IsolatedTest):
    def test_wall_clock_timeout_is_not_retried(self):
        client, transport = self.client({"/api/user/me": [OperationTimeout()]})
        with self.assertRaises(AppError) as error:
            client.verify_session(SESSION)
        self.assertEqual(error.exception.exit_code, ExitCode.NETWORK)
        self.assertEqual(len(transport.requests), 1)

    def test_deadline_interrupts_blocking_main_thread(self):
        with self.assertRaises(OperationTimeout):
            with deadline(0.02):
                time.sleep(1)

    def client(self, routes, **kwargs):
        transport = ScriptedOpener(routes)
        client = VieApiClient(Config(), opener=transport, sleep=lambda delay: None, **kwargs)
        return client, transport

    def test_required_identity_and_precise_balance_with_partial_dashboard(self):
        client, transport = self.client({
            "/api/user/me": [b'{"id":"fixture-id","username":"demo","balance":0.1234567890123456789,"currency":"FIX"}'],
            "/api/user/stats": [http_error(503)],
            "/api/faucet/info": [{"reward": "0.00000001", "access_token": "must-not-appear"}],
            "/api/home": [{"totalUsers": 3, "password": "must-not-appear"}],
        })
        data, warnings = client.dashboard(SESSION)
        self.assertEqual(data["balance"], "0.1234567890123456789")
        self.assertEqual(len(warnings), 1)
        self.assertNotIn("must-not-appear", str(data))
        self.assertEqual(transport.requests[0].get_header("Authorization"), "Bearer " + SESSION.access_token)
        self.assertEqual(transport.requests[0].get_header("User-agent"), DEFAULT_USER_AGENT)

    def test_custom_ua_overrides_legacy_session_for_http(self):
        custom = "Mozilla/5.0 (Linux; Android 14; Pixel 8 Pro) Chrome/158.0.8127.36.1 Mobile"
        transport = ScriptedOpener({"/api/user/me": [{"id": "fixture", "email": "fixture@example.invalid"}]})
        client = VieApiClient(Config(user_agent=custom), opener=transport)
        client.verify_session(SESSION)
        self.assertEqual(transport.requests[0].get_header("User-agent"), custom)

    def test_401_is_not_retried(self):
        client, transport = self.client({"/api/user/me": [http_error(401)]})
        with self.assertRaises(AppError) as error:
            client.verify_session(SESSION)
        self.assertEqual(error.exception.exit_code, ExitCode.AUTHENTICATION)
        self.assertEqual(len(transport.requests), 1)

    def test_rate_limit_wait_beyond_deadline_is_not_slept_or_retried(self):
        client, transport = self.client({"/api/user/me": [http_error(429, headers={"Retry-After": "999"})]})
        with self.assertRaises(AppError) as error:
            client.verify_session(SESSION)
        self.assertEqual(error.exception.exit_code, ExitCode.NETWORK)
        self.assertEqual(len(transport.requests), 1)

    def test_html_challenge_is_not_treated_as_bad_password(self):
        client, _ = self.client({"/api/user/me": [b"<html>Just a moment...</html>"]})
        with self.assertRaises(AppError) as error:
            client.verify_session(SESSION)
        self.assertEqual(error.exception.exit_code, ExitCode.NETWORK)

    def test_missing_required_identity_is_contract_error(self):
        client, _ = self.client({"/api/user/me": [{"balance": 123}]})
        with self.assertRaises(AppError) as error:
            client.verify_session(SESSION)
        self.assertEqual(error.exception.exit_code, ExitCode.API_CONTRACT)

    def test_foreign_redirect_is_blocked_before_forwarding_bearer(self):
        handler = SameOriginRedirect("https://viefaucet.com")
        with self.assertRaises(AppError):
            handler.redirect_request(Request("https://viefaucet.com/api/user/me", headers={"Authorization": "Bearer fixture"}),
                                     None, 302, "fixture", {}, "https://foreign.invalid/")

    def test_response_size_limit(self):
        client, _ = self.client({"/api/user/me": [b"x" * 2049]})
        client.config = replace(Config(), max_response_bytes=2048)
        with self.assertRaises(AppError) as error:
            client.verify_session(SESSION)
        self.assertEqual(error.exception.code, "response_too_large")
