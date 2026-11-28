"""Adapter boundary: the three things that touch the outside world.

The app factory receives an `Adapters` bundle, so tests inject fakes and the
console command injects the real implementations.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol


def watch_url(video_id: str) -> str:
    """The canonical YouTube watch URL of a video."""
    return f"https://www.youtube.com/watch?v={video_id}"


def playlist_url(playlist_id: str) -> str:
    """The canonical YouTube URL of a playlist."""
    return f"https://www.youtube.com/playlist?list={playlist_id}"


@dataclass(frozen=True)
class VideoEntry:
    """One video a URL resolved to. `index` is its 1-based playlist position, or None for a
    video submitted on its own. `url` is the video's canonical watch URL."""

    id: str
    title: str
    url: str
    index: int | None = None


@dataclass(frozen=True)
class SingleVideo:
    """A URL that resolved to one video."""

    video: VideoEntry


@dataclass(frozen=True)
class Playlist:
    """A URL that resolved to a playlist. `url` is the canonical playlist URL."""

    id: str
    title: str
    url: str
    entries: tuple[VideoEntry, ...]


@dataclass(frozen=True)
class SubtitleTrack:
    """A subtitle track YouTube offers for a video. `language` is YouTube's language key as
    reported (e.g. "zh", "zh-TW", "en"); `automatic` marks auto-generated tracks."""

    language: str
    automatic: bool


@dataclass(frozen=True)
class VideoDetails:
    """What a full look at one video reveals. `language` is None when YouTube does not
    report it."""

    id: str
    title: str
    language: str | None
    subtitle_tracks: tuple[SubtitleTrack, ...]


@dataclass(frozen=True)
class DownloadOptions:
    """How to download: the tallest video stream allowed, and how many connections to split
    one download across."""

    max_height: int
    connections: int


@dataclass(frozen=True)
class DownloadedVideo:
    """A finished download: an H.264/AAC MP4 inside the work folder, plus the video's
    details (gathered by the same extraction, so no second request is needed)."""

    file: Path
    details: VideoDetails


# Why a video could not be had. unavailable: the video itself is out of reach (private,
# members-only, age-restricted, removed, blocked in this country), so trying again will not
# help until that changes on YouTube. temporary: a network problem, or YouTube limiting
# requests; trying again later should work. error: anything else.
FailureKind = Literal["unavailable", "temporary", "error"]


class VideoSourceError(Exception):
    """The Video source could not do what was asked. `str()` is a reason meant for the
    user; `kind` says whether trying again could help."""

    def __init__(self, reason: str, kind: FailureKind = "error") -> None:
        super().__init__(reason)
        self.kind: FailureKind = kind


class VideoSource(Protocol):
    """YouTube, as the rest of the tool sees it (yt-dlp in production)."""

    def resolve(self, url: str) -> SingleVideo | Playlist:
        """Resolve a URL into one video or a playlist with its entries in order, each with its
        1-based position. A watch URL that carries `list=` resolves to that playlist. Entries
        carry no language or Subtitle tracks; those come from `probe()` or `download()`
        (docs/adr/0002)."""
        ...

    def probe(self, video_id: str) -> VideoDetails:
        """Look up one video's language and subtitle tracks without downloading it."""
        ...

    def download(
        self,
        video_id: str,
        work_dir: Path,
        options: DownloadOptions,
        on_progress: Callable[[float], None],
    ) -> DownloadedVideo:
        """Download one video into `work_dir`, an empty folder owned by the caller, reporting
        progress as a fraction from 0 to 1. Format policy: H.264 video + AAC audio at or below
        `options.max_height`, merged to MP4; otherwise the best stream at or below it,
        converted to MP4. Everything written, finished or not, stays inside `work_dir`."""
        ...

    def fetch_subtitle(self, video_id: str, track: SubtitleTrack, work_dir: Path) -> Path:
        """Download one subtitle track into `work_dir` as WebVTT and return its path."""
        ...


@dataclass(frozen=True)
class Segment:
    """One timed piece of recognised speech. Times are in seconds."""

    start: float
    end: float
    text: str


class TranscriptionError(Exception):
    """The speech model could not transcribe a file. `str()` is a reason meant for the
    user."""


class Transcriber(Protocol):
    """The speech model (mlx-whisper + Breeze-ASR-25 in production)."""

    def transcribe(self, media: Path) -> list[Segment]:
        """Recognise the speech in an audio or video file as timed segments in time order.
        Raises TranscriptionError."""
        ...


class TranscriptionWorker(Protocol):
    """One transcription worker: it creates its Transcriber (loading the speech model) once,
    the first time it is asked, and reuses it for every later file. A worker is used by one
    thread at a time."""

    def transcribe(self, media: Path) -> list[Segment]:
        """As `Transcriber.transcribe`. Raises TranscriptionError, or WorkerStoppedError
        when the worker itself is gone and must not be used again."""
        ...

    def close(self) -> None:
        """Stop the worker, abandoning a transcription in progress."""
        ...


class WorkerStoppedError(TranscriptionError):
    """The transcription worker stopped (crashed or was closed) and cannot be used again."""


class Opener(Protocol):
    """Opens a file with the operating system's default application."""

    def open(self, path: Path) -> None: ...


@dataclass(frozen=True)
class Adapters:
    video_source: VideoSource
    # Starts one transcription worker. The pipeline starts as many as the Settings allow
    # and keeps them for later files, so the model is loaded once per worker.
    transcription_worker: Callable[[], TranscriptionWorker]
    opener: Opener


class MacOpener:
    """Opens files with the macOS default app via `open`."""

    def open(self, path: Path) -> None:
        subprocess.run(["/usr/bin/open", str(path)], check=True)
