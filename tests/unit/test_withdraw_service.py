"""Service-level tests for `vie wd` with a fake client (no network)."""

import json
from pathlib import Path
from unittest.mock import Mock

from tests.support import IsolatedTest, SESSION
from vie.adapters.api.withdraw import CaptchaChallenge, WithdrawAddress, WithdrawMethod
from vie.core.errors import AppError, ExitCode
from vie.core.models import CommandName, CommandRequest, OutputFormat
from vie.services.withdraw import Withdraw

def _png() -> bytes:
    from io import BytesIO
    from PIL import Image
    buffer = BytesIO()
    Image.new("RGB", (300, 300), (200, 200, 200)).save(buffer, format="PNG")
    return buffer.getvalue()

PNG = _png()

class FakeWithdrawClient:
    def __init__(self, *, submit_error=None, reject_captcha=0):
        self.submits = []
        self.captcha_calls = 0
        self.submit_error = submit_error
        self.reject_captcha = reject_captcha

    def methods(self):
        return [WithdrawMethod("m1", "USDT", "USDT - FaucetPay", "faucetpay", 1.012, 3.5, 500, False, 0.0),
                WithdrawMethod("m2", "DOGE", "DOGE - FaucetPay", "faucetpay", 0.05, 8.0, 500, False, 0.0)]

    def addresses(self):
        return [WithdrawAddress("a1", "USDT-.com", "trinketrealme@gmail.com", "USDT", True)]

    def history(self):
        return {"totalItems": 1, "items": [{"status": "approved", "amount": 500}]}

    def captcha(self):
        self.captcha_calls += 1
        return CaptchaChallenge(f"cap-{self.captcha_calls}", 300, 300, PNG)

    def submit(self, method_id, *, address, amount, captcha, memo=None, agree_later=False):
        self.submits.append({"method_id": method_id, "address": address, "amount": amount,
                             "captcha": captcha, "memo": memo})
        if self.reject_captcha and len(self.submits) <= self.reject_captcha:
            raise AppError("withdraw_forbidden", "Invalid captcha", ExitCode.VERIFICATION)
        if self.submit_error:
            raise self.submit_error
        return {"msg": "ok"}

    def fee(self, method_id):
        return {"fee": 0}

class WithdrawServiceTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.initialize()
        self.runtime.sessions.save(SESSION)
        self.runtime.api_factory = lambda config: Mock(get=lambda path, session: {"user": {"balance": 2071.3}})
        self.messages = []
        self.runtime.terminal = Mock(interactive=Mock(return_value=False),
                                     say=lambda message: self.messages.append(message),
                                     ask=Mock(return_value="147,170"))

    def flow(self, client, **options):
        base = {"wallet": "usdt", "amount": "max"}
        base.update(options)
        request = CommandRequest(CommandName.WITHDRAW, None, OutputFormat.TEXT, base)
        return Withdraw(request, self.runtime, client=client)

    def test_list_without_wallet_never_submits(self):
        client = FakeWithdrawClient()
        result = self.flow(client, wallet=None).run()
        self.assertEqual({row["code"] for row in result.data["wallets"]}, {"USDT", "DOGE"})
        self.assertEqual(client.submits, [])

    def test_dry_run_never_submits_and_hides_address(self):
        client = FakeWithdrawClient()
        result = self.flow(client, amount="500").run()
        self.assertEqual(client.submits, [])
        self.assertEqual(result.data["amount"], 500)
        self.assertTrue(result.data["address"].startswith("trin"))
        self.assertNotIn("trinketrealme", result.data["address"])

    def test_submit_requires_literal_yes(self):
        client = FakeWithdrawClient()
        with self.assertRaises(AppError) as caught:
            self.flow(client, submit="no").run()
        self.assertEqual(caught.exception.exit_code, ExitCode.USAGE)
        self.assertEqual(client.submits, [])

    def test_manual_captcha_creates_artifacts_and_submits(self):
        client = FakeWithdrawClient()
        self.runtime.terminal.interactive.return_value = True
        self.runtime.terminal.ask.return_value = "147,170"
        result = self.flow(client, submit="yes", amount="500").run()
        self.assertEqual(len(client.submits), 1)
        payload = client.submits[0]["captcha"]
        self.assertEqual(payload["type"], "rocket-captcha")
        self.assertEqual(payload["id"], "cap-1")
        artifact = Path(result.data["artifact"])
        self.assertTrue(artifact.exists())
        metadata = json.loads(artifact.read_text())
        self.assertEqual(metadata["coords"], {"x": 147, "y": 170})
        self.assertTrue(metadata["submitted"])
        self.assertFalse(any("Bearer" in message or "rocket-captcha" in message for message in self.messages))

    def test_manual_non_interactive_requires_coords(self):
        client = FakeWithdrawClient()
        with self.assertRaises(AppError) as caught:
            self.flow(client, submit="yes").run()
        self.assertEqual(caught.exception.code, "captcha_manual_required")
        self.assertEqual(client.submits, [])

    def test_captcha_coords_flag_skips_prompt(self):
        client = FakeWithdrawClient()
        self.flow(client, submit="yes", captcha_coords="10,20").run()
        self.assertEqual(client.submits[0]["captcha"]["id"], "cap-1")
        self.runtime.terminal.ask.assert_not_called()

    def test_solver_codex_uses_injected_solver(self):
        from vie.adapters.captcha.codex import CodexAnswer
        calls = []
        client = FakeWithdrawClient()
        flow = self.flow(client, submit="yes", solver="codex")
        flow.solver = lambda path: (calls.append(path), CodexAnswer(244, 140, "dolphin", "x=244,y=140"))[1]
        result = flow.run()
        self.assertEqual(calls and calls[0].name.endswith("-sheet.jpg"), True)
        self.assertEqual(client.submits[0]["captcha"]["id"], "cap-1")
        self.assertEqual(result.data["status"], "submitted")

    def test_retry_on_captcha_rejection(self):
        client = FakeWithdrawClient(reject_captcha=1)
        self.flow(client, submit="yes", captcha_coords="10,20").run()
        self.assertEqual(len(client.submits), 2)
        self.assertEqual(client.captcha_calls, 2)

    def test_gives_up_after_three_captcha_rejections(self):
        client = FakeWithdrawClient(reject_captcha=5)
        with self.assertRaises(AppError) as caught:
            self.flow(client, submit="yes", captcha_coords="10,20").run()
        self.assertEqual(caught.exception.code, "captcha_failed")
        self.assertEqual(len(client.submits), 3)
