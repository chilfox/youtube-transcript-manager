"""Library: the only module that knows the on-disk layout under the library root.

Layout::

    <library root>/
        Singles/                      videos submitted on their own
            .ytm-collection.json      Collection metadata (see `CollectionMetadata`)
            .partial/<video id>/      work folder of an unfinished download
            Title.mp4
        <Playlist title>/
            ...

Every non-hidden folder under the root is a Collection, and every non-hidden video file
directly inside it is a video, so whatever is added or removed in Finder shows up on the
next listing. A video is identified by its file name (docs/adr/0001). The metadata adds
what files can't say (YouTube ids, titles, source URLs; its format rules are in
docs/adr/0004); hidden entries (metadata, unfinished downloads) are never listed.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import tempfile
import threading
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from youtube_transcript_manager.adapters import VideoEntry

SINGLES = "Singles"
METADATA_FILENAME = ".ytm-collection.json"
WORK_DIRNAME = ".partial"
VIDEO_SUFFIXES = frozenset({".mp4", ".m4v", ".mov", ".mkv", ".webm"})

# APFS limits a name to 255 bytes (UTF-8, so ~85 CJK characters). Leave room for a
# collision marker like " (12)" and the longest sibling suffix (".mp4", ".srt", ...).
_MAX_STEM_BYTES = 255 - len(" (999)") - len(".partial")

# "singles": the Singles Collection. "linked": its metadata remembers the YouTube playlist
# it came from. "unlinked": any other folder, e.g. one made in Finder.
CollectionKind = Literal["singles", "linked", "unlinked"]
TranscriptSource = Literal["youtube", "speech_model"]
METADATA_FORMAT: Final = 1


class _Document(BaseModel):
    # Fields written by a later version are kept on rewrite rather than dropped.
    model_config = ConfigDict(frozen=True, extra="allow")


class PlaylistOrigin(_Document):
    """The YouTube playlist a linked Collection came from. Matched by `id`, so a playlist
    renamed on YouTube still maps to the same Collection."""

    id: str
    title: str
    # The canonical playlist URL, used to update the Collection.
    url: str


class VideoRecord(_Document):
    """What the metadata remembers about one downloaded video."""

    id: str
    title: str
    # The video's own watch URL.
    url: str
    # 1-based playlist position; None in Singles.
    index: int | None = None
    # File name of the video inside the Collection; its Transcript shares the stem.
    file: str
    downloaded_at: datetime
    # Where the video's Transcript came from. Only meaningful while the `.srt` exists.
    transcript_source: TranscriptSource | None = None


class CollectionMetadata(_Document):
    """The per-Collection metadata document, persisted in the user's library.

    `format` is bumped on incompatible changes. A document with a higher `format` was
    written by a newer version of the tool: it is ignored when listing and never
    overwritten. Unknown fields are preserved. `playlist` is None for Singles.
    """

    format: Literal[1] = METADATA_FORMAT
    playlist: PlaylistOrigin | None = None
    videos: tuple[VideoRecord, ...] = ()


@dataclass(frozen=True)
class CollectionSummary:
    name: str
    kind: CollectionKind
    video_count: int


@dataclass(frozen=True)
class LibraryVideo:
    """A video file in a Collection. `file` (its name) identifies it within the Collection;
    `video_id` is its YouTube id when known. YouTube facts are None for videos the tool did
    not download (e.g. added in Finder); `added_at` is the download time, or the file's
    modification time for those. Transcript state comes from the `.srt` next to the video."""

    file: str
    title: str
    video_id: str | None
    url: str | None
    index: int | None
    added_at: datetime
    has_transcript: bool
    transcript_source: TranscriptSource | None
    path: Path


class NotFoundError(Exception):
    """No such Collection or video in the current library."""


class NewerMetadataError(Exception):
    """The Collection's metadata was written by a newer version of the tool, so this one
    must not change it. `str()` is a reason meant for the user."""


def sanitize_title(title: str) -> str:
    """Turn a YouTube title into a safe file stem. Chinese (and any other) letters are
    kept; characters illegal in file names become full-width lookalikes."""
    text = unicodedata.normalize("NFC", title)
    # Control characters (tabs, newlines, NUL, ...) become spaces, then runs of spaces one.
    text = "".join(
        " " if unicodedata.category(ch) == "Cc" else _SUBSTITUTES.get(ch, ch) for ch in text
    )
    text = re.sub(r"\s+", " ", text).strip(" .")
    text = _truncate_utf8(text, _MAX_STEM_BYTES).rstrip(" .")
    return text or "Untitled"


_SUBSTITUTES = {
    "/": "⧸",
    "\\": "⧹",
    ":": "：",
    "*": "＊",
    "?": "？",
    '"': "＂",
    "<": "＜",
    ">": "＞",
    "|": "｜",
}


def _truncate_utf8(text: str, max_bytes: int) -> str:
    encoded = text.encode()
    if len(encoded) <= max_bytes:
        return text
    return encoded[:max_bytes].decode(errors="ignore")


class Library:
    """The library under the current library root. The root is read on every call, so a
    changed root is reflected immediately and nothing under the old root is touched."""

    def __init__(self, root: Callable[[], Path]) -> None:
        self._root = root
        # Serialises naming and metadata writes, which read-modify-write shared state.
        self._lock = threading.Lock()

    def collections(self) -> list[CollectionSummary]:
        root = self._root()
        if not root.is_dir():
            return []
        found = [
            Collection(path, self._lock).summary()
            for path in root.iterdir()
            if path.is_dir() and not path.name.startswith(".")
        ]
        return sorted(found, key=lambda c: (c.name != SINGLES, c.name.casefold()))

    def collection(self, name: str) -> Collection:
        """The Collection named `name` (as listed). Raises NotFoundError."""
        root = self._root()
        for path in root.iterdir() if root.is_dir() else ():
            if path.name == name and path.is_dir() and not path.name.startswith("."):
                return Collection(path, self._lock)
        raise NotFoundError(f"No Collection named {name!r}")

    def singles(self) -> Collection:
        """The Singles Collection, created if needed."""
        path = self._root() / SINGLES
        path.mkdir(parents=True, exist_ok=True)
        return Collection(path, self._lock)


class Collection:
    """One Collection folder. Obtained from `Library`; pinned to its folder, so work in
    progress is not redirected by a library root change."""

    def __init__(self, path: Path, lock: threading.Lock) -> None:
        self._path = path
        self._lock = lock

    @property
    def name(self) -> str:
        return self._path.name

    def summary(self) -> CollectionSummary:
        return CollectionSummary(self.name, self._kind(), len(self._video_files()))

    def videos(self) -> list[LibraryVideo]:
        """Videos in display order: Singles newest first, others by playlist position."""
        records = {r.file: r for r in self._load().metadata.videos}
        videos = [_video(path, records.get(path.name)) for path in self._video_files()]
        if self.name == SINGLES:
            return sorted(videos, key=lambda v: v.added_at, reverse=True)
        return sorted(videos, key=lambda v: (v.index is None, v.index or 0, v.file.casefold()))

    def video(self, file: str) -> LibraryVideo:
        """The video whose file name is `file` (as listed). Raises NotFoundError."""
        for video in self.videos():
            if video.file == file:
                return video
        raise NotFoundError(f"No video {file!r} in {self.name}")

    def find(self, video_id: str) -> LibraryVideo | None:
        """The downloaded video with this YouTube id, if its file is still here."""
        return next((v for v in self.videos() if v.video_id == video_id), None)

    def work_dir(self, video_id: str) -> Path:
        """A fresh, empty hidden folder to download `video_id` into. Raises
        NewerMetadataError if the Collection cannot take new videos."""
        self._load().check_writable()
        work = self._path / WORK_DIRNAME / video_id
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        return work

    def discard_work(self, video_id: str) -> None:
        """Remove what an unfinished download of `video_id` left behind."""
        work = self._path / WORK_DIRNAME
        shutil.rmtree(work / video_id, ignore_errors=True)
        _remove_if_empty(work)

    def add(self, entry: VideoEntry, downloaded: Path) -> LibraryVideo:
        """Move a finished download into the Collection under a fresh, collision-free name
        and record it in the metadata. The rename is atomic, so the video appears whole.
        Raises NewerMetadataError (leaving `downloaded` in place) if the metadata is from a
        newer version."""
        with self._lock:
            stored = self._load()
            stored.check_writable()
            stem = self._free_stem(_stem_for(entry))
            target = self._path / f"{stem}{downloaded.suffix.lower()}"
            downloaded.replace(target)
            record = VideoRecord(
                id=entry.id,
                title=entry.title,
                url=entry.url,
                index=entry.index,
                file=target.name,
                downloaded_at=datetime.now(UTC),
            )
            metadata = stored.metadata
            kept = [r for r in metadata.videos if r.id != entry.id and r.file != target.name]
            if stored.state == "unreadable":
                self._set_aside_unreadable()
            self._write(metadata.model_copy(update={"videos": (*kept, record)}))
        self.discard_work(entry.id)
        return _video(target, record)

    def add_transcript(self, file: str, srt: str, source: TranscriptSource) -> LibraryVideo:
        """Write the Transcript of the video `file` next to it (same stem, `.srt`) and record
        its source. The write is atomic: the `.srt` appears whole or not at all. Raises
        NotFoundError if the video is gone, NewerMetadataError (writing nothing) if the
        metadata is from a newer version."""
        with self._lock:
            stored = self._load()
            stored.check_writable()
            video = self.video(file)
            target = video.path.with_suffix(".srt")
            _write_atomically(target, srt.encode("utf-8"))
            metadata = stored.metadata
            videos = tuple(
                r.model_copy(update={"transcript_source": source}) if r.file == file else r
                for r in metadata.videos
            )
            if videos != metadata.videos:
                self._write(metadata.model_copy(update={"videos": videos}))
        return self.video(file)

    def _kind(self) -> CollectionKind:
        if self.name == SINGLES:
            return "singles"
        return "linked" if self._load().metadata.playlist is not None else "unlinked"

    def _video_files(self) -> list[Path]:
        return [
            path
            for path in self._path.iterdir()
            if not path.name.startswith(".")
            and path.suffix.lower() in VIDEO_SUFFIXES
            and path.is_file()
        ]

    def _free_stem(self, wanted: str) -> str:
        # Compare case-insensitively: APFS is case-insensitive by default.
        taken = {p.stem.casefold() for p in self._path.iterdir() if not p.name.startswith(".")}
        stem, n = wanted, 1
        while stem.casefold() in taken:
            n += 1
            stem = f"{wanted} ({n})"
        return stem

    @property
    def _metadata_path(self) -> Path:
        return self._path / METADATA_FILENAME

    def _load(self) -> _Stored:
        """The stored metadata. When it is absent, unreadable or from a newer version,
        listings proceed as if there were none."""
        try:
            raw = self._metadata_path.read_bytes()
        except FileNotFoundError:
            return _Stored("absent")
        except OSError:
            return _Stored("unreadable")
        try:
            document = json.loads(raw)
        except ValueError:
            return _Stored("unreadable")
        version = document.get("format") if isinstance(document, dict) else None
        if isinstance(version, int) and not isinstance(version, bool) and version > METADATA_FORMAT:
            return _Stored("newer")
        try:
            return _Stored("ok", CollectionMetadata.model_validate(document))
        except ValidationError:
            return _Stored("unreadable")

    def _set_aside_unreadable(self) -> None:
        """Keep an unreadable document aside rather than silently overwriting it."""
        path = self._metadata_path
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        path.replace(path.with_name(f"{path.name}.unreadable-{stamp}"))

    def _write(self, metadata: CollectionMetadata) -> None:
        document = json.dumps(metadata.model_dump(mode="json"), indent=2, ensure_ascii=False)
        _write_atomically(self._metadata_path, f"{document}\n".encode())


@dataclass(frozen=True)
class _Stored:
    """The result of reading a Collection's metadata document."""

    state: Literal["absent", "ok", "unreadable", "newer"]
    metadata: CollectionMetadata = field(default_factory=CollectionMetadata)

    def check_writable(self) -> None:
        if self.state == "newer":
            raise NewerMetadataError(
                "This Collection was last written by a newer version of the tool; "
                "update the tool to add videos to it."
            )


