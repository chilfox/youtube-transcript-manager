"""Transcription workers run the speech model in processes of their own, so the server's
process never decodes speech; each loads the model once and keeps it, and a worker that
crashes or hangs fails only its video and is replaced.

These tests run the real worker processes with a spawnable fake speech model that writes
which process it ran in, and how many times that process loaded the model, into the
Transcript (see `SpawnedTranscriber`)."""

from __future__ import annotations

import os
from typing import Any

import pytest

from tests.conftest import Harness
from tests.fakes import SpawnedTranscriber
from youtube_transcript_manager.transcription_workers import ProcessWorker

# Seconds a worker may take over one file before it counts as hung. Fake transcriptions
# answer in milliseconds; the first file of a worker also gets the (much longer) time
# allowed for loading the model, which covers starting the process.
TIME_LIMIT = 2.0


@pytest.fixture
def spawned(harness: Harness) -> Harness:
    harness.transcription_worker = lambda: ProcessWorker(
        SpawnedTranscriber, time_limit=lambda _: TIME_LIMIT
    )
    return harness


def _ran_in(harness: Harness, job: dict[str, Any]) -> tuple[int, int]:
    """(pid, model loads in that process) of the transcription of a Singles video."""
    [video] = job["videos"]
    assert video["status"] == "done", video
    srt = (harness.singles / video["file"]).with_suffix(".srt").read_text(encoding="utf-8")
    pid, loads = srt.splitlines()[2].split()
    return int(pid), int(loads)


def _failure(job: dict[str, Any]) -> str:
    [video] = job["videos"]
    assert video["status"] == "failed", video
    error: str = video["error"]
    return error


def test_the_model_runs_in_a_worker_process_that_loads_it_once(spawned: Harness) -> None:
    first = _ran_in(spawned, spawned.download("aaaaaaaaaaa", "First"))
    second = _ran_in(spawned, spawned.download("bbbbbbbbbbb", "Second"))

    assert first[0] != os.getpid()
    assert first == (first[0], 1)
    assert second == (first[0], 1)
    assert SpawnedTranscriber.loads == 0  # never loaded in the server's process


def test_each_configured_worker_is_a_process_loading_the_model_once(spawned: Harness) -> None:
    spawned.change_settings(transcription_workers=2)
    playlist = spawned.video_source.add_playlist(
        "PL123", "Course", [(f"video{n:06d}", f"Part {n}") for n in range(1, 5)]
    )

    job = spawned.submit(playlist.url)

    course = spawned.collection("Course")
    ran_in = set()
    for video in job["videos"]:
        assert video["status"] == "done", video
        pid, loads = (
            (course / video["file"]).with_suffix(".srt").read_text().splitlines()[2].split()
        )
        ran_in.add((int(pid), int(loads)))
    assert 1 <= len(ran_in) <= 2
    assert {loads for _, loads in ran_in} == {1}


def test_a_failed_transcription_reports_why_and_keeps_its_worker(spawned: Harness) -> None:
    pid, _ = _ran_in(spawned, spawned.download("aaaaaaaaaaa", "First"))

    failed = spawned.download("bbbbbbbbbbb", "unreadable")

    assert _failure(failed) == "Transcript: ffmpeg could not read unreadable.mp4"
    assert _ran_in(spawned, spawned.download("ccccccccccc", "Next")) == (pid, 1)


def test_a_crashed_worker_fails_its_video_and_is_replaced(spawned: Harness) -> None:
    pid, _ = _ran_in(spawned, spawned.download("aaaaaaaaaaa", "First"))

    crashed = spawned.download("bbbbbbbbbbb", "crash")

    assert "stopped unexpectedly" in _failure(crashed)
    replacement, loads = _ran_in(spawned, spawned.download("ccccccccccc", "Next"))
    assert (replacement != pid, loads) == (True, 1)


def test_a_hung_worker_fails_its_video_and_is_replaced(spawned: Harness) -> None:
    pid, _ = _ran_in(spawned, spawned.download("aaaaaaaaaaa", "First"))

    hung = spawned.download("bbbbbbbbbbb", "hang")

    assert _failure(hung) == (
        "Transcript: The speech model stopped responding (no result after 2 seconds)."
    )
    replacement, loads = _ran_in(spawned, spawned.download("ccccccccccc", "Next"))
    assert (replacement != pid, loads) == (True, 1)
