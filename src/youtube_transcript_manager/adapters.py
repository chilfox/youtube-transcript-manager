"""Adapter boundary: the three things that touch the outside world.

The app factory receives an `Adapters` bundle, so tests inject fakes and the
console command injects the real implementations. Each protocol grows its methods
in the ticket that first needs them.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


class VideoSource(Protocol):
    """Resolves a URL into a playlist or single video, downloads one video to a target
    path with progress callbacks, and fetches one subtitle track (yt-dlp in production)."""


@dataclass(frozen=True)
class Segment:
    """One timed piece of recognised speech. Times are in seconds."""

    start: float
    end: float
    text: str


class Transcriber(Protocol):
    """Converts an audio or video file into timed segments (mlx-whisper + Breeze)."""

    def transcribe(self, media: Path) -> list[Segment]: ...


class Opener(Protocol):
    """Opens a file with the operating system's default application."""

    def open(self, path: Path) -> None: ...


@dataclass(frozen=True)
class Adapters:
    video_source: VideoSource
    # A factory, not an instance: each transcription worker creates its own
    # Transcriber once and reuses it, so the model is loaded once per worker.
    transcriber_factory: Callable[[], Transcriber]
    opener: Opener


class MacOpener:
    """Opens files with the macOS default app via `open`."""

    def open(self, path: Path) -> None:
        subprocess.run(["/usr/bin/open", str(path)], check=True)
