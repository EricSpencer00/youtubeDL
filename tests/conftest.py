"""Fixtures that run the real yt-dlp pipeline with mocked site extractors.

Only the step that talks to a website is replaced: URL matching, format selection, the
download itself (from a throwaway local server), ffmpeg and file naming are all real.
"""

import shutil
import socket
import subprocess
import threading
from functools import partial
from http.cookiejar import Cookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest
import yt_dlp.cookies
from yt_dlp.cookies import YoutubeDLCookieJar
from yt_dlp.extractor.instagram import InstagramIE
from yt_dlp.extractor.twitter import TwitterIE
from yt_dlp.extractor.youtube import YoutubeIE

EXTRACTORS = {"youtube": YoutubeIE, "instagram": InstagramIE, "x": TwitterIE}


@pytest.fixture(autouse=True)
def no_internet(monkeypatch):
    """Fail loudly if a test tries to reach anything but this machine."""
    real_connect = socket.socket.connect

    def connect(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and address[0] not in ("127.0.0.1", "::1"):
            raise AssertionError(f"test tried to connect to {address}")
        return real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.setenv("NO_PROXY", "*")


@pytest.fixture(autouse=True)
def browser_cookies(monkeypatch):
    """Stand in for the browser's cookie store and record which one was read."""
    reads = []

    def extract(browser, profile=None, logger=None, *, keyring=None, container=None):
        reads.append((browser, profile))
        jar = YoutubeDLCookieJar()
        jar.set_cookie(Cookie(
            0, "session", f"from-{browser}", None, False, "127.0.0.1", True, False, "/", True,
            False, None, False, None, None, {},
        ))
        return jar

    monkeypatch.setattr(yt_dlp.cookies, "extract_cookies_from_browser", extract)
    return reads


@pytest.fixture(scope="session")
def media_dir(tmp_path_factory):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg is not installed")
    directory = tmp_path_factory.mktemp("media")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=64x64:rate=10:duration=1",
         "-f", "lavfi", "-i", "sine=duration=1", "-shortest", str(directory / "clip.mp4")],
        check=True,
    )
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1", str(directory / "song.ogg")], check=True
    )
    return directory


@pytest.fixture
def media_server(media_dir):
    """Serve media_dir and .pages (path -> HTML) on localhost; .cookies records what clients sent."""
    cookies = []
    pages = {}

    class Handler(SimpleHTTPRequestHandler):
        def do_GET(self):
            cookies.append(self.headers.get("Cookie"))
            if self.path not in pages:
                return super().do_GET()
            body = pages[self.path].encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(media_dir)))
    server.url = f"http://127.0.0.1:{server.server_port}"
    server.cookies = cookies
    server.pages = pages
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def mock_site(monkeypatch):
    """mock_site("x", result) makes that site's extractor return (or raise) result."""

    def mock(site, result):
        def real_extract(self, url):
            if isinstance(result, Exception):
                raise result
            return result(url) if callable(result) else result

        monkeypatch.setattr(EXTRACTORS[site], "_real_initialize", lambda self: None)
        monkeypatch.setattr(EXTRACTORS[site], "_real_extract", real_extract)

    return mock


@pytest.fixture
def clip(media_server):
    """Build the info dict an extractor returns for one downloadable video."""

    def build(video_id="abc123", title="A clip", path="clip.mp4"):
        return {
            "id": video_id,
            "title": title,
            "formats": [{"format_id": "0", "url": f"{media_server.url}/{path}", "ext": "mp4", "height": 64}],
        }

    return build
