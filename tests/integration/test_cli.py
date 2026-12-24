"""Exercise source from a different CWD with writes/network/spawn forbidden."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


PROJECT_ROOT = Path(__file__).resolve().parents[2]
_AUDITED_RUNNER = """
import os
import sys

def guard(event, args):
    if event == 'open':
        flags = args[2]
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
            raise AssertionError('CLI attempted to write a file')
    if event in {
        'os.mkdir', 'os.rmdir', 'os.remove', 'os.rename', 'os.chmod',
        'os.chown', 'os.truncate', 'os.symlink', 'os.link', 'os.utime',
        'subprocess.Popen', 'os.fork', 'os.exec', 'os.system',
    } or event.startswith('socket.'):
        raise AssertionError('CLI attempted a forbidden side effect: ' + event)

sys.addaudithook(guard)
from vie.cli import main
try:
    status = main(sys.argv[1:])
except SystemExit as error:
    status = error.code

for name in sys.modules:
    if name.split('.')[0] in {
        'cloakbrowser', 'playwright', 'httpx', 'cryptography', 'tomlkit',
        'nuitka', 'setuptools',
    }:
        raise AssertionError('Optional dependency was imported: ' + name)
raise SystemExit(status)
"""


class CliBoundaryTests(unittest.TestCase):
    def run_cli(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["PYTHONPATH"] = str(PROJECT_ROOT / "src")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        with tempfile.TemporaryDirectory(prefix="vie-source-check-") as working_dir:
            return subprocess.run(
                [sys.executable, "-B", "-c", _AUDITED_RUNNER, *arguments],
                cwd=working_dir,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                encoding="utf-8",
                timeout=10,
                check=False,
            )

    def test_help_and_version_are_offline_read_only_and_sdk_free(self) -> None:
        invocations = [
            ("--help",),
            ("--version",),
            *((name, "--help") for name in (
                "install", "uninstall", "login", "useragent",
                "dashboard", "log", "doctor", "env",
            )),
        ]
        for arguments in invocations:
            with self.subTest(arguments=arguments):
                result = self.run_cli(*arguments)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(result.stdout)
                self.assertEqual(result.stderr, "")

    def test_unsupported_secret_flags_do_not_echo_the_secret(self) -> None:
        secret = "synthetic-secret-must-not-be-printed"
        for arguments in (
            ("login", "--password-google", secret),
            ("login", f"--otp={secret}"),
            ("install", "--license-key", secret),
        ):
            with self.subTest(option=arguments[1].partition("=")[0]):
                result = self.run_cli(*arguments)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertNotIn(secret, result.stdout + result.stderr)
                self.assertIn("Rahasia tidak diterima", result.stderr)
