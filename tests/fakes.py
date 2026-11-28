"""Fake adapters injected at the adapter boundary.

They grow (playlists, subtitle tracks, delays, transcription failures) as the behaviours
that need them arrive. Downloads and transcriptions can be held mid-way by a `Gate`, so
tests can observe the pipeline while work is in flight; both fakes count how many calls
are in flight at once.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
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
    TranscriptionWorker,
    VideoDetails,
    VideoEntry,
    VideoSourceError,
    playlist_url,
    watch_url,
)

# How long held work waits for its gate before giving up, so a broken test cannot hang.
GATE_TIMEOUT = 10.0


class Gate:
    """Holds work until opened."""

    def __init__(self) -> None:
        self._opened = threading.Event()

    def open(self) -> None:
        self._opened.set()

    def pass_through(self) -> None:
        if not self._opened.wait(GATE_TIMEOUT):
            raise TimeoutError("the test never opened this gate")


class InFlight:
    """Counts calls in progress, and the most there ever were at once."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.now = 0
        self.most = 0

    @contextmanager
    def track(self) -> Iterator[None]:
        with self._lock:
            self.now += 1
            self.most = max(self.most, self.now)
        try:
            yield
        finally:
            with self._lock:
                self.now -= 1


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
    # When set, the download writes a partial file and then fails with this reason (a
    # plain reason fails as an "error").
    failure: str | VideoSourceError | None = None
    # When set, fetching any Subtitle track fails with this reason.
    subtitle_failure: str | None = None
    # When set, the download reports `held_at` progress, then waits for the gate.
    gate: Gate | None = None
    held_at: float = 0.25
    # When set, looking the video up (`probe`) waits for the gate.
    probe_gate: Gate | None = None
    # When set, the download is a copy of this media file rather than a placeholder.
    media: Path | None = None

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
    `downloaded`; resolved URLs are recorded in `resolved`."""

    videos: dict[str, FakeVideo] = field(default_factory=dict)
    playlists: dict[str, FakePlaylist] = field(default_factory=dict)
    downloaded: list[str] = field(default_factory=list)
    # Every URL asked to be resolved, in order.
    resolved: list[str] = field(default_factory=list)
    # When set, resolving any URL fails with this error.
    resolve_failure: VideoSourceError | None = None
    in_flight: InFlight = field(default_factory=InFlight)

    def add_video(
        self,
        video_id: str,
        title: str,
        *,
        language: str | None = None,
        subtitles: dict[SubtitleTrack, str] | None = None,
        failure: str | VideoSourceError | None = None,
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
        self.resolved.append(url)
        if self.resolve_failure is not None:
            raise self.resolve_failure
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
        video = self._video(video_id)
        if video.probe_gate is not None:
            video.probe_gate.pass_through()
        return video.details()

    def download(
        self,
        video_id: str,
        work_dir: Path,
        options: DownloadOptions,
        on_progress: Callable[[float], None],
    ) -> DownloadedVideo:
        with self.in_flight.track():
            return self._download(video_id, work_dir, options, on_progress)

    def hold(self, video_id: str) -> Gate:
        """Make the download of `video_id` wait part-way until the returned gate opens."""
        gate = Gate()
        self.videos[video_id].gate = gate
        return gate

    def hold_probe(self, video_id: str) -> Gate:
        """Make looking up `video_id` wait until the returned gate opens."""
        gate = Gate()
        self.videos[video_id].probe_gate = gate
        return gate

    def _download(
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
            if isinstance(video.failure, VideoSourceError):
                raise video.failure
            raise VideoSourceError(video.failure)
        if video.gate is not None:
            on_progress(video.held_at)
            video.gate.pass_through()
        on_progress(0.5)
        file = work_dir / "video.mp4"
        if video.media is not None:
            shutil.copyfile(video.media, file)
        else:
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
    """Scripted speech model: every file "says" `segments`, or fails with `failure` (or
    with its reason in `failures`, by file name). Records which files it was asked to
    transcribe; `after` runs once it has succeeded."""

    segments: list[Segment] = field(default_factory=lambda: [Segment(0.0, 2.0, "大家好")])
    failure: str | None = None
    failures: dict[str, str] = field(default_factory=dict)
    after: Callable[[], None] | None = None
    transcribed: list[Path] = field(default_factory=list)
    in_flight: InFlight = field(default_factory=InFlight)
    # Files whose transcription waits for a gate, by file name.
    gates: dict[str, Gate] = field(default_factory=dict)

    def hold(self, file_name: str) -> Gate:
        """Make the transcription of the file `file_name` wait until the gate opens."""
        gate = Gate()
        self.gates[file_name] = gate
        return gate

    def transcribe(self, media: Path) -> list[Segment]:
        with self.in_flight.track():
            gate = self.gates.get(media.name)
            if gate is not None:
                gate.pass_through()
            return self._transcribe(media)

    def _transcribe(self, media: Path) -> list[Segment]:
        self.transcribed.append(media)
        failure = self.failures.get(media.name, self.failure)
        if failure is not None:
            raise TranscriptionError(failure)
        if self.after is not None:
            self.after()
        return list(self.segments)


class RunningWorkers:
    """Wraps a transcription worker factory, counting the workers started and not yet
    stopped."""

    def __init__(self, start: Callable[[], TranscriptionWorker]) -> None:
        self._start = start
        self._lock = threading.Lock()
        self.now = 0

    def __call__(self) -> TranscriptionWorker:
        worker = self._start()
        with self._lock:
            self.now += 1
        return _CountedWorker(worker, self._stopped)

    def _stopped(self) -> None:
        with self._lock:
            self.now -= 1


class _CountedWorker:
    def __init__(self, worker: TranscriptionWorker, on_close: Callable[[], None]) -> None:
        self._worker = worker
        self._on_close = on_close
        self._closed = False

    def transcribe(self, media: Path) -> list[Segment]:
        return self._worker.transcribe(media)

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._worker.close()
            self._on_close()


class RecordingOpener:
    def __init__(self) -> None:
        self.opened: list[Path] = []

    def open(self, path: Path) -> None:
        self.opened.append(path)


class SpawnedTranscriber:
    """A speech model for worker processes: says which process it ran in and how many
    times that process loaded the model ("<pid> <loads>"). A file named `crash.mp4` kills
    the process, `hang.mp4` never finishes, and `unreadable.mp4` fails like a file the
    model cannot read."""

    loads = 0

    def __init__(self) -> None:
        SpawnedTranscriber.loads += 1

    def transcribe(self, media: Path) -> list[Segment]:
        if media.name == "crash.mp4":
            os._exit(1)
        if media.name == "hang.mp4":
            threading.Event().wait()
        if media.name == "unreadable.mp4":
            raise TranscriptionError(f"ffmpeg could not read {media.name}")
        return [Segment(0.0, 1.0, f"{os.getpid()} {SpawnedTranscriber.loads}")]
