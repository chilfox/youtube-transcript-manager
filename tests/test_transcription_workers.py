"""Transcription workers run the speech model in processes of their own, so the server's
process never decodes speech; each loads the model once and keeps it."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.fakes import SpawnedTranscriber
from youtube_transcript_manager.adapters import TranscriptionError
from youtube_transcript_manager.transcription_workers import ProcessWorker, TranscriptionWorkers


@pytest.fixture
def workers() -> Iterator[TranscriptionWorkers]:
    pool = TranscriptionWorkers(lambda: ProcessWorker(SpawnedTranscriber))
    yield pool
    pool.close()


def _ran_in(workers: TranscriptionWorkers, name: str) -> tuple[int, int]:
    """(pid, model loads in that process) of a transcription of the file `name`."""
    [segment] = workers.transcribe(Path(name), workers=1)
    pid, loads = segment.text.split()
    return int(pid), int(loads)


def test_the_model_runs_in_another_process_and_is_loaded_there_once(
    workers: TranscriptionWorkers,
) -> None:
    first = _ran_in(workers, "a.mp4")
    second = _ran_in(workers, "b.mp4")

    assert first[0] != os.getpid()
    assert second == (first[0], 1)
    assert SpawnedTranscriber.loads == 0  # never loaded in the server's process


def test_a_failed_transcription_reports_why_and_keeps_the_worker(
    workers: TranscriptionWorkers,
) -> None:
    pid, _ = _ran_in(workers, "a.mp4")

    with pytest.raises(TranscriptionError, match=r"could not read unreadable\.mp4"):
        workers.transcribe(Path("unreadable.mp4"), workers=1)

    assert _ran_in(workers, "b.mp4") == (pid, 1)


def test_a_crashed_worker_fails_its_file_and_is_replaced(workers: TranscriptionWorkers) -> None:
    pid, _ = _ran_in(workers, "a.mp4")

    with pytest.raises(TranscriptionError, match="stopped unexpectedly"):
        workers.transcribe(Path("crash.mp4"), workers=1)

    replacement, loads = _ran_in(workers, "b.mp4")
    assert replacement != pid
    assert loads == 1
