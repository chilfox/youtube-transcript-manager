"""The production Video source: YouTube through yt-dlp, imported as a library.

yt-dlp is installed with its default extras, which bundle the EJS player-challenge
solver (it runs on a JavaScript runtime such as Deno). Merging and converting need ffmpeg.
Every call creates its own `YoutubeDL`, so calls may run on different threads at once.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import yt_dlp
from yt_dlp.networking.exceptions import TransportError
from yt_dlp.utils import DownloadError

from youtube_transcript_manager.adapters import (
    DownloadedVideo,
    DownloadOptions,
    FailureKind,
    Playlist,
    SingleVideo,
    SubtitleTrack,
    VideoDetails,
    VideoEntry,
    VideoSourceError,
    playlist_url,
    watch_url,
)

_log = logging.getLogger(__name__)

Info = dict[str, Any]


def format_selector(max_height: int) -> str:
    """H.264 + AAC at or below `max_height` (separate streams, then combined), otherwise
    the best streams at or below it. `bv` rather than `bv*`, so a low combined stream is
    not preferred over a proper video-only one."""
    h = max_height
    return (
        f"bv[vcodec^=avc1][height<={h}]+ba[acodec^=mp4a]"
        f"/b[vcodec^=avc1][acodec^=mp4a][height<={h}]"
        f"/bv[height<={h}]+ba/b[height<={h}]"
    )


class YtDlpVideoSource:
    def resolve(self, url: str) -> SingleVideo | Playlist:
        info = self._extract(url, {"extract_flat": "in_playlist"})
        if info.get("_type") == "playlist":
            return _playlist(info)
        return SingleVideo(_entry(info, index=None))

    def probe(self, video_id: str) -> VideoDetails:
        return _details(self._extract(watch_url(video_id), {"ignore_no_formats_error": True}))

    def download(
        self,
        video_id: str,
        work_dir: Path,
        options: DownloadOptions,
        on_progress: Callable[[float], None],
    ) -> DownloadedVideo:
        progress = _Progress(on_progress)
        params: dict[str, Any] = {
            "format": format_selector(options.max_height),
            # H.264/AAC streams merge into MP4; anything else lands in MKV and is converted.
            "merge_output_format": "mp4/mkv",
            "outtmpl": {"default": str(work_dir / "video.%(ext)s")},
            # Split each download across connections: "dashy" turns YouTube's plain https
            # formats into fragmented ones so fragments download concurrently.
            "concurrent_fragment_downloads": options.connections,
            "extractor_args": {"youtube": {"formats": ["dashy"]}},
            # Keep the download time as the file's modification time.
            "updatetime": False,
            "progress_hooks": [progress.hook],
        }
        with _youtube_dl(params) as ydl:
            try:
                info = ydl.extract_info(watch_url(video_id), download=False)
                progress.plan(info)
                info = ydl.process_ie_result(info, download=True)
            except DownloadError as exc:
                raise video_source_error(exc) from exc
        downloads = info.get("requested_downloads") or [{}]
        file = Path(downloads[0].get("filepath") or "")
        if not file.is_file():
            raise VideoSourceError("The download finished without producing a video file.")
        file = _ensure_h264_aac_mp4(file, info)
        on_progress(1.0)
        return DownloadedVideo(file=file, details=_details(info))

    def fetch_subtitle(self, video_id: str, track: SubtitleTrack, work_dir: Path) -> Path:
        params: dict[str, Any] = {
            "skip_download": True,
            "ignore_no_formats_error": True,
            "writesubtitles": not track.automatic,
            "writeautomaticsub": track.automatic,
            "subtitleslangs": [track.language],
            # WebVTT is offered for both uploaded and auto-generated tracks.
            "subtitlesformat": "vtt",
            "outtmpl": {"default": str(work_dir / "subtitle.%(ext)s")},
        }
        with _youtube_dl(params) as ydl:
            try:
                info = ydl.extract_info(watch_url(video_id), download=True)
            except DownloadError as exc:
                raise video_source_error(exc) from exc
        requested = (info.get("requested_subtitles") or {}).get(track.language) or {}
        path = Path(requested.get("filepath") or "")
        if requested.get("ext") != "vtt" or not path.is_file():
            raise VideoSourceError(f"YouTube has no {track.language} WebVTT subtitles.")
        return path

    def _extract(self, url: str, extra: dict[str, Any]) -> Info:
        with _youtube_dl({"skip_download": True, **extra}) as ydl:
            try:
                info: Info = ydl.extract_info(url, download=False)
            except DownloadError as exc:
                raise video_source_error(exc) from exc
        return info


def _youtube_dl(params: dict[str, Any]) -> yt_dlp.YoutubeDL:
    return yt_dlp.YoutubeDL({"logger": _Logger(), "noprogress": True, **params})


class _Logger:
    """Routes yt-dlp's console output to logging."""

    def debug(self, msg: str) -> None:
        _log.debug("%s", msg)

    def info(self, msg: str) -> None:
        _log.info("%s", msg)

    def warning(self, msg: str) -> None:
        _log.warning("%s", msg)

    def error(self, msg: str) -> None:
        _log.debug("%s", msg)  # also raised as DownloadError, which carries it


