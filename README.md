# Video Downloader

Download video (MP4) or audio (MP3) from YouTube, Instagram, X and
[the many other sites yt-dlp supports](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md),
from the command line or a page on localhost. It reads your login cookies from Brave, so it can
download what you can see in your browser.

For personal use. Only download what you have the right to.

![The localhost UI](static/menu_screenshot.png)

## Install

You need:

- Python 3.11 or newer
- [ffmpeg](https://ffmpeg.org/download.html) (macOS: `brew install ffmpeg`)
- [Deno](https://deno.com/) or a recent Node.js, which yt-dlp uses for YouTube (macOS: `brew install deno`)

```bash
git clone https://github.com/EricSpencer00/youtubeDL.git
cd youtubeDL
python3 -m venv venv
source venv/bin/activate   # Windows: .\venv\Scripts\activate
pip install -e .
```

## Localhost UI

```bash
youtubedl ui
```

This opens <http://127.0.0.1:8765>. `./run.sh` does the same on macOS and Linux, and also handles
the virtual environment and updates yt-dlp first.

The page is only reachable from your own computer. Use `--port` to change the port and `--no-open`
to stop it opening a tab. Cancelling a download leaves its `.part` file, so that downloading the same
URL again can resume.

## Command line

```bash
youtubedl "https://www.youtube.com/watch?v=..."
youtubedl -f mp3 "https://www.youtube.com/watch?v=..."
youtubedl --max-height 1080 -o ~/Movies "https://x.com/.../status/..." "https://www.instagram.com/reel/..."
```

| Option | Meaning |
| --- | --- |
| `-f`, `--format` | `mp4` (default) or `mp3` |
| `--max-height` | Prefer video no taller than this, e.g. `1080` |
| `-o`, `--output-dir` | Where to save files (default `~/Downloads`) |
| `--playlist` | If a video URL also names a playlist, download all of it |
| `--cookies-from-browser` | Browser to read cookies from (default `brave`) |
| `--no-cookies` | Do not read browser cookies |

A URL that is itself a playlist, channel or multi-video post always downloads every video in it.

## Cookies

Cookies come from Brave by default. If you have several Brave profiles, the most recently used one
is read. To choose one, use its folder name (the last part of "Profile Path" on `brave://version`):

```bash
youtubedl --cookies-from-browser "brave:Profile 1" URL
youtubedl ui --cookies-from-browser "brave:Profile 1"
```

`chrome`, `firefox`, `safari`, `edge` and others work too. On macOS, you may be asked to allow access
to "Brave Safe Storage" in your keychain. On Windows, yt-dlp often cannot decrypt cookies from
Brave and other Chromium browsers; use Firefox there.

Cookies are read on your computer for each download, are only sent to the sites they belong to, and
are not saved by this tool. Sites can restrict accounts that download a lot, so use `--no-cookies`
for public videos if that worries you.

## Troubleshooting

- **A site stopped working:** update yt-dlp with `pip install -U "yt-dlp[default,curl-cffi]"`.
- **"Could not read cookies from brave":** check that Brave is installed and you have opened it at
  least once, or use `--no-cookies`.
- **Instagram or X photos:** only video and audio are supported.

## Tests

```bash
pip install -e ".[test]"
pytest
```

The tests replace the YouTube, Instagram and X extractors with mocks and never use the internet.
They need ffmpeg.

## License

MIT. See [LICENSE](LICENSE).

## Brave button

With `youtubedl ui` running, open `brave://extensions`, turn on Developer mode, choose **Load unpacked** and pick `extension/`. The button opens the downloader with the current page filled in.
