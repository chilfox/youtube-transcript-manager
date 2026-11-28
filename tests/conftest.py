"""The HTTP test seam: the backend API driven in-process against a temporary project
folder and library root, with fake adapters injected."""

from __future__ import annotations

import signal
import socket
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.fakes import FakeTranscriber, FakeVideoSource, RecordingOpener, RunningWorkers
from youtube_transcript_manager.adapters import Adapters, TranscriptionWorker
from youtube_transcript_manager.app import create_app
from youtube_transcript_manager.cli import Server
from youtube_transcript_manager.transcription_workers import InProcessWorker

# How long a test waits for the background pipeline before it fails.
WAIT_SECONDS = 10.0
# Seconds a stopping live server waits for open requests.
GRACE_PERIOD = 10


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--integration",
        action="store_true",
        default=False,
        help="run opt-in integration tests against the real yt-dlp / mlx-whisper",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if config.getoption("--integration"):
        return
    skip = pytest.mark.skip(reason="integration test; pass --integration to run")
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip)


@dataclass
class Harness:
    """One running instance of the tool, plus the knobs to restart it."""

    project_dir: Path
    default_library_root: Path
    static_dir: Path | None = None
    video_source: FakeVideoSource = field(default_factory=FakeVideoSource)
    transcriber: FakeTranscriber = field(default_factory=FakeTranscriber)
    opener: RecordingOpener = field(default_factory=RecordingOpener)
    # Serve over real HTTP on a free local port (for streams and the browser) rather than
    # in-process.
    live: bool = False
    # Starts one transcription worker; by default one that runs `transcriber` on the
    # calling thread.
    transcription_worker: Callable[[], TranscriptionWorker] | None = None
    # How many times a transcription worker loaded `transcriber`.
    models_loaded: int = 0
    # The transcription workers running, once started.
    workers: RunningWorkers | None = None
    # The running app, once started.
    app: FastAPI | None = None
    _client: httpx2.Client | None = None
    _server: LiveServer | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def settings_path(self) -> Path:
        return self.project_dir / "settings.json"

    @property
    def client(self) -> httpx2.Client:
        if self._client is None:
            self._client = self._start()
        return self._client

    @property
    def base_url(self) -> str:
        """Where the live instance is served."""
        self.client  # noqa: B018 (starts the instance)
        assert self._server is not None, "only a live Harness has a URL"
        return self._server.url

    @property
    def singles(self) -> Path:
        """The Singles Collection folder under the default library root."""
        return self.default_library_root / "Singles"

    def submit(self, url: str) -> dict[str, Any]:
        """Submit a URL as a Job, wait for it to finish and return the finished Job as the
        API reports it."""
        return self.wait_until_finished(self.start(url))

    def start(self, url: str) -> dict[str, Any]:
        """Submit a URL as a Job and return the Job as posted, without waiting for it."""
        response = self.client.post("/api/jobs", json={"url": url})
        assert response.status_code == 200, response.text
        job: dict[str, Any] = response.json()
        return job

    def job(self, job_id: int) -> dict[str, Any]:
        response = self.client.get(f"/api/jobs/{job_id}")
        assert response.status_code == 200, response.text
        job: dict[str, Any] = response.json()
        return job

    def statuses(self, job: dict[str, Any]) -> list[str]:
        """The current status of each video of `job`."""
        return [video["status"] for video in self.job(job["id"])["videos"]]

    def wait_for(self, condition: Callable[[], object], what: str) -> None:
        """Wait until `condition()` holds, failing the test after `WAIT_SECONDS`."""
        deadline = time.monotonic() + WAIT_SECONDS
        while not condition():
            if time.monotonic() > deadline:
                pytest.fail(f"Timed out waiting for {what}")
            time.sleep(0.005)

    def wait_until_finished(self, job: dict[str, Any]) -> dict[str, Any]:
        self.wait_for(
            lambda: all(s in ("done", "failed") for s in self.statuses(job)),
            f"Job {job['id']} to finish",
        )
        return self.job(job["id"])

    def download(self, video_id: str, title: str) -> dict[str, Any]:
        """Register a video with the fake Video source and submit its URL."""
        return self.submit(self.video_source.add_video(video_id, title).url)

    def collection(self, name: str) -> Path:
        """A Collection folder under the default library root."""
        return self.default_library_root / name

    def update(self, collection: str) -> dict[str, Any]:
        """Press Update on a Collection and return the Job it started, once finished."""
        response = self.client.post(f"/api/collections/{quote(collection, safe='')}/update")
        assert response.status_code == 200, response.text
        job: dict[str, Any] = response.json()
        return self.wait_until_finished(job)

    def videos(self, collection: str) -> list[dict[str, Any]]:
        response = self.client.get(f"/api/collections/{quote(collection, safe='')}/videos")
        assert response.status_code == 200, response.text
        videos: list[dict[str, Any]] = response.json()
        return videos

    def open(self, collection: str, file: str) -> int:
        """Ask to open a video; returns the HTTP status."""
        path = f"/api/collections/{quote(collection, safe='')}/videos/{quote(file, safe='')}/open"
        return self.client.post(path).status_code

    def change_settings(self, **changes: Any) -> None:
        settings = self.client.get("/api/settings").json()
        response = self.client.put("/api/settings", json={**settings, **changes})
        assert response.status_code == 200, response.text

    def restart(self) -> httpx2.Client:
        """Stop the current instance (if any) and start a fresh one on the same folders."""
        self.stop()
        return self.client

    def stop(self) -> None:
        if self._client is not None:
            self._client.__exit__(None, None, None)
            self._client = None
        self.stop_server()

    def stop_server(self) -> None:
        """Stop the live server as Ctrl-C stops the tool's, leaving the client open."""
        if self._server is not None:
            self._server.stop()
            self._server = None

    def _load_model(self) -> FakeTranscriber:
        with self._lock:
            self.models_loaded += 1
        return self.transcriber

    def _start(self) -> httpx2.Client:
        self.workers = RunningWorkers(
            self.transcription_worker or (lambda: InProcessWorker(self._load_model))
        )
        app = create_app(
            settings_path=self.settings_path,
            adapters=Adapters(
                video_source=self.video_source,
                transcription_worker=self.workers,
                opener=self.opener,
            ),
            default_library_root=self.default_library_root,
            static_dir=self.static_dir,
        )
        self.app = app
        if self.live:
            self._server = LiveServer(app)
            return httpx2.Client(base_url=self._server.url, timeout=WAIT_SECONDS)
        client = TestClient(app)
        client.__enter__()
        return client