class _Progress:
    """Combines per-stream progress (video, then audio) into one fraction of the whole."""

    def __init__(self, report: Callable[[float], None]) -> None:
        self._report = report
        self._totals: dict[str, float] = {}
        self._done: dict[str, float] = {}
        self._last = 0.0

    def plan(self, info: Info) -> None:
        for fmt in info.get("requested_formats") or [info]:
            size = fmt.get("filesize") or fmt.get("filesize_approx")
            if fmt.get("format_id") and size:
                self._totals[str(fmt["format_id"])] = float(size)

    def hook(self, d: dict[str, Any]) -> None:
        format_id = str((d.get("info_dict") or {}).get("format_id", ""))
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        if total:
            self._totals[format_id] = float(total)
        done = d.get("downloaded_bytes")
        if done is not None:
            self._done[format_id] = float(done)
        if d.get("status") == "finished" and format_id in self._totals:
            self._done[format_id] = self._totals[format_id]
        whole = sum(self._totals.values())
        if whole <= 0:
            return
        # Kept below 1 until the file is final, and never moving backwards.
        fraction = min(sum(self._done.values()) / whole, 0.99)
        if fraction > self._last:
            self._last = fraction
            self._report(fraction)


def _ensure_h264_aac_mp4(file: Path, info: Info) -> Path:
    """Convert anything that is not H.264 + AAC in MP4, re-encoding only what needs it."""
    vcodec, acodec = _codecs(info)
    video_ok = vcodec.startswith(("avc1", "h264"))
    audio_ok = acodec.startswith("mp4a") or acodec == "none"
    if file.suffix.lower() == ".mp4" and video_ok and audio_ok:
        return file
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise VideoSourceError("ffmpeg is needed to convert this video to MP4.")
    target = file.with_name("converted.mp4")
    command = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(file)]
    command += ["-map", "0:v:0", "-map", "0:a:0?"]
    command += ["-c:v", "copy"] if video_ok else ["-c:v", "libx264", "-preset", "medium"]
    command += ["-crf", "20"] if not video_ok else []
    command += ["-c:a", "copy"] if audio_ok else ["-c:a", "aac", "-b:a", "160k"]
    command += ["-movflags", "+faststart", str(target)]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise VideoSourceError(f"Converting to MP4 failed: {result.stderr.strip()[-300:]}")
    file.unlink()
    return target


def _codecs(info: Info) -> tuple[str, str]:
    vcodec, acodec = str(info.get("vcodec") or ""), str(info.get("acodec") or "")
    for fmt in info.get("requested_formats") or []:
        if fmt.get("vcodec") not in (None, "none"):
            vcodec = str(fmt["vcodec"])
        if fmt.get("acodec") not in (None, "none"):
            acodec = str(fmt["acodec"])
    return vcodec.lower(), acodec.lower()


def _playlist(info: Info) -> Playlist:
    # Positions are the order YouTube lists the entries in; `requested_entries` holds the
    # original positions when yt-dlp returned a subset.
    positions = info.get("requested_entries") or range(1, len(info.get("entries") or []) + 1)
    entries = tuple(
        _entry(entry, index=int(position))
        for position, entry in zip(positions, info.get("entries") or [], strict=False)
        if entry and entry.get("id")
    )
    playlist_id = str(info["id"])
    return Playlist(
        id=playlist_id,
        title=str(info.get("title") or playlist_id),
        url=playlist_url(playlist_id),
        entries=entries,
    )


def _entry(info: Info, *, index: int | None) -> VideoEntry:
    video_id = str(info["id"])
    return VideoEntry(
        id=video_id, title=str(info.get("title") or video_id), url=watch_url(video_id), index=index
    )


