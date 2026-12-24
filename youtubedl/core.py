"""Download logic shared by the CLI and the localhost UI."""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from yt_dlp.cookies import SUPPORTED_BROWSERS, SUPPORTED_KEYRINGS, CookieLoadError
from yt_dlp.postprocessor import FFmpegExtractAudioPP, FFmpegMetadataPP, FFmpegVideoRemuxerPP
from yt_dlp.utils import DownloadCancelled, YoutubeDLError

from .sites import SUNO_LOCKED, create_ydl

DEFAULT_BROWSER = "brave"
DEFAULT_OUTPUT_DIR = Path("~/Downloads")
FORMATS = ("mp4", "mp3")

# Same syntax as yt-dlp: BROWSER[+KEYRING][:PROFILE][::CONTAINER]
_BROWSER_SPEC = re.compile(
    r"(?P<name>[^+:]+)"
    r"(?:\s*\+\s*(?P<keyring>[^:]+))?"
    r"(?:\s*:\s*(?!:)(?P<profile>.+?))?"
    r"(?:\s*::\s*(?P<container>.+))?"
)


class DownloadFailed(Exception):
    """Nothing was downloaded; the message is suitable for showing to the user."""

    def __init__(self, message: str, *, may_be_outdated: bool = False) -> None:
        super().__init__(message)
        # Whether a newer yt-dlp might succeed, as opposed to a problem on this computer.
        self.may_be_outdated = may_be_outdated


class Cancelled(Exception):
    """The caller asked for the download to stop."""


@dataclass(frozen=True)
class Options:
    format: str = "mp4"
    max_height: int | None = None
    output_dir: Path = DEFAULT_OUTPUT_DIR
    # None means "do not use browser cookies".
    cookies_from_browser: str | None = DEFAULT_BROWSER
    playlist: bool = False


@dataclass(frozen=True)
class Progress:
    status: str  # "updating", "downloading" or "processing"
    title: str | None = None
    percent: float | None = None
    speed: float | None = None  # bytes per second
    eta: float | None = None  # seconds


@dataclass
class Result:
    title: str
    files: list[Path]
    # Playlist items that failed while others succeeded.
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def parse_browser(spec: str) -> tuple[str, str | None, str | None, str | None]:
    """Turn ``brave:Profile 1`` into yt-dlp's (browser, profile, keyring, container)."""
    match = _BROWSER_SPEC.fullmatch(spec.strip())
    if not match:
        raise ValueError(f"Invalid browser: {spec!r}")
    name, keyring, profile, container = match.group("name", "keyring", "profile", "container")
    name = name.strip().lower()
    if name not in SUPPORTED_BROWSERS:
        raise ValueError(
            f"Unsupported browser {name!r}. Choose from: {', '.join(sorted(SUPPORTED_BROWSERS))}"
        )
    if keyring is not None:
        keyring = keyring.strip().upper()
        if keyring not in SUPPORTED_KEYRINGS:
            raise ValueError(
                f"Unsupported keyring {keyring!r}. Choose from: {', '.join(sorted(SUPPORTED_KEYRINGS))}"
            )
    return name, profile, keyring, container


def validate_url(text: str) -> str:
    """Return the http(s) URL in ``text``, or raise ValueError if there isn't one.

    Accepts what people actually paste: a URL without "https://", or a phone's share
    text such as "Check out this song https://...".
    """
    url = text.strip()
    if re.search(r"\s", url):
        match = re.search(r"https?://\S+", url, re.IGNORECASE)
        url = match.group().rstrip(".,;!?)>\"'") if match else ""
    elif re.match(r"[\w-]+(\.[\w-]+)*\.[a-z][\w-]+(:\d+)?([/?#]|$)", url, re.IGNORECASE):
        url = f"https://{url}"
    try:
        parts = urlsplit(url)
        valid = parts.scheme in ("http", "https") and parts.hostname
    except ValueError:
        valid = False
    if not valid:
        raise ValueError(f"Not a web address: {text.strip()!r}")
    return url


class _Mp4OrMp3PP(FFmpegVideoRemuxerPP):
    """Make an MP4, or an MP3 if the site only had audio (songs, podcasts)."""

    def __init__(self, downloader=None) -> None:
        super().__init__(downloader, preferedformat="mp4")

    def run(self, info):
        streams = self.get_metadata_object(info["filepath"])["streams"]
        has_video = any(
            stream.get("codec_type") == "video" and not stream.get("disposition", {}).get("attached_pic")
            for stream in streams
        )
        if has_video:
            return super().run(info)
        extract = FFmpegExtractAudioPP(self._downloader, preferredcodec="mp3", preferredquality="192")
        return extract.run(info)


class _Log:
    """yt-dlp logger that keeps errors and warnings instead of printing them."""

    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def debug(self, message: str) -> None:
        pass

    info = debug

    def warning(self, message: str) -> None:
        self.warnings.append(message.removeprefix("WARNING: "))

    def error(self, message: str) -> None:
        self.errors.append(message.removeprefix("ERROR: "))


