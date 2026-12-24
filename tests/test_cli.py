from pathlib import Path

import pytest

from youtubedl import cli, core, runner, web


@pytest.fixture
def downloads(monkeypatch):
    """Replace runner.download; URLs containing "bad" fail."""
    calls = []

    def download(url, options, *, auto_update, on_progress):
        calls.append((url, options))
        if "bad" in url:
            raise core.DownloadFailed("it broke")
        return core.Result("t", [Path("/out/t.mp4")])

    monkeypatch.setattr(runner, "download", download)
    return calls


def test_defaults(downloads, capsys):
    assert cli.main(["https://x.com/a/status/1"]) == 0
    assert downloads == [("https://x.com/a/status/1", core.Options())]
    assert downloads[0][1].cookies_from_browser == "brave"
    assert capsys.readouterr().out == "/out/t.mp4\n"


def test_all_options(downloads):
    cli.main(["-f", "mp3", "--max-height", "720", "-o", "/music", "--playlist",
              "--cookies-from-browser", "brave:Profile 1", "https://e.com/1"])
    assert downloads[0][1] == core.Options("mp3", 720, Path("/music"), "brave:Profile 1", True)


def test_no_cookies(downloads):
    cli.main(["--no-cookies", "https://e.com/1"])
    assert downloads[0][1].cookies_from_browser is None


def test_failure_does_not_stop_later_urls(downloads, capsys):
    assert cli.main(["https://e.com/bad", "https://e.com/good"]) == 1
    captured = capsys.readouterr()
    assert "Error: it broke" in captured.err
    assert captured.out == "/out/t.mp4\n"


def test_partial_playlist_failure_sets_exit_code(monkeypatch, capsys):
    monkeypatch.setattr(runner, "download", lambda *a, **k: core.Result("t", [Path("/a.mp4")], ["item 2 failed"]))
    assert cli.main(["https://e.com/1"]) == 1
    assert "item 2 failed" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [
    [],
    ["--cookies-from-browser", "netscape", "https://e.com"],
    ["--max-height", "0", "https://e.com"],
    ["-f", "avi", "https://e.com"],
])
def test_bad_arguments(argv, downloads):
    with pytest.raises(SystemExit) as error:
        cli.main(argv)
    assert error.value.code == 2
    assert downloads == []


def test_ui_command(monkeypatch):
    calls = []
    monkeypatch.setattr(web, "serve", lambda **kwargs: calls.append(kwargs))
    assert cli.main(["ui", "--port", "9000", "--no-open", "-o", "/v"]) == 0
    assert calls == [{"output_dir": Path("/v"), "browser": "brave", "port": 9000, "open_browser": False,
                      "auto_update": True}]


def test_ctrl_c(monkeypatch):
    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(runner, "download", interrupt)
    assert cli.main(["https://e.com/1"]) == 130


def test_no_update(monkeypatch):
    seen = []
    monkeypatch.setattr(runner, "download", lambda *a, auto_update, **k: seen.append(auto_update) or core.Result("t", []))
    cli.main(["https://e.com/1"])
    cli.main(["--no-update", "https://e.com/1"])
    assert seen == [True, False]
