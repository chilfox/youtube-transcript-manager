"""Jobs: the work triggered by submitting one URL.

For now a Job runs to completion inside `submit`, one video at a time. Each video is
downloaded into a hidden work folder and only moved into its Collection once complete,
then given a Transcript unless it already has one.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from youtube_transcript_manager.adapters import (
    DownloadOptions,
    Playlist,
    Transcriber,
    TranscriptionError,
    VideoDetails,
    VideoEntry,
    VideoSource,
    VideoSourceError,
)
from youtube_transcript_manager.library import (
    Collection,
    Library,
    LibraryVideo,
    NewerMetadataError,
    NotFoundError,
)
from youtube_transcript_manager.settings import Settings
from youtube_transcript_manager.transcripts import TranscriptBuilder

VideoStatus = Literal["done", "failed"]


class UnsupportedSubmissionError(Exception):
    """The URL cannot become a Job. `str()` is a message for the user."""


@dataclass(frozen=True)
class JobVideo:
    video_id: str
    title: str
    collection: str
    status: VideoStatus
    # The video's file in its Collection once done.
    file: str | None = None
    # Why the video failed, for the user.
    error: str | None = None

    @classmethod
    def of(
        cls,
        entry: VideoEntry,
        collection: Collection,
        status: VideoStatus,
        *,
        file: str | None = None,
        error: str | None = None,
    ) -> JobVideo:
        return cls(entry.id, entry.title, collection.name, status, file, error)


@dataclass(frozen=True)
class Job:
    url: str
    videos: tuple[JobVideo, ...]


class Jobs:
    def __init__(
        self,
        library: Library,
        video_source: VideoSource,
        settings: Callable[[], Settings],
        transcriber_factory: Callable[[], Transcriber],
    ) -> None:
        self._library = library
        self._video_source = video_source
        self._settings = settings
        self._transcript_builder = TranscriptBuilder(video_source, transcriber_factory)

    def submit(self, url: str) -> Job:
        """Resolve `url` and download what it points to. Raises UnsupportedSubmissionError."""
        try:
            resolved = self._video_source.resolve(url)
        except VideoSourceError as exc:
            raise UnsupportedSubmissionError(str(exc)) from exc
        if isinstance(resolved, Playlist):
            raise UnsupportedSubmissionError("Playlists are not supported yet.")
        singles = self._library.singles()
        return Job(url=url, videos=(self._fetch_into(singles, resolved.video),))

    def _fetch_into(self, collection: Collection, entry: VideoEntry) -> JobVideo:
        """Bring one video into `collection` (unless its file is already there), then give it
        a Transcript (unless it has one)."""
        video = collection.find(entry.id)
        details: VideoDetails | None = None
        if video is None:
            downloaded = self._download(collection, entry)
            if isinstance(downloaded, JobVideo):
                return downloaded
            video, details = downloaded
        if not video.has_transcript:
            try:
                transcript = self._transcript_builder.build(
                    video.path,
                    entry.id,
                    use_youtube_subtitles=self._settings().use_youtube_subtitles,
                    details=details,
                )
                video = collection.add_transcript(video.file, transcript.srt, transcript.source)
            except (TranscriptionError, NewerMetadataError, NotFoundError, OSError) as exc:
                return JobVideo.of(
                    entry, collection, "failed", file=video.file, error=f"Transcript: {exc}"
                )
        return JobVideo.of(entry, collection, "done", file=video.file)

    def _download(
        self, collection: Collection, entry: VideoEntry
    ) -> tuple[LibraryVideo, VideoDetails] | JobVideo:
        """Download one video into `collection`, with the details its download revealed
        (docs/adr/0002); a failed JobVideo if that fails."""
        settings = self._settings()
        options = DownloadOptions(
            max_height=settings.max_resolution, connections=settings.connections_per_video
        )
        try:
            work_dir = collection.work_dir(entry.id)
            downloaded = self._video_source.download(entry.id, work_dir, options, _ignore)
            video = collection.add(entry, downloaded.file)
        except (VideoSourceError, NewerMetadataError) as exc:
            collection.discard_work(entry.id)
            return JobVideo.of(entry, collection, "failed", error=str(exc))
        except BaseException:
            collection.discard_work(entry.id)
            raise
        return video, downloaded.details


def _ignore(_: float) -> None:
    """Progress is not reported until Jobs run in the background."""
