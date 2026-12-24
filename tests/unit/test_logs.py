"""Retention, cross-process coordination, redaction, and rotation-follow tests."""

from dataclasses import replace
import multiprocessing
import os
from pathlib import Path
import threading
from contextlib import redirect_stderr
from io import StringIO
from unittest.mock import patch

from tests.support import IsolatedTest
from vie.adapters.storage.config import Config
from vie.adapters.storage.files import ensure_dir
from vie.observability.logs import SafeLogger, log_records, _tail_file, redact


def write_events(paths, config):
    logger = SafeLogger(paths, config)
    for index in range(25):
        logger.event("INFO", "fixture", f"bounded event {index} " + "x" * 60)


class LogTests(IsolatedTest):
    def test_logging_failure_warns_once_without_failing_command(self):
        output = StringIO()
        logger = SafeLogger(self.paths, Config())
        with patch("vie.observability.logs.file_lock", side_effect=PermissionError), redirect_stderr(output):
            logger.event("INFO", "fixture", "first")
            logger.event("INFO", "fixture", "second")
        self.assertEqual(output.getvalue().count("log tidak dapat ditulis"), 1)

    def test_secret_and_terminal_control_redaction(self):
        value = redact('token="synthetic" password=hidden Bearer fixture\x1b[31m\u202e')
        self.assertNotIn("synthetic", value)
        self.assertNotIn("hidden", value)
        self.assertNotIn("fixture", value)
        self.assertNotIn("\x1b", value)
        self.assertNotIn("\u202e", value)

    def test_follow_snapshot_does_not_duplicate_concurrent_append(self):
        logger = SafeLogger(self.paths, Config())
        logger.event("INFO", "fixture", "before snapshot")
        appended = False

        def append_during_initial_read(*args, **kwargs):
            nonlocal appended
            if not appended:
                logger.event("INFO", "fixture", "during snapshot")
                appended = True
            return _tail_file(*args, **kwargs)

        reader = log_records(self.paths, 2, follow=True)
        self.addCleanup(reader.close)
        with patch("vie.observability.logs._tail_file", side_effect=append_during_initial_read):
            self.assertIn("before snapshot", next(reader)["line"])
            self.assertIn("during snapshot", next(reader)["line"])
        timer = threading.Timer(0.05, logger.event, args=("INFO", "fixture", "after snapshot"))
        timer.start()
        self.addCleanup(timer.join, 2)
        self.assertIn("after snapshot", next(reader)["line"])

    def test_tail_spans_archives_in_chronological_order_and_redacts(self):
        self.paths.ensure()
        ensure_dir(self.paths.logs, self.paths.user.uid, self.paths.user.gid)
        for name, text in (("vie.log.2", "a1\na2\n"), ("vie.log.1", "b1\nb2\n"), ("vie.log", "c1\nBearer synthetic-secret\n")):
            path = self.paths.logs / name
            path.write_text(text)
            path.chmod(0o600)
        before = {p.name: p.stat().st_mtime_ns for p in self.paths.logs.iterdir()}
        rows = list(log_records(self.paths, 5))
        self.assertEqual([row["line"] for row in rows], ["a2", "b1", "b2", "c1", "Bearer ***"])
        self.assertEqual(before, {p.name: p.stat().st_mtime_ns for p in self.paths.logs.iterdir()})

    def test_follow_reopens_rotated_file_without_replaying_old_lines(self):
        logger = SafeLogger(self.paths, Config())
        logger.event("INFO", "fixture", "first")
        reader = log_records(self.paths, 1, follow=True)
        self.addCleanup(reader.close)
        self.assertIn("first", next(reader)["line"])
        active = self.paths.logs / "vie.log"
        os.replace(active, active.with_name("vie.log.1"))
        logger.event("INFO", "fixture", "second")
        self.assertIn("second", next(reader)["line"])

    def test_multiple_processes_rotate_under_quota(self):
        self.paths.ensure()
        ensure_dir(self.paths.logs, self.paths.user.uid, self.paths.user.gid)
        config = replace(Config(), file_max_bytes=1024, backup_count=3, total_max_bytes=4096)
        context = multiprocessing.get_context("fork")
        children = [context.Process(target=write_events, args=(self.paths, config)) for _ in range(3)]
        for child in children:
            child.start()
        for child in children:
            child.join(10)
            self.assertEqual(child.exitcode, 0)
        files = list(self.paths.logs.glob("vie.log*"))
        self.assertLessEqual(sum(p.stat().st_size for p in files), config.total_max_bytes)
        self.assertTrue(files)
        for path in files:
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
