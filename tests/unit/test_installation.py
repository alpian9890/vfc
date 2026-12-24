"""Actual prefix/state filesystem operations using synthetic ELF, no executable build."""

import json
import os
from pathlib import Path
from unittest.mock import patch

from tests.support import IsolatedTest
from vie.core.errors import AppError
from vie.installation.manager import Installation, digest


class InstallationTests(IsolatedTest):
    def manager(self):
        return Installation(self.paths, self.terminal)

    def installed(self):
        self.prefix = self.directory / "prefix"
        self.source = self.elf()
        with patch.object(Installation, "verify_candidate", return_value="0.1.0.dev0"):
            return self.manager().install(prefix=self.prefix, binary=self.source)

    def test_dry_run_does_not_create_prefix_state_or_execute_candidate(self):
        source = self.elf()
        selected = self.directory / "prefix"
        with patch.object(Installation, "verify_candidate", side_effect=AssertionError("execution forbidden")):
            result = self.manager().install(prefix=selected, binary=source, dry_run=True)
        self.assertTrue(result["dry_run"])
        self.assertFalse(selected.exists())
        self.assertFalse(self.paths.root.exists())

    def test_real_copy_install_reinstall_and_uninstall_keep_config(self):
        result = self.installed()
        target = Path(result["executable"])
        self.assertEqual(digest(target), digest(self.source))
        before = self.paths.config.read_bytes()
        with patch.object(Installation, "verify_candidate", return_value="0.1.0.dev0"):
            self.manager().install(prefix=self.prefix, binary=self.source)
        self.assertEqual(self.paths.config.read_bytes(), before)
        self.manager().uninstall(prefix=self.prefix, yes=True, keep_config=True)
        self.assertFalse(target.exists())
        self.assertTrue(self.paths.config.exists())

    def test_upgrade_failed_publish_restores_old_binary_and_manifest(self):
        result = self.installed()
        target = Path(result["executable"])
        manifest = Path(result["manifest"])
        before = target.read_bytes(), manifest.read_bytes()
        self.elf(self.source, payload=b"changed fixture")
        real_replace = os.replace

        def fail_publish(source, destination):
            if Path(source).name.startswith(".vie-install-") and Path(destination) == target:
                raise OSError("fixture publication failure")
            return real_replace(source, destination)

        with patch.object(Installation, "verify_candidate", return_value="0.2.0"), patch("vie.installation.manager.os.replace", side_effect=fail_publish):
            with self.assertRaises(OSError):
                self.manager().install(prefix=self.prefix, binary=self.source)
        self.assertEqual((target.read_bytes(), manifest.read_bytes()), before)

    def test_foreign_target_and_forged_manifest_are_not_removed(self):
        result = self.installed()
        target = Path(result["executable"])
        target.write_bytes(target.read_bytes() + b"changed outside installer")
        with self.assertRaises(AppError):
            self.manager().uninstall(prefix=self.prefix, yes=True)
        self.assertTrue(self.paths.config.exists())
        record = json.loads(Path(result["manifest"]).read_text())
        record["executable"] = str(self.directory / "victim")
        Path(result["manifest"]).write_text(json.dumps(record))
        with self.assertRaises(AppError):
            self.manager().uninstall(prefix=self.prefix, yes=True)
        self.assertTrue(target.exists())

    def test_uninstall_cancel_and_dry_run_preserve_everything(self):
        result = self.installed()
        self.terminal.agreed = False
        self.assertTrue(self.manager().uninstall(prefix=self.prefix)["cancelled"])
        self.manager().uninstall(prefix=self.prefix, dry_run=True)
        self.assertTrue(Path(result["executable"]).exists())
        self.assertTrue(self.paths.config.exists())

    def test_full_uninstall_and_repeat_are_idempotent(self):
        result = self.installed()
        self.manager().uninstall(prefix=self.prefix, yes=True)
        self.assertFalse(Path(result["executable"]).exists())
        self.assertFalse(self.paths.root.exists())
        self.manager().uninstall(prefix=self.prefix, yes=True)