class LiveServer:
    """Serves an app on a free local port, on a background thread, with the server the
    console command uses."""

    def __init__(self, app: FastAPI) -> None:
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._socket.bind(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self._socket.getsockname()[1]}"
        self._server = Server(app, log_level="warning", timeout_graceful_shutdown=GRACE_PERIOD)
        self._thread = threading.Thread(
            target=self._server.run, kwargs={"sockets": [self._socket]}, daemon=True
        )
        self._thread.start()
        deadline = time.monotonic() + WAIT_SECONDS
        while not self._server.started:
            if time.monotonic() > deadline or not self._thread.is_alive():
                raise RuntimeError("The live server did not start")
            time.sleep(0.01)

    def stop(self) -> None:
        self._server.handle_exit(signal.SIGINT, None)
        self._thread.join(WAIT_SECONDS + GRACE_PERIOD)
        self._socket.close()


@pytest.fixture
def harness(tmp_path: Path) -> Iterator[Harness]:
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    h = Harness(project_dir=project_dir, default_library_root=tmp_path / "library")
    yield h
    h.stop()


@pytest.fixture
def client(harness: Harness) -> TestClient:
    client = harness.client
    assert isinstance(client, TestClient)
    return client


@pytest.fixture
def live(tmp_path: Path) -> Iterator[Harness]:
    """A Harness served over real HTTP."""
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    h = Harness(project_dir=project_dir, default_library_root=tmp_path / "library", live=True)
    yield h
    h.stop()


def visible_files(folder: Path) -> list[str]:
    """What Finder shows in `folder` (hidden entries excluded), sorted."""
    return sorted(p.name for p in folder.iterdir() if not p.name.startswith("."))
