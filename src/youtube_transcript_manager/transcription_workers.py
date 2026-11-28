"""Transcription workers: where the speech model runs, and how many of them there are.

mlx-whisper keeps one model per process and holds the GIL while it decodes, so in
production each worker is its own spawned process (`ProcessWorker`) and the server's
process never decodes: the dashboard stays responsive however long a transcription takes,
and a crashing model cannot take the server down. Each worker creates its Transcriber
once, on its first file, and reuses it. A worker that gives no answer within a time
limit scaled from the file's duration has hung: it is stopped like a crashed one, so it
cannot hold its place forever. `InProcessWorker` runs a Transcriber on the
calling thread, for fakes in tests.

`TranscriptionWorkers` is the transcription stage: it runs at most the configured number
of transcriptions at once, starts a worker when every existing one is busy, keeps idle
ones (their model stays loaded) and stops those beyond the configured number.
"""

from __future__ import annotations

import logging
import multiprocessing
import signal
import subprocess
import threading
from collections.abc import Callable
from functools import partial
from multiprocessing.connection import Connection
from pathlib import Path

from youtube_transcript_manager.adapters import (
    Segment,
    Transcriber,
    TranscriptionError,
    TranscriptionWorker,
    WorkerStoppedError,
)
from youtube_transcript_manager.stages import Stage

_log = logging.getLogger(__name__)

# Transcribes one file on a transcription worker.
Transcribe = Callable[[Path], list[Segment]]


class InProcessWorker:
    """Runs a Transcriber on the calling thread. Created with the Transcriber's factory,
    which it calls on its first file."""

    def __init__(self, factory: Callable[[], Transcriber]) -> None:
        self._factory = factory
        self._transcriber: Transcriber | None = None

    def transcribe(self, media: Path) -> list[Segment]:
        if self._transcriber is None:
            self._transcriber = self._factory()
        return self._transcriber.transcribe(media)

    def close(self) -> None:
        self._transcriber = None


# A worker that takes longer than this over one file is taken to have hung. Breeze runs at
# about 16x realtime, so a video's own duration is a very generous allowance (it covers
# several workers sharing the GPU), plus a margin for decoding the file.
TIME_MARGIN = 10 * 60.0
# The allowance for a file whose duration cannot be read (it will likely fail anyway).
UNKNOWN_DURATION_LIMIT = 4 * 60 * 60.0
# The extra allowance for a worker's first file: starting the process and loading the
# model, which the first time includes downloading it (about 3 GB).
MODEL_LOAD_LIMIT = 30 * 60.0


_FFPROBE_DURATION = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0"]


def time_limit(media: Path) -> float:
    """How long a worker may take over `media` (in seconds) before it counts as hung."""
    duration = media_duration(media)
    return UNKNOWN_DURATION_LIMIT if duration is None else TIME_MARGIN + duration


