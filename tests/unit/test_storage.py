"""Preservation, private permissions, parsing, and write-failure regressions."""

from dataclasses import replace
import json
import os
import multiprocessing
import stat
import tomllib
from unittest.mock import patch

from tests.support import IsolatedTest, SESSION
from vie.adapters.storage.config import ConfigStore, parse_config, DEFAULT_TOML
from vie.adapters.storage.environment import Environment, parse_env
from vie.adapters.storage.files import atomic_write, file_lock, owner_permissions
from vie.adapters.storage.session import JsonSessionStore
from vie.core.errors import AppError


def check_owner_rights(connection, forbidden):
    denied = False
    try:
        with owner_permissions(65534, 65534):
            try:
                forbidden.write_text("must not be written")
            except PermissionError:
                denied = True
            raise RuntimeError("fixture body failure")
    except RuntimeError:
        connection.send(("checked", denied, os.geteuid()))
    except (PermissionError, AppError):
        connection.send(("unsupported", False, os.geteuid()))
    finally:
        connection.close()


class StorageTests(IsolatedTest):
    def test_sudo_state_operations_drop_rights_and_restore_on_failure(self):
        if os.geteuid() != 0:
            self.skipTest("requires root in an isolated child")
        context = multiprocessing.get_context("fork")
        receiver, sender = context.Pipe(duplex=False)
        forbidden = self.directory / "root-owned-target"
        child = context.Process(target=check_owner_rights, args=(sender, forbidden))
        child.start()
        sender.close()
        try:
            self.assertTrue(receiver.poll(5), "owner-rights child did not finish")
            result, denied, restored = receiver.recv()
            child.join(5)
            self.assertEqual(child.exitcode, 0)
            self.assertEqual(restored, 0)
            if result == "unsupported":
                self.skipTest("kernel does not grant UID switching")
            self.assertTrue(denied)
            self.assertFalse(forbidden.exists())
        finally:
            receiver.close()
            if child.is_alive():
                child.terminate()
                child.join(5)

    def test_default_reads_do_not_create_state(self):
        self.assertEqual(ConfigStore(self.paths).load().user_agent, "auto")
        self.assertIsNone(JsonSessionStore(self.paths).load())
        self.assertFalse(self.paths.root.exists())

    def test_config_update_preserves_comments_and_unknown_types(self):
        self.initialize()
        with self.paths.config.open("a") as handle:
            handle.write('\n# keep this comment\n[custom]\narray = [1, 2]\ndate = 2026-12-24\n')
        ConfigStore(self.paths).set_user_agent("Fixture/2.0")
        text = self.paths.config.read_text()
        parsed = tomllib.loads(text)
        self.assertIn("# keep this comment", text)
        self.assertEqual(parsed["custom"]["array"], [1, 2])
        self.assertEqual(str(parsed["custom"]["date"]), "2026-12-24")
        self.assertEqual(parsed["user_agent"], "Fixture/2.0")
        self.assertEqual(stat.S_IMODE(self.paths.config.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.paths.root.stat().st_mode), 0o700)

    def test_invalid_and_future_config_are_not_overwritten(self):
        self.initialize()
        for content in ('schema_version = 2\n', 'schema_version = 1\n[broken\n'):
            self.paths.config.write_text(content)
            with self.assertRaises(AppError):
                ConfigStore(self.paths).set_user_agent("Fixture/3.0")
            self.assertEqual(self.paths.config.read_text(), content)

    def test_config_symlink_is_not_followed(self):
        self.paths.ensure()
        outside = self.directory / "outside"
        outside.write_text("untouched")
        self.paths.config.symlink_to(outside)
        with self.assertRaises(AppError):
            ConfigStore(self.paths).set_user_agent("Fixture/2.0")
        self.assertEqual(outside.read_text(), "untouched")

    def test_insecure_secret_file_is_rejected(self):
        self.initialize()
        self.paths.env.write_text("CLOAKBROWSER_LICENSE_KEY=synthetic-secret\n")
        self.paths.env.chmod(0o644)
        with self.assertRaises(AppError):
            Environment(self.paths, {})

    def test_environment_empty_precedence_masking_and_no_shell_execution(self):
        self.initialize()
        marker = self.directory / "must-not-be-created"
        raw = f'CLOAKBROWSER_LICENSE_KEY="synthetic-file-secret"\nVIE_OTHER="$(touch {marker})"\n'
        self.paths.env.write_text(raw)
        self.paths.env.chmod(0o600)
        env = Environment(self.paths, {"CLOAKBROWSER_LICENSE_KEY": ""})
        self.assertEqual(env.get("CLOAKBROWSER_LICENSE_KEY").source, "shell")
        self.assertEqual(env.get("CLOAKBROWSER_LICENSE_KEY").value, "")
        output = json.dumps(env.public())
        self.assertNotIn("synthetic-file-secret", output)
        self.assertNotIn("touch", output)
        self.assertFalse(marker.exists())
        with self.assertRaises(AppError):
            parse_env("VIE_A=1\nVIE_A=2")

    def test_session_failed_replace_preserves_old_session(self):
        self.initialize()
        store = JsonSessionStore(self.paths)
        store.save(SESSION)
        previous = self.paths.session.read_bytes()
        with patch("vie.adapters.storage.files.os.replace", side_effect=OSError("fixture disk error")):
            with self.assertRaises(OSError):
                store.save(replace(SESSION, access_token="another-synthetic-token"))
        self.assertEqual(self.paths.session.read_bytes(), previous)
        self.assertEqual(store.load(), SESSION)
        self.assertFalse(list(self.paths.root.glob(".session.json-*")))

    def test_session_future_schema_is_not_overwritten(self):
        self.initialize()
        self.paths.session.write_text('{"schema_version": 999}')
        self.paths.session.chmod(0o600)
        with self.assertRaises(AppError):
            JsonSessionStore(self.paths).save(SESSION)
        self.assertIn("999", self.paths.session.read_text())

    def test_boolean_numeric_and_invalid_timezone_config_rejected(self):
        for content in (DEFAULT_TOML.replace("timeout = 30", "timeout = true"),
                        DEFAULT_TOML.replace('timezone = ""', 'timezone = "Not/AZone"'),
                        DEFAULT_TOML.replace('user_agent = "auto"', 'user_agent = "bad\\nheader"')):
            with self.assertRaises(AppError):
                parse_config(content)
