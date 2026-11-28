"""The Job board: the one place that holds every Job's state while the tool runs, and
tells subscribers about each change.

Pipeline threads change a video's status only through the board. Every change is applied
and numbered under one lock, and handed to every subscriber in that same order while the
lock is held, so subscribers see the changes in the order they happened, each exactly
once. A subscriber starts from a snapshot taken under the same lock: the changes it then
receives are exactly those after the snapshot, numbered from `Snapshot.seq + 1` on.
"""

from __future__ import annotations

import dataclasses
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import ClassVar, Literal

from youtube_transcript_manager.adapters import FailureKind

_log = logging.getLogger(__name__)

# queued: waiting for a download slot (or for another Job working on the same video).
# downloading: `progress` holds the percentage. downloaded: in its Collection, waiting for
# its Transcript (a Subtitle track lookup or a transcription worker). transcribing: its
# Transcript is being made. done / failed: finished; `error` says why a video failed.
VideoStatus = Literal["queued", "downloading", "downloaded", "transcribing", "done", "failed"]

FINISHED: frozenset[VideoStatus] = frozenset({"done", "failed"})


@dataclass(frozen=True)
class JobVideo:
    # The YouTube id; None for a video the tool did not download (e.g. added in Finder).
    video_id: str | None
    title: str
    collection: str
    status: VideoStatus = "queued"
    # Download percentage (0-100) while downloading, otherwise None.
    progress: int | None = None
    # The video's file in its Collection once downloaded.
    file: str | None = None
    # Why the video failed, for the user, and whether trying again could help.
    error: str | None = None
    failure: FailureKind | None = None


@dataclass(frozen=True)
class Job:
    id: int
    # The submitted URL; None for a Job the tool started itself (see `Jobs.start`).
    url: str | None
    # The playlist's title, or the video's for a video submitted on its own.
    title: str
    collection: str
    # The library root the Job works in: the one when it was posted, even if it has changed.
    library_root: str
    submitted_at: datetime
    videos: tuple[JobVideo, ...]

    @property
    def finished(self) -> bool:
        """Whether every video is done or failed; until then the Job is active."""
        return all(video.status in FINISHED for video in self.videos)


@dataclass(frozen=True)
class Snapshot:
    """Every Job as of change number `seq`."""

    # What a subscriber's stream calls it.
    event: ClassVar[str] = "snapshot"
    seq: int
    jobs: tuple[Job, ...]


@dataclass(frozen=True)
class JobAdded:
    event: ClassVar[str] = "job"
    seq: int
    job: Job


@dataclass(frozen=True)
class VideoChanged:
    """The video at `position` (0-based) in Job `job_id` is now `video`."""

    event: ClassVar[str] = "video"
    seq: int
    job_id: int
    position: int
    video: JobVideo


Change = JobAdded | VideoChanged


class JobBoard:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[int, Job] = {}
        self._last_job_id = 0
        self._seq = 0
        self._subscribers: dict[int, Callable[[Change | None], object]] = {}
        self._next_subscriber = 0
        self._closed = False

    def add(
        self,
        url: str | None,
        title: str,
        collection: str,
        library_root: str,
        videos: list[JobVideo],
    ) -> Job:
        """Post a new Job with its videos queued."""
        with self._lock:
            self._last_job_id += 1
            job = Job(
                id=self._last_job_id,
                url=url,
                title=title,
                collection=collection,
                library_root=library_root,
                submitted_at=datetime.now(UTC),
                videos=tuple(videos),
            )
            self._jobs[job.id] = job
            self._publish(JobAdded(self._next_seq(), job))
            return job

    def update(
        self,
        job_id: int,
        position: int,
        status: VideoStatus,
        *,
        progress: int | None = None,
        file: str | None = None,
        error: str | None = None,
        failure: FailureKind | None = None,
    ) -> None:
        """Set one video's status. `progress`, `error` and `failure` belong to the new
        status alone;
        a known `file` is kept unless a new one is given. A finished video stays as it is
        (until `reset`), and a change that changes nothing is not published."""
        with self._lock:
            job = self._jobs[job_id]
            current = job.videos[position]
            if current.status in FINISHED:
                return
            video = dataclasses.replace(
                current,
                status=status,
                progress=progress,
                file=file or current.file,
                error=error,
                failure=failure,
            )
            if video == current:
                return
            videos = list(job.videos)
            videos[position] = video
            self._jobs[job_id] = dataclasses.replace(job, videos=tuple(videos))
            self._publish(VideoChanged(self._next_seq(), job_id, position, video))

    def reset(self, job_id: int, position: int) -> Job | None:
        """Put a failed video back in the queue, without its failure, so it can be worked
        on again; returns the Job as it then is. Returns None, changing
        nothing, if the video has not failed."""
        with self._lock:
            job = self._jobs[job_id]
            current = job.videos[position]
            if current.status != "failed":
                return None
            # A failed video's file is known only if it is in its Collection, so it stays.
            video = JobVideo(current.video_id, current.title, current.collection, file=current.file)
            videos = list(job.videos)
            videos[position] = video
            job = dataclasses.replace(job, videos=tuple(videos))
            self._jobs[job_id] = job
            self._publish(VideoChanged(self._next_seq(), job_id, position, video))
            return job

    def jobs(self) -> list[Job]:
        """Every Job, in submission order."""
        with self._lock:
            return list(self._jobs.values())

    def job(self, job_id: int) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def subscribe(
        self, deliver: Callable[[Change | None], object]
    ) -> tuple[Snapshot, Callable[[], None]]:
        """The current Snapshot, and from then on every change passed to `deliver`, then
        None if the board closes. `deliver` is called on the changing thread with the board
        locked, so it must only hand the change over (e.g. to an event loop); if it raises,
        the subscription ends as if the board closed (it is given None, if it takes it).
        Returns the snapshot and a function that ends the
        subscription."""
        with self._lock:
            key = self._next_subscriber
            self._next_subscriber += 1
            snapshot = Snapshot(self._seq, tuple(self._jobs.values()))
            if self._closed:
                deliver(None)
            else:
                self._subscribers[key] = deliver

        def unsubscribe() -> None:
            with self._lock:
                self._subscribers.pop(key, None)

        return snapshot, unsubscribe

    def close(self) -> None:
        """End every subscription (each gets None), e.g. because the tool is stopping.
        Closing again does nothing."""
        with self._lock:
            self._closed = True
            for deliver in self._subscribers.values():
                _end(deliver)
            self._subscribers.clear()

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def _publish(self, change: Change) -> None:
        for key, deliver in list(self._subscribers.items()):
            try:
                deliver(change)
            except Exception:
                # A subscriber that missed a change must not carry on as if it had not.
                _log.debug("Ending a Job board subscriber that could not take a change")
                del self._subscribers[key]
                _end(deliver)


def _end(deliver: Callable[[Change | None], object]) -> None:
    try:
        deliver(None)
    except Exception:
        _log.debug("A Job board subscriber could not take the end")
