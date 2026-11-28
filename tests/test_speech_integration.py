"""Opt-in checks of the real Transcriber: Breeze-ASR-25 through mlx-whisper.

Run with `uv run pytest --integration`. Needs the model in the Hugging Face cache (it is
downloaded on first use, several GB), ffmpeg, and macOS `say` with the Mandarin (Taiwan)
voice Meijia to speak the clip.
"""

from __future__ import annotations

import shutil
import statistics
import subprocess
import time
from pathlib import Path

import pytest

from tests.conftest import Harness
from youtube_transcript_manager.speech import BreezeTranscriber
from youtube_transcript_manager.transcription_workers import ProcessWorker

pytestmark = pytest.mark.integration

SPOKEN = "今天我們來介紹機器學習。接下來我們會談到神經網路和梯度下降。"


@pytest.fixture
def clip(tmp_path: Path) -> Path:
    say = shutil.which("say")
    if say is None:
        pytest.skip("macOS `say` is needed to speak the test clip")
    clip = tmp_path / "clip.aiff"
    subprocess.run([say, "-v", "Meijia", "-o", str(clip), SPOKEN], check=True)
    return clip


def test_the_real_transcriber_recognises_mandarin_speech(clip: Path) -> None:
    segments = BreezeTranscriber().transcribe(clip)

    assert segments
    assert segments[0].start < 1.0
    assert "學習" in "".join(segment.text for segment in segments)


def test_the_dashboard_stays_responsive_while_the_real_model_transcribes(
    live: Harness, clip: Path
) -> None:
    # As in production: the model runs in a worker process of its own.
    live.transcription_worker = lambda: ProcessWorker(BreezeTranscriber)
    video = live.video_source.add_video("aaaaaaaaaaa", "Lecture")
    video.media = clip
    live.client  # noqa: B018 (starts the instance)
    cpu_before, wall_before = time.process_time(), time.monotonic()

    job = live.start(video.url)

    # Time API requests while the worker loads the model and decodes.
    latencies = []
    while live.statuses(job) != ["done"]:
        assert live.statuses(job) != ["failed"], live.job(job["id"])
        started = time.monotonic()
        assert live.client.get("/api/settings").status_code == 200
        latencies.append(time.monotonic() - started)
        time.sleep(0.02)
    cpu = time.process_time() - cpu_before
    wall = time.monotonic() - wall_before

    assert len(latencies) >= 20, "the transcription finished too soon to measure"
    # The median is robust against a busy machine; the worst case only rules out stalls.
    assert statistics.median(latencies) < 0.05
    assert max(latencies) < 1.0
    # The server's process (this one: the server runs on a thread of it) only waited:
    # loading and running the model here keeps it busy almost the whole time (measured
    # 95%, against 8% with a worker process). CPU time, unlike latency, does not grow
    # when the machine is busy, so this holds under load.
    assert cpu < 0.5 * wall
    srt = (live.singles / "Lecture.srt").read_text(encoding="utf-8")
    assert srt.splitlines()[0] == "1"
    assert srt.splitlines()[1].startswith("00:00:00,")
    assert "機器學習" in srt
    assert [v["transcript_source"] for v in live.videos("Singles")] == ["speech_model"]
