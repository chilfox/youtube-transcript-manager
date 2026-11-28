"""The pipeline: the stages every Job's videos flow through, shared by every Job, first
come first served.

A video sent through the pipeline goes

- to the download stage, at most `concurrent_downloads` at once, unless its Collection
  has it already: download it into a hidden work folder (split across
  `connections_per_video` connections) and move it into its Collection once complete;
- then, unless it has a Transcript, to the subtitle stage if it is a YouTube video and
  "use YouTube subtitles" is on: look up a Subtitle track in its language and make the
  Transcript from it. These are small YouTube requests, made at most `SUBTITLE_LOOKUPS`
  at once and never in a download slot, so videos that only need a Transcript (as on
  startup) never hold up downloads;
- otherwise, or when no track will do, to the transcription stage, at most
  `transcription_workers` at once: recognise the speech on a transcription worker, which
  loads the model once and keeps it.

So a video is transcribed while later ones are still downloading, and nothing already
in the library is done again. The Settings are read as each step starts, so changed
values apply to work started afterwards.

A video that is in progress for one Job is never worked on by another at the same time:
the later Job's video waits, then finds the video (and its Transcript) already there. A
video that fails is marked failed on the Job board with its reason; the rest carry on.
"""

from __future__ import annotations

import dataclasses
import logging
import threading
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

from youtube_transcript_manager.adapters import (
    DownloadOptions,
    FailureKind,
    TranscriptionError,
    TranscriptionWorker,
    VideoDetails,
    VideoEntry,
    VideoSource,
    VideoSourceError,
)
from youtube_transcript_manager.job_board import JobBoard, VideoStatus
from youtube_transcript_manager.library import (
    Collection,
    LibraryVideo,
    NewerMetadataError,
    NotFoundError,
)
from youtube_transcript_manager.settings import Settings
from youtube_transcript_manager.stages import Stage
from youtube_transcript_manager.transcription_workers import Transcribe, TranscriptionWorkers
from youtube_transcript_manager.transcripts import Transcript, TranscriptBuilder

_log = logging.getLogger(__name__)

# How many Subtitle track lookups run at once.
SUBTITLE_LOOKUPS = 2


@dataclass(frozen=True)
class _VideoKey:
    """The same video in the same Collection, whichever Job works on it: by its YouTube id
    when known, otherwise by its file name."""

    collection: Path
    video_id: str | None
    file: str | None


@dataclass(eq=False)
class PipelineVideo:
    """One video of one Job on its way through the pipeline: a YouTube video (`entry`),
    downloaded unless its Collection has it already, or a video file already in the
    Collection (`file`), which only needs its Transcript."""

    job_id: int
    # The video's 0-based place in its Job.
    position: int
    collection: Collection
    entry: VideoEntry | None = None
    file: str | None = None
    # The YouTube id, when known: always for `entry`, and for a `file` the tool downloaded.
    video_id: str | None = None

    @classmethod
    def from_youtube(
        cls, job_id: int, position: int, collection: Collection, entry: VideoEntry
    ) -> PipelineVideo:
        return cls(job_id, position, collection, entry=entry, video_id=entry.id)

    @classmethod
    def in_collection(
        cls, job_id: int, position: int, collection: Collection, video: LibraryVideo
    ) -> PipelineVideo:
        return cls(job_id, position, collection, file=video.file, video_id=video.video_id)

    def again(self) -> PipelineVideo:
        """The same video sent again: whatever this one still does no longer counts."""
        return dataclasses.replace(self)

    @property
    def key(self) -> _VideoKey:
        if self.video_id is not None:
            return _VideoKey(self.collection.path, self.video_id, None)
        return _VideoKey(self.collection.path, None, self.file)

    @property
    def name(self) -> str:
        return self.video_id or f"{self.collection.name}/{self.file}"


@dataclass(eq=False)
class _Claim:
    """A video in progress: the work on it now, and that of later Jobs waiting for it."""

    owner: PipelineVideo
    waiting: deque[PipelineVideo] = field(default_factory=deque)


