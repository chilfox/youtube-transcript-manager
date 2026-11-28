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
Submitting the URL of a Job that is still active returns that Job rather than a new one.

A video that fails is marked failed with its reason, and the rest of its Job carries on.
Retrying it sends it through the pipeline again, as if its Job had just been posted. On
startup (`start`), every video in the library without a Transcript is transcribed.
"""

from __future__ import annotations

import dataclasses
import logging
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

from youtube_transcript_manager.adapters import (
    DownloadOptions,
    FailureKind,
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
from youtube_transcript_manager.urls import UnsupportedUrlError, parse_youtube_url

_log = logging.getLogger(__name__)


class UnsupportedSubmissionError(Exception):
    """The URL cannot become a Job. `str()` is a message for the user."""


class NotRetryableError(Exception):
    """Only a failed video can be retried. `str()` is a message for the user."""


# What a Job works on, the same whatever form its URL was submitted in: ("video", id) or
# ("playlist", id).
Target = tuple[str, str]


@dataclass(frozen=True)
class Submitted:
    """The Job a submission started, or the active Job already working on its URL, in
    which case `notice` says so."""

    job: Job
    notice: str | None = None


@dataclass(eq=False)
class _Work:
    """One video of one Job, on its way through the pipeline: a YouTube video (`entry`),
    downloaded unless its Collection has it already, or a video file already in the
    Collection (`file`), which is only transcribed."""

    job_id: int
    position: int
    collection: Collection
    entry: VideoEntry | None = None
    file: str | None = None
    # The YouTube id, when known: always for `entry`, and for a `file` the tool downloaded.
    video_id: str | None = None

    @property
    def key(self) -> tuple[Path, str, str]:
        """Identifies the video across Jobs: the same video in the same Collection."""
        if self.video_id is not None:
            return self.collection.path, "id", self.video_id
        assert self.file is not None
        return self.collection.path, "file", self.file

    @property
    def name(self) -> str:
        return self.video_id or f"{self.collection.name}/{self.file}"


def _youtube_work(job_id: int, position: int, collection: Collection, entry: VideoEntry) -> _Work:
    return _Work(job_id, position, collection, entry=entry, video_id=entry.id)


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
        self._in_progress: dict[tuple[Path, str, str], _Claim] = {}
        # Every Job's videos as first sent through the pipeline, for retrying them.
        self._works: dict[int, list[_Work]] = {}
        # What each Job submitted from a URL works on.
        self._targets: dict[int, Target] = {}

    def submit(self, url: str) -> Submitted:
        """Resolve `url` and start bringing in what it points to; returns the Job as
        posted, its videos queued. If a Job for the same video or playlist is still active,
        returns that one instead, with a notice. Raises UnsupportedSubmissionError."""
        try:
            parsed = parse_youtube_url(url)
        except UnsupportedUrlError as exc:
            raise UnsupportedSubmissionError(str(exc)) from exc
        # Found before asking YouTube anything, then again once resolved: a watch URL with
        # `list=` names its playlist only by an id YouTube may report differently.
        with self._lock:
            active = self._active(parsed.target)
        if active is not None:
            return active
        url = parsed.url
        try:
            resolved = self._video_source.resolve(url)
        except VideoSourceError as exc:
            raise UnsupportedSubmissionError(str(exc)) from exc
        if isinstance(resolved, Playlist):
            try:
                collection = self._library.linked(resolved)
            except NewerMetadataError as exc:
                raise UnsupportedSubmissionError(str(exc)) from exc
            target: Target = ("playlist", resolved.id)
            entries = _first_occurrences(resolved)
            return self._start(url, resolved.title, collection, entries, target)
        entry = resolved.video
        return self._start(url, entry.title, self._library.singles(), [entry], ("video", entry.id))

    def update(self, collection_name: str) -> Submitted:
        """Re-run a Linked Collection from the playlist it remembers: download the videos
        it lacks and transcribe those without a Transcript. Raises NotFoundError and
        UnsupportedSubmissionError."""
        playlist = self._library.collection(collection_name).playlist
        if playlist is None:
            raise UnsupportedSubmissionError(
                f"{collection_name} did not come from a YouTube playlist, so it cannot be updated."
            )
        return self.submit(playlist.url)

    def start(self) -> None:
        """Pick up after the last run, before any other work starts: remove what its
        interrupted downloads left behind, then transcribe every video in the library that
        has no Transcript, one Job per Collection."""
        self._library.discard_leftovers()
        for summary in self._library.collections():
            collection = self._library.collection(summary.name)
            untranscribed = [video for video in collection.videos() if not video.has_transcript]
            if untranscribed:
                self._resume(collection, untranscribed)

    def _resume(self, collection: Collection, videos: list[LibraryVideo]) -> None:
        with self._lock:
            job = self.board.add(
                None,
                f"Transcripts for {collection.name}",
                collection.name,
                [JobVideo(v.video_id, v.title, collection.name, file=v.file) for v in videos],
            )
            works = [
                _Work(job.id, position, collection, file=video.file, video_id=video.video_id)
                for position, video in enumerate(videos)
            ]
            self._works[job.id] = works
            ready = [work for work in works if self._claim(work)]
        for work in ready:
            self._downloads.submit(partial(self._fetch, work))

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
        self,
        url: str,
        title: str,
        collection: Collection,
        entries: list[VideoEntry],
        target: Target,
    ) -> Submitted:
        with self._lock:
            active = self._active(target)
            if active is not None:
                return active
            # The board never calls back into Jobs, so posting under this lock is safe.
            job = self.board.add(
                url,
                title,
                collection.name,
                [JobVideo(entry.id, entry.title, collection.name) for entry in entries],
            )
            self._targets[job.id] = target
            works = [
                _youtube_work(job.id, position, collection, entry)
                for position, entry in enumerate(entries)
            ]
            self._works[job.id] = works
            ready = [work for work in works if self._claim(work)]
        for work in ready:
            self._downloads.submit(partial(self._fetch, work))
        return Submitted(job)

    def _active(self, target: Target) -> Submitted | None:
        """The active Job working on `target`, with a notice saying so. The caller holds
        the lock."""
        for job_id, job_target in self._targets.items():
            job = self.board.job(job_id)
            if job_target == target and job is not None and not job.finished:
                notice = f"{job.title} is already in progress, so no new Job was started."
                return Submitted(job, notice)
        return None

    def retry(self, job_id: int, position: int) -> Job:
        """Work on the failed video at `position` (0-based) of Job `job_id` again, as when
        the Job was posted; returns the Job with the video queued. Raises NotFoundError and
        NotRetryableError."""
        with self._lock:
            works = self._works.get(job_id)
            if works is None or not 0 <= position < len(works):
                raise NotFoundError(f"No video {position} in Job {job_id}")
            job = self.board.reset(job_id, position)
            if job is None:
                raise NotRetryableError("Only a failed video can be retried.")
            # A fresh piece of work: whatever the failed one still does no longer counts.
            work = dataclasses.replace(works[position])
        self._claim_and_fetch(work)
        return job

    def _claim_and_fetch(self, work: _Work) -> None:
        """Send the video to the download stage, or, if another Job is working on it, have
        it wait for that Job to finish with it."""
        with self._lock:
            ready = self._claim(work)
        if ready:
            self._downloads.submit(partial(self._fetch, work))

    def _claim(self, work: _Work) -> bool:
        """Claim the video for `work`; False if another Job is working on it, in which case
        `work` waits for it. The caller holds the lock."""
        claim = self._in_progress.get(work.key)
        if claim is not None:
            claim.waiting.append(work)
            return False
        self._in_progress[work.key] = _Claim(work)
        return True

    def _finish(
        self,
        work: _Work,
        status: VideoStatus,
        *,
        file: str | None,
        error: str | None = None,
        failure: FailureKind | None = None,
    ) -> None:
        """Mark the video done or failed and, in the same step, hand it to the next Job
        waiting for it. Work that has finished already is left as it is."""
        with self._lock:
            claim = self._in_progress.get(work.key)
            if claim is None or claim.owner is not work:
                return
            # The board never calls back into Jobs, so posting under this lock is safe.
            self.board.update(
                work.job_id, work.position, status, file=file, error=error, failure=failure
            )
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
            details: VideoDetails | None = None
            if work.entry is None:
                video = self._present(work)
                if video is None:
                    return
            else:
                video = work.collection.find(work.entry.id)
                if video is None:
                    downloaded = self._download(work, work.entry)
                    if downloaded is None:
                        return
                    video, details = downloaded
            if video.has_transcript:
                self._finish(work, "done", file=video.file)
                return
            track = None
            if work.video_id is not None and self._settings().use_youtube_subtitles:
                track = self._transcripts.youtube_track(work.video_id, details)
            if track is not None and work.video_id is not None:
                self.board.update(work.job_id, work.position, "transcribing", file=video.file)
                transcript = self._transcripts.from_youtube(work.video_id, track)
                if transcript is not None:
                    self._save(work, video, transcript)
                    return
            self.board.update(work.job_id, work.position, "downloaded", file=video.file)
            self._transcriptions.submit(partial(self._transcribe, work, video))
        except Exception as exc:
            self._fail_unexpectedly(work, exc)

    def _present(self, work: _Work) -> LibraryVideo | None:
        """The video file `work` is about, if it is still in its Collection; None once it is
        marked failed."""
        assert work.file is not None
        try:
            return work.collection.video(work.file)
        except NotFoundError:
            self._finish(
                work,
                "failed",
                file=None,
                error="The video is no longer in its Collection.",
                failure="unavailable",
            )
            return None

    def _download(self, work: _Work, entry: VideoEntry) -> tuple[LibraryVideo, VideoDetails] | None:
        """Download the video into its Collection, with the details its download revealed
        (docs/adr/0002); None once it is marked failed."""
        settings = self._settings()
        options = DownloadOptions(
            max_height=settings.max_resolution, connections=settings.connections_per_video
        )
        collection = work.collection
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
        except VideoSourceError as exc:
            collection.discard_work(entry.id)
            self._finish(work, "failed", file=None, error=str(exc), failure=exc.kind)
            return None
        except NewerMetadataError as exc:
            collection.discard_work(entry.id)
            self._finish(work, "failed", file=None, error=str(exc), failure="error")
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
                self._finish(
                    work, "failed", file=video.file, error=f"Transcript: {exc}", failure="error"
                )
                return
            self._save(work, video, self._transcripts.from_speech(segments))
        except Exception as exc:
            self._fail_unexpectedly(work, exc)

    def _save(self, work: _Work, video: LibraryVideo, transcript: Transcript) -> None:
        try:
            saved = work.collection.add_transcript(video.file, transcript.srt, transcript.source)
        except (NewerMetadataError, NotFoundError, OSError) as exc:
            self._finish(
                work, "failed", file=video.file, error=f"Transcript: {exc}", failure="error"
            )
            return
        self._finish(work, "done", file=saved.file)

    def _fail_unexpectedly(self, work: _Work, exc: Exception) -> None:
        _log.exception("Unexpected error while working on %s", work.name)
        self._finish(work, "failed", file=None, error=f"Unexpected error: {exc}", failure="error")


def _first_occurrences(playlist: Playlist) -> list[VideoEntry]:
    """The playlist's entries, each video once, at its first position (docs/adr/0003)."""
    seen: set[str] = set()
    entries = []
    for entry in playlist.entries:
        if entry.id not in seen:
            seen.add(entry.id)
            entries.append(entry)
    return entries
