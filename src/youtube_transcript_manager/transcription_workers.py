"""Transcription workers: where the speech model runs, and how many of them there are.

mlx-whisper keeps one model per process and holds the GIL while it decodes, so in
production each worker is its own spawned process (`ProcessWorker`) and the server's
process never decodes: the dashboard stays responsive however long a transcription takes,
and a crashing model cannot take the server down. Each worker creates its Transcriber
once, on its first file, and reuses it. `InProcessWorker` runs a Transcriber on the
calling thread, for fakes in tests.

`TranscriptionWorkers` keeps the workers: it starts one when every existing worker is
busy, keeps idle ones (their model stays loaded) and stops those beyond the configured
number. The caller (the pipeline) limits how many transcriptions run at once.
"""

from __future__ import annotations

import logging
import multiprocessing
import signal
import threading
from collections.abc import Callable
from multiprocessing.connection import Connection
from pathlib import Path

from youtube_transcript_manager.adapters import (
    Segment,
    Transcriber,
    TranscriptionError,
    TranscriptionWorker,
    WorkerStoppedError,
)

_log = logging.getLogger(__name__)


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


class ProcessWorker:
    """Runs a Transcriber in a spawned process of its own. `factory` must be importable by
    name (a module-level class or function), since the process is spawned, not forked."""

    def __init__(self, factory: Callable[[], Transcriber]) -> None:
        context = multiprocessing.get_context("spawn")
        self._connection, child = context.Pipe()
        self._process = context.Process(
            target=_serve, args=(child, factory), name="ytm-transcription-worker", daemon=True
        )
        self._process.start()
        child.close()

    @property
    def pid(self) -> int | None:
        return self._process.pid

    def transcribe(self, media: Path) -> list[Segment]:
        try:
            self._connection.send(str(media))
            outcome, payload = self._connection.recv()
        except (EOFError, OSError) as exc:
            raise WorkerStoppedError("The transcription worker stopped unexpectedly.") from exc
        if outcome == "failed":
            raise TranscriptionError(str(payload))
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
    """The running transcription workers, started with `start_worker` as needed."""

    def __init__(self, start_worker: Callable[[], TranscriptionWorker]) -> None:
        self._start_worker = start_worker
        self._lock = threading.Lock()
        self._idle: list[TranscriptionWorker] = []
        self._all: set[TranscriptionWorker] = set()
        self._closed = False

    def transcribe(self, media: Path, workers: int) -> list[Segment]:
        """Transcribe `media` on an idle worker, or on a new one if all are busy. Afterwards
        the worker is kept for later files, unless there are more than `workers`. Raises
        TranscriptionError."""
        worker = self._acquire()
        usable = True
        try:
            return worker.transcribe(media)
        except WorkerStoppedError:
            usable = False
            raise
        finally:
            self._release(worker, usable=usable, workers=workers)

    def trim(self, workers: int) -> None:
        """Stop idle workers beyond `workers`, freeing their memory."""
        with self._lock:
            surplus = []
            while len(self._all) > workers and self._idle:
                worker = self._idle.pop(0)
                self._all.discard(worker)
                surplus.append(worker)
        _close_all(surplus)

    def close(self) -> None:
        """Stop every worker, abandoning transcriptions in progress."""
        with self._lock:
            self._closed = True
            workers = list(self._all)
            self._all.clear()
            self._idle.clear()
        _close_all(workers)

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

    def _release(self, worker: TranscriptionWorker, *, usable: bool, workers: int) -> None:
        with self._lock:
            keep = usable and worker in self._all and len(self._all) <= workers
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
