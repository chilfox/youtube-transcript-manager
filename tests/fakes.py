"""Fake adapters injected at the adapter boundary.

They start minimal; later tickets grow them (scripted playlists, placeholder MP4s,
fixed segments, failures and delays) as the behaviours that need them arrive.
"""

from __future__ import annotations

from pathlib import Path

from youtube_transcript_manager.adapters import Segment


class FakeVideoSource:
    pass


class FakeTranscriber:
    def __init__(self, segments: list[Segment] | None = None) -> None:
        self.segments = segments or []

    def transcribe(self, media: Path) -> list[Segment]:
        return list(self.segments)


class RecordingOpener:
    def __init__(self) -> None:
        self.opened: list[Path] = []

    def open(self, path: Path) -> None:
        self.opened.append(path)
