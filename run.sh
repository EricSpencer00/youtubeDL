#!/usr/bin/env bash
# Set up a virtual environment and start the localhost UI.
# Arguments are passed on, e.g. ./run.sh --port 9000 --cookies-from-browser "brave:Profile 1"
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v ffmpeg >/dev/null; then
    echo "ffmpeg is required. Install it first (macOS: brew install ffmpeg)." >&2
    exit 1
fi

[ -d venv ] || python3 -m venv venv
venv/bin/pip install --quiet --editable .
# Sites change often, so always start with the newest yt-dlp.
venv/bin/pip install --quiet --upgrade "yt-dlp[default,curl-cffi]"
exec venv/bin/youtubedl ui "$@"
