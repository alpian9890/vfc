"""Public output must not automatically serialize private state or causes."""

import json
import unittest

from vie.core.errors import AppError, ExitCode
from vie.core.models import CommandName, CommandRequest, CommandResult, Session, UserIdentity
from vie.presentation.json import render_error, render_result
from vie.presentation.text import render_error as render_text_error


class PublicOutputTests(unittest.TestCase):
    def test_error_only_exposes_the_public_message(self) -> None:
        secret = "synthetic-internal-token"
        error = AppError("authentication_failed", "Login ditolak.", ExitCode.AUTHENTICATION)
        error.__cause__ = RuntimeError(secret)
        output = render_error(CommandName.LOGIN, error)
        payload = json.loads(output)
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["status"], "error")
        self.assertEqual(payload["error"]["code"], "authentication_failed")
        self.assertNotIn(secret, output + render_text_error(error))

    def test_private_state_is_not_automatically_json_serialized(self) -> None:
        secret = "synthetic-private-access-token"
        session = Session(secret, UserIdentity("test-user-id"))
        self.assertNotIn(secret, repr(session))
        result = CommandResult(CommandName.DASHBOARD, data={"session": session})
        with self.assertRaises(TypeError):
            render_result(result)

    def test_request_does_not_expose_or_retain_mutable_options(self) -> None:
        secret = "synthetic-sensitive-option"
        options = {"value": secret}
        request = CommandRequest(CommandName.USERAGENT, action="set", options=options)
        options["value"] = "modified"
        self.assertEqual(request.options["value"], secret)
        self.assertNotIn(secret, repr(request))
