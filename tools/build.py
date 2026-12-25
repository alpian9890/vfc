"""Native packaging in GitHub Actions only. Never downloads a browser."""

import argparse
from datetime import datetime, timezone
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import urllib.request


ROOT = Path(__file__).resolve().parent.parent
ARCH = "amd64" if os.environ.get("VIE_BUILD_ARCH") == "amd64" else "arm64"
BUILD = ROOT / "build" / ARCH
DIST = ROOT / "dist"
NAME = f"vie-{ARCH}"


def checksum(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def compile_binary(mode):
    BUILD.mkdir(parents=True, exist_ok=True)
    # Nuitka collects Node as a nested executable, rather than a Python shared
    # library. Give it a relocatable search path to the payload's root, where
    # Nuitka places libatomic and the other collected native dependencies.
    node = Path(metadata.distribution("playwright").locate_file("playwright/driver/node"))
    subprocess.run(["patchelf", "--set-rpath", "$ORIGIN/../..", str(node)], check=True)
    options = [
        sys.executable, "-m", "nuitka", f"--mode={mode}",
        f"--output-dir={BUILD}", f"--output-filename={NAME}",
        "--include-package=vie", "--include-package=cloakbrowser",
        "--include-package=playwright", "--include-package-data=cloakbrowser",
        "--include-package=PIL",
        "--include-package-data=certifi", "--playwright-include-browser=none",
        f"--user-package-configuration-file={ROOT / 'tools' / 'nuitka-package.config.yml'}",
        "--assume-yes-for-downloads", "--lto=no", "--jobs=4", "--clang",
        f"--report={BUILD / ('report-' + mode + '.xml')}",
    ]
    if mode == "onefile":
        from patch_nuitka_cache import apply_cache_guard
        from vie import __version__
        apply_cache_guard()
        key = f"{__version__}-{os.environ['GITHUB_SHA']}-{ARCH}"
        options.extend(["--onefile-cache-mode=cached", f"--onefile-tempdir-spec={{HOME}}/.cache/viefaucet/runtime/{key}"])
    for name in ("tomlkit", "cloakbrowser", "playwright", "httpx", "cryptography", "pillow"):
        options.append(f"--include-distribution-metadata={name}")
    options.append(str(ROOT / "tools" / "vie_entrypoint.py"))
    subprocess.run(options, check=True, cwd=ROOT)
    copied_node = BUILD / "vie_entrypoint.dist" / "playwright" / "driver" / "node"
    subprocess.run(["patchelf", "--print-rpath", str(copied_node)], check=True)


def collect_notices(target):
    """Preserve installed license files, plus driver/CPython/compiler notices."""
    target.mkdir()
    inventory = []
    for distribution in sorted(metadata.distributions(), key=lambda d: d.metadata["Name"].lower()):
        name = distribution.metadata["Name"]
        if name == "viefaucet-cli":
            continue
        record = {"name": name, "version": distribution.version, "license_files": []}
        for item in distribution.files or []:
            if not any(part.upper().startswith(("LICENSE", "LICENCE", "NOTICE", "COPYING", "THIRDPARTYNOTICES")) for part in item.parts):
                continue
            source = Path(distribution.locate_file(item))
            if not source.is_file() or ".." in item.parts:
                continue
            destination = target / name / str(item)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
            record["license_files"].append(str(destination.relative_to(target)))
        inventory.append(record)
    # The Node executable has its own third-party inventory in this directory.
    playwright = metadata.distribution("playwright")
    driver = Path(playwright.locate_file("playwright/driver"))
    for source in driver.rglob("*"):
        if source.is_file() and any(word in source.name.lower() for word in ("license", "notice", "copying")):
            destination = target / "playwright-driver" / source.relative_to(driver)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
    references = {
        "CPython-LICENSE.txt": f"https://raw.githubusercontent.com/python/cpython/v{platform.python_version()}/LICENSE",
        "Nuitka-LICENSE-RUNTIME.txt": f"https://raw.githubusercontent.com/Nuitka/Nuitka/{metadata.version('Nuitka')}/LICENSE-RUNTIME.txt",
    }
    for filename, url in references.items():
        with urllib.request.urlopen(url, timeout=60) as response:
            (target / filename).write_bytes(response.read())
    # System runtime libraries that the native compiler may place in the payload.
    for name in ("libgcc-s1", "libatomic1", "libstdc++6", "libc6", "zlib1g", "libssl3t64", "libffi8", "libbz2-1.0", "liblzma5", "libsqlite3-0", "libuuid1", "libexpat1", "libreadline8t64", "libtinfo6"):
        source = Path("/usr/share/doc") / name / "copyright"
        if source.is_file():
            shutil.copyfile(source, target / (name + "-copyright.txt"))
    (target / "inventory.json").write_text(json.dumps(inventory, indent=2) + "\n")


def package():
    from vie import __version__
    from vie.core.useragents import DEFAULT_USER_AGENT, CHROME_ANDROID_STABLE, CHROME_STABLE_CHECKED_AT

    DIST.mkdir(exist_ok=True)
    payload = DIST / f"vie-linux-{ARCH}"
    payload.mkdir()
    binary = payload / NAME
    shutil.copyfile(BUILD / NAME, binary)
    binary.chmod(0o755)
    (payload / (NAME + ".sha256")).write_text(f"{checksum(binary)}  {NAME}\n")
    dependencies = {d.metadata["Name"]: d.version for d in metadata.distributions()}
    info = {
        "app_version": __version__, "commit_sha": os.environ["GITHUB_SHA"],
        "ref": os.environ["GITHUB_REF"], "run_id": os.environ["GITHUB_RUN_ID"],
        "run_url": f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}",
        "built_at": datetime.now(timezone.utc).isoformat(),
        "os": platform.platform(), "architecture": platform.machine(),
        "python": platform.python_version(), "nuitka": metadata.version("Nuitka"),
        "compiler": subprocess.check_output(["clang", "--version"], text=True).splitlines()[0],
        "dependencies": dependencies,
        "requirement_hashes": {str(p.relative_to(ROOT)): checksum(p) for p in sorted((ROOT / "requirements").glob("*.lock"))},
        "binary_size": binary.stat().st_size, "binary_sha256": checksum(binary),
        "default_user_agent": DEFAULT_USER_AGENT, "chrome_android_stable": CHROME_ANDROID_STABLE,
        "chrome_stable_checked_at": CHROME_STABLE_CHECKED_AT,
        "smoke_tests": ["standalone", "onefile", "runtime_cache_security_and_concurrency", "minimal_ubuntu_without_python_node", "local_sdk_driver", "self_install_uninstall"],
        "browser_bundled": False, "production_login_tested": False,
        "runtime_cache": {"mode": "cached", "private": True, "retained_builds": 2, "native_guard": True},
    }
    (payload / f"build-info-{ARCH}.json").write_text(json.dumps(info, indent=2, sort_keys=True) + "\n")
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        shutil.copyfile(ROOT / name, payload / name)
    collect_notices(payload / "licenses")
    with tarfile.open(DIST / f"vie-linux-{ARCH}.tar.gz", "w:gz") as archive:
        archive.add(payload, arcname=payload.name)
    print(json.dumps({"binary_bytes": binary.stat().st_size, "sha256": checksum(binary)}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("standalone", "onefile", "package"))
    args = parser.parse_args()
    if os.environ.get("GITHUB_ACTIONS") != "true":
        parser.error("Build/packaging hanya dijalankan di GitHub Actions; lokal untuk edit dan test source.")
    native = {"amd64": {"x86_64", "amd64"}, "arm64": {"arm64", "aarch64"}}[ARCH]
    if platform.system() != "Linux" or platform.machine().lower() not in native:
        parser.error(f"Workflow ini memerlukan runner Linux {ARCH} native.")
    if args.stage == "package":
        package()
    else:
        compile_binary(args.stage)


if __name__ == "__main__":
    main()
