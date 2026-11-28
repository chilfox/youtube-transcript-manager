"""Fake adapters injected at the adapter boundary.

They grow (playlists, subtitle tracks, delays, transcription failures) as the behaviours
that need them arrive.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from youtube_transcript_manager.adapters import (
    DownloadedVideo,
    DownloadOptions,
    Playlist,
    Segment,
    SingleVideo,
    SubtitleTrack,
    VideoDetails,
    VideoEntry,
    VideoSourceError,
)


def watch_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


@dataclass
class FakeVideo:
    id: str
    title: str
    language: str | None = None
    subtitle_tracks: tuple[SubtitleTrack, ...] = ()
    # When set, the download writes a partial file and then fails with this reason.
    failure: str | None = None

    @property
    def url(self) -> str:
        return watch_url(self.id)

    @property
    def content(self) -> bytes:
        return f"fake mp4 of {self.id}".encode()

    def details(self) -> VideoDetails:
        return VideoDetails(
            id=self.id,
            title=self.title,
            language=self.language,
            subtitle_tracks=self.subtitle_tracks,
        )


@dataclass(frozen=True)
class DownloadCall:
    video_id: str
    options: DownloadOptions


@dataclass
class FakeVideoSource:
    """Scripted YouTube: videos are registered by id and resolved from their watch URL.
    Downloads write a placeholder MP4 whose content names the video."""

    videos: dict[str, FakeVideo] = field(default_factory=dict)
    downloads: list[DownloadCall] = field(default_factory=list)

    def add_video(self, video_id: str, title: str, *, failure: str | None = None) -> FakeVideo:
        video = FakeVideo(video_id, title, failure=failure)
        self.videos[video_id] = video
        return video

    def resolve(self, url: str) -> SingleVideo | Playlist:
        for video in self.videos.values():
            if video.url == url:
                return SingleVideo(VideoEntry(id=video.id, title=video.title, url=video.url))
        raise VideoSourceError(f"Nothing found at {url}")

    def probe(self, video_id: str) -> VideoDetails:
        return self._video(video_id).details()

    def download(
        self,
        video_id: str,
        work_dir: Path,
        options: DownloadOptions,
        on_progress: Callable[[float], None],
    ) -> DownloadedVideo:
        video = self._video(video_id)
        self.downloads.append(DownloadCall(video_id, options))
        if video.failure is not None:
            (work_dir / "video.f136.mp4.part").write_bytes(video.content[:4])
            raise VideoSourceError(video.failure)
        on_progress(0.5)
        file = work_dir / "video.mp4"
        file.write_bytes(video.content)
        on_progress(1.0)
        return DownloadedVideo(file=file, details=video.details())

    def fetch_subtitle(self, video_id: str, track: SubtitleTrack, work_dir: Path) -> Path:
        raise NotImplementedError("scripted subtitle tracks arrive with YouTube subtitles")

    def _video(self, video_id: str) -> FakeVideo:
        try:
            return self.videos[video_id]
        except KeyError:
            raise VideoSourceError("This video is unavailable") from None


class FakeTranscriber:
    def __init__(self, segments: list[Segment] | None = None) -> None:
        self.segments = segments or []

    def transcribe(self, media: Path) -> list[Segment]:
        return list(self.segments)


class RecordingOpener:
    def __init__(self) -> None:
        self.opened: list[Path] = []

    def open(self, path: Path) -> None:
        self.opened.append(path)
