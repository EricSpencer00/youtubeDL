import subprocess

import pytest
import yt_dlp
import yt_dlp.cookies
from yt_dlp.utils import ExtractorError

from youtubedl import core

URLS = {
    "youtube": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    "instagram": "https://www.instagram.com/reel/Chunk8-jurw/",
    "x": "https://x.com/someone/status/1577855540407197696",
}


@pytest.fixture
def options(tmp_path):
    return core.Options(output_dir=tmp_path / "out")


def streams(path):
    output = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name", "-of", "csv=p=0", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout
    return output.split()


@pytest.mark.parametrize("site", URLS)
def test_downloads_mp4_from_each_site(site, options, mock_site, clip):
    mock_site(site, clip(title=f"Clip from {site}"))

    result = core.download(URLS[site], options)

    assert result.title == f"Clip from {site}"
    assert result.files == [options.output_dir / f"Clip from {site} [abc123].mp4"]
    assert len(streams(result.files[0])) == 2
    assert result.errors == []


def test_downloads_mp3(tmp_path, mock_site, clip):
    mock_site("youtube", clip())

    result = core.download(URLS["youtube"], core.Options(format="mp3", output_dir=tmp_path))

    assert [path.name for path in result.files] == ["A clip [abc123].mp3"]
    assert streams(result.files[0]) == ["mp3"]
    assert list(tmp_path.iterdir()) == result.files  # the source video is cleaned up


def test_second_download_reuses_the_file(options, mock_site, clip, media_server):
    mock_site("youtube", clip())
    first = core.download(URLS["youtube"], options)
    requests = len(media_server.cookies)

    second = core.download(URLS["youtube"], options)

    assert second.files == first.files
    assert len(media_server.cookies) == requests


def test_brave_cookies_are_sent_by_default(options, mock_site, clip, media_server, browser_cookies):
    mock_site("instagram", clip())

    core.download(URLS["instagram"], options)

    assert browser_cookies == [("brave", None)]
    assert "session=from-brave" in media_server.cookies[-1]


def test_cookies_can_be_turned_off(tmp_path, mock_site, clip, media_server, browser_cookies):
    mock_site("instagram", clip())

    core.download(URLS["instagram"], core.Options(output_dir=tmp_path, cookies_from_browser=None))

    assert browser_cookies == []
    assert media_server.cookies[-1] is None


def test_unreadable_cookies_give_a_clear_error(options, mock_site, clip, monkeypatch):
    def missing(*args, **kwargs):
        raise FileNotFoundError("could not find brave cookies database")

    monkeypatch.setattr(yt_dlp.cookies, "extract_cookies_from_browser", missing)
    mock_site("youtube", clip())

    with pytest.raises(core.DownloadFailed, match="cookies from brave: could not find brave cookies database"):
        core.download(URLS["youtube"], options)


def test_extractor_error_is_reported(options, mock_site):
    mock_site("x", ExtractorError("This post is protected", expected=True))

    with pytest.raises(core.DownloadFailed, match="This post is protected"):
        core.download(URLS["x"], options)


def test_failed_media_request_is_reported(options, mock_site, clip):
    mock_site("x", clip(path="missing.mp4"))

    with pytest.raises(core.DownloadFailed, match="404"):
        core.download(URLS["x"], options)


def test_carousel_keeps_good_items_when_one_fails(options, mock_site, clip):
    mock_site("instagram", {
        "_type": "playlist",
        "id": "post",
        "title": "Holiday",
        "entries": [clip("1", "One"), clip("2", "Two", path="missing.mp4"), clip("3", "Three")],
    })

    result = core.download(URLS["instagram"], options)

    assert result.title == "Holiday"
    assert [path.name for path in result.files] == ["One [1].mp4", "Three [3].mp4"]
    assert len(result.errors) == 1 and "404" in result.errors[0]


def test_long_captions_make_valid_file_names(options, mock_site, clip):
    mock_site("instagram", clip(title="é/" * 400))

    result = core.download(URLS["instagram"], options)

    assert result.files[0].is_file()
    assert result.files[0].parent == options.output_dir


