"""Check the public default action through parsing, wiring, and rendering."""

from contextlib import redirect_stdout
from io import StringIO
import json
import unittest
from unittest.mock import Mock, patch

from vie.cli import main
from vie.core.models import CommandResult


class DispatchTests(unittest.TestCase):
    def test_useragent_without_subcommand_dispatches_show(self) -> None:
        application = Mock()
        application.execute.side_effect = lambda request: CommandResult(
            request.command, data={"action": request.action}
        )
        output = StringIO()
        with patch("vie.bootstrap.create_application", return_value=application):
            with redirect_stdout(output):
                status = main(["useragent", "--json"])
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(output.getvalue())["data"]["action"], "show")