def build_params(options: Options) -> dict:
    """Translate our options into parameters for ``yt_dlp.YoutubeDL``."""
    if options.format not in FORMATS:
        raise ValueError(f"Unsupported format {options.format!r}. Choose from: {', '.join(FORMATS)}")

    params: dict = {
        # Titles on Instagram and X are whole captions, so cap their length. The cap
        # (in bytes) is well under the usual 255 limit because yt-dlp applies it before
        # replacing characters such as "/" with longer lookalikes. The id keeps two posts
        # with the same title from overwriting each other.
        "outtmpl": "%(title).120B [%(id)s].%(ext)s",
        "paths": {"home": str(options.output_dir.expanduser())},
        "noplaylist": not options.playlist,
        # Keep going when one playlist item fails; download() reports what went wrong.
        "ignoreerrors": True,
        "final_ext": options.format,
        "quiet": True,
        "noprogress": True,
        "color": {"stdout": "never", "stderr": "never"},
        # YouTube needs a JavaScript runtime; yt-dlp uses whichever of these is installed.
        "js_runtimes": {"deno": {}, "node": {}},
    }
    if options.cookies_from_browser:
        params["cookiesfrombrowser"] = parse_browser(options.cookies_from_browser)

    if options.format == "mp3":
        params["format"] = "bestaudio/best"
        params["postprocessors"] = [
            {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"},
            {"key": "FFmpegMetadata"},
        ]
    else:
        resolution = f"res:{options.max_height}" if options.max_height else "res"
        params["format"] = "bestvideo*+bestaudio/best"
        # Original language first, then resolution, then streams that are already mp4/m4a.
        params["format_sort"] = ["lang", resolution, "fps", "ext:mp4:m4a"]
        params["merge_output_format"] = "mp4"
        # download() adds the postprocessors, because yt-dlp can't look up our own by name.
    return params


def _collapse_locked(errors: list[str]) -> list[str]:
    """Say once, not per song, that a Suno playlist can't be downloaded."""
    locked = [error for error in errors if SUNO_LOCKED in error]
    if len(locked) < 2:
        return errors
    return [error for error in errors if error not in locked] + [f"{len(locked)} songs skipped: {SUNO_LOCKED}"]


def _percent(event: dict) -> float | None:
    total = event.get("total_bytes") or event.get("total_bytes_estimate")
    done = event.get("downloaded_bytes")
    if not total or done is None:
        return None
    return min(100.0, 100 * done / total)


def download(
    url: str,
    options: Options = Options(),
    *,
    on_progress: Callable[[Progress], None] = lambda progress: None,
    is_cancelled: Callable[[], bool] = lambda: False,
) -> Result:
    """Download ``url`` and return the files written.

    Raises ValueError for bad input, DownloadFailed if nothing could be downloaded
    and Cancelled if ``is_cancelled`` returned true along the way.
    """
    url = validate_url(url)
    params = build_params(options)
    if not shutil.which("ffmpeg"):
        raise DownloadFailed("ffmpeg is required but was not found on your PATH.")

    log = _Log()
    files: list[Path] = []

    def check_cancelled() -> None:
        if is_cancelled():
            raise DownloadCancelled

    def progress_hook(event: dict) -> None:
        check_cancelled()
        if event["status"] == "downloading":
            on_progress(Progress(
                "downloading",
                title=event.get("info_dict", {}).get("title"),
                percent=_percent(event),
                speed=event.get("speed"),
                eta=event.get("eta"),
            ))

    def postprocessor_hook(event: dict) -> None:
        check_cancelled()
        if event["status"] == "started":
            on_progress(Progress("processing", title=event.get("info_dict", {}).get("title")))

    params |= {
        "logger": log,
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [postprocessor_hook],
        # Called with the final path, after merging and conversion.
        "post_hooks": [lambda path: files.append(Path(path))],
    }

    info = None
    try:
        with create_ydl(params) as ydl:
            if options.format == "mp4":
                ydl.add_post_processor(_Mp4OrMp3PP())
                ydl.add_post_processor(FFmpegMetadataPP(ydl))
            check_cancelled()
            info = ydl.extract_info(url, download=True)
    except DownloadCancelled:
        raise Cancelled from None
    except CookieLoadError as error:
        reason = log.errors[-1] if log.errors else str(error)
        raise DownloadFailed(
            f"Could not read cookies from {options.cookies_from_browser}: {reason}. "
            "Turn cookies off (--no-cookies) to download without them."
        ) from error
    except (YoutubeDLError, OSError) as error:
        raise DownloadFailed(str(error), may_be_outdated=True) from error

    log.errors = _collapse_locked(log.errors)
    if not files:
        raise DownloadFailed(
            "\n".join(log.errors) or "No video or audio was found at that URL.",
            may_be_outdated=not any(SUNO_LOCKED in error for error in log.errors),
        )
    return Result(
        title=(info or {}).get("title") or files[0].stem,
        files=files,
        errors=log.errors,
        warnings=log.warnings,
    )
