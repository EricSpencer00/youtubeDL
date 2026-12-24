"""Extractors for sites yt-dlp doesn't know, and a fallback for arbitrary pages."""

from __future__ import annotations

import html
import json
import re
from urllib.parse import urljoin, urlsplit

import yt_dlp
from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.extractor.generic import GenericIE as YtDlpGenericIE
from yt_dlp.utils import (
    ExtractorError,
    UnsupportedError,
    determine_ext,
    float_or_none,
    parse_iso8601,
    url_or_none,
)

_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


class _SongSiteIE(InfoExtractor):
    """Base for sites that embed their songs in the page as Next.js/TanStack query data."""

    _SONG_URL: str
    # Most songs the site puts in a list page; the rest only load while scrolling.
    _PAGE_LIMIT = 50

    def _queries(self, webpage: str) -> list[tuple[list, dict]]:
        """Return the (key, data) pairs of the queries embedded in the page."""
        text = ""
        for chunk in re.findall(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)', webpage):
            text += json.loads(chunk)
        decoder = json.JSONDecoder()
        queries = []
        for match in re.finditer(r'\{"dehydratedAt":', text):
            try:
                query, _ = decoder.raw_decode(text, match.start())
                key, data = query["queryKey"], query["state"]["data"]
            except (ValueError, KeyError, TypeError):
                continue
            if isinstance(data, dict):
                queries.append((key, data))
        return queries

    def _song_list(self, url: str, list_id: str, webpage: str, songs: list[dict], title: str | None):
        if not songs:
            raise ExtractorError("No public songs were found on that page", expected=True)
        if len(songs) >= self._PAGE_LIMIT:
            self.report_warning(
                f"{self.IE_NAME} only lists the first {len(songs)} songs on this page; later ones are skipped"
            )
        title = title or self._html_extract_title(webpage, default=list_id)
        return self.playlist_result(
            [self.url_result(self._SONG_URL % song["id"], type(self), song["id"]) for song in songs], list_id, title
        )


SUNO_LOCKED = (
    "Suno isn't offering a download of this song to your account; its public stream is encrypted. "
    "If you can download it on suno.com, check that you are logged in there in the browser whose cookies are used"
)


class SunoIE(_SongSiteIE):
    IE_NAME = "suno"
    _SONG_URL = "https://suno.com/song/%s"
    _VALID_URL = r"https?://(?:www\.|app\.)?suno\.(?:com|ai)/(?P<kind>song|embed|s|playlist|@)/?(?P<id>[\w.-]+)"

    def _real_extract(self, url):
        kind, page_id = self._match_valid_url(url).group("kind", "id")
        if kind == "embed":
            url, kind = f"https://suno.com/song/{page_id}", "song"
        webpage = self._download_webpage(url, page_id)
        songs = {
            data["id"]: data for _, data in self._queries(webpage)
            if data.get("entity_type") == "song_schema" and data.get("id")
        }
        if kind in ("playlist", "@"):
            title = f"@{page_id}" if kind == "@" else self._og_search_title(webpage, default=None)
            self._PAGE_LIMIT = 20 if kind == "@" else 50
            return self._song_list(url, page_id, webpage, list(songs.values()), title)
        # Short /s/ links use a different id, but their page holds just the one song.
        song = songs.get(page_id) or next(iter(songs.values()), None)
        if not song:
            raise ExtractorError("That song is private or no longer exists", expected=True)
        return self._song_info(song)

    def _song_info(self, song: dict) -> dict:
        formats = []
        # A ".../forbidden" placeholder unless Suno lets this viewer have the file.
        # media_urls is no substitute: it is the encrypted stream of Suno's own player.
        audio_url = url_or_none(song.get("audio_url"))
        if audio_url and determine_ext(audio_url, None) in ("mp3", "m4a", "wav"):
            formats.append({"format_id": "audio", "url": audio_url, "vcodec": "none"})
        # Listed for everyone, but refused without a signed link.
        video_url = url_or_none(song.get("video_url"))
        if video_url and self._is_valid_url(video_url, song["id"], "video"):
            formats.append({"format_id": "video", "url": video_url, "ext": "mp4"})
        if not formats:
            self.raise_no_formats(SUNO_LOCKED, expected=True, video_id=song["id"])
        metadata = song.get("metadata") or {}
        return {
            "id": song["id"],
            "title": song.get("title") or "Untitled",
            "artist": song.get("display_name"),
            "uploader": song.get("display_name"),
            "uploader_id": song.get("handle"),
            "duration": float_or_none(metadata.get("duration")),
            "timestamp": parse_iso8601(song.get("created_at")),
            "thumbnail": url_or_none(song.get("image_large_url")),
            "webpage_url": self._SONG_URL % song["id"],
            "formats": formats,
        }


