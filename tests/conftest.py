"""The HTTP test seam: the backend API driven in-process against a temporary project
folder and library root, with fake adapters injected."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from tests.fakes import FakeTranscriber, FakeVideoSource, RecordingOpener
from youtube_transcript_manager.adapters import Adapters
from youtube_transcript_manager.app import create_app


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
    _client: TestClient | None = None

    @property
    def settings_path(self) -> Path:
        return self.project_dir / "settings.json"

    @property
    def client(self) -> TestClient:
        if self._client is None:
            self._client = self._start()
        return self._client

    @property
    def singles(self) -> Path:
        """The Singles Collection folder under the default library root."""
        return self.default_library_root / "Singles"

    def submit(self, url: str) -> dict[str, Any]:
        """Submit a URL as a Job and return the Job as the API reports it."""
        response = self.client.post("/api/jobs", json={"url": url})
        assert response.status_code == 200, response.text
        job: dict[str, Any] = response.json()
        return job

    def download(self, video_id: str, title: str) -> dict[str, Any]:
        """Register a video with the fake Video source and submit its URL."""
        return self.submit(self.video_source.add_video(video_id, title).url)

    def collection(self, name: str) -> Path:
        """A Collection folder under the default library root."""
        return self.default_library_root / name

    def update(self, collection: str) -> dict[str, Any]:
        """Press Update on a Collection and return the Job it started."""
        response = self.client.post(f"/api/collections/{quote(collection, safe='')}/update")
        assert response.status_code == 200, response.text
        job: dict[str, Any] = response.json()
        return job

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

    def restart(self) -> TestClient:
        """Stop the current instance (if any) and start a fresh one on the same folders."""
        self.stop()
        return self.client

    def stop(self) -> None:
        if self._client is not None:
            self._client.__exit__(None, None, None)
            self._client = None

    def _start(self) -> TestClient:
        app = create_app(
            settings_path=self.settings_path,
            adapters=Adapters(
                video_source=self.video_source,
                transcriber_factory=lambda: self.transcriber,
                opener=self.opener,
            ),
            default_library_root=self.default_library_root,
            static_dir=self.static_dir,
        )
        client = TestClient(app)
        client.__enter__()
        return client


@pytest.fixture
def harness(tmp_path: Path) -> Iterator[Harness]:
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    h = Harness(project_dir=project_dir, default_library_root=tmp_path / "library")
    yield h
    h.stop()


@pytest.fixture
def client(harness: Harness) -> TestClient:
    return harness.client


def visible_files(folder: Path) -> list[str]:
    """What Finder shows in `folder` (hidden entries excluded), sorted."""
    return sorted(p.name for p in folder.iterdir() if not p.name.startswith("."))
