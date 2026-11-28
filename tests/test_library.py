"""Browsing the library and opening videos. The file system is the source of truth."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi.testclient import TestClient

from tests.conftest import Harness, visible_files


def test_opening_a_video_by_collection_and_file_opens_it_with_the_default_app(
    harness: Harness, client: TestClient
) -> None:
    harness.download("aaaaaaaaaaa", "機器學習：第一講?")

    status = harness.open("Singles", "機器學習：第一講？.mp4")

    assert status == 204
    assert harness.opener.opened == [harness.singles / "機器學習：第一講？.mp4"]


def test_opening_something_that_is_not_a_listed_video_is_refused(
    harness: Harness, client: TestClient, tmp_path: Path
) -> None:
    harness.download("aaaaaaaaaaa", "Lecture")
    singles = harness.singles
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
        assert harness.open(collection, file) == 404, (collection, file)
    assert harness.opener.opened == []


def test_changing_the_library_root_shows_the_new_roots_contents_and_keeps_the_old(
    harness: Harness, client: TestClient, tmp_path: Path
) -> None:
    harness.download("aaaaaaaaaaa", "Old lecture")
    new_root = tmp_path / "new library"
    (new_root / "Course").mkdir(parents=True)
    (new_root / "Course" / "001 - Intro.mp4").write_bytes(b"intro")

    harness.change_settings(library_root=str(new_root))

    assert client.get("/api/collections").json() == [
        {"name": "Course", "kind": "unlinked", "video_count": 1}
    ]
    assert harness.open("Course", "001 - Intro.mp4") == 204
    assert harness.opener.opened == [new_root / "Course" / "001 - Intro.mp4"]
    assert (harness.singles / "Old lecture.mp4").exists()

    harness.download("bbbbbbbbbbb", "New lecture")
    assert (new_root / "Singles" / "New lecture.mp4").exists()
    assert not (harness.singles / "New lecture.mp4").exists()


def test_a_job_running_when_the_library_root_changes_finishes_in_its_original_root(
    harness: Harness, tmp_path: Path
) -> None:
    video = harness.video_source.add_video("aaaaaaaaaaa", "Lecture")
    gate = harness.video_source.hold(video.id)
    job = harness.start(video.url)
    harness.wait_for(lambda: harness.statuses(job) == ["downloading"], "the download")
    new_root = tmp_path / "new library"

    harness.change_settings(library_root=str(new_root))
    gate.open()

    finished = harness.wait_until_finished(job)
    assert (finished["collection"], finished["library_root"]) == (
        "Singles",
        str(harness.default_library_root),
    )
    assert finished["videos"][0]["status"] == "done"
    assert visible_files(harness.singles) == ["Lecture.mp4", "Lecture.srt"]
    assert not new_root.exists()
    # A Job started afterwards works in the new root.
    assert harness.download("bbbbbbbbbbb", "Later")["library_root"] == str(new_root)


def test_a_video_retried_after_the_library_root_changed_goes_to_its_jobs_original_root(
    harness: Harness, tmp_path: Path
) -> None:
    video = harness.video_source.add_video("aaaaaaaaaaa", "Lecture", failure="Network down")
    job = harness.submit(video.url)
    video.failure = None
    new_root = tmp_path / "new library"
    harness.change_settings(library_root=str(new_root))

    retried = harness.client.post(f"/api/jobs/{job['id']}/videos/0/retry")

    assert retried.status_code == 200
    [result] = harness.wait_until_finished(job)["videos"]
    assert (result["status"], result["file"]) == ("done", "Lecture.mp4")
    assert visible_files(harness.singles) == ["Lecture.mp4", "Lecture.srt"]
    assert not new_root.exists()
    assert harness.client.get("/api/collections").json() == []


def test_videos_and_collections_changed_in_finder_show_up_on_the_next_listing(
    harness: Harness, client: TestClient
) -> None:
    harness.download("aaaaaaaaaaa", "Downloaded")
    harness.download("bbbbbbbbbbb", "Deleted later")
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
    singles_videos = harness.videos("Singles")
    course_videos = harness.videos("My Course")

    assert collections == [
        {"name": "Singles", "kind": "singles", "video_count": 2},
        {"name": "My Course", "kind": "unlinked", "video_count": 2},
    ]
    assert [(v["file"], v["title"], v["video_id"]) for v in singles_videos] == [
        ("Downloaded.mp4", "Downloaded", "aaaaaaaaaaa"),
        ("Added in Finder.mp4", "Added in Finder", None),
    ]
    assert [v["file"] for v in course_videos] == ["a.MOV", "b.mp4"]


def test_a_name_freed_in_finder_can_be_reused(harness: Harness, client: TestClient) -> None:
    harness.download("aaaaaaaaaaa", "Lecture")
    singles = harness.singles
    (singles / "Lecture.mp4").unlink()
    (singles / "Lecture.srt").unlink()

    harness.download("bbbbbbbbbbb", "Lecture")

    videos = harness.videos("Singles")
    assert [(v["file"], v["video_id"]) for v in videos] == [("Lecture.mp4", "bbbbbbbbbbb")]


def test_a_video_deleted_in_finder_is_downloaded_again_when_resubmitted(
    harness: Harness, client: TestClient
) -> None:
    harness.download("aaaaaaaaaaa", "Lecture")
    (harness.singles / "Lecture.mp4").unlink()
    (harness.singles / "Lecture.srt").unlink()

    harness.download("aaaaaaaaaaa", "Lecture")

    assert visible_files(harness.singles) == ["Lecture.mp4", "Lecture.srt"]


def test_unreadable_metadata_does_not_hide_the_videos(harness: Harness, client: TestClient) -> None:
    harness.download("aaaaaaaaaaa", "Lecture")
    singles = harness.singles
    (singles / ".ytm-collection.json").write_text("{not json")

    videos = harness.videos("Singles")
    harness.download("bbbbbbbbbbb", "Another")

    assert [(v["file"], v["video_id"]) for v in videos] == [("Lecture.mp4", None)]
    assert [p.name for p in singles.glob(".ytm-collection.json.unreadable-*")] != []
    videos = harness.videos("Singles")
    assert {v["file"] for v in videos} == {"Lecture.mp4", "Another.mp4"}