class TrebloIE(_SongSiteIE):
    IE_NAME = "treblo"
    _SONG_URL = "https://treblo.com/song/%s"
    _VALID_URL = r"https?://(?:www\.)?treblo\.com/(?P<kind>song|playlist|artist|tag)/(?P<id>[^/?#]+)"

    def _real_extract(self, url):
        kind, page_id = self._match_valid_url(url).group("kind", "id")
        webpage = self._download_webpage(url, page_id)
        queries = self._queries(webpage)
        songs = {data["id"]: data for _, data in queries if data.get("type") == "song" and data.get("id")}
        if kind != "song":
            if kind == "playlist":
                # The page can also hold songs that are only recommendations.
                members = {
                    song_id for key, data in queries if key[:2] == ["playlist", "songs"] and page_id in key
                    for song_id in re.findall(_UUID, json.dumps(data))
                }
                songs = {song_id: song for song_id, song in songs.items() if not members or song_id in members}
            return self._song_list(url, page_id, webpage, list(songs.values()), None)
        if page_id not in songs:
            raise ExtractorError("That song is private or no longer exists", expected=True)
        return self._song_info(songs[page_id])

    def _song_info(self, song: dict) -> dict:
        formats = []
        if audio_url := url_or_none(song.get("songPath")):
            formats.append({"format_id": "audio", "url": audio_url, "vcodec": "none"})
        if video_url := url_or_none(song.get("videoPath")):
            formats.append({"format_id": "video", "url": video_url, "ext": "mp4"})
        artwork = song.get("artwork")
        return {
            "id": song["id"],
            "title": song.get("title") or "Untitled",
            "artist": song.get("artistUsername"),
            "uploader": song.get("artistUsername"),
            "duration": float_or_none(song.get("duration")),
            "timestamp": parse_iso8601(song.get("createdAt")),
            "thumbnail": f"https://scdn.treblo.com/images/{artwork}" if artwork else None,
            "webpage_url": self._SONG_URL % song["id"],
            "formats": formats,
        }


_MEDIA_EXTENSIONS = "m3u8|mpd|mp4|m4v|webm|mov|mp3|m4a|aac|ogg|oga|opus|wav|flac"
_ABSOLUTE_MEDIA = re.compile(rf"https?://[^\s\"'<>\\]+?\.(?:{_MEDIA_EXTENSIONS})(?:\?[^\s\"'<>\\]*)?(?=[\s\"'<>\\]|$)", re.I)
_ATTRIBUTE_MEDIA = re.compile(rf"=\s*[\"']([^\s\"'<>]+?\.(?:{_MEDIA_EXTENSIONS})(?:\?[^\s\"'<>]*)?)[\"']", re.I)
_IFRAME = re.compile(r"<iframe\b[^>]*?\b(?:data-)?src\s*=\s*[\"']([^\"']+)", re.I)


def find_media_urls(webpage: str, base_url: str) -> list[str]:
    """Find media files mentioned anywhere in a page, including inside embedded JSON."""
    text = re.sub(r"\\u002[fF]|\\+/", "/", html.unescape(webpage))
    text = re.sub(r"\\u0026", "&", text)
    found = _ABSOLUTE_MEDIA.findall(text)
    found += [urljoin(base_url, path) for path in _ATTRIBUTE_MEDIA.findall(text)]
    return [url for url in dict.fromkeys(found) if urlsplit(url).scheme in ("http", "https")]


class GenericIE(YtDlpGenericIE):
    """yt-dlp's generic extractor, plus a search of the page when that finds nothing.

    Keeping the class name makes it take the place of yt-dlp's own generic extractor.
    """

    def _real_extract(self, url):
        try:
            return super()._real_extract(url)
        except UnsupportedError:
            page_id = self._generic_id(url)
            webpage, handle = self._download_webpage_handle(url, page_id, note="Searching page for media")
            for src in _IFRAME.findall(webpage):
                src = urljoin(handle.url, html.unescape(src))
                if self._has_own_extractor(src):
                    return self.url_result(src)
            media = find_media_urls(webpage, handle.url)
            if not media:
                raise
        title = self._og_search_title(webpage, default=None) or self._html_extract_title(webpage, default=page_id)
        if len(media) > 1 and self.get_param("noplaylist"):
            self.report_warning(
                f"Found {len(media)} media files on this page; downloading the first. "
                "Turn on the playlist option to get all of them"
            )
            media = media[:1]
        entries = [
            self._media_info(media_url, page_id if len(media) == 1 else f"{page_id}-{number}", title, handle.url)
            for number, media_url in enumerate(media, 1)
        ]
        return entries[0] if len(entries) == 1 else self.playlist_result(entries, page_id, title)

    def _has_own_extractor(self, url: str) -> bool:
        return any(
            key != self.ie_key() and ie.suitable(url)
            for key, ie in self._downloader._ies.items()
            if key != "UnsupportedURL" and not key.startswith("KnownDRM") and not key.startswith("KnownPiracy")
        )

    def _media_info(self, url: str, media_id: str, title: str, referer: str) -> dict:
        info = {"id": media_id, "title": title, "http_headers": {"Referer": referer}}
        ext = determine_ext(url)
        if ext == "m3u8":
            formats = self._extract_m3u8_formats(url, media_id, "mp4", headers=info["http_headers"])
        elif ext == "mpd":
            formats = self._extract_mpd_formats(url, media_id, headers=info["http_headers"])
        else:
            is_audio = ext in ("mp3", "m4a", "aac", "ogg", "oga", "opus", "wav", "flac")
            formats = [{"url": url, "ext": ext, **({"vcodec": "none"} if is_audio else {})}]
        return {**info, "formats": formats}


def create_ydl(params: dict) -> yt_dlp.YoutubeDL:
    """Create a YoutubeDL that also knows the extractors in this module."""
    ydl = yt_dlp.YoutubeDL(params, auto_init=False)
    # Instances, because yt-dlp looks classes up by name among its own extractors.
    # The first extractor that accepts a URL wins, and yt-dlp's generic one accepts everything.
    ydl.add_info_extractor(SunoIE())
    ydl.add_info_extractor(TrebloIE())
    ydl.add_default_info_extractors()
    ydl.add_info_extractor(GenericIE())
    return ydl
