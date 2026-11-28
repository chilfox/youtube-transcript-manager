"""Jobs: the work triggered by submitting one URL, run as a pipeline in the background.

Submitting resolves the URL and posts the Job on the Job board; its videos then flow
through two stages shared by every Job, first come first served:

- the download stage, at most `concurrent_downloads` at once: download the video into a
  hidden work folder (split across `connections_per_video` connections) and move it into
  its Collection once complete, then try a YouTube Subtitle track for its Transcript;
- the transcription stage, at most `transcription_workers` at once: recognise the speech
  on a transcription worker, which loads the model once and keeps it.

So a video is transcribed while later ones are still downloading. A video already in its
Collection is not downloaded again, and one that has a Transcript is not transcribed
again, so re-submitting a playlist only fills in what is missing. The Settings are read
as each step starts, so changed values apply to work started afterwards.

A video that is in progress for one Job is never worked on by another at the same time:
the later Job's video waits, then finds the video (and its Transcript) already there.
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

from youtube_transcript_manager.adapters import (
    DownloadOptions,
    Playlist,
    TranscriptionError,
    TranscriptionWorker,
    VideoDetails,
    VideoEntry,
    VideoSource,
    VideoSourceError,
)
from youtube_transcript_manager.job_board import (
    Job,
    JobBoard,
    JobVideo,
    VideoStatus,
)
from youtube_transcript_manager.library import (
    Collection,
    Library,
    LibraryVideo,
    NewerMetadataError,
    NotFoundError,
)
from youtube_transcript_manager.settings import Settings
from youtube_transcript_manager.stages import Stage
from youtube_transcript_manager.transcription_workers import Transcribe, TranscriptionWorkers
from youtube_transcript_manager.transcripts import Transcript, TranscriptBuilder

_log = logging.getLogger(__name__)


class UnsupportedSubmissionError(Exception):
    """The URL cannot become a Job. `str()` is a message for the user."""


@dataclass(eq=False)
class _Work:
    """One video of one Job, on its way through the pipeline."""

    job_id: int
    position: int
    collection: Collection
    entry: VideoEntry

    @property
    def key(self) -> tuple[Path, str]:
        """Identifies the video across Jobs: the same video in the same Collection."""
        return self.collection.path, self.entry.id


@dataclass(eq=False)
class _Claim:
    """A video in progress: the work on it now, and that of later Jobs waiting for it."""

    owner: _Work
    waiting: deque[_Work] = field(default_factory=deque)


class Jobs:
    def __init__(
        self,
        library: Library,
        video_source: VideoSource,
        settings: Callable[[], Settings],
        transcription_worker: Callable[[], TranscriptionWorker],
    ) -> None:
        self.board = JobBoard()
        self._library = library
        self._video_source = video_source
        self._settings = settings
        self._transcripts = TranscriptBuilder(video_source)
        self._downloads = Stage("download", lambda: settings().concurrent_downloads)
        self._transcriptions = TranscriptionWorkers(
            transcription_worker, lambda: settings().transcription_workers
        )
        self._lock = threading.Lock()
        # Videos in progress, by `_Work.key`.
        self._in_progress: dict[tuple[Path, str], _Claim] = {}

    def submit(self, url: str) -> Job:
        """Resolve `url` and start bringing in what it points to; returns the Job as
        posted, its videos queued. Raises UnsupportedSubmissionError."""
        try:
            resolved = self._video_source.resolve(url)
        except VideoSourceError as exc:
            raise UnsupportedSubmissionError(str(exc)) from exc
        if isinstance(resolved, Playlist):
            try:
                collection = self._library.linked(resolved)
            except NewerMetadataError as exc:
                raise UnsupportedSubmissionError(str(exc)) from exc
            return self._start(url, resolved.title, collection, _first_occurrences(resolved))
        entry = resolved.video
        return self._start(url, entry.title, self._library.singles(), [entry])

    def update(self, collection_name: str) -> Job:
        """Re-run a Linked Collection from the playlist it remembers: download the videos
        it lacks and transcribe those without a Transcript. Raises NotFoundError and
        UnsupportedSubmissionError."""
        playlist = self._library.collection(collection_name).playlist
        if playlist is None:
            raise UnsupportedSubmissionError(
                f"{collection_name} did not come from a YouTube playlist, so it cannot be updated."
            )
        return self.submit(playlist.url)

    def settings_changed(self) -> None:
        """Apply new Settings to work that has not started yet."""
        self._downloads.wake()
        self._transcriptions.limit_changed()

    def close(self) -> None:
        """Start no more work, stop the transcription workers and end every subscription
        to the board. Closing again does nothing."""
        self._downloads.close()
        self._transcriptions.close()
        self.board.close()

    def _start(
        self, url: str, title: str, collection: Collection, entries: list[VideoEntry]
    ) -> Job:
        job = self.board.add(
            url,
            title,
            collection.name,
            [JobVideo(entry.id, entry.title, collection.name) for entry in entries],
        )
        for position, entry in enumerate(entries):
            work = _Work(job.id, position, collection, entry)
            with self._lock:
                claim = self._in_progress.get(work.key)
                if claim is not None:
                    claim.waiting.append(work)
                    continue
                self._in_progress[work.key] = _Claim(work)
            self._downloads.submit(partial(self._fetch, work))
        return job

    def _finish(
        self, work: _Work, status: VideoStatus, *, file: str | None, error: str | None = None
    ) -> None:
        """Mark the video done or failed and, in the same step, hand it to the next Job
        waiting for it. Work that has finished already is left as it is."""
        with self._lock:
            claim = self._in_progress.get(work.key)
            if claim is None or claim.owner is not work:
                return
            # The board never calls back into Jobs, so posting under this lock is safe.
            self.board.update(work.job_id, work.position, status, file=file, error=error)
            successor = claim.waiting.popleft() if claim.waiting else None
            if successor is None:
                del self._in_progress[work.key]
            else:
                claim.owner = successor
        if successor is not None:
            self._downloads.submit(partial(self._fetch, successor))

    def _fetch(self, work: _Work) -> None:
        """The download stage: bring the video into its Collection, and give it a Transcript
        from YouTube if possible; otherwise hand it to the transcription stage."""
        try:
            video = work.collection.find(work.entry.id)
            details: VideoDetails | None = None
            if video is None:
                downloaded = self._download(work)
                if downloaded is None:
                    return
                video, details = downloaded
            if video.has_transcript:
                self._finish(work, "done", file=video.file)
                return
            track = None
            if self._settings().use_youtube_subtitles:
                track = self._transcripts.youtube_track(work.entry.id, details)
            if track is not None:
                self.board.update(work.job_id, work.position, "transcribing", file=video.file)
                transcript = self._transcripts.from_youtube(work.entry.id, track)
                if transcript is not None:
                    self._save(work, video, transcript)
                    return
            self.board.update(work.job_id, work.position, "downloaded", file=video.file)
            self._transcriptions.submit(partial(self._transcribe, work, video))
        except Exception as exc:
            self._fail_unexpectedly(work, exc)

    def _download(self, work: _Work) -> tuple[LibraryVideo, VideoDetails] | None:
        """Download the video into its Collection, with the details its download revealed
        (docs/adr/0002); None once it is marked failed."""
        settings = self._settings()
        options = DownloadOptions(
            max_height=settings.max_resolution, connections=settings.connections_per_video
        )
        collection, entry = work.collection, work.entry
        self.board.update(work.job_id, work.position, "downloading", progress=0)
        reported = 0

        def on_progress(fraction: float) -> None:
            nonlocal reported
            percent = max(0, min(100, int(fraction * 100)))
            if percent > reported:
                reported = percent
                self.board.update(work.job_id, work.position, "downloading", progress=percent)

        try:
            work_dir = collection.work_dir(entry.id)
            downloaded = self._video_source.download(entry.id, work_dir, options, on_progress)
            video = collection.add(entry, downloaded.file)
        except (VideoSourceError, NewerMetadataError) as exc:
            collection.discard_work(entry.id)
            self._finish(work, "failed", file=None, error=str(exc))
            return None
        except BaseException:
            collection.discard_work(entry.id)
            raise
        return video, downloaded.details

    def _transcribe(self, work: _Work, video: LibraryVideo, transcribe: Transcribe) -> None:
        """The transcription stage: recognise the video's speech on a transcription worker."""
        try:
            self.board.update(work.job_id, work.position, "transcribing", file=video.file)
            try:
                segments = transcribe(video.path)
            except TranscriptionError as exc:
                self._finish(work, "failed", file=video.file, error=f"Transcript: {exc}")
                return
            self._save(work, video, self._transcripts.from_speech(segments))
        except Exception as exc:
            self._fail_unexpectedly(work, exc)

    def _save(self, work: _Work, video: LibraryVideo, transcript: Transcript) -> None:
        try:
            saved = work.collection.add_transcript(video.file, transcript.srt, transcript.source)
        except (NewerMetadataError, NotFoundError, OSError) as exc:
            self._finish(work, "failed", file=video.file, error=f"Transcript: {exc}")
            return
        self._finish(work, "done", file=saved.file)

    def _fail_unexpectedly(self, work: _Work, exc: Exception) -> None:
        _log.exception("Unexpected error while working on %s", work.entry.id)
        self._finish(work, "failed", file=None, error=f"Unexpected error: {exc}")


def _first_occurrences(playlist: Playlist) -> list[VideoEntry]:
    """The playlist's entries, each video once, at its first position (docs/adr/0003)."""
    seen: set[str] = set()
    entries = []
    for entry in playlist.entries:
        if entry.id not in seen:
            seen.add(entry.id)
            entries.append(entry)
    return entries
