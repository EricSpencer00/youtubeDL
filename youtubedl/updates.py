"""Keep yt-dlp current.

Sites change to break downloaders and yt-dlp responds with new releases, often within
days. We look for a stable release once a day, and when a download fails we go straight
to the newest nightly build, which is where fixes appear first.
"""

from __future__ import annotations

import importlib
import importlib.metadata
import subprocess
import sys
import time
from pathlib import Path

STABLE = "yt-dlp[default,curl-cffi]"
# Naming a dev version is how pip is told to accept pre-releases of this package only.
NIGHTLY = "yt-dlp[default,curl-cffi]>=2026.12.12.dev0"

DAILY = 24 * 60 * 60
AFTER_FAILURE = 60 * 60
_TIMEOUT = 180


class UpdateFailed(Exception):
    pass


def installed_version() -> str:
    importlib.invalidate_caches()
    return importlib.metadata.version("yt-dlp")


def _stamp(requirement: str) -> Path:
    name = "nightly" if requirement == NIGHTLY else "stable"
    return Path(sys.prefix) / f".youtubedl-{name}-check"


def is_due(requirement: str, interval: float) -> bool:
    try:
        return time.time() - _stamp(requirement).stat().st_mtime > interval
    except OSError:
        return True


def update(requirement: str) -> bool:
    """Install the newest yt-dlp allowed by ``requirement``; return whether the version changed."""
    before = installed_version()
    try:
        _stamp(requirement).touch()
    except OSError as error:
        raise UpdateFailed(f"Could not update yt-dlp: {error}") from error
    command = [sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
               "--no-input", "--upgrade", requirement]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=_TIMEOUT, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise UpdateFailed(f"Could not update yt-dlp: {error}") from error
    if done.returncode:
        reason = (done.stderr.strip().splitlines() or ["pip failed"])[-1]
        raise UpdateFailed(f"Could not update yt-dlp: {reason}")
    return installed_version() != before
