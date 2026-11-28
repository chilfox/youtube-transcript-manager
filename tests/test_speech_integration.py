"""Opt-in check that the real Transcriber recognises speech with Breeze-ASR-25.

Run with `uv run pytest --integration`. Needs the model in the Hugging Face cache (it is
downloaded on first use, several GB) and macOS `say` with the Mandarin (Taiwan) voice
Meijia to speak the clip.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from youtube_transcript_manager.speech import BreezeTranscriber
from youtube_transcript_manager.transcripts import TranscriptBuilder
from youtube_transcript_manager.youtube import YtDlpVideoSource

pytestmark = pytest.mark.integration

SPOKEN = "今天我們來介紹機器學習。"


def test_the_real_transcriber_writes_a_traditional_chinese_transcript(tmp_path: Path) -> None:
    say = shutil.which("say")
    if say is None:
        pytest.skip("macOS `say` is needed to speak the test clip")
    clip = tmp_path / "clip.aiff"
    subprocess.run([say, "-v", "Meijia", "-o", str(clip), SPOKEN], check=True)

    builder = TranscriptBuilder(YtDlpVideoSource(), BreezeTranscriber)
    transcript = builder.build(clip, "clip", use_youtube_subtitles=False)

    first_cue = transcript.srt.splitlines()[:3]
    assert first_cue[0] == "1"
    assert first_cue[1].startswith("00:00:00,")
    assert "機器學習" in transcript.srt
    assert transcript.source == "speech_model"
