import json

import pytest

from youtubedl import core, sites

ID = "4eed94d1-9d36-4a8b-aa74-71250bbb8b0f"
ID2 = "58cefa12-bb4b-42e6-8849-7a83ba442fc9"
ID3 = "a17107be-5951-408e-96e8-9ea87f9236cc"
LIST_ID = "3f24676a-8450-490d-afa2-a4ba1b14c0fb"


def page(*queries, title="Page title"):
    """Build a page the way Next.js does: query data inside a string, split over scripts."""
    state = {"queries": [
        {"dehydratedAt": 1, "state": {"data": data}, "queryKey": key} for key, data in queries
    ]}
    # Raw text rows such as lyrics sit in between and contain newlines and braces.
    text = f'1:T9,la {{la}}\n"la"2:["$","$L9d",null,{json.dumps(state, separators=(",", ":"))}]\n'
    middle = len(text) // 2
    scripts = "".join(
        f"<script>self.__next_f.push({json.dumps([1, part], separators=(',', ':'))})</script>"
        for part in (text[:middle], text[middle:])
    )
    return f"<html><head><title>{title}</title></head><body>{scripts}</body></html>"


@pytest.fixture
def options(tmp_path):
    return core.Options(output_dir=tmp_path)


@pytest.fixture
def serve(monkeypatch):
    """serve({url: html}) answers the song sites' page requests."""

    def install(pages):
        for extractor in (sites.SunoIE, sites.TrebloIE):
            monkeypatch.setattr(extractor, "_download_webpage", lambda self, url, *a, **k: pages[url])

    return install


@pytest.fixture
def treblo_song(media_server):
    def build(song_id=ID, title="No More Secrets", **extra):
        return ["posts", "viewer", "anonymous", "entity", song_id], {
            "id": song_id, "type": "song", "title": title, "artistUsername": "zaptrem", "duration": 1,
            "videoPath": "$undefined", "songPath": f"{media_server.url}/song.ogg", **extra,
        }

    return build


@pytest.fixture
def suno_song(media_server):
    def build(song_id=ID, title="deadstar", audio=None, video=None):
        return [{"scope": "clips", "clipId": song_id}], {
            "id": song_id, "entity_type": "song_schema", "title": title, "display_name": "someone",
            "audio_url": audio or "https://studio-api.prod.suno.com/api/forbidden",
            "video_url": video or "",
            "media_urls": [{"url": f"{media_server.url}/clip.mp4", "delivery": "progressive", "encoding": "1.0.0"}],
            "metadata": {"duration": 1},
        }

    return build


def names(result):
    return [path.name for path in result.files]


def test_treblo_song_becomes_mp3_even_when_mp4_is_selected(serve, treblo_song, options):
    url = f"https://treblo.com/song/{ID}"
    serve({url: page(treblo_song(ID2, "Recommended"), treblo_song())})
    assert names(core.download(url, options)) == [f"No More Secrets [{ID}].mp3"]


def test_treblo_song_with_video(serve, treblo_song, options, media_server):
    url = f"https://treblo.com/song/{ID}"
    serve({url: page(treblo_song(videoPath=f"{media_server.url}/clip.mp4"))})
    assert names(core.download(url, options)) == [f"No More Secrets [{ID}].mp4"]


def test_treblo_playlist_skips_recommendations(serve, treblo_song, options):
    url = f"https://treblo.com/playlist/{LIST_ID}"
    members = (["playlist", "songs", "viewer", "anonymous", LIST_ID], {"pages": [{"ids": [ID, ID2]}]})
    one, two, other = treblo_song(ID, "One"), treblo_song(ID2, "Two"), treblo_song(ID3, "Other")
    serve({
        url: page(members, one, other, two),
        f"https://treblo.com/song/{ID}": page(one),
        f"https://treblo.com/song/{ID2}": page(two),
    })
    result = core.download(url, options)
    assert (result.title, names(result)) == ("Page title", [f"One [{ID}].mp3", f"Two [{ID2}].mp3"])


def test_missing_treblo_song(serve, treblo_song, options):
    url = f"https://treblo.com/song/{ID}"
    serve({url: page(treblo_song(ID2))})
    with pytest.raises(core.DownloadFailed, match="private or no longer exists"):
        core.download(url, options)


@pytest.mark.parametrize("url", [f"https://suno.com/song/{ID}?sh=x", "https://suno.com/s/AbC123"])
def test_suno_song_when_a_file_is_offered(url, serve, suno_song, options, media_server, media_dir):
    (media_dir / "song.mp3").write_bytes((media_dir / "song.ogg").read_bytes())
    serve({url: page(suno_song(audio=f"{media_server.url}/song.mp3"))})
    assert names(core.download(url, options)) == [f"deadstar [{ID}].mp3"]


