"""Installed-package entry point used by the GitHub Actions native compiler."""

from vie.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
