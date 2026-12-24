"""The process handling is tested with real child processes, the updates with a fake pip."""

import subprocess
import time

import pytest

from youtubedl import core, runner, updates


@pytest.fixture
def options(tmp_path):
    return core.Options(output_dir=tmp_path / "out", cookies_from_browser=None)


def test_download_in_child_process(options, media_server):
    seen = []
    result = runner.download(f"{media_server.url}/clip.mp4", options, auto_update=False, on_progress=seen.append)
    assert result.files == [options.output_dir / "clip [clip].mp4"]
    assert result.files[0].is_file()
    assert {progress.status for progress in seen} == {"downloading", "processing"}


def test_failure_in_child_process(options, media_server):
    with pytest.raises(core.DownloadFailed, match="404") as error:
        runner.download(f"{media_server.url}/missing.mp4", options, auto_update=False)
    assert error.value.may_be_outdated


def test_modules_in_the_current_directory_are_not_imported(options, media_server, tmp_path, monkeypatch):
    (tmp_path / "json.py").write_text("raise SystemExit('planted')")
    monkeypatch.chdir(tmp_path)
    assert runner.download(f"{media_server.url}/clip.mp4", options, auto_update=False).files


def test_cancel_child_process(options, media_server):
    started = time.monotonic()
    with pytest.raises(core.Cancelled):
        runner.download(f"{media_server.url}/clip.mp4", options, auto_update=False, is_cancelled=lambda: True)
    assert time.monotonic() - started < 15


class FakeSetup:
    """yt-dlp "1" is installed; downloads work from version ``works_with`` on."""

    def __init__(self, monkeypatch, tmp_path, *, stable="1", nightly="2.dev", works_with="2.dev"):
        self.version = "1"
        self.attempts, self.installs = [], []
        self.failure = core.DownloadFailed("site changed", may_be_outdated=True)
        available = {updates.STABLE: stable, updates.NIGHTLY: nightly}

        def pip(command, **kwargs):
            self.installs.append(command[-1])
            new = available[command[-1]]
            if new is None:
                return subprocess.CompletedProcess(command, 1, "", "noise\nno network")
            self.version = new
            return subprocess.CompletedProcess(command, 0, "", "")

        def worker(url, options, on_progress, is_cancelled):
            self.attempts.append(self.version)
            if self.version != works_with:
                raise self.failure
            return core.Result("t", [])

        monkeypatch.setattr(updates.sys, "prefix", str(tmp_path))
        monkeypatch.setattr(updates.subprocess, "run", pip)
        monkeypatch.setattr(updates, "installed_version", lambda: self.version)
        monkeypatch.setattr(runner, "_run_worker", worker)

    def download(self, **kwargs):
        return runner.download("https://e.com/1", **kwargs)


def test_failed_download_updates_and_retries(monkeypatch, tmp_path):
    setup = FakeSetup(monkeypatch, tmp_path)
    seen = []
    setup.download(on_progress=seen.append)
    assert setup.installs == [updates.STABLE, updates.NIGHTLY]
    assert setup.attempts == ["1", "2.dev"]
    assert [progress.status for progress in seen] == ["updating", "updating"]


def test_update_checks_are_limited(monkeypatch, tmp_path):
    setup = FakeSetup(monkeypatch, tmp_path, nightly="1")
    for _ in range(3):
        with pytest.raises(core.DownloadFailed, match="site changed"):
            setup.download()
    assert setup.installs == [updates.STABLE, updates.NIGHTLY]
    assert setup.attempts == ["1", "1", "1"]


def test_working_download_only_checks_stable(monkeypatch, tmp_path):
    setup = FakeSetup(monkeypatch, tmp_path, stable="1.1", works_with="1.1")
    setup.download()
    setup.download()
    assert setup.installs == [updates.STABLE]


def test_no_update_for_problems_on_this_computer(monkeypatch, tmp_path):
    setup = FakeSetup(monkeypatch, tmp_path)
    setup.failure = core.DownloadFailed("ffmpeg is required")
    with pytest.raises(core.DownloadFailed):
        setup.download()
    assert updates.NIGHTLY not in setup.installs


def test_updates_can_be_turned_off(monkeypatch, tmp_path):
    setup = FakeSetup(monkeypatch, tmp_path)
    with pytest.raises(core.DownloadFailed):
        setup.download(auto_update=False)
    assert (setup.installs, setup.attempts) == ([], ["1"])


def test_failed_update_does_not_block_downloads(monkeypatch, tmp_path):
    setup = FakeSetup(monkeypatch, tmp_path, stable=None, works_with="1")
    assert setup.download().warnings == ["Could not update yt-dlp: no network"]


def test_update_waits_for_running_downloads(monkeypatch, tmp_path):
    setup = FakeSetup(monkeypatch, tmp_path)
    monkeypatch.setattr(runner, "_active", 1)
    monkeypatch.setattr(runner, "_WAIT_FOR_OTHER_DOWNLOADS", 0.05)
    with pytest.raises(core.DownloadFailed):
        setup.download()
    assert setup.installs == []