def test_progress_is_reported(options, mock_site, clip):
    mock_site("youtube", clip())
    seen = []

    core.download(URLS["youtube"], options, on_progress=seen.append)

    downloading = [progress for progress in seen if progress.status == "downloading"]
    assert downloading[-1].percent == 100
    assert downloading[-1].title == "A clip"
    assert seen[-1].status == "processing"


def test_cancel_during_download(options, mock_site, clip):
    mock_site("youtube", clip())
    seen = []

    with pytest.raises(core.Cancelled):
        core.download(URLS["youtube"], options, on_progress=seen.append, is_cancelled=lambda: bool(seen))

    assert len(seen) == 1


def test_missing_ffmpeg(options, monkeypatch):
    monkeypatch.setattr(core.shutil, "which", lambda name: None)

    with pytest.raises(core.DownloadFailed, match="ffmpeg"):
        core.download(URLS["youtube"], options)


@pytest.mark.parametrize("url", ["", "not a url", "file:///etc/passwd", "https://", "https://[", "ytsearch:cats", "cats"])
def test_rejects_urls_that_are_not_http(url):
    with pytest.raises(ValueError):
        core.download(url)


@pytest.mark.parametrize(("text", "url"), [
    (" https://x.com/a/status/1 ", "https://x.com/a/status/1"),
    ("youtu.be/abc?t=1", "https://youtu.be/abc?t=1"),
    ("example.com", "https://example.com"),
    ("Listen to my song on Suno! https://suno.com/s/AbC123.", "https://suno.com/s/AbC123"),
    ("web.archive.org/web/2020/https://e.com/a.mp4", "https://web.archive.org/web/2020/https://e.com/a.mp4"),
])
def test_accepts_pasted_urls(text, url):
    assert core.validate_url(text) == url


@pytest.mark.parametrize(("spec", "expected"), [
    ("brave", ("brave", None, None, None)),
    ("Brave:Profile 1", ("brave", "Profile 1", None, None)),
    ("brave+gnomekeyring:Work", ("brave", "Work", "GNOMEKEYRING", None)),
    ("firefox::Personal", ("firefox", None, None, "Personal")),
])
def test_parse_browser(spec, expected):
    assert core.parse_browser(spec) == expected


@pytest.mark.parametrize("spec", ["", "netscape", "brave+nokeyring"])
def test_parse_browser_rejects_unknown(spec):
    with pytest.raises(ValueError):
        core.parse_browser(spec)


def test_playlist_option():
    assert core.build_params(core.Options())["noplaylist"] is True
    assert core.build_params(core.Options(playlist=True))["noplaylist"] is False


@pytest.mark.parametrize(("max_height", "expected"), [
    (None, "2160-webm+m4a"), (1080, "1080-mp4+m4a"), (720, "720-mp4+m4a"), (100, "720-mp4+m4a"),
])
def test_format_selection(max_height, expected):
    def video(height, ext):
        return {"format_id": f"{height}-{ext}", "url": "http://127.0.0.1/v", "ext": ext, "height": height,
                "width": height * 2, "vcodec": "avc1" if ext == "mp4" else "vp9", "acodec": "none"}

    info = {
        "id": "1", "title": "t", "extractor": "test", "extractor_key": "Test",
        "formats": [
            {"format_id": "opus", "url": "http://127.0.0.1/a", "ext": "webm", "vcodec": "none", "acodec": "opus"},
            {"format_id": "m4a", "url": "http://127.0.0.1/a", "ext": "m4a", "vcodec": "none", "acodec": "mp4a"},
            video(720, "webm"), video(720, "mp4"), video(1080, "webm"), video(1080, "mp4"), video(2160, "webm"),
        ],
    }
    params = core.build_params(core.Options(max_height=max_height, cookies_from_browser=None))

    with yt_dlp.YoutubeDL(params) as ydl:
        assert ydl.process_ie_result(info, download=False)["format_id"] == expected
