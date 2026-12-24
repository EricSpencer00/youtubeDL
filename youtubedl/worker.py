"""Child process that performs one download (started by runner.py).

Reads a job as one JSON line on stdin and writes events as JSON lines to stdout.
stdin closing means "cancel", which also covers the parent process going away.
"""

from __future__ import annotations

import dataclasses
import json
import signal
import sys
import threading
from pathlib import Path

from . import core


def main() -> None:
    # Ctrl+C reaches the whole process group; the parent decides what to do about it.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    # Keep stdout for events even if a library prints something.
    events, sys.stdout = sys.stdout, sys.stderr

    def send(kind: str, **data) -> None:
        print(json.dumps({"kind": kind, **data}), file=events, flush=True)

    job = json.loads(sys.stdin.readline())
    options = core.Options(**{**job["options"], "output_dir": Path(job["options"]["output_dir"])})

    cancelled = threading.Event()

    def watch_stdin() -> None:
        sys.stdin.read()
        cancelled.set()

    threading.Thread(target=watch_stdin, daemon=True).start()

    try:
        result = core.download(
            job["url"], options,
            on_progress=lambda progress: send("progress", **dataclasses.asdict(progress)),
            is_cancelled=cancelled.is_set,
        )
    except core.Cancelled:
        send("cancelled")
    except core.DownloadFailed as error:
        send("failed", message=str(error), may_be_outdated=error.may_be_outdated)
    except Exception as error:
        send("failed", message=f"Unexpected error: {error}", may_be_outdated=True)
    else:
        send("done", **{**dataclasses.asdict(result), "files": [str(path) for path in result.files]})


if __name__ == "__main__":
    main()
