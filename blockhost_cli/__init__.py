from __future__ import annotations

import warnings
from importlib.metadata import PackageNotFoundError, version as _package_version

warnings.filterwarnings(
    "ignore",
    message=r".*Core Pydantic V1 functionality isn't compatible with Python 3\.14 or greater.*",
)

warnings.filterwarnings(
    "ignore",
    message=r".*Pydantic serializer warnings.*",
)

try:
    # Single source of truth is pyproject.toml (installed package metadata).
    __version__ = _package_version("blockhost-cli")
except PackageNotFoundError:  # running from a source checkout without install
    __version__ = "0.0.0.dev0"
