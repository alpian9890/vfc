"""Cache retention is bounded, owner-scoped and respects active build leases."""

import fcntl
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tests.support import IsolatedTest
from vie.adapters.storage.runtime_cache import maintain_cache


class RuntimeCacheTests(IsolatedTest):
    def cache(self, number):
        root = self.directory / ".cache/viefaucet/runtime"
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        key = f"0.1.0.dev{number}-{'a' * 40}-arm64"
        directory = root / key
        directory.mkdir(mode=0o700)
        marker = directory / ".vie-runtime.json"
        marker.write_text(json.dumps({"schema_version":1,"key":key}))
        marker.chmod(0o600)
        lease = directory / ".use.lock"
        lease.touch(mode=0o600)
        (directory / "fixture").write_text("owned runtime payload fixture")
        os.utime(directory, ns=(number * 1000000,number * 1000000))
        return directory

    def run_cache(self, current):
        with patch("vie.adapters.storage.runtime_cache.pwd.getpwuid", return_value=SimpleNamespace(pw_dir=str(self.directory))):
            maintain_cache(current)

    def test_keeps_current_and_one_rollback_build(self):
        old, rollback, current = [self.cache(number) for number in (1,2,3)]
        self.run_cache(current)
        self.assertFalse(old.exists())
        self.assertTrue(rollback.is_dir())
        self.assertTrue(current.is_dir())

    def test_active_old_build_is_not_removed(self):
        old, rollback, current = [self.cache(number) for number in (1,2,3)]
        descriptor = os.open(old / ".use.lock",os.O_RDWR|os.O_CREAT,0o600)
        try:
            fcntl.flock(descriptor,fcntl.LOCK_SH)
            self.run_cache(current)
            self.assertTrue(old.is_dir())
        finally:
            os.close(descriptor)
        self.run_cache(current)
        self.assertFalse(old.exists())

    def test_unmanaged_directories_and_symlinks_are_preserved(self):
        current = self.cache(3)
        other = current.parent / "user-data"
        other.mkdir()
        outside = self.directory / "outside"
        outside.mkdir()
        content = outside / "keep.txt"
        content.write_text("user data")
        (current.parent / f"0.1.0.dev1-{'b'*40}-arm64").symlink_to(outside, target_is_directory=True)
        self.run_cache(current)
        self.assertEqual(content.read_text(),"user data")
        self.assertTrue(other.is_dir())

    def test_first_marker_is_private_and_stable(self):
        current = self.cache(1)
        marker = current / ".vie-runtime.json"
        marker.unlink()
        self.run_cache(current)
        before = marker.stat().st_mtime_ns
        self.run_cache(current)
        self.assertEqual(marker.stat().st_mtime_ns,before)
        self.assertEqual(marker.stat().st_mode & 0o777,0o600)

    def test_writable_cache_root_is_rejected(self):
        current = self.cache(1)
        current.parent.chmod(0o777)
        with self.assertRaises(OSError):
            self.run_cache(current)

    def test_foreign_path_is_not_managed(self):
        other = self.directory / "somewhere"
        other.mkdir()
        self.run_cache(other)
        self.assertEqual(list(other.iterdir()),[])
