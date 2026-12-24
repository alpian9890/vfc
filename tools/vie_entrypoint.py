"""Installed-package entry point used by the GitHub Actions native compiler."""

from vie.cli import main
from vie.adapters.storage.runtime_cache import maintain_runtime_cache

if __name__ == "__main__":
    maintain_runtime_cache()
    raise SystemExit(main())