def media_duration(media: Path) -> float | None:
    """The duration of an audio or video file in seconds, as ffprobe reports it."""
    try:
        probed = subprocess.run(
            [*_FFPROBE_DURATION, str(media)],
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
        return float(probed.stdout.strip())
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


class ProcessWorker:
    """Runs a Transcriber in a spawned process of its own. `factory` must be importable by
    name (a module-level class or function), since the process is spawned, not forked.

    A worker with no answer within `time_limit(media)` seconds (plus `load_time_limit` on
    its first file) has hung: it is stopped, and the file fails with WorkerStoppedError."""

    def __init__(
        self,
        factory: Callable[[], Transcriber],
        *,
        time_limit: Callable[[Path], float] = time_limit,
        load_time_limit: float = MODEL_LOAD_LIMIT,
    ) -> None:
        self._time_limit = time_limit
        self._load_time_limit = load_time_limit
        self._loaded = False
        context = multiprocessing.get_context("spawn")
        self._connection, child = context.Pipe()
        self._process = context.Process(
            target=_serve, args=(child, factory), name="ytm-transcription-worker", daemon=True
        )
        self._process.start()
        child.close()

    def transcribe(self, media: Path) -> list[Segment]:
        limit = self._time_limit(media)
        allowed = limit if self._loaded else limit + self._load_time_limit
        try:
            self._connection.send(str(media))
            answered = self._connection.poll(allowed)
            if answered:
                outcome, payload = self._connection.recv()
        except (EOFError, OSError) as exc:
            raise WorkerStoppedError("The transcription worker stopped unexpectedly.") from exc
        if not answered:
            self.close()
            raise WorkerStoppedError(
                f"The speech model stopped responding (no result after {_readable(allowed)})."
            )
        if outcome == "failed":
            raise TranscriptionError(str(payload))
        self._loaded = True
        return [Segment(start, end, text) for start, end, text in payload]

    def close(self) -> None:
        # Stop the process first: a thread waiting in `transcribe` then sees the pipe end.
        if self._process.is_alive():
            self._process.terminate()
            self._process.join(timeout=5)
            if self._process.is_alive():
                self._process.kill()
                self._process.join()
        self._connection.close()


def _readable(seconds: float) -> str:
    if seconds < 120:
        count, unit = round(seconds), "second"
    else:
        count, unit = round(seconds / 60), "minute"
    return f"{count} {unit}{'' if count == 1 else 's'}"


def _serve(connection: Connection, factory: Callable[[], Transcriber]) -> None:
    """A worker process: transcribe each path received, answering `("done", segments)` or
    `("failed", reason)`, until the pipe closes."""
    # Ctrl-C in the terminal reaches the whole process group; the server stops workers.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    transcriber: Transcriber | None = None
    while True:
        try:
            media = connection.recv()
        except (EOFError, OSError):
            return
        try:
            if transcriber is None:
                transcriber = factory()
            segments = transcriber.transcribe(Path(media))
            answer: tuple[str, object] = (
                "done",
                [(float(s.start), float(s.end), str(s.text)) for s in segments],
            )
        except TranscriptionError as exc:
            answer = ("failed", str(exc))
        except Exception as exc:
            answer = ("failed", f"The speech model failed: {exc}")
        connection.send(answer)


class TranscriptionWorkers:
    """The transcription stage: at most `limit()` transcriptions at once, first come first
    served, on workers started with `start_worker` as needed. It is the one place that
    applies the configured number of workers: it reads `limit()` whenever a transcription
    could start and whenever a worker becomes idle, so a raised limit starts waiting work
    (after `limit_changed()`) and a lowered one stops each surplus worker as soon as it
    is idle, while running transcriptions finish undisturbed."""

    def __init__(
        self, start_worker: Callable[[], TranscriptionWorker], limit: Callable[[], int]
    ) -> None:
        self._start_worker = start_worker
        self._limit = limit
        self._stage = Stage("transcription", limit)
        self._lock = threading.Lock()
        self._idle: list[TranscriptionWorker] = []
        self._all: set[TranscriptionWorker] = set()
        self._closed = False

    def submit(self, work: Callable[[Transcribe], None]) -> None:
        """Queue `work`; once a slot is free it runs on a thread of its own, given the
        function that transcribes a file on a worker (raising TranscriptionError). `work`
        handles its own errors: anything it raises is only logged."""
        self._stage.submit(partial(work, self._transcribe))

    def limit_changed(self) -> None:
        """Apply a new limit: start the waiting work it allows and stop idle workers
        beyond it, freeing their memory."""
        self._stage.wake()
        with self._lock:
            surplus = []
            while len(self._all) > self._limit() and self._idle:
                worker = self._idle.pop(0)
                self._all.discard(worker)
                surplus.append(worker)
        _close_all(surplus)

    def close(self) -> None:
        """Start nothing more and stop every worker, abandoning transcriptions in
        progress."""
        self._stage.close()
        with self._lock:
            self._closed = True
            workers = list(self._all)
            self._all.clear()
            self._idle.clear()
        _close_all(workers)

    def _transcribe(self, media: Path) -> list[Segment]:
        """Transcribe `media` on an idle worker, or on a new one if all are busy, keeping
        the worker for later files unless it stopped or is beyond the limit."""
        worker = self._acquire()
        usable = True
        try:
            return worker.transcribe(media)
        except WorkerStoppedError:
            usable = False
            raise
        finally:
            self._release(worker, usable=usable)

    def _acquire(self) -> TranscriptionWorker:
        with self._lock:
            if self._closed:
                raise WorkerStoppedError("The tool is shutting down.")
            if self._idle:
                return self._idle.pop()
        try:
            worker = self._start_worker()
        except Exception as exc:
            raise TranscriptionError(f"Could not start a transcription worker: {exc}") from exc
        with self._lock:
            if not self._closed:
                self._all.add(worker)
                return worker
        worker.close()
        raise WorkerStoppedError("The tool is shutting down.")

    def _release(self, worker: TranscriptionWorker, *, usable: bool) -> None:
        with self._lock:
            keep = usable and worker in self._all and len(self._all) <= self._limit()
            if keep:
                self._idle.append(worker)
            else:
                self._all.discard(worker)
        if not keep:
            _close_all([worker])


def _close_all(workers: list[TranscriptionWorker]) -> None:
    for worker in workers:
        try:
            worker.close()
        except Exception:
            _log.exception("Could not stop a transcription worker")
