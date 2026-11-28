"""Transcript builder: turns a downloaded video into the text of its Transcript.

The builder decides where a Transcript comes from (for now always the speech model) and
renders it as SubRip (`.srt`). It neither reads nor writes the library: it takes a media
file and returns a plain, picklable `Transcript`, so it can run inside a transcription
worker process that holds its own Transcriber, while the Library writes the result.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from pathlib import Path

import opencc

from youtube_transcript_manager.adapters import Segment, Transcriber
from youtube_transcript_manager.library import TranscriptSource


@dataclass(frozen=True)
class Transcript:
    """A finished Transcript: its SubRip text and where it came from."""

    srt: str
    source: TranscriptSource


class TranscriptBuilder:
    """Builds Transcripts with one Transcriber, created once and reused."""

    def __init__(self, transcriber: Transcriber) -> None:
        self._transcriber = transcriber

    def build(self, media: Path) -> Transcript:
        """The Transcript of `media`. Raises TranscriptionError."""
        segments = self._transcriber.transcribe(media)
        return Transcript(srt=render_srt(_to_taiwanese(segments)), source="speech_model")


# A cue shown for less than this cannot be read.
MIN_CUE_SECONDS = 1.0


def render_srt(segments: list[Segment]) -> str:
    """SubRip text with one cue per segment that has text, numbered from 1 in time order.
    Cue text is kept to one line (a blank line would end the cue early) and every cue
    lasts at least `MIN_CUE_SECONDS`."""
    cues = [
        (s.start, max(s.end, s.start + MIN_CUE_SECONDS), text)
        for s in sorted(segments, key=lambda s: s.start)
        if (text := " ".join(s.text.split()))
    ]
    blocks = [
        f"{n}\n{_timestamp(start)} --> {_timestamp(end)}\n{text}\n"
        for n, (start, end, text) in enumerate(cues, start=1)
    ]
    return "\n".join(blocks)


def _to_taiwanese(segments: list[Segment]) -> list[Segment]:
    """Traditional Chinese with Taiwanese phrasing (OpenCC `s2twp`). Text that already
    reads so passes through unchanged."""
    convert = _s2twp().convert
    return [Segment(s.start, s.end, convert(s.text)) for s in segments]


@cache
def _s2twp() -> opencc.OpenCC:
    return opencc.OpenCC("s2twp")


def _timestamp(seconds: float) -> str:
    millis = round(seconds * 1000)
    hours, millis = divmod(millis, 3_600_000)
    minutes, millis = divmod(millis, 60_000)
    secs, millis = divmod(millis, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"
