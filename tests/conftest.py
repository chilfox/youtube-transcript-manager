"""The HTTP test seam: the backend API driven in-process against a temporary project
folder and library root, with fake adapters injected."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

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
