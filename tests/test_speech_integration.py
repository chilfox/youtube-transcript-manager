"""Opt-in check that the real Transcriber recognises speech with Breeze-ASR-25.

Run with `uv run pytest --integration`. Needs the model in the Hugging Face cache (it is
downloaded on first use, several GB) and macOS `say` with the Mandarin (Taiwan) voice
Meijia to speak the clip.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from youtube_transcript_manager.speech import BreezeTranscriber
from youtube_transcript_manager.transcription_workers import ProcessWorker, TranscriptionWorkers
from youtube_transcript_manager.transcripts import TranscriptBuilder

pytestmark = pytest.mark.integration

SPOKEN = "今天我們來介紹機器學習。"


def test_the_real_transcriber_writes_a_traditional_chinese_transcript(tmp_path: Path) -> None:
    say = shutil.which("say")
    if say is None:
        pytest.skip("macOS `say` is needed to speak the test clip")
    clip = tmp_path / "clip.aiff"
    subprocess.run([say, "-v", "Meijia", "-o", str(clip), SPOKEN], check=True)

    # As in production: the model runs in a worker process of its own, waited for on a
    # thread of the server's process, which meanwhile keeps running promptly.
    workers = TranscriptionWorkers(lambda: ProcessWorker(BreezeTranscriber))
    with ThreadPoolExecutor(1) as pool:
        try:
            pending = pool.submit(workers.transcribe, clip, 1)
            longest_stall = _longest_stall_until(pending.done)
            transcript = TranscriptBuilder.from_speech(pending.result())
        finally:
            workers.close()

    assert longest_stall < 0.1

    first_cue = transcript.srt.splitlines()[:3]
    assert first_cue[0] == "1"
    assert first_cue[1].startswith("00:00:00,")
    assert "機器學習" in transcript.srt
    assert transcript.source == "speech_model"


def _longest_stall_until(done: Callable[[], bool]) -> float:
    """Tick every 10 ms until `done()`, returning the longest gap between ticks."""
    longest = 0.0
    last = time.monotonic()
    while not done():
        time.sleep(0.01)
        now = time.monotonic()
        longest = max(longest, now - last - 0.01)
        last = now
    return longest
