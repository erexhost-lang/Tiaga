"""Best-effort update check against PyPI.

Checks at most once every 24h (cached in the CLI config dir), prints a single
one-line notice, and never raises: any failure (offline, timeout, bad cache)
is silently ignored so the CLI keeps working.
"""

from __future__ import annotations

import json
import os
import sys
import time

import httpx
from rich.console import Console

from blockhost_cli import __version__
from blockhost_cli.cloud.config import AUTH_DIR

_CACHE_FILE = AUTH_DIR / "update_check.json"
_CACHE_TTL_SECONDS = 24 * 60 * 60
_PYPI_URL = "https://pypi.org/pypi/blockhost-cli/json"
UPGRADE_HINT = "pipx upgrade blockhost-cli"


def _parse_version(value: str) -> tuple[int, ...]:
    parts: list[int] = []
    for piece in value.split("."):
        digits = "".join(ch for ch in piece if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def _is_newer(latest: str, current: str) -> bool:
    try:
        return _parse_version(latest) > _parse_version(current)
    except Exception:
        return False


def _read_cache() -> dict | None:
    try:
        return json.loads(_CACHE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return None


def _write_cache(latest_version: str) -> None:
    try:
        AUTH_DIR.mkdir(parents=True, exist_ok=True)
        _CACHE_FILE.write_text(
            json.dumps({"checked_at": time.time(), "latest": latest_version}),
            encoding="utf-8",
        )
    except Exception:
        pass


def check_for_update() -> str | None:
    """Return the newest PyPI version if it is newer than the installed one."""
    try:
        cache = _read_cache()
        if cache and time.time() - cache.get("checked_at", 0) < _CACHE_TTL_SECONDS:
            latest = cache.get("latest", "")
            return latest if _is_newer(latest, __version__) else None

        with httpx.Client(timeout=2.0) as client:
            resp = client.get(_PYPI_URL)
        if resp.status_code == 200:
            latest = resp.json().get("info", {}).get("version", "")
            if latest:
                _write_cache(latest)
                return latest if _is_newer(latest, __version__) else None
    except Exception:
        pass
    return None


def maybe_notify_update(console: Console) -> None:
    """Print a one-line upgrade notice when a newer release exists."""
    if not sys.stdout.isatty():
        return
    if os.getenv("BLOCKHOST_SKIP_UPDATE_CHECK"):
        return
    latest = check_for_update()
    if latest:
        console.print(
            f"[dim]↟ blockhost-cli {latest} available — run: {UPGRADE_HINT}[/dim]"
        )
