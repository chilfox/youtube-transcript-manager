"""Transcript builder: turns a downloaded video into the text of its Transcript.

The builder decides where a Transcript comes from and renders it as SubRip (`.srt`): a
Subtitle track in the video's own language when YouTube subtitles are wanted and one
exists, otherwise the speech model. It neither reads nor writes the library: it takes a
media file and returns a plain, picklable `Transcript`, while the Library writes the
result.
"""

from __future__ import annotations

import html
import logging
import re
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import opencc

from youtube_transcript_manager.adapters import (
    Segment,
    SubtitleTrack,
    Transcriber,
    VideoDetails,
    VideoSource,
    VideoSourceError,
)
from youtube_transcript_manager.library import TranscriptSource

_log = logging.getLogger(__name__)

# The language assumed for a video whose language YouTube does not report.
DEFAULT_LANGUAGE = "zh"


@dataclass(frozen=True)
class Transcript:
    """A finished Transcript: its SubRip text and where it came from."""

    srt: str
    source: TranscriptSource


class TranscriptBuilder:
    """Builds Transcripts from YouTube Subtitle tracks or with one Transcriber. The
    Transcriber (which loads the speech model) is created the first time it is needed, then
    reused."""

    def __init__(
        self, video_source: VideoSource, transcriber_factory: Callable[[], Transcriber]
    ) -> None:
        self._video_source = video_source
        self._transcriber_factory = transcriber_factory
        self._transcriber: Transcriber | None = None

    def build(
        self,
        media: Path,
        video_id: str,
        *,
        use_youtube_subtitles: bool,
        details: VideoDetails | None = None,
    ) -> Transcript:
        """The Transcript of the video `video_id`, downloaded as `media`. With
        `use_youtube_subtitles`, a Subtitle track in the video's language is used when there
        is one; `details` saves looking the video up again. Otherwise, or when the track
        cannot be fetched, the speech model recognises `media`. Raises TranscriptionError."""
        if use_youtube_subtitles:
            transcript = self._from_youtube(video_id, details)
            if transcript is not None:
                return transcript
        segments = self._speech_model().transcribe(media)
        return Transcript(srt=render_srt(_to_taiwanese(segments)), source="speech_model")

    def _from_youtube(self, video_id: str, details: VideoDetails | None) -> Transcript | None:
        """The Transcript made from the video's Subtitle track in its own language, or None
        when there is no such track or it cannot be fetched."""
        try:
            if details is None:
                details = self._video_source.probe(video_id)
            track = choose_track(details)
            if track is None:
                return None
            with tempfile.TemporaryDirectory(prefix="ytm-subtitle-") as work_dir:
                vtt = self._video_source.fetch_subtitle(video_id, track, Path(work_dir))
                segments = parse_webvtt(vtt.read_text(encoding="utf-8"))
        except (VideoSourceError, OSError, UnicodeDecodeError) as exc:
            _log.warning("No YouTube subtitles for %s, using the speech model: %s", video_id, exc)
            return None
        if not any(s.text.strip() for s in segments):
            return None
        if _primary(track.language) == "zh":
            segments = _to_taiwanese(segments)
        return Transcript(srt=render_srt(segments), source="youtube")

    def _speech_model(self) -> Transcriber:
        if self._transcriber is None:
            self._transcriber = self._transcriber_factory()
        return self._transcriber


# Subtags marking Traditional Chinese, preferred over unmarked and Simplified tracks.
_TRADITIONAL = {"hant", "tw", "hk", "mo"}


def choose_track(details: VideoDetails) -> SubtitleTrack | None:
    """The Subtitle track in the video's own language (Chinese when YouTube does not say),
    or None. Uploaded tracks win over auto-generated ones; then Traditional Chinese over
    other variants, and the exact or unmarked language over regional ones."""
    language = details.language or DEFAULT_LANGUAGE
    matching = [t for t in details.subtitle_tracks if _primary(t.language) == _primary(language)]

    def preference(track: SubtitleTrack) -> tuple[bool, int]:
        subtags = set(track.language.lower().split("-")[1:])
        if subtags & _TRADITIONAL:
            rank = 0
        elif not subtags or track.language.lower() == language.lower():
            rank = 1
        else:
            rank = 2
        return track.automatic, rank

    return min(matching, key=preference, default=None)


def _primary(language: str) -> str:
    """The primary language subtag: "zh" for "zh-TW", "en" for "en_US"."""
    return re.split(r"[-_]", language, maxsplit=1)[0].lower()


_CUE_TIMING = re.compile(
    r"^\s*((?:\d+:)?\d{1,2}:\d{2}\.\d{3})\s+-->\s+((?:\d+:)?\d{1,2}:\d{2}\.\d{3})"
)
_TAG = re.compile(r"<[^>]*>")


def parse_webvtt(text: str) -> list[Segment]:
    """The cues of a WebVTT document as segments of plain text, in document order.

    YouTube's auto-generated tracks roll: each cue repeats the line before it, with a short
    cue between them showing only that line. Lines the previous cue already showed are
    dropped, and a cue that only repeats the last segment extends it."""
    normalized = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    segments: list[Segment] = []
    previous: list[str] = []
    # Only an empty line ends a block: YouTube's cues hold lines of a single space.
    for block in re.split(r"\n{2,}", normalized):
        lines = block.split("\n")
        timing = next(
            ((i, m) for i, line in enumerate(lines) if (m := _CUE_TIMING.match(line))), None
        )
        if timing is None:
            continue  # the header, or a NOTE, STYLE or REGION block
        at, match = timing
        start, end = _seconds(match[1]), _seconds(match[2])
        cue = [line for raw in lines[at + 1 :] if (line := _plain(raw))]
        new = [line for line in cue if line not in previous]
        if new:
            segments.append(Segment(start, end, " ".join(new)))
        elif cue and segments and " ".join(cue) == segments[-1].text:
            last = segments[-1]
            segments[-1] = Segment(last.start, max(last.end, end), last.text)
        previous = cue
    return segments


def _plain(line: str) -> str:
    """A cue line without markup (`<c>`, `<i>`, inline timestamps) or character references."""
    return html.unescape(_TAG.sub("", line)).strip()


def _seconds(timestamp: str) -> float:
    *hours, minutes, seconds = timestamp.split(":")
    return (int(hours[0]) * 3600 if hours else 0) + int(minutes) * 60 + float(seconds)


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
