"""Submitted URLs: which YouTube video or playlist a pasted URL points to.

Checked before YouTube is asked anything, so a URL that can never become a Job is
rejected at once, and so the URL of an active Job is recognised whatever form it was
pasted in. Only video and playlist URLs are accepted: yt-dlp would also take a channel or
a search and download everything on it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import parse_qs, urlsplit

from youtube_transcript_manager.adapters import playlist_url, watch_url

_YOUTUBE_HOSTS = frozenset(
    {
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
        "youtube-nocookie.com",
        "www.youtube-nocookie.com",
    }
)
_SHORT_HOSTS = frozenset({"youtu.be", "www.youtu.be"})
# Paths whose next segment is a video id, as in /shorts/<id>.
_VIDEO_PATHS = frozenset({"shorts", "live", "embed", "v", "e"})
_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_PLAYLIST_ID = re.compile(r"[A-Za-z0-9_-]{2,}")

NOT_YOUTUBE = "Not a YouTube URL. Paste the link to a YouTube video or playlist."
UNSUPPORTED_PAGE = (
    "Only YouTube videos and playlists can be downloaded, not channels, searches or other pages."
)


class UnsupportedUrlError(Exception):
    """Not the URL of a YouTube video or playlist. `str()` is a message for the user."""


@dataclass(frozen=True)
class Target:
    """What a Job of a URL works on, the same for every form of the URL: one YouTube
    video or one playlist, by its id."""

    kind: Literal["video", "playlist"]
    id: str


@dataclass(frozen=True)
class YouTubeUrl:
    """A video, a playlist, or a playlist opened at one of its videos (which counts as the
    playlist)."""

    video_id: str | None
    playlist_id: str | None

    @property
    def target(self) -> Target:
        if self.playlist_id is not None:
            return Target("playlist", self.playlist_id)
        assert self.video_id is not None
        return Target("video", self.video_id)

    @property
    def url(self) -> str:
        """The canonical form, without tracking or timestamp parameters. A playlist opened
        at a video keeps the video: YouTube's mixes are only found through it."""
        if self.playlist_id is None:
            assert self.video_id is not None
            return watch_url(self.video_id)
        if self.video_id is None:
            return playlist_url(self.playlist_id)
        return f"{watch_url(self.video_id)}&list={self.playlist_id}"


def parse_youtube_url(text: str) -> YouTubeUrl:
    """The YouTube video or playlist `text` points to. Raises UnsupportedUrlError."""
    text = text.strip()
    if "://" not in text:
        # Pasted without its scheme, as in "youtube.com/watch?v=…".
        text = f"https://{text}"
    try:
        parts = urlsplit(text)
        host = (parts.hostname or "").lower()
    except ValueError:
        raise UnsupportedUrlError(NOT_YOUTUBE) from None
    if parts.scheme.lower() not in ("http", "https"):
        raise UnsupportedUrlError(NOT_YOUTUBE)
    query = parse_qs(parts.query)
    segments = [segment for segment in parts.path.split("/") if segment]
    if host in _SHORT_HOSTS:
        video_id = segments[0] if len(segments) == 1 else None
        if video_id is None:
            raise UnsupportedUrlError(UNSUPPORTED_PAGE)
    elif host in _YOUTUBE_HOSTS:
        video_id = _video_id(segments, query)
    else:
        raise UnsupportedUrlError(NOT_YOUTUBE)
    playlist_id = _first(query, "list")
    if video_id is not None and not _VIDEO_ID.fullmatch(video_id):
        raise UnsupportedUrlError(UNSUPPORTED_PAGE)
    if playlist_id is not None and not _PLAYLIST_ID.fullmatch(playlist_id):
        raise UnsupportedUrlError(UNSUPPORTED_PAGE)
    if video_id is None and (playlist_id is None or segments not in (["playlist"], ["watch"])):
        raise UnsupportedUrlError(UNSUPPORTED_PAGE)
    return YouTubeUrl(video_id, playlist_id)


def _video_id(segments: list[str], query: dict[str, list[str]]) -> str | None:
    if segments == ["watch"]:
        return _first(query, "v")
    if len(segments) == 2 and segments[0] in _VIDEO_PATHS:
        return segments[1]
    return None


def _first(query: dict[str, list[str]], name: str) -> str | None:
    values = query.get(name)
    return values[0] if values else None
