"""Run downloads in child processes and keep yt-dlp up to date around them.

A child imports yt-dlp afresh, so an update takes effect on the very next download even
in a UI that has been running for weeks, and a failed download can be retried with it.
"""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path

from . import core, updates

_CANCEL_GRACE_SECONDS = 3
_WAIT_FOR_OTHER_DOWNLOADS = 60

# Packages must not be replaced while a download is using them.
_idle = threading.Condition()
_active = 0


def _run_worker(
    url: str,
    options: core.Options,
    on_progress: Callable[[core.Progress], None],
    is_cancelled: Callable[[], bool],
) -> core.Result:
    package_parent = str(Path(__file__).resolve().parent.parent)
    python_path = os.pathsep.join(filter(None, [package_parent, os.environ.get("PYTHONPATH")]))
    process = subprocess.Popen(
        # -P: never import modules from the directory the user happens to be in.
        [sys.executable, "-P", "-m", "youtubedl.worker"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8",
        env={**os.environ, "PYTHONPATH": python_path, "PYTHONIOENCODING": "utf-8"},
    )
    finished = threading.Event()

    def stop() -> None:
        try:
            process.stdin.close()
        except OSError:
            pass
        try:
            process.wait(_CANCEL_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()

    def watch_for_cancel() -> None:
        while not finished.wait(0.1):
            if is_cancelled():
                stop()
                return

    watcher = threading.Thread(target=watch_for_cancel, daemon=True)
    last_event = None
    try:
        job = {"url": url, "options": {**dataclasses.asdict(options), "output_dir": str(options.output_dir)}}
        try:
            process.stdin.write(json.dumps(job) + "\n")
            process.stdin.flush()
        except OSError:
            pass  # the worker died at startup; reported below
        watcher.start()
        for line in process.stdout:
            event = json.loads(line)
            kind = event.pop("kind")
            if kind == "progress":
                on_progress(core.Progress(**event))
            else:
                last_event = kind, event
    finally:
        finished.set()
        if watcher.ident:
            watcher.join()
        stop()
        process.stdout.close()

    if last_event is None:
        if is_cancelled():
            raise core.Cancelled
        raise core.DownloadFailed("The download process stopped unexpectedly.")
    kind, event = last_event
    if kind == "cancelled":
        raise core.Cancelled
    if kind == "failed":
        raise core.DownloadFailed(event["message"], may_be_outdated=event["may_be_outdated"])
    return core.Result(**{**event, "files": [Path(path) for path in event["files"]]})


def _update(requirement: str, interval: float, on_progress: Callable[[core.Progress], None]) -> bool:
    """Update if due and no download is running; return whether yt-dlp changed."""
    with _idle:
        if not updates.is_due(requirement, interval):
            return False
        if not _idle.wait_for(lambda: _active == 0, _WAIT_FOR_OTHER_DOWNLOADS):
            return False
        # Another download may have updated while this one waited.
        if not updates.is_due(requirement, interval):
            return False
        on_progress(core.Progress("updating"))
        # Holding the lock keeps new downloads from starting until pip is done.
        return updates.update(requirement)


def download(
    url: str,
    options: core.Options = core.Options(),
    *,
    auto_update: bool = True,
    on_progress: Callable[[core.Progress], None] = lambda progress: None,
    is_cancelled: Callable[[], bool] = lambda: False,
) -> core.Result:
    """Like core.download, but in a child process and with automatic yt-dlp updates."""
    global _active
    url = core.validate_url(url)
    core.build_params(options)
    warnings: list[str] = []

    def update(requirement: str, interval: float) -> bool:
        try:
            return auto_update and _update(requirement, interval, on_progress)
        except updates.UpdateFailed as error:
            warnings.append(str(error))
            return False

    def attempt() -> core.Result:
        global _active
        with _idle:
            _active += 1
        try:
            return _run_worker(url, options, on_progress, is_cancelled)
        finally:
            with _idle:
                _active -= 1
                _idle.notify_all()

    update(updates.STABLE, updates.DAILY)
    if is_cancelled():
        raise core.Cancelled
    version = updates.installed_version()
    try:
        result = attempt()
    except core.DownloadFailed as error:
        if not error.may_be_outdated:
            raise
        update(updates.NIGHTLY, updates.AFTER_FAILURE)
        # Compare versions rather than trusting update(): another download may have done it.
        if not auto_update or updates.installed_version() == version:
            raise core.DownloadFailed("\n".join([str(error), *warnings]), may_be_outdated=True) from error
        if is_cancelled():
            raise core.Cancelled from None
        result = attempt()
    result.warnings[:0] = warnings
    return result
