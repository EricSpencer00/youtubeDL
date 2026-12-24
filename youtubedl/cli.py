"""Command line entry point."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import core, runner

DEFAULT_PORT = 8765


def _browser(value: str) -> str:
    try:
        core.parse_browser(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from None
    return value


def _positive_int(value: str) -> int:
    if not value.isdecimal() or int(value) == 0:
        raise argparse.ArgumentTypeError(f"{value!r} is not a positive number")
    return int(value)


def _shared_options() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument(
        "-o", "--output-dir", type=Path, default=core.DEFAULT_OUTPUT_DIR, metavar="DIR",
        help="where to save files (default: %(default)s)",
    )
    cookies = parser.add_mutually_exclusive_group()
    cookies.add_argument(
        "--cookies-from-browser", type=_browser, default=core.DEFAULT_BROWSER, metavar="BROWSER[:PROFILE]",
        help="browser to read login cookies from (default: %(default)s)",
    )
    cookies.add_argument(
        "--no-cookies", dest="cookies_from_browser", action="store_const", const=None,
        help="do not read cookies from any browser",
    )
    parser.add_argument(
        "--no-update", action="store_true", help="do not update yt-dlp automatically",
    )
    return parser


def _download_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="youtubedl",
        parents=[_shared_options()],
        description="Download video or audio from YouTube, Instagram, X and many other sites.",
        epilog="Run 'youtubedl ui' for the browser interface ('youtubedl ui --help' for its options).",
    )
    parser.add_argument("urls", nargs="+", metavar="URL")
    parser.add_argument(
        "-f", "--format", choices=core.FORMATS, default="mp4", help="output format (default: %(default)s)"
    )
    parser.add_argument(
        "--max-height", type=_positive_int, metavar="PIXELS",
        help="prefer video no taller than this, e.g. 1080 (default: best available)",
    )
    parser.add_argument(
        "--playlist", action="store_true",
        help="when a video URL also names a playlist, download the whole playlist",
    )
    return parser


def _ui_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="youtubedl ui", parents=[_shared_options()], description="Run the UI on localhost."
    )
    parser.add_argument("--port", type=_positive_int, default=DEFAULT_PORT, help="default: %(default)s")
    parser.add_argument("--no-open", action="store_true", help="do not open a browser tab")
    return parser


class _ProgressLine:
    """Single, constantly rewritten status line; silent when stderr isn't a terminal."""

    def __init__(self) -> None:
        self._enabled = sys.stderr.isatty()

    def __call__(self, progress: core.Progress) -> None:
        if progress.status != "downloading":
            self._write("Updating yt-dlp..." if progress.status == "updating" else "Processing...")
            return
        parts = ["Downloading"]
        if progress.percent is not None:
            parts.append(f"{progress.percent:5.1f}%")
        if progress.speed:
            parts.append(f"{progress.speed / 1_000_000:.1f} MB/s")
        if progress.eta is not None:
            parts.append(f"{progress.eta:.0f}s left")
        self._write("  ".join(parts))

    def clear(self) -> None:
        self._write("")

    def _write(self, text: str) -> None:
        if self._enabled:
            print(f"\r\033[K{text}", end="", file=sys.stderr, flush=True)


def _run_downloads(args: argparse.Namespace) -> int:
    options = core.Options(
        format=args.format,
        max_height=args.max_height,
        output_dir=args.output_dir,
        cookies_from_browser=args.cookies_from_browser,
        playlist=args.playlist,
    )
    failed = False
    for url in args.urls:
        print(url, file=sys.stderr)
        line = _ProgressLine()
        try:
            result = runner.download(
                url, options, auto_update=not args.no_update, on_progress=line
            )
        except (ValueError, core.DownloadFailed) as error:
            line.clear()
            print(f"Error: {error}", file=sys.stderr)
            failed = True
            continue
        line.clear()
        for warning in result.warnings:
            print(f"Warning: {warning}", file=sys.stderr)
        for error in result.errors:
            print(f"Error: {error}", file=sys.stderr)
            failed = True
        for path in result.files:
            print(path)
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    try:
        if argv[:1] == ["ui"]:
            from . import web

            args = _ui_parser().parse_args(argv[1:])
            web.serve(
                output_dir=args.output_dir,
                browser=args.cookies_from_browser,
                port=args.port,
                auto_update=not args.no_update,
                open_browser=not args.no_open,
            )
            return 0
        return _run_downloads(_download_parser().parse_args(argv))
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
        return 130
