"""Jobs: the work triggered by submitting one URL, run in the background.

Submitting resolves the URL, posts the Job on the Job board and sends its videos
through the pipeline (see `pipeline`), which every Job shares. A Job works in the
Collection it was posted for, under the library root of that moment, to the end:
changing the root only affects Jobs posted afterwards. Submitting the URL of a Job that
is still active returns that Job rather than a new one.

A video that fails is marked failed with its reason, and the rest of its Job carries on.
Retrying it sends it through the pipeline again, as if its Job had just been posted. On
startup (`start`), every video in the library without a Transcript gets one.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass

from youtube_transcript_manager.adapters import (
    FailureKind,
    Playlist,
    TranscriptionWorker,
    VideoEntry,
    VideoSource,
    VideoSourceError,
)
from youtube_transcript_manager.job_board import Job, JobBoard, JobVideo
from youtube_transcript_manager.library import (
    Collection,
    Library,
    LibraryVideo,
    NewerMetadataError,
    NotFoundError,
)
from youtube_transcript_manager.pipeline import Pipeline, PipelineVideo
from youtube_transcript_manager.settings import Settings
from youtube_transcript_manager.urls import Target, UnsupportedUrlError, parse_youtube_url


class UnsupportedSubmissionError(Exception):
    """The URL cannot become a Job. `str()` is a message for the user."""


class UnresolvedSubmissionError(Exception):
    """YouTube could not say what the URL points to. `str()` is a reason meant for the
    user; `kind` says whether submitting it again could help (`temporary`) or not."""

    def __init__(self, reason: str, kind: FailureKind) -> None:
        super().__init__(reason)
        self.kind: FailureKind = kind


class NotRetryableError(Exception):
    """Only a failed video can be retried. `str()` is a message for the user."""


@dataclass(frozen=True)
class Submitted:
    """The Job a submission started, or the active Job already working on its URL, in
    which case `notice` says so."""

    job: Job
    notice: str | None = None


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
        self._pipeline = Pipeline(self.board, video_source, settings, transcription_worker)
        self._lock = threading.Lock()
        # Every Job's videos as first sent through the pipeline, for retrying them.
        self._videos: dict[int, list[PipelineVideo]] = {}
        # What each Job submitted from a URL works on.
        self._targets: dict[int, Target] = {}

    def submit(self, url: str) -> Submitted:
        """Resolve `url` and start bringing in what it points to; returns the Job as
        posted, its videos queued. If a Job for the same video or playlist is still active,
        returns that one instead, with a notice. Raises UnsupportedSubmissionError and
        UnresolvedSubmissionError."""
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
            raise UnresolvedSubmissionError(str(exc), exc.kind) from exc
        if isinstance(resolved, Playlist):
            try:
                collection = self._library.linked(resolved)
            except NewerMetadataError as exc:
                raise UnsupportedSubmissionError(str(exc)) from exc
            target = Target("playlist", resolved.id)
            return self._from_youtube(
                url, resolved.title, collection, _first_occurrences(resolved), target
            )
        entry = resolved.video
        return self._from_youtube(
            url, entry.title, self._library.singles(), [entry], Target("video", entry.id)
        )

    def update(self, collection_name: str) -> Submitted:
        """Re-run a Linked Collection from the playlist it remembers: download the videos
        it lacks and transcribe those without a Transcript. Raises NotFoundError,
        UnsupportedSubmissionError and UnresolvedSubmissionError."""
        playlist = self._library.collection(collection_name).playlist
        if playlist is None:
            raise UnsupportedSubmissionError(
                f"{collection_name} did not come from a YouTube playlist, so it cannot be updated."
            )
        return self.submit(playlist.url)

    def start(self) -> None:
        """Pick up after the last run, before any other work starts: remove what its
        interrupted downloads left behind, then give every video in the library that has
        no Transcript its Transcript, one Job per Collection."""
        self._library.discard_leftovers()
        for summary in self._library.collections():
            collection = self._library.collection(summary.name)
            untranscribed = [video for video in collection.videos() if not video.has_transcript]
            if untranscribed:
                self._resume(collection, untranscribed)

    def retry(self, job_id: int, position: int) -> Job:
        """Work on the failed video at `position` (0-based) of Job `job_id` again, as when
        the Job was posted (in the same Collection, even if the library root has changed
        since); returns the Job with the video queued. Raises NotFoundError and
        NotRetryableError."""
        with self._lock:
            videos = self._videos.get(job_id)
            if videos is None or not 0 <= position < len(videos):
                raise NotFoundError(f"No video {position} in Job {job_id}")
            job = self.board.reset(job_id, position)
            if job is None:
                raise NotRetryableError("Only a failed video can be retried.")
            video = videos[position].again()
        self._pipeline.send([video])
        return job

    def settings_changed(self) -> None:
        """Apply new Settings to work that has not started yet."""
        self._pipeline.settings_changed()

    def close(self) -> None:
        """Start no more work, stop the transcription workers and end every subscription
        to the board. Closing again does nothing."""
        self._pipeline.close()
        self.board.close()

    def _from_youtube(
        self,
        url: str,
        title: str,
        collection: Collection,
        entries: list[VideoEntry],
        target: Target,
    ) -> Submitted:
        return self._post(
            url,
            title,
            collection,
            [JobVideo(entry.id, entry.title, collection.name) for entry in entries],
            lambda job_id: [
                PipelineVideo.from_youtube(job_id, position, collection, entry)
                for position, entry in enumerate(entries)
            ],
            target,
        )

    def _resume(self, collection: Collection, videos: list[LibraryVideo]) -> None:
        self._post(
            None,
            f"Transcripts for {collection.name}",
            collection,
            [JobVideo(v.video_id, v.title, collection.name, file=v.file) for v in videos],
            lambda job_id: [
                PipelineVideo.in_collection(job_id, position, collection, video)
                for position, video in enumerate(videos)
            ],
        )

    def _post(
        self,
        url: str | None,
        title: str,
        collection: Collection,
        listed: list[JobVideo],
        videos_of: Callable[[int], list[PipelineVideo]],
        target: Target | None = None,
    ) -> Submitted:
        """Post a Job listing `listed` and send its videos (`videos_of` its id, in the
        same order) through the pipeline; or, if a Job for `target` is active, return
        that one."""
        with self._lock:
            if target is not None:
                active = self._active(target)
                if active is not None:
                    return active
            # The board never calls back into Jobs, so posting under this lock is safe.
            job = self.board.add(url, title, collection.name, str(collection.root), listed)
            if target is not None:
                self._targets[job.id] = target
            videos = videos_of(job.id)
            self._videos[job.id] = videos
        self._pipeline.send(videos)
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


def _first_occurrences(playlist: Playlist) -> list[VideoEntry]:
    """The playlist's entries, each video once, at its first position (docs/adr/0003)."""
    seen: set[str] = set()
    entries = []
    for entry in playlist.entries:
        if entry.id not in seen:
            seen.add(entry.id)
            entries.append(entry)
    return entries
