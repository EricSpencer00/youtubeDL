import threading
import time

import pytest

from youtubedl import core, runner, web

URL = "https://x.com/someone/status/1577855540407197696"


@pytest.fixture
def client(tmp_path):
    app = web.create_app(tmp_path, "brave:Work")
    yield app.test_client()
    app.extensions["shut_down_downloads"]()


def wait_for(client, *statuses):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        job = client.get("/api/jobs").json[0]
        if job["status"] in statuses:
            return job
        time.sleep(0.02)
    pytest.fail(f"job never reached {statuses}: {job}")


def test_page_and_config(client, tmp_path):
    assert b"Video Downloader" in client.get("/").data
    assert client.get("/api/config").json == {"browser": "brave:Work", "output_dir": str(tmp_path)}


def test_download_end_to_end(client, mock_site, clip, browser_cookies, tmp_path, monkeypatch):
    # Stay in this process, where the extractors and cookies are mocked.
    monkeypatch.setattr(runner, "download", lambda *args, auto_update, **kwargs: core.download(*args, **kwargs))
    mock_site("x", clip(title="Post"))

    assert client.post("/api/jobs", json={"url": URL}).status_code == 201
    job = wait_for(client, "done", "failed")

    assert (job["status"], job["title"], job["files"]) == ("done", "Post", ["Post [abc123].mp4"])
    assert browser_cookies == [("brave", "Work")]
    response = client.get(f"/api/jobs/{job['id']}/files/0")
    assert response.data == (tmp_path / "Post [abc123].mp4").read_bytes()
    assert response.headers["Content-Disposition"].startswith("attachment")
    assert client.get(f"/api/jobs/{job['id']}/files/1").status_code == 404


def test_request_options_reach_the_downloader(client, monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(runner, "download", lambda url, options, **k: seen.append(options) or core.Result("t", []))

    client.post("/api/jobs", json={
        "url": URL, "format": "mp3", "max_height": 720, "playlist": True, "cookies": False,
    })
    wait_for(client, "done")

    assert seen == [core.Options("mp3", 720, tmp_path, None, True)]


@pytest.mark.parametrize(("error", "message"), [
    (core.DownloadFailed("private post"), "private post"),
    (RuntimeError("boom"), "Unexpected error: boom"),
])
def test_failures_are_shown(client, monkeypatch, error, message):
    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(runner, "download", fail)
    client.post("/api/jobs", json={"url": URL})
    assert wait_for(client, "failed")["errors"] == [message]


def test_cancel(client, monkeypatch):
    started = threading.Event()

    def download(url, options, *, auto_update, on_progress, is_cancelled):
        started.set()
        while not is_cancelled():
            time.sleep(0.01)
        raise core.Cancelled

    monkeypatch.setattr(runner, "download", download)
    job_id = client.post("/api/jobs", json={"url": URL}).json["id"]
    assert started.wait(5)
    assert client.post(f"/api/jobs/{job_id}/cancel", json={}).status_code == 200
    wait_for(client, "cancelled")


@pytest.mark.parametrize("body", [
    [], {}, {"url": "file:///etc/passwd"}, {"url": URL, "format": "exe"}, {"url": URL, "max_height": "big"},
    {"url": URL, "max_height": -1}, {"url": URL, "format": ["mp4"]},
])
def test_bad_requests(client, body):
    response = client.post("/api/jobs", json=body)
    assert response.status_code == 400
    assert response.json["error"]
    assert client.get("/api/jobs").json == []


def test_unknown_job(client):
    assert client.post("/api/jobs/nope/cancel", json={}).status_code == 404
    assert client.get("/api/jobs/nope/files/0").status_code == 404


def test_other_websites_cannot_use_the_server(client):
    body = {"url": URL}
    # DNS rebinding: a hostile domain pointing at 127.0.0.1.
    assert client.get("/api/jobs", headers={"Host": "evil.example"}).status_code == 403
    # Cross-origin fetch, and an HTML form (which cannot send application/json).
    assert client.post("/api/jobs", json=body, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/jobs", json=body, headers={"Origin": "null"}).status_code == 403
    assert client.post("/api/jobs", data=body).status_code == 415
    assert client.get("/api/jobs").json == []
