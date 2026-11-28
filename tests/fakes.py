"""Fake adapters injected at the adapter boundary.

They grow (playlists, subtitle tracks, delays, transcription failures) as the behaviours
that need them arrive.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from youtube_transcript_manager.adapters import (
    DownloadedVideo,
    DownloadOptions,
    Playlist,
    Segment,
    SingleVideo,
    SubtitleTrack,
    TranscriptionError,
    VideoDetails,
    VideoEntry,
    VideoSourceError,
    playlist_url,
    watch_url,
)


@dataclass(frozen=True)
class Placeholder:
    """What a fake download wrote into its MP4: which video, and how it was asked for."""

    video_id: str
    max_height: int
    connections: int

    @classmethod
    def read(cls, file: Path) -> Placeholder:
        return cls(**json.loads(file.read_text()))


@dataclass
class FakeVideo:
    id: str
    title: str
    language: str | None = None
    # The Subtitle tracks YouTube offers, each with its WebVTT text.
    subtitles: dict[SubtitleTrack, str] = field(default_factory=dict)
    # When set, the download writes a partial file and then fails with this reason.
    failure: str | None = None
    # When set, fetching any Subtitle track fails with this reason.
    subtitle_failure: str | None = None

    @property
    def url(self) -> str:
        return watch_url(self.id)

    def details(self) -> VideoDetails:
        return VideoDetails(
            id=self.id,
            title=self.title,
            language=self.language,
            subtitle_tracks=tuple(self.subtitles),
        )


@dataclass
class FakePlaylist:
    id: str
    title: str
    # Video ids in playlist order; a video may be listed more than once.
    video_ids: list[str]

    @property
    def url(self) -> str:
        return playlist_url(self.id)


@dataclass
class FakeVideoSource:
    """Scripted YouTube: videos are registered by id and resolved from their watch URL,
    playlists from their playlist URL or a watch URL carrying `list=`. Downloads write a
    placeholder MP4 (see `Placeholder`) recording what was asked for, and are recorded in
    `downloaded`."""

    videos: dict[str, FakeVideo] = field(default_factory=dict)
    playlists: dict[str, FakePlaylist] = field(default_factory=dict)
    downloaded: list[str] = field(default_factory=list)

    def add_video(
        self,
        video_id: str,
        title: str,
        *,
        language: str | None = None,
        subtitles: dict[SubtitleTrack, str] | None = None,
        failure: str | None = None,
    ) -> FakeVideo:
        video = FakeVideo(video_id, title, language, dict(subtitles or {}), failure)
        self.videos[video_id] = video
        return video

    def add_playlist(
        self, playlist_id: str, title: str, videos: list[tuple[str, str]]
    ) -> FakePlaylist:
        """Register a playlist of `(video id, title)` pairs, registering the videos too."""
        for video_id, video_title in videos:
            if video_id not in self.videos:
                self.add_video(video_id, video_title)
        playlist = FakePlaylist(playlist_id, title, [video_id for video_id, _ in videos])
        self.playlists[playlist_id] = playlist
        return playlist

    def resolve(self, url: str) -> SingleVideo | Playlist:
        # Like yt-dlp, a watch URL that carries `list=` resolves to the playlist.
        list_id = next(iter(parse_qs(urlsplit(url).query).get("list", [])), None)
        if list_id in self.playlists:
            playlist = self.playlists[list_id]
            entries = tuple(
                VideoEntry(
                    id=video_id,
                    title=self.videos[video_id].title,
                    url=watch_url(video_id),
                    index=position,
                )
                for position, video_id in enumerate(playlist.video_ids, 1)
            )
            return Playlist(playlist.id, playlist.title, playlist.url, entries)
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
        self.downloaded.append(video_id)
        if video.failure is not None:
            (work_dir / "video.f136.mp4.part").write_bytes(b"half")
            raise VideoSourceError(video.failure)
        on_progress(0.5)
        file = work_dir / "video.mp4"
        placeholder = Placeholder(video_id, options.max_height, options.connections)
        file.write_text(json.dumps(asdict(placeholder)))
        on_progress(1.0)
        return DownloadedVideo(file=file, details=video.details())

    def fetch_subtitle(self, video_id: str, track: SubtitleTrack, work_dir: Path) -> Path:
        video = self._video(video_id)
        if video.subtitle_failure is not None:
            raise VideoSourceError(video.subtitle_failure)
        try:
            vtt = video.subtitles[track]
        except KeyError:
            raise VideoSourceError(f"YouTube has no {track.language} WebVTT subtitles.") from None
        file = work_dir / f"subtitle.{track.language}.vtt"
        file.write_text(vtt, encoding="utf-8")
        return file

    def _video(self, video_id: str) -> FakeVideo:
        try:
            return self.videos[video_id]
        except KeyError:
            raise VideoSourceError("This video is unavailable") from None


@dataclass
class FakeTranscriber:
    """Scripted speech model: every file "says" `segments`, or fails with `failure`.
    Records which files it was asked to transcribe; `after` runs once it has succeeded."""

    segments: list[Segment] = field(default_factory=lambda: [Segment(0.0, 2.0, "大家好")])
    failure: str | None = None
    after: Callable[[], None] | None = None
    transcribed: list[Path] = field(default_factory=list)

    def transcribe(self, media: Path) -> list[Segment]:
        self.transcribed.append(media)
        if self.failure is not None:
            raise TranscriptionError(self.failure)
        if self.after is not None:
            self.after()
        return list(self.segments)


class RecordingOpener:
    def __init__(self) -> None:
        self.opened: list[Path] = []

    def open(self, path: Path) -> None:
        self.opened.append(path)
