"""Offline checks of a compiled executable; run on disposable GitHub runners."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

from vie import __version__
from vie.core.useragents import DEFAULT_USER_AGENT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--standalone", action="store_true")
    args = parser.parse_args()
    if os.environ.get("GITHUB_ACTIONS") != "true":
        parser.error("Smoke install hanya pada environment CI sementara.")
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="vie-smoke-") as directory:
        prefix = Path(directory) / "prefix"

        def run(*arguments, expected=0, executable=binary):
            process = subprocess.run([str(executable), *arguments], cwd=directory, text=True,
                                     capture_output=True, stdin=subprocess.DEVNULL, timeout=120)
            if process.returncode != expected:
                raise RuntimeError(f"Smoke {arguments!r}: exit {process.returncode}\n{process.stdout}\n{process.stderr}")
            return process.stdout

        assert run("--version").strip() == f"vie {__version__}"
        for command in ("install", "uninstall", "login", "useragent", "dashboard", "log", "doctor", "env"):
            assert "usage:" in run(command, "--help")
        assert json.loads(run("env", "--json"))["command"] == "env"
        ua = json.loads(run("useragent", "--json"))["data"]
        assert ua["effective"] == ua["browser_user_agent"] == DEFAULT_USER_AGENT
        if args.standalone:
            # A standalone directory has adjacent libraries; copying only its
            # inner executable is intentionally not the distribution contract.
            run("useragent", "reset")
            report = json.loads(run("doctor", "--check-driver", "--json"))
            checks = {item["name"]: item for item in report["data"]["checks"]}
            for name in ("tomlkit", "cloakbrowser", "playwright", "driver", "driver_runtime"):
                assert checks[name]["status"] == "OK", (name, checks[name])
            print("PASS: standalone commands, dependency metadata and local SDK/Node driver")
            return
        run("install", "--prefix", str(prefix), "--dry-run")
        assert not prefix.exists()
        run("install", "--prefix", str(prefix), "--no-env")
        installed = prefix / "bin" / "vie"
        assert run("--version", executable=installed).strip() == f"vie {__version__}"
        with binary.open("rb") as source, installed.open("rb") as target:
            assert hashlib.file_digest(source, "sha256").digest() == hashlib.file_digest(target, "sha256").digest()
        report = json.loads(run("doctor", "--check-driver", "--json", executable=installed))
        checks = {item["name"]: item for item in report["data"]["checks"]}
        for name in ("tomlkit", "cloakbrowser", "playwright", "driver", "driver_runtime", "manifest"):
            assert checks[name]["status"] == "OK", (name, checks[name])
        run("useragent", "set", "Vie-CI/1", executable=installed)
        assert json.loads(run("useragent", "--json", executable=installed))["data"]["effective"] == "Vie-CI/1"
        assert json.loads(run("useragent", "--json", executable=installed))["data"]["browser_user_agent"] == "Vie-CI/1"
        run("useragent", "reset", executable=installed)
        error = json.loads(run("dashboard", "--json", executable=installed, expected=11))
        assert error["error"]["code"] == "login_required"
        run("log", "--lines", "10", "--json", executable=installed)
        run("uninstall", "--prefix", str(prefix), "--dry-run", "--keep-config", executable=installed)
        run("uninstall", "--prefix", str(prefix), "--yes", executable=installed)
        assert not installed.exists()
    print("PASS: different cwd, commands, SDK/Node driver, metadata, self-install, JSON, uninstall")


if __name__ == "__main__":
    main()