def _stem_for(entry: VideoEntry) -> str:
    title = sanitize_title(entry.title)
    return title if entry.index is None else f"{entry.index:03d} - {title}"


def _video(path: Path, record: VideoRecord | None) -> LibraryVideo:
    has_transcript = path.with_suffix(".srt").is_file()
    if record is None:
        return LibraryVideo(
            file=path.name,
            title=path.stem,
            video_id=None,
            url=None,
            index=None,
            added_at=datetime.fromtimestamp(path.stat().st_mtime, UTC),
            has_transcript=has_transcript,
            transcript_source=None,
            path=path,
        )
    return LibraryVideo(
        file=path.name,
        title=record.title,
        video_id=record.id,
        url=record.url,
        index=record.index,
        added_at=record.downloaded_at,
        has_transcript=has_transcript,
        transcript_source=record.transcript_source if has_transcript else None,
        path=path,
    )


def _write_atomically(target: Path, content: bytes) -> None:
    """Replace `target` with `content` so that readers see the old file or the whole new
    one, never a part. The temporary file is hidden, so it is never listed."""
    hidden = target.name if target.name.startswith(".") else f".{target.name}"
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f"{hidden}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        Path(tmp).replace(target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _remove_if_empty(folder: Path) -> None:
    with contextlib.suppress(OSError):
        folder.rmdir()
