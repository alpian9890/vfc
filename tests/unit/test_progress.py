"""Terminal rendering and task deadlines using a controllable monotonic clock."""

from io import StringIO
import os
import re
import unittest
from unittest.mock import patch

from vie.core.telemetry import NetworkUsage
from vie.presentation.progress import HttpProgress, TaskCountdown, fit_line, format_progress_bar, quality_color


class TerminalStream(StringIO):
    def isatty(self):
        return True


class Clock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class ProgressTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {'TERM': 'xterm'}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def test_latency_tiers_and_retry_match_reference(self):
        for elapsed, attempt, code in ((0, 1, 32), (1.99, 1, 32), (2, 1, 33),
                                       (4.99, 1, 33), (5, 1, 31), (0, 2, 31)):
            self.assertEqual(quality_color(elapsed, attempt=attempt), f'\033[{code}m')
            self.assertEqual(quality_color(elapsed, attempt=attempt, bright=True), f'\033[{code + 60}m')

    def progress(self, stream=None):
        clock = Clock()
        usage = NetworkUsage(clock=clock)
        stream = stream if stream is not None else TerminalStream()
        progress = HttpProgress(usage, stream=stream, interval=100)
        self.addCleanup(progress.close)
        usage.observer = progress.event
        return usage, progress, stream, clock

    def test_requests_reuse_transient_line_and_data_appears_only_at_end(self):
        usage, progress, stream, clock = self.progress()
        for path in ('/api/user/me', '/api/user/stats'):
            usage.logical()
            metric = usage.begin(path, 1)
            usage.add(metric, sent=100, received=200)
            clock.now += .3
            with progress._lock:
                progress._paint()
            usage.finish(metric)
        active = stream.getvalue()
        self.assertNotIn('\n', active)
        self.assertNotIn('IN ~', active)
        self.assertNotIn('OUT ~', active)
        self.assertIn('⠋', active)
        self.assertIn('\033[32m', active)
        self.assertTrue(active.endswith('\r\033[2K'))
        progress.close()
        progress.close()
        self.assertEqual(stream.getvalue().count('\n'), 1)
        self.assertIn('[net] 2 req | IN ~400 B OUT ~200 B', stream.getvalue())

    def test_narrow_terminal_long_path_does_not_wrap_and_preserves_timer(self):
        usage, progress, stream, clock = self.progress()
        with patch('vie.presentation.progress.terminal_columns', return_value=32):
            metric = usage.begin('/api/' + 'long-path-' * 20, 1)
            clock.now = 3.2
            with progress._lock:
                progress._paint()
            usage.finish(metric)
        plain = re.sub(r'\033\[[0-9;]*m', '', stream.getvalue())
        for line in plain.split('\r\033[2K'):
            self.assertLessEqual(len(line), 31)
        self.assertIn('3.2s', plain)
        self.assertNotIn('\n', plain)
        self.assertEqual(fit_line('界' * 20, 10), '界' * 4)
        self.assertNotIn('\n', fit_line('path\r\n\033[bad', 30))

    def test_no_color_keeps_inline_animation_without_color_codes(self):
        with patch.dict(os.environ, {'NO_COLOR': ''}):
            usage, progress, stream, _ = self.progress()
            usage.finish(usage.begin('/api/fixture', 1))
            progress.close()
        self.assertIn('\r\033[2K', stream.getvalue())
        self.assertNotRegex(stream.getvalue(), r'\033\[[0-9;]*m')

    def test_redirected_quiet_and_no_spinner_outputs_never_contain_animation(self):
        for stream, options in ((StringIO(), {}), (TerminalStream(), {'animate': False}),
                                (TerminalStream(), {'enabled': False})):
            usage = NetworkUsage()
            progress = HttpProgress(usage, stream=stream, **options)
            usage.observer = progress.event
            usage.finish(usage.begin('/api/fixture', 1))
            self.assertEqual(stream.getvalue(), '')
            progress.close()
            self.assertNotIn('\r', stream.getvalue())
            # An interactive summary may color elapsed time even without animation.
            if options.get('enabled') is False:
                self.assertEqual(stream.getvalue(), '')
            elif not stream.isatty():
                self.assertNotIn('\033', stream.getvalue())

    def test_one_second_bar_has_fractional_frames_and_waits_full_duration(self):
        clock, stream = Clock(), TerminalStream()
        with TaskCountdown(1, stream=stream, clock=clock) as countdown:
            countdown.wait(clock.sleep)
        self.assertAlmostEqual(clock.now, 1)
        self.assertGreaterEqual(len(clock.sleeps), 39)
        self.assertLessEqual(max(clock.sleeps), .025)
        frames = re.findall(r'(\d+)%', stream.getvalue())
        self.assertEqual(frames[0], '0')
        self.assertEqual(frames[-1], '100')
        self.assertGreater(len(set(frames)), 20)
        self.assertNotIn('\n', stream.getvalue())
        self.assertIn(' 25%', format_progress_bar(.25, 1))
        self.assertNotIn('100%', format_progress_bar(.9999, 1))

    def test_disabled_output_and_broken_output_still_wait(self):
        class BrokenStream(TerminalStream):
            def write(self, text):
                raise OSError('fixture closed terminal')
        for enabled, stream in ((False, TerminalStream()), (True, BrokenStream())):
            clock = Clock()
            with TaskCountdown(2, stream=stream, enabled=enabled, clock=clock) as countdown:
                countdown.wait(clock.sleep)
            self.assertGreaterEqual(clock.now, 2)

    def test_deadline_accounts_for_oversleep_and_early_wakeup(self):
        for factor in (.5, 2):
            clock = Clock()
            def sleep(seconds):
                clock.now += seconds * factor
                # Avoid a floating-point tail in the early-wakeup fixture.
                if 0 < 1 - clock.now < 1e-9:
                    clock.now = 1
            with TaskCountdown(1, stream=StringIO(), enabled=False, clock=clock) as countdown:
                countdown.wait(sleep)
            self.assertGreaterEqual(clock.now, 1)

    def test_interrupt_clears_bar_and_propagates(self):
        stream, clock = TerminalStream(), Clock()
        with self.assertRaises(KeyboardInterrupt):
            with TaskCountdown(1, stream=stream, clock=clock) as countdown:
                countdown.wait(lambda seconds: (_ for _ in ()).throw(KeyboardInterrupt()))
        self.assertTrue(stream.getvalue().endswith('\r\033[2K'))
