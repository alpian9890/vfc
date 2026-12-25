"""Offline tests for the Aviso client and the YouTube views loop (no network)."""

import json
from unittest.mock import Mock, patch

from tests.support import IsolatedTest, SESSION
from vie.adapters.api.aviso import AvisoClient, Identity
from vie.adapters.storage.config import Config, DEFAULT_TOML, parse_config
from vie.core.errors import AppError, ExitCode
from vie.core.models import CommandName, CommandRequest, OutputFormat
from vie.presentation.progress import TaskCountdown, format_progress_bar, format_summary
from vie.services.youtube_views import YoutubeViewTask, YoutubeViews, _task, _token_from_url, _valid_touch_url

class FakeAviso:
    def __init__(self, tasks=None, start=None, timer=None, complete=None):
        self.usage = Mock()
        self.user_agent = "FixtureUA/1.0"
        self.config = Config()
        self.tasks = tasks or []
        self.start_data = start or {"attemptId": 11, "videoId": "vid", "url": "https://example.com/x?token=abc",
                                    "duration": 1, "amount": 18.5}
        self.timer_data = timer or {"status": "good", "verified": True}
        self.complete_data = complete or {"earned": 18.5}
        self.started = []
        self.completed = []
        self.timer_calls = []
        self.counters_calls = 0

    def identify(self, email):
        return Identity(344862, email, "hash")

    def counters(self, email, *, platform=None):
        self.counters_calls += 1
        return {"ads": 3, "like": 0, "sub": 0}

    def available(self, email, *, platform=None):
        return list(self.tasks)

    def start(self, **kwargs):
        self.started.append(kwargs)
        return dict(self.start_data)

    def timer_status(self, attempt_id, *, token, watched):
        self.timer_calls.append((attempt_id, token, watched))
        return dict(self.timer_data)

    def complete(self, attempt_id, *, token):
        self.completed.append((attempt_id, token))
        return dict(self.complete_data)

    def close(self):
        pass

class RecordingTerminal:
    def __init__(self):
        self.messages = []

    def say(self, message):
        self.messages.append(message)

    def interactive(self):
        return False

class AvisoClientContractTests(IsolatedTest):
    def test_config_parses_youtube_section_and_validation(self):
        config = parse_config(DEFAULT_TOML)
        self.assertEqual(config.youtube_delay, 2)
        self.assertTrue(config.youtube_touch)
        self.assertTrue(config.aviso_api_key.startswith("ak_"))
        with self.assertRaises(AppError):
            parse_config(DEFAULT_TOML.replace("delay = 2", "delay = 1000"))
        with self.assertRaises(AppError):
            parse_config(DEFAULT_TOML.replace('aviso_api_key = "ak_', 'aviso_api_key = "xx_'))

    def test_client_rejects_unknown_json_and_signature_errors(self):
        responses = [
            (200, b"not-json"),
        ]
        client = AvisoClient(Config(), environ={})
        try:
            with patch.object(client.transport, "request", side_effect=self._response(responses)):
                with self.assertRaises(AppError) as caught:
                    client.identify("fixture@example.invalid")
            self.assertEqual(caught.exception.exit_code, ExitCode.API_CONTRACT)
        finally:
            client.close()

    def test_client_requires_identity_signature(self):
        client = AvisoClient(Config(), environ={})
        try:
            with patch.object(client.transport, "request",
                              return_value=Mock(status=403, body=json.dumps({"code": "identity_signature_required"}).encode())):
                with self.assertRaises(AppError) as caught:
                    client.start(task_id=1, email="a@b.c", user_id=1, signature="x")
            self.assertEqual(caught.exception.code, "aviso_signature_required")
            self.assertEqual(caught.exception.exit_code, ExitCode.AUTHENTICATION)
        finally:
            client.close()

    def _response(self, values):
        queue = list(values)

        def request(*args, **kwargs):
            status, body = queue.pop(0)
            return Mock(status=status, body=body)
        return request

class YoutubeViewsLoopTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.initialize()
        self.runtime.sessions.save(SESSION)
        self.runtime.terminal = RecordingTerminal()
        self.runtime.api_factory = lambda config: Mock(get=Mock(return_value={"user": {"balance": "10"}}))

    def flow(self, client, output_format=OutputFormat.JSON, **options):
        request = CommandRequest(CommandName.START, None, output_format,
                                 {"youtube_views": True, **options})
        state = {"tick": 1000.0}

        def clock():
            return state["tick"]

        def sleep(seconds):
            state["tick"] += seconds

        return YoutubeViews(request, self.runtime, client=client, signature=lambda: "s" * 64,
                            sleep=sleep, clock=clock)

    def test_json_and_quiet_wait_full_task_duration_before_verification(self):
        from contextlib import redirect_stdout
        from io import StringIO
        for output, quiet in ((OutputFormat.JSON, False), (OutputFormat.TEXT, True)):
            with self.subTest(output=output, quiet=quiet):
                client = FakeAviso(tasks=[{"id": 5, "duration": 1}])
                flow = self.flow(client, output_format=output, quiet=quiet, limit=1, no_touch=True, no_balance=True)
                started = flow.clock()
                original = client.timer_status

                def checked_status(*args, **kwargs):
                    self.assertGreaterEqual(flow.clock() - started, 1)
                    return original(*args, **kwargs)

                client.timer_status = checked_status
                with redirect_stdout(StringIO()):
                    result = flow.run()
                self.assertEqual(result.data['ok'], 1)

    def test_task_usage_is_printed_after_completed_task(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from vie.core.telemetry import NetworkUsage
        client = FakeAviso(tasks=[{"id": 5, "duration": 1}])
        flow = self.flow(client, output_format=OutputFormat.TEXT, limit=1, no_touch=True, no_balance=True)
        client.usage = NetworkUsage(clock=flow.clock)
        original = client.complete

        def complete(*args, **kwargs):
            metric = client.usage.begin('/fixture/complete', 1)
            client.usage.add(metric, sent=100, received=200)
            client.usage.finish(metric)
            return original(*args, **kwargs)

        client.complete = complete
        output = StringIO()
        with redirect_stdout(output):
            flow.run()
        self.assertEqual(output.getvalue().count('[net]'), 1)
        self.assertIn('IN ~200 B OUT ~100 B', output.getvalue())
        self.assertGreater(output.getvalue().index('[net]'), output.getvalue().index('video_id:'))

    def test_dry_run_lists_tasks_without_start(self):
        client = FakeAviso(tasks=[{"id": 1, "amount": 18.5, "duration": 1, "inProgress": False,
                                   "sourceTraffic": "blogspot", "secondsLeft": None}])
        result = self.flow(client, dry_run=True).run()
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(client.started, [])

    def test_limit_completes_tasks_and_reports_summary(self):
        client = FakeAviso(tasks=[{"id": 5, "amount": 18.5, "duration": 1, "inProgress": False,
                                   "sourceTraffic": "blogspot", "secondsLeft": None}])
        result = self.flow(client, limit=1, no_balance=True, no_touch=True).run()
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.data["ok"], 1)
        self.assertEqual(result.data["earned"], 18.5)
        self.assertEqual(client.timer_calls, [(11, "abc", 1)])

    def test_empty_task_list_stops_cleanly(self):
        client = FakeAviso(tasks=[])
        result = self.flow(client, no_balance=True).run()
        self.assertEqual(result.data["total"], 0)
        self.assertEqual(result.exit_code, 0)

    def test_failed_complete_counts_as_failure(self):
        client = FakeAviso(tasks=[{"id": 7, "amount": 20.4, "duration": 1, "inProgress": False,
                                   "sourceTraffic": "blogspot", "secondsLeft": None}])
        client.complete = Mock(side_effect=AppError("aviso_http", "fixture", ExitCode.NETWORK))
        result = self.flow(client, limit=1, no_balance=True, no_touch=True, max_rounds=1).run()
        self.assertEqual(result.data["failed"], 1)
        self.assertEqual(result.exit_code, 0)

class ParserTests(IsolatedTest):
    def test_token_and_touch_url_helpers(self):
        self.assertEqual(_token_from_url("https://x/y?a=1&token=abc&b=2"), "abc")
        self.assertIsNone(_token_from_url(None))
        self.assertTrue(_valid_touch_url("https://playviewvideo.blogspot.com/?x=1"))
        self.assertFalse(_valid_touch_url("https://127.0.0.1/x"))
        self.assertFalse(_valid_touch_url("http://localhost/x"))
        self.assertFalse(_valid_touch_url("ftp://example.com/x"))

    def test_task_parsing_skips_invalid_rows(self):
        self.assertIsNone(_task({"id": "x"}))
        parsed = _task({"id": 9, "amount": "18.5", "duration": 2, "inProgress": True, "secondsLeft": 4})
        self.assertEqual(parsed, YoutubeViewTask(9, 18.5, 2, None, True, 4))

    def test_progress_and_summary_formatting(self):
        self.assertIn("100%", format_progress_bar(10, 10))
        self.assertIn("  50%", format_progress_bar(5, 10))
        summary = format_summary({"ok": 2, "failed": 1, "total": 3, "earned": 37.0,
                                  "balance_before": "10", "balance_after": "47", "duration_s": 65,
                                  "requests": 9, "bytes_in": 2048, "bytes_out": 512})
        self.assertIn("berhasil : 2", summary)
        self.assertIn("+37.0 tokens", summary)
        self.assertIn("1m 5s", summary)

    def test_countdown_non_tty_prints_quarter_steps(self):
        from io import StringIO
        stream = StringIO()
        now = [0.0]
        def sleep(seconds): now[0] += seconds
        with TaskCountdown(4, stream=stream, clock=lambda: now[0]) as countdown:
            countdown.wait(sleep)
        self.assertEqual(stream.getvalue().count("%"), 4)