class Pipeline:
    def __init__(
        self,
        board: JobBoard,
        video_source: VideoSource,
        settings: Callable[[], Settings],
        transcription_worker: Callable[[], TranscriptionWorker],
    ) -> None:
        self._board = board
        self._video_source = video_source
        self._settings = settings
        self._transcripts = TranscriptBuilder(video_source)
        self._downloads = Stage("download", lambda: settings().concurrent_downloads)
        self._subtitles = Stage("subtitles", lambda: SUBTITLE_LOOKUPS)
        self._transcriptions = TranscriptionWorkers(
            transcription_worker, lambda: settings().transcription_workers
        )
        self._lock = threading.Lock()
        # Videos in progress, by `PipelineVideo.key`.
        self._in_progress: dict[_VideoKey, _Claim] = {}

    def send(self, videos: Iterable[PipelineVideo]) -> None:
        """Start work on `videos`, in order, each queued on the Job board. A video another
        Job is working on waits until that Job is finished with it."""
        with self._lock:
            ready = [video for video in videos if self._claim(video)]
        for video in ready:
            self._start(video)

    def settings_changed(self) -> None:
        """Apply new Settings to work that has not started yet."""
        self._downloads.wake()
        self._transcriptions.limit_changed()

    def close(self) -> None:
        """Start no more work and stop the transcription workers."""
        self._downloads.close()
        self._subtitles.close()
        self._transcriptions.close()

    def _claim(self, video: PipelineVideo) -> bool:
        """Claim the video; False if another Job is working on it, in which case `video`
        waits for it. The caller holds the lock."""
        claim = self._in_progress.get(video.key)
        if claim is not None:
            claim.waiting.append(video)
            return False
        self._in_progress[video.key] = _Claim(video)
        return True

    def _finish(
        self,
        video: PipelineVideo,
        status: VideoStatus,
        *,
        file: str | None,
        error: str | None = None,
        failure: FailureKind | None = None,
    ) -> None:
        """Mark the video done or failed and, in the same step, hand it to the next Job
        waiting for it. Work that has finished already is left as it is."""
        with self._lock:
            claim = self._in_progress.get(video.key)
            if claim is None or claim.owner is not video:
                return
            # The board never calls back into the pipeline, so posting under this lock is safe.
            self._board.update(
                video.job_id, video.position, status, file=file, error=error, failure=failure
            )
            successor = claim.waiting.popleft() if claim.waiting else None
            if successor is None:
                del self._in_progress[video.key]
            else:
                claim.owner = successor
        if successor is not None:
            self._start(successor)

    def _start(self, video: PipelineVideo) -> None:
        """Send a claimed video to the first stage it needs."""
        try:
            if video.entry is None:
                present = self._still_there(video)
                if present is None:
                    return
            else:
                present = video.collection.find(video.entry.id)
                if present is None:
                    self._downloads.submit(partial(self._download, video, video.entry))
                    return
            self._make_transcript(video, present)
        except Exception as exc:
            self._fail_unexpectedly(video, exc)

    def _still_there(self, video: PipelineVideo) -> LibraryVideo | None:
        """The video file `video` is about, if it is still in its Collection; None once it
        is marked failed."""
        assert video.file is not None
        try:
            return video.collection.video(video.file)
        except NotFoundError:
            self._finish(
                video,
                "failed",
                file=None,
                error="The video is no longer in its Collection.",
                failure="error",
            )
            return None

    def _download(self, video: PipelineVideo, entry: VideoEntry) -> None:
        """The download stage: bring the video into its Collection."""
        try:
            downloaded = self._fetch(video, entry)
            if downloaded is not None:
                present, details = downloaded
                self._make_transcript(video, present, details)
        except Exception as exc:
            self._fail_unexpectedly(video, exc)

    def _fetch(
        self, video: PipelineVideo, entry: VideoEntry
    ) -> tuple[LibraryVideo, VideoDetails] | None:
        """Download the video into its Collection, with the details its download revealed
        (docs/adr/0002); None once it is marked failed."""
        settings = self._settings()
        options = DownloadOptions(
            max_height=settings.max_resolution, connections=settings.connections_per_video
        )
        collection = video.collection
        self._board.update(video.job_id, video.position, "downloading", progress=0)
        reported = 0

        def on_progress(fraction: float) -> None:
            nonlocal reported
            percent = max(0, min(100, int(fraction * 100)))
            if percent > reported:
                reported = percent
                self._board.update(video.job_id, video.position, "downloading", progress=percent)

        try:
            work_dir = collection.work_dir(entry.id)
            downloaded = self._video_source.download(entry.id, work_dir, options, on_progress)
            present = collection.add(entry, downloaded.file)
        except VideoSourceError as exc:
            collection.discard_work(entry.id)
            self._finish(video, "failed", file=None, error=str(exc), failure=exc.kind)
            return None
        except NewerMetadataError as exc:
            collection.discard_work(entry.id)
            self._finish(video, "failed", file=None, error=str(exc), failure="error")
            return None
        except BaseException:
            collection.discard_work(entry.id)
            raise
        return present, downloaded.details

    def _make_transcript(
        self, video: PipelineVideo, present: LibraryVideo, details: VideoDetails | None = None
    ) -> None:
        """Give the video, now in its Collection, its Transcript unless it has one: from
        YouTube if possible, otherwise from the speech model. `details` saves looking the
        video up again."""
        if present.has_transcript:
            self._finish(video, "done", file=present.file)
            return
        self._board.update(video.job_id, video.position, "downloaded", file=present.file)
        if video.video_id is not None and self._settings().use_youtube_subtitles:
            self._subtitles.submit(
                partial(self._from_youtube, video, video.video_id, present, details)
            )
        else:
            self._to_speech_model(video, present)

    def _from_youtube(
        self,
        video: PipelineVideo,
        video_id: str,
        present: LibraryVideo,
        details: VideoDetails | None,
    ) -> None:
        """The subtitle stage: make the Transcript from a YouTube Subtitle track in the
        video's language, or hand the video to the transcription stage."""
        try:
            track = self._transcripts.youtube_track(video_id, details)
            if track is not None:
                self._board.update(video.job_id, video.position, "transcribing", file=present.file)
                transcript = self._transcripts.from_youtube(video_id, track)
                if transcript is not None:
                    self._save(video, present, transcript)
                    return
                self._board.update(video.job_id, video.position, "downloaded", file=present.file)
            self._to_speech_model(video, present)
        except Exception as exc:
            self._fail_unexpectedly(video, exc)

    def _to_speech_model(self, video: PipelineVideo, present: LibraryVideo) -> None:
        self._transcriptions.submit(partial(self._transcribe, video, present))

    def _transcribe(
        self, video: PipelineVideo, present: LibraryVideo, transcribe: Transcribe
    ) -> None:
        """The transcription stage: recognise the video's speech on a transcription worker."""
        try:
            self._board.update(video.job_id, video.position, "transcribing", file=present.file)
            try:
                segments = transcribe(present.path)
            except TranscriptionError as exc:
                self._finish(
                    video, "failed", file=present.file, error=f"Transcript: {exc}", failure="error"
                )
                return
            self._save(video, present, self._transcripts.from_speech(segments))
        except Exception as exc:
            self._fail_unexpectedly(video, exc)

    def _save(self, video: PipelineVideo, present: LibraryVideo, transcript: Transcript) -> None:
        try:
            saved = video.collection.add_transcript(present.file, transcript.srt, transcript.source)
        except (NewerMetadataError, NotFoundError, OSError) as exc:
            self._finish(
                video, "failed", file=present.file, error=f"Transcript: {exc}", failure="error"
            )
            return
        self._finish(video, "done", file=saved.file)

    def _fail_unexpectedly(self, video: PipelineVideo, exc: Exception) -> None:
        _log.exception("Unexpected error while working on %s", video.name)
        self._finish(video, "failed", file=None, error=f"Unexpected error: {exc}", failure="error")