def _details(info: Info) -> VideoDetails:
    video_id = str(info["id"])
    uploaded = [
        SubtitleTrack(language, automatic=False)
        for language in (info.get("subtitles") or {})
        if language != "live_chat"
    ]
    automatic = [
        SubtitleTrack(language, automatic=True)
        for language, formats in (info.get("automatic_captions") or {}).items()
        if not language.endswith("-orig") and not _translated(formats)
    ]
    language = info.get("language")
    return VideoDetails(
        id=video_id,
        title=str(info.get("title") or video_id),
        language=str(language) if language else None,
        subtitle_tracks=tuple(uploaded + automatic),
    )


def _translated(formats: list[dict[str, Any]]) -> bool:
    """YouTube machine-translates auto-generated captions into many languages; those
    tracks are fetched with a `tlang` parameter. Only the original recognition counts."""
    return any("tlang" in parse_qs(urlsplit(str(f.get("url", ""))).query) for f in formats)


_REASON_PREFIX = re.compile(r"^(?:ERROR:\s*)?(?:\[[^\]]+\]\s*)?(?:[\w-]{11}:\s*)?")

_TRY_LATER = "Try again later."
# yt-dlp's messages (lowercased substrings) and what they mean for the user, first match
# wins: the bot check also says "sign in", so it comes before the sign-in cases. Each is
# checked in tests/test_youtube_errors.py (docs/adr/0006).
_KNOWN_FAILURES: tuple[tuple[tuple[str, ...], str, FailureKind], ...] = (
    (
        ("not a bot",),
        f"YouTube asked to confirm this is not a bot, as it does after many requests. {_TRY_LATER}",
        "temporary",
    ),
    (
        ("try again later", "http error 429", "too many requests"),
        f"YouTube is limiting requests. {_TRY_LATER}",
        "temporary",
    ),
    (("private video",), "This video is private.", "unavailable"),
    (
        ("playlist does not exist", "playlist is private"),
        "This playlist does not exist or is private.",
        "unavailable",
    ),
    (
        ("members-only", "channel's members", "channel members"),
        "This video is for channel members only.",
        "unavailable",
    ),
    (
        ("confirm your age", "age-restricted", "age restricted", "inappropriate for some users"),
        "This video is age-restricted, so it needs a signed-in YouTube account.",
        "unavailable",
    ),
    (
        ("available in your country", "geo restrict", "geo-restrict"),
        "This video is not available in your country.",
        "unavailable",
    ),
    (
        ("live event will begin", "premieres in", "premiere will begin"),
        "This live stream or premiere has not started yet.",
        "unavailable",
    ),
    (
        ("requires payment", "purchase"),
        "This video must be bought or rented on YouTube.",
        "unavailable",
    ),
    (
        ("video unavailable", "video is unavailable", "has been removed", "been terminated"),
        "This video has been removed or is unavailable.",
        "unavailable",
    ),
)


def video_source_error(exc: DownloadError) -> VideoSourceError:
    """yt-dlp's error as a reason for the user, saying whether the video is out of reach
    (private, members-only, age-restricted, removed, ...) or the problem is temporary."""
    message = str(exc)
    lowered = message.lower()
    for needles, reason, kind in _KNOWN_FAILURES:
        if any(needle in lowered for needle in needles):
            return VideoSourceError(reason, kind)
    if _network_problem(exc):
        return VideoSourceError(
            f"Could not reach YouTube (a network problem). {_TRY_LATER}", "temporary"
        )
    stripped = _REASON_PREFIX.sub("", message).strip()
    return VideoSourceError(stripped or f"YouTube could not be reached. {_TRY_LATER}")


def _network_problem(exc: BaseException) -> bool:
    """Whether a network failure is behind `exc`: yt-dlp wraps it as the cause of the
    extractor's error, which the DownloadError carries."""
    seen: set[int] = set()
    pending: list[BaseException | None] = [exc]
    while pending:
        current = pending.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, (TransportError, ConnectionError, TimeoutError)):
            return True
        exc_info = getattr(current, "exc_info", None)
        inner = exc_info[1] if isinstance(exc_info, tuple) and len(exc_info) > 1 else None
        cause = getattr(current, "cause", None)
        pending += [
            inner if isinstance(inner, BaseException) else None,
            cause if isinstance(cause, BaseException) else None,
            current.__cause__,
        ]
    return False
