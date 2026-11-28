"""The Collection metadata persisted in the user's library, and what it means for listings.

Some tests write a metadata document by hand, standing in for one an earlier (or later)
run of the tool left in the library.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tests.conftest import Harness, visible_files

METADATA = ".ytm-collection.json"


def _read(collection: Path) -> dict[str, Any]:
    document: dict[str, Any] = json.loads((collection / METADATA).read_text())
    return document


def _write(collection: Path, document: dict[str, Any]) -> None:
    collection.mkdir(parents=True, exist_ok=True)
    (collection / METADATA).write_text(json.dumps(document))


def _record(video_id: str, file: str, **fields: Any) -> dict[str, Any]:
    return {
        "id": video_id,
        "title": Path(file).stem,
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "index": None,
        "file": file,
        "downloaded_at": "2026-11-01T10:00:00Z",
        "transcript_source": None,
        **fields,
    }


def test_a_collection_that_remembers_its_playlist_is_listed_as_linked(harness: Harness) -> None:
    # Written while the tool runs, so startup does not transcribe the videos.
    harness.client  # noqa: B018 (starts the tool)
    course = harness.default_library_root / "ML 2026"
    _write(
        course,
        {
            "format": 1,
            "playlist": {
                "id": "PL123",
                "title": "ML 2026",
                "url": "https://www.youtube.com/playlist?list=PL123",
            },
            "videos": [
                _record("bbbbbbbbbbb", "002 - Second.mp4", index=2),
                _record("aaaaaaaaaaa", "001 - First.mp4", index=1),
            ],
        },
    )
    for name in ("001 - First.mp4", "002 - Second.mp4"):
        (course / name).write_bytes(b"video")

    collections = harness.client.get("/api/collections").json()
    videos = harness.videos("ML 2026")

    assert collections == [{"name": "ML 2026", "kind": "linked", "video_count": 2}]
    assert [(v["file"], v["video_id"], v["index"]) for v in videos] == [
        ("001 - First.mp4", "aaaaaaaaaaa", 1),
        ("002 - Second.mp4", "bbbbbbbbbbb", 2),
    ]


def test_fields_this_version_does_not_know_are_kept_when_the_metadata_is_rewritten(
    harness: Harness,
) -> None:
    harness.download("aaaaaaaaaaa", "First")
    document = _read(harness.singles)
    document["added_by_a_later_version"] = {"anything": [1, 2]}
    document["videos"][0]["rating"] = 5
    _write(harness.singles, document)

    harness.download("bbbbbbbbbbb", "Second")

    rewritten = _read(harness.singles)
    assert rewritten["added_by_a_later_version"] == {"anything": [1, 2]}
    assert [(r["id"], r.get("rating")) for r in rewritten["videos"]] == [
        ("aaaaaaaaaaa", 5),
        ("bbbbbbbbbbb", None),
    ]


def test_metadata_from_a_newer_version_is_never_overwritten(harness: Harness) -> None:
    newer = {"format": 2, "videos": [], "something": "new"}
    _write(harness.singles, newer)

    job = harness.download("aaaaaaaaaaa", "Lecture")

    [video] = job["videos"]
    assert video["status"] == "failed"
    assert "newer version" in video["error"]
    assert _read(harness.singles) == newer
    assert visible_files(harness.singles) == []
    assert not (harness.singles / ".partial").exists()


def test_a_transcript_source_is_reported_only_while_its_srt_exists(harness: Harness) -> None:
    harness.download("aaaaaaaaaaa", "Lecture")
    transcript = harness.singles / "Lecture.srt"
    srt = transcript.read_bytes()

    transcript.unlink()
    [deleted] = harness.videos("Singles")
    transcript.write_bytes(srt)
    [restored] = harness.videos("Singles")

    assert (deleted["has_transcript"], deleted["transcript_source"]) == (False, None)
    assert (restored["has_transcript"], restored["transcript_source"]) == (True, "speech_model")


def test_a_transcript_added_in_finder_counts_but_has_no_known_source(harness: Harness) -> None:
    folder = harness.default_library_root / "Mine"
    folder.mkdir(parents=True)
    (folder / "Talk.mp4").write_bytes(b"video")
    (folder / "Talk.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n")

    [video] = harness.videos("Mine")

    assert (video["has_transcript"], video["transcript_source"]) == (True, None)