def test_locked_suno_song_is_explained_and_its_stream_left_alone(serve, suno_song, options, media_server):
    url = f"https://suno.com/song/{ID}"
    serve({url: page(suno_song(video=f"{media_server.url}/missing.mp4"))})
    with pytest.raises(core.DownloadFailed, match="public stream is encrypted") as error:
        core.download(url, options)
    assert not error.value.may_be_outdated
    assert not list(options.output_dir.iterdir())


def test_suno_playlist_keeps_going_past_locked_songs(serve, suno_song, options, media_server):
    url = f"https://suno.com/playlist/{LIST_ID}"
    locked, locked2 = suno_song(ID, "Locked"), suno_song(ID3, "Locked too")
    free = suno_song(ID2, "Free", video=f"{media_server.url}/clip.mp4")
    serve({
        url: page(locked, free, locked2),
        f"https://suno.com/song/{ID}": page(locked),
        f"https://suno.com/song/{ID3}": page(locked2),
        f"https://suno.com/song/{ID2}": page(free),
    })
    result = core.download(url, options)
    assert names(result) == [f"Free [{ID2}].mp4"]
    assert len(result.errors) == 1 and result.errors[0].startswith("2 songs skipped")


def test_find_media_urls():
    html = r'''
        <a href="/files/talk.mp3?x=1&amp;y=2">x</a> <img src="a.png"> <a href="/about.mp4-info">no</a>
        {"u":"https:\/\/cdn.e.com\/a.m3u8?t=1\u0026s=2","v":"https:\u002F\u002Fcdn.e.com\u002Fb.mp4"}
        <video data-src='clip.webm'></video> <a href="/files/talk.mp3?x=1&amp;y=2">again</a>
    '''
    assert sites.find_media_urls(html, "https://e.com/p/") == [
        "https://cdn.e.com/a.m3u8?t=1&s=2",
        "https://cdn.e.com/b.mp4",
        "https://e.com/files/talk.mp3?x=1&y=2",
        "https://e.com/p/clip.webm",
    ]


def test_unknown_page_with_media_in_a_script(options, media_server):
    media_server.pages["/post"] = '<title>My post</title><script>x={"f":"\\/clip.mp4","g":"%s"}</script>' % (
        f"{media_server.url}/clip.mp4".replace("/", "\\/")
    )
    assert names(core.download(f"{media_server.url}/post", options)) == ["My post [post].mp4"]


def test_several_files_on_a_page_need_the_playlist_option(tmp_path, media_server):
    media_server.pages["/post"] = '<title>Mix</title><a href="/clip.mp4">1</a><a href="/song.ogg">2</a>'
    first = core.download(f"{media_server.url}/post", core.Options(output_dir=tmp_path / "a"))
    assert names(first) == ["Mix [post].mp4"]
    assert any("Found 2 media files" in warning for warning in first.warnings)

    both = core.download(f"{media_server.url}/post", core.Options(output_dir=tmp_path / "b", playlist=True))
    assert names(both) == ["Mix [post-1].mp4", "Mix [post-2].mp3"]


def test_page_embedding_a_known_site(options, media_server, mock_site, clip):
    mock_site("youtube", clip(title="Embedded"))
    media_server.pages["/post"] = '<title>t</title><iframe data-src="//youtu.be/dQw4w9WgXcQ"></iframe>'
    assert names(core.download(f"{media_server.url}/post", options)) == ["Embedded [abc123].mp4"]


def test_page_without_media(options, media_server):
    media_server.pages["/post"] = "<title>Just text</title>"
    with pytest.raises(core.DownloadFailed, match="Unsupported URL"):
        core.download(f"{media_server.url}/post", options)


def test_extractor_order():
    with sites.create_ydl({"quiet": True}) as ydl:
        def pick(url):
            return next(ie for ie in ydl._ies.values() if ie.suitable(url)).ie_key()

        assert pick(f"https://suno.com/song/{ID}") == "Suno"
        assert pick("https://suno.com/@suno") == "Suno"
        assert pick("https://treblo.com/artist/zaptrem") == "Treblo"
        assert pick("https://youtu.be/dQw4w9WgXcQ") == "Youtube"
        assert pick("https://example.com/") == "Generic"
        assert isinstance(ydl.get_info_extractor("Generic"), sites.GenericIE)
