"""Offline tests for `vie wd`: wallet resolution, amounts, captcha, codex parsing."""

import json
from unittest.mock import Mock

from tests.support import IsolatedTest
from vie.adapters.api.withdraw import (WithdrawAddress, WithdrawClient, WithdrawMethod,
                                       _masked_address)
from vie.adapters.captcha import codex, images
from vie.core.errors import AppError, ExitCode
from vie.services.withdraw import _parse_amount, _resolve_address, _resolve_method

def method(code="USDT", provider="faucetpay", min_amount=500, price=1.012, balance=3.5):
    return WithdrawMethod("id-" + provider, code, f"{code} - {provider}", provider, price,
                          balance, min_amount, False, 0.0)

def address(code="USDT", verified=True):
    return WithdrawAddress("addr-1", "USDT-.com", "trinketrealme@gmail.com", code, verified)

class WalletResolutionTests(IsolatedTest):
    def test_single_provider_resolves(self):
        self.assertEqual(_resolve_method([method()], "usdt", None).provider, "faucetpay")

    def test_unknown_wallet_lists_choices(self):
        with self.assertRaises(AppError) as caught:
            _resolve_method([method("USDT")], "doge", None)
        self.assertEqual(caught.exception.exit_code, ExitCode.USAGE)
        self.assertIn("USDT", caught.exception.message)

    def test_ambiguous_wallet_picks_largest_or_requires_provider(self):
        low = method("DOGE", "faucetpay", balance=1.0)
        high = method("DOGE", "ccpayment-direct", balance=9.0)
        self.assertEqual(_resolve_method([low, high], "doge", None).provider, "ccpayment-direct")
        self.assertEqual(_resolve_method([low, high], "doge", "faucetpay").provider, "faucetpay")

    def test_missing_address_and_unverified(self):
        with self.assertRaises(AppError) as caught:
            _resolve_address([], "USDT")
        self.assertEqual(caught.exception.exit_code, ExitCode.AUTHENTICATION)
        with self.assertRaises(AppError) as caught:
            _resolve_address([address(verified=False)], "USDT")
        self.assertEqual(caught.exception.exit_code, ExitCode.AUTHENTICATION)

    def test_masked_address(self):
        self.assertEqual(_masked_address("trinketrealme@gmail.com"), "trin…@gmail.com")
        self.assertEqual(_masked_address("0x1234567890abcdef"), "0x1234…cdef")

class AmountTests(IsolatedTest):
    def test_max_and_numeric(self):
        self.assertEqual(_parse_amount("max", 2071.3, 500), 2071.3)
        self.assertEqual(_parse_amount(None, 2071.3, 500), 2071.3)
        self.assertEqual(_parse_amount("500", 2071.3, 500), 500)

    def test_rejections(self):
        for value, code in (("1", "amount_too_small"), ("9999", "amount_too_large"),
                            ("abc", "amount_invalid"), ("0", "amount_invalid")):
            with self.assertRaises(AppError) as caught:
                _parse_amount(value, 2071.3, 500)
            self.assertEqual(caught.exception.code, code, value)

class CaptchaHelperTests(IsolatedTest):
    def test_parse_coords(self):
        self.assertEqual(images.parse_coords("147,170", 300, 300), (147, 170))
        self.assertEqual(images.parse_coords("x=147,y=170", 300, 300), (147, 170))
        self.assertEqual(images.parse_coords("none", 300, 300), (0, 0))
        self.assertEqual(images.parse_coords("0,0", 300, 300), (0, 0))
        self.assertIsNone(images.parse_coords("400,10", 300, 300))
        self.assertIsNone(images.parse_coords("garbage", 300, 300))

    def test_token_is_base64_json(self):
        import base64
        token = images.captcha_token("abc", 147, 170, 300, 300)
        payload = json.loads(base64.b64decode(token))
        self.assertEqual(payload, {"percentX": 49, "percentY": 56, "id": "abc", "x": 147, "y": 170})
        obj = images.captcha_object("abc", 0, 0, 300, 300)
        self.assertEqual(obj["type"], "rocket-captcha")
        self.assertEqual(obj["id"], "abc")

    def test_percent_bounds(self):
        self.assertEqual(images.percent(300, 300), 100)
        self.assertEqual(images.percent(-5, 300), 0)

class CodexParseTests(IsolatedTest):
    def test_parse_coordinate_and_summary(self):
        answer = codex.parse("x=147,y=170\nUpside-down green dragon.")
        self.assertEqual((answer.x, answer.y), (147, 170))
        self.assertIn("dragon", answer.summary)

    def test_parse_ignores_cli_noise(self):
        output = "\n".join([
            "2026-12-25T10:49:00.665Z ERROR codex_models_manager: timeout",
            "sandbox: danger-full-access",
            "session id: abc",
            "codex",
            "x=243,y=135",
            "It is a gray seal.",
            "tokens used",
            "3,696",
        ])
        answer = codex.parse(output)
        self.assertEqual((answer.x, answer.y), (243, 135))
        self.assertEqual(answer.summary, "It is a gray seal.")

    def test_parse_none_and_failure(self):
        self.assertEqual((codex.parse("none").x, codex.parse("none").y), (0, 0))
        with self.assertRaises(AppError) as caught:
            codex.parse("I cannot help with that.")
        self.assertEqual(caught.exception.exit_code, ExitCode.VERIFICATION)

    def test_missing_binary_message_is_actionable(self):
        with self.assertRaises(AppError) as caught:
            codex.require_binary.__globals__["shutil"].which = lambda name: None
            try:
                codex.require_binary()
            finally:
                import shutil
                shutil.which = __import__("shutil").which
        self.assertEqual(caught.exception.exit_code, ExitCode.CONFIGURATION)
        self.assertIn("codex login", caught.exception.message)

class WithdrawClientTests(IsolatedTest):
    def client(self, responses):
        client = WithdrawClient.__new__(WithdrawClient)
        client.config = Mock(http_timeout=30, user_agent="Fixture/1.0", timezone="UTC")
        client.token = "synthetic"
        client.usage = Mock(logical=Mock(), begin=Mock(return_value=Mock()), finish=Mock(),
                            retry=Mock())
        client.clock = lambda: 0.0
        client.sleep = lambda value: None
        queue = list(responses)

        def request(*args, **kwargs):
            status, body = queue.pop(0)
            return Mock(status=status, body=body)
        client.transport = Mock(request=request)
        return client

    def test_methods_parsing_skips_invalid_rows(self):
        body = json.dumps({"currencies": [
            {"_id": "a", "code": "USDT", "name": "USDT - FaucetPay", "provider": "faucetpay",
             "price": 1.012, "balance": 3.8, "minAmount": 500, "requireMemo": False, "estimatedFee": 0},
            {"_id": "b", "code": "SHIB", "provider": "ccpayment", "minAmount": 500},
            {"no_id": True},
        ]}).encode()
        methods = self.client([(200, body)]).methods()
        self.assertEqual([m.code for m in methods], ["USDT", "SHIB"])
        self.assertEqual(methods[0].min_amount, 500)

    def test_403_reports_verification_exit(self):
        body = json.dumps({"msg": "Invalid captcha", "reload": "captcha"}).encode()
        with self.assertRaises(AppError) as caught:
            self.client([(403, body)]).submit("m", address="a", amount=500, captcha={})
        self.assertEqual(caught.exception.exit_code, ExitCode.VERIFICATION)

    def test_401_reports_authentication(self):
        with self.assertRaises(AppError) as caught:
            self.client([(401, b"{}")]).methods()
        self.assertEqual(caught.exception.exit_code, ExitCode.AUTHENTICATION)
