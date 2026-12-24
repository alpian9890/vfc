"""A terminal that cannot disable echo must not fall back to reading secrets."""

import getpass
import unittest
from unittest.mock import patch

from vie.core.errors import AppError, ExitCode
from vie.presentation.prompts import Terminal


class PromptTests(unittest.TestCase):
    def test_secret_prompt_fails_closed_if_echo_cannot_be_disabled(self):
        terminal = Terminal()
        with patch.object(terminal, "interactive", return_value=True), patch("getpass.getpass", side_effect=getpass.GetPassWarning("fixture")):
            with self.assertRaises(AppError) as error:
                terminal.ask("OTP: ", secret=True, verification=True)
        self.assertEqual(error.exception.code, "secure_input_unavailable")
        self.assertEqual(error.exception.exit_code, ExitCode.VERIFICATION)
