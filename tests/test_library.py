"""Browsing the library and opening videos. The file system is the source of truth."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import quote

from fastapi.testclient import TestClient

from tests.conftest import Harness


def _download(harness: Harness, client: TestClient, video_id: str, title: str) -> None:
    video = harness.video_source.add_video(video_id, title)
    assert client.post("/api/jobs", json={"url": video.url}).status_code == 200


def _open(client: TestClient, collection: str, file: str) -> int:
    url = f"/api/collections/{quote(collection, safe='')}/videos/{quote(file, safe='')}/open"
    return client.post(url).status_code


def test_opening_a_video_by_collection_and_file_opens_it_with_the_default_app(
    harness: Harness, client: TestClient
) -> None:
    _download(harness, client, "aaaaaaaaaaa", "機器學習：第一講?")

    status = _open(client, "Singles", "機器學習：第一講？.mp4")

    assert status == 204
    assert harness.opener.opened == [
        harness.default_library_root / "Singles" / "機器學習：第一講？.mp4"
    ]


def test_opening_something_that_is_not_a_listed_video_is_refused(
    harness: Harness, client: TestClient, tmp_path: Path
) -> None:
    _download(harness, client, "aaaaaaaaaaa", "Lecture")
    singles = harness.default_library_root / "Singles"
    (singles / "notes.txt").write_text("not a video")
    outside = tmp_path / "secret.mp4"
    outside.write_bytes(b"outside the library")

    for collection, file in [
        ("Singles", "Missing.mp4"),
        ("Singles", "notes.txt"),
        ("Singles", ".ytm-collection.json"),
        ("Singles", "../../secret.mp4"),
        ("..", "secret.mp4"),
        ("Nope", "Lecture.mp4"),
    ]:
        assert _open(client, collection, file) == 404, (collection, file)
    assert harness.opener.opened == []


def test_changing_the_library_root_shows_the_new_roots_contents_and_keeps_the_old(
    harness: Harness, client: TestClient, tmp_path: Path
) -> None:
    _download(harness, client, "aaaaaaaaaaa", "Old lecture")
    new_root = tmp_path / "new library"
    (new_root / "Course").mkdir(parents=True)
    (new_root / "Course" / "001 - Intro.mp4").write_bytes(b"intro")

    settings = client.get("/api/settings").json()
    client.put("/api/settings", json={**settings, "library_root": str(new_root)})

    assert client.get("/api/collections").json() == [
        {"name": "Course", "kind": "folder", "video_count": 1}
    ]
    assert _open(client, "Course", "001 - Intro.mp4") == 204
    assert harness.opener.opened == [new_root / "Course" / "001 - Intro.mp4"]
    assert (harness.default_library_root / "Singles" / "Old lecture.mp4").exists()

    _download(harness, client, "bbbbbbbbbbb", "New lecture")
    assert (new_root / "Singles" / "New lecture.mp4").exists()
    assert not (harness.default_library_root / "Singles" / "New lecture.mp4").exists()


def test_videos_and_collections_changed_in_finder_show_up_on_the_next_listing(
    harness: Harness, client: TestClient
) -> None:
    _download(harness, client, "aaaaaaaaaaa", "Downloaded")
    _download(harness, client, "bbbbbbbbbbb", "Deleted later")
    root = harness.default_library_root
    singles = root / "Singles"
    (singles / "Deleted later.mp4").unlink()
    added = singles / "Added in Finder.mp4"
    added.write_bytes(b"mine")
    os.utime(added, (0, 0))
    (root / "My Course").mkdir()
    (root / "My Course" / "b.mp4").write_bytes(b"b")
    (root / "My Course" / "a.MOV").write_bytes(b"a")
    (root / "My Course" / "notes.txt").write_text("not a video")
    (root / ".hidden").mkdir()

    collections = client.get("/api/collections").json()
    singles_videos = client.get("/api/collections/Singles/videos").json()
    course_videos = client.get("/api/collections/My Course/videos").json()

    assert collections == [
        {"name": "Singles", "kind": "singles", "video_count": 2},
        {"name": "My Course", "kind": "folder", "video_count": 2},
    ]
    assert [(v["file"], v["title"], v["video_id"]) for v in singles_videos] == [
        ("Downloaded.mp4", "Downloaded", "aaaaaaaaaaa"),
        ("Added in Finder.mp4", "Added in Finder", None),
    ]
    assert [v["file"] for v in course_videos] == ["a.MOV", "b.mp4"]


def test_a_name_freed_in_finder_can_be_reused(harness: Harness, client: TestClient) -> None:
    _download(harness, client, "aaaaaaaaaaa", "Lecture")
    singles = harness.default_library_root / "Singles"
    (singles / "Lecture.mp4").unlink()

    _download(harness, client, "bbbbbbbbbbb", "Lecture")

    videos = client.get("/api/collections/Singles/videos").json()
    assert [(v["file"], v["video_id"]) for v in videos] == [("Lecture.mp4", "bbbbbbbbbbb")]


def test_a_video_deleted_in_finder_is_downloaded_again_when_resubmitted(
    harness: Harness, client: TestClient
) -> None:
    _download(harness, client, "aaaaaaaaaaa", "Lecture")
    (harness.default_library_root / "Singles" / "Lecture.mp4").unlink()

    _download(harness, client, "aaaaaaaaaaa", "Lecture")

    assert len(harness.video_source.downloads) == 2
    assert (harness.default_library_root / "Singles" / "Lecture.mp4").exists()


def test_unreadable_metadata_does_not_hide_the_videos(harness: Harness, client: TestClient) -> None:
    _download(harness, client, "aaaaaaaaaaa", "Lecture")
    singles = harness.default_library_root / "Singles"
    (singles / ".ytm-collection.json").write_text("{not json")

    videos = client.get("/api/collections/Singles/videos").json()
    _download(harness, client, "bbbbbbbbbbb", "Another")

    assert [(v["file"], v["video_id"]) for v in videos] == [("Lecture.mp4", None)]
    assert [p.name for p in singles.glob(".ytm-collection.json.unreadable-*")] != []
    videos = client.get("/api/collections/Singles/videos").json()
    assert {v["file"] for v in videos} == {"Lecture.mp4", "Another.mp4"}
