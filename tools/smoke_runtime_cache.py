"""Native CI checks of cache reuse and bootstrap ownership before Python starts."""

import json
import os
from pathlib import Path
import pwd
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

from vie import __version__


def main():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("Cache smoke runs only on disposable GitHub runners")
    binary = Path(sys.argv[1]).resolve(strict=True)
    root = Path(pwd.getpwuid(os.geteuid()).pw_dir) / ".cache/viefaucet/runtime"
    arch = "amd64" if os.environ.get("VIE_BUILD_ARCH") == "amd64" else "arm64"
    current = root / f"{__version__}-{os.environ['GITHUB_SHA']}-{arch}"

    def run(expected=0):
        started = time.perf_counter()
        process = subprocess.run([str(binary),"--version"], capture_output=True, text=True, timeout=60)
        if process.returncode != expected:
            raise RuntimeError(f"Cache smoke exit {process.returncode}, expected {expected}: {process.stderr}")
        return time.perf_counter() - started

    run()
    marker = current / ".vie-runtime.json"
    assert json.loads(marker.read_text())["key"] == current.name
    assert marker.stat().st_mode & 0o777 == 0o600
    node = current / "playwright/driver/node"
    before = (node.stat().st_ino,node.stat().st_mtime_ns)
    warm = [run() for _ in range(3)]
    assert before == (node.stat().st_ino,node.stat().st_mtime_ns)
    assert current.stat().st_mode & 0o777 == 0o700
    assert node.stat().st_mode & 0o022 == 0
    try:
        current.chmod(0o777)
        run(expected=14)
    finally:
        current.chmod(0o700)
    with tempfile.TemporaryDirectory(prefix="vie-cache-smoke-") as directory:
        backup = current.with_name("cache-smoke-backup")
        current.rename(backup)
        try:
            current.symlink_to(directory,target_is_directory=True)
            run(expected=14)
            assert list(Path(directory).iterdir()) == []
        finally:
            current.unlink()
            backup.rename(current)
    # All children have exited. Rebuild this disposable cache concurrently.
    shutil.rmtree(current)
    processes = [subprocess.Popen([str(binary),"--version"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
    for process in processes:
        out, err = process.communicate(timeout=90)
        assert process.returncode == 0, err
        assert out.strip() == "vie " + __version__
    print(json.dumps({"runtime_cache":"PASS", "warm_startup_median_s":round(statistics.median(warm),4),
                      "checks":["reused_payload", "private_modes", "writable_path_rejected", "symlink_rejected", "concurrent_cold_start"]}))


if __name__ == "__main__":
    main()
