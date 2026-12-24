"""Localhost UI.

Downloads run with the user's browser cookies, so other websites open in that browser
must not be able to drive this server. It only binds to the loopback interface, only
answers to loopback host names (DNS rebinding), and only accepts same-origin JSON
writes (cross-site request forgery).
"""

from __future__ import annotations

import logging
import threading
import uuid
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, abort, jsonify, request, send_file

from . import core, runner

MAX_PARALLEL_DOWNLOADS = 2
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost"}


@dataclass
class Job:
    url: str
    options: core.Options
    auto_update: bool = True
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    status: str = "queued"  # queued, updating, downloading, processing, done, failed, cancelled
    progress: core.Progress | None = None
    result: core.Result | None = None
    error: str | None = None
    cancel: threading.Event = field(default_factory=threading.Event)

    def run(self) -> None:
        if self.cancel.is_set():
            self.status = "cancelled"
            return
        self.status = "downloading"
        try:
            self.result = runner.download(
                self.url,
                self.options,
                auto_update=self.auto_update,
                on_progress=self._on_progress,
                is_cancelled=self.cancel.is_set,
            )
            self.status = "done"
        except core.Cancelled:
            self.status = "cancelled"
        except (ValueError, core.DownloadFailed) as error:
            self.error = str(error)
            self.status = "failed"
        except Exception as error:  # a crash must not leave the job "downloading" forever
            self.error = f"Unexpected error: {error}"
            self.status = "failed"
            raise

    def _on_progress(self, progress: core.Progress) -> None:
        self.progress = progress
        self.status = progress.status

    def to_json(self) -> dict:
        progress, result = self.progress, self.result
        return {
            "id": self.id,
            "url": self.url,
            "format": self.options.format,
            "status": self.status,
            "title": result.title if result else progress.title if progress else None,
            "percent": progress.percent if progress else None,
            "speed": progress.speed if progress else None,
            "eta": progress.eta if progress else None,
            "files": [path.name for path in result.files] if result else [],
            "errors": result.errors if result else [self.error] if self.error else [],
            "warnings": result.warnings if result else [],
        }


def create_app(
    output_dir: Path = core.DEFAULT_OUTPUT_DIR,
    browser: str | None = core.DEFAULT_BROWSER,
    auto_update: bool = True,
) -> Flask:
    app = Flask(__name__)
    defaults = core.Options(output_dir=output_dir, cookies_from_browser=browser)
    jobs: dict[str, Job] = {}
    executor = ThreadPoolExecutor(MAX_PARALLEL_DOWNLOADS, thread_name_prefix="download")

    def find_job(job_id: str) -> Job:
        return jobs.get(job_id) or abort(404)

    @app.before_request
    def only_local_same_origin():
        if urlsplit(f"//{request.host}").hostname not in _LOOPBACK_HOSTS:
            abort(403)
        if request.method == "POST":
            origin = request.headers.get("Origin")
            if origin is not None and origin != request.host_url.rstrip("/"):
                abort(403)
            if not request.is_json:
                abort(415)

    @app.get("/")
    def index():
        return app.send_static_file("index.html")

    @app.get("/api/config")
    def config():
        return jsonify(browser=browser, output_dir=str(output_dir))

    @app.get("/api/jobs")
    def list_jobs():
        return jsonify([job.to_json() for job in reversed(list(jobs.values()))])

    @app.post("/api/jobs")
    def create_job():
        data = request.get_json()
        if not isinstance(data, dict):
            return jsonify(error="Expected a JSON object."), 400
        max_height = data.get("max_height")
        if max_height is not None and (type(max_height) is not int or max_height <= 0):
            return jsonify(error="max_height must be a positive number."), 400
        options = replace(
            defaults,
            format=data.get("format", defaults.format),
            max_height=max_height,
            playlist=data.get("playlist") is True,
            # The page can turn cookies off, but not choose which browser is read.
            cookies_from_browser=browser if data.get("cookies", True) is True else None,
        )
        try:
            url = core.validate_url(str(data.get("url", "")))
            core.build_params(options)
        except ValueError as error:
            return jsonify(error=str(error)), 400
        job = Job(url, options, auto_update)
        jobs[job.id] = job
        executor.submit(job.run)
        return jsonify(job.to_json()), 201

    @app.post("/api/jobs/<job_id>/cancel")
    def cancel_job(job_id: str):
        job = find_job(job_id)
        job.cancel.set()
        return jsonify(job.to_json())

    @app.get("/api/jobs/<job_id>/files/<int:index>")
    def job_file(job_id: str, index: int):
        job = find_job(job_id)
        if not job.result or index >= len(job.result.files):
            abort(404)
        path = job.result.files[index].resolve()
        if not path.is_file():
            abort(404)
        return send_file(path, as_attachment=True, download_name=path.name)

    def shut_down() -> None:
        for job in list(jobs.values()):
            job.cancel.set()
        executor.shutdown(wait=True, cancel_futures=True)

    app.extensions["shut_down_downloads"] = shut_down
    return app


def serve(output_dir: Path, browser: str | None, port: int, open_browser: bool, auto_update: bool) -> None:
    app = create_app(output_dir, browser, auto_update)
    url = f"http://127.0.0.1:{port}"
    if open_browser:
        timer = threading.Timer(1, webbrowser.open, [url])
        timer.daemon = True
        timer.start()
    # The page polls for progress, so don't log every request.
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    print(f"Open {url} (Ctrl+C to stop)")
    try:
        app.run(host="127.0.0.1", port=port, threaded=True)
    finally:
        app.extensions["shut_down_downloads"]()
