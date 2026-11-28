"""Videos submitted on their own land in the Singles Collection."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from tests.conftest import Harness, visible_files
from tests.fakes import Placeholder


def test_a_submitted_video_is_downloaded_into_singles_named_by_its_title(
    harness: Harness, client: TestClient
) -> None:
    video = harness.video_source.add_video("dQw4w9WgXcQ", "機器學習 第一講")

    job = harness.submit(video.url)

    assert Placeholder.read(harness.singles / "機器學習 第一講.mp4").video_id == "dQw4w9WgXcQ"
    assert job["videos"] == [
        {
            "video_id": "dQw4w9WgXcQ",
            "title": "機器學習 第一講",
            "collection": "Singles",
            "status": "done",
            "progress": None,
            "file": "機器學習 第一講.mp4",
            "error": None,
            "failure": None,
        }
    ]


def test_the_dashboard_lists_singles_with_its_video_count_and_videos(
    harness: Harness, client: TestClient
) -> None:
    video = harness.video_source.add_video("dQw4w9WgXcQ", "Lecture 1")
    harness.submit(video.url)

    collections = client.get("/api/collections").json()
    videos = harness.videos("Singles")

    assert collections == [{"name": "Singles", "kind": "singles", "video_count": 1}]
    assert [(v["file"], v["title"], v["video_id"], v["url"]) for v in videos] == [
        ("Lecture 1.mp4", "Lecture 1", "dQw4w9WgXcQ", video.url)
    ]


def test_the_library_is_empty_before_anything_is_downloaded(client: TestClient) -> None:
    assert client.get("/api/collections").json() == []


def test_an_unknown_collection_is_not_found(client: TestClient) -> None:
    assert client.get("/api/collections/Nope/videos").status_code == 404


def test_the_collection_metadata_records_each_videos_id_title_and_source_url(
    harness: Harness, client: TestClient
) -> None:
    harness.download("dQw4w9WgXcQ", "Lecture: 1")

    metadata = json.loads((harness.singles / ".ytm-collection.json").read_text())

    # Singles came from no playlist; each video carries its own URL.
    assert metadata == {
        "format": 1,
        "playlist": None,
        "videos": [
            {
                "id": "dQw4w9WgXcQ",
                "title": "Lecture: 1",
                "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                "index": None,
                "file": "Lecture： 1.mp4",
                "downloaded_at": metadata["videos"][0]["downloaded_at"],
                "transcript_source": "speech_model",
            }
        ],
    }


@pytest.mark.parametrize(
    ("title", "file"),
    [
        ("深度學習 Deep Learning (2026)", "深度學習 Deep Learning (2026).mp4"),
        ('a/b\\c:d*e?f"g<h>i|j', "a⧸b⧹c：d＊e？f＂g＜h＞i｜j.mp4"),
        ("  .hidden title.  ", "hidden title.mp4"),
        ("tab\tand\nnewline", "tab and newline.mp4"),
        ("...", "Untitled.mp4"),
        ("..", "Untitled.mp4"),
    ],
)
def test_titles_are_sanitised_into_safe_file_names(
    harness: Harness, client: TestClient, title: str, file: str
) -> None:
    video = harness.video_source.add_video("abcdefghijk", title)

    harness.submit(video.url)

    assert visible_files(harness.singles) == [file, file.removesuffix(".mp4") + ".srt"]
    [listed] = client.get("/api/collections/Singles/videos").json()
    assert listed["title"] == title


def test_a_very_long_chinese_title_is_cut_to_fit_the_file_name_limit(
    harness: Harness, client: TestClient
) -> None:
    video = harness.video_source.add_video("abcdefghijk", "機" * 200)

    harness.submit(video.url)

    [file, transcript] = visible_files(harness.singles)
    assert file.startswith("機機機")
    assert file.endswith(".mp4")
    assert transcript == file.removesuffix(".mp4") + ".srt"
    assert len(file.encode()) <= 255


def test_different_videos_with_the_same_title_get_distinct_names(
    harness: Harness, client: TestClient
) -> None:
    first = harness.video_source.add_video("aaaaaaaaaaa", "Lecture")
    second = harness.video_source.add_video("bbbbbbbbbbb", "Lecture")
    third = harness.video_source.add_video("ccccccccccc", "lecture")

    for video in (first, second, third):
        harness.submit(video.url)

    singles = harness.singles
    assert visible_files(singles) == [
        "Lecture (2).mp4",
        "Lecture (2).srt",
        "Lecture.mp4",
        "Lecture.srt",
        "lecture (3).mp4",
        "lecture (3).srt",
    ]
    assert Placeholder.read(singles / "Lecture.mp4").video_id == first.id
    assert Placeholder.read(singles / "Lecture (2).mp4").video_id == second.id
    assert Placeholder.read(singles / "lecture (3).mp4").video_id == third.id


def test_submitting_a_video_already_in_singles_does_not_download_it_again(
    harness: Harness, client: TestClient
) -> None:
    video = harness.video_source.add_video("aaaaaaaaaaa", "Lecture")
    harness.submit(video.url)
    # A second download would be asked for 1080p and land as "Lecture (2).mp4".
    harness.change_settings(max_resolution=1080)

    job = harness.submit(video.url)

    assert visible_files(harness.singles) == ["Lecture.mp4", "Lecture.srt"]
    assert Placeholder.read(harness.singles / "Lecture.mp4").max_height == 720
    assert job["videos"] == [
        {
            "video_id": "aaaaaaaaaaa",
            "title": "Lecture",
            "collection": "Singles",
            "status": "done",
            "progress": None,
            "file": "Lecture.mp4",
            "error": None,
            "failure": None,
        }
    ]


def test_singles_are_listed_newest_download_first(harness: Harness, client: TestClient) -> None:
    for video_id, title in [("aaaaaaaaaaa", "B first"), ("bbbbbbbbbbb", "A second")]:
        harness.submit(harness.video_source.add_video(video_id, title).url)
    # Re-submitting does not count as a new download.
    harness.submit(harness.video_source.videos["aaaaaaaaaaa"].url)
    harness.submit(harness.video_source.add_video("ccccccccccc", "C third").url)

    videos = harness.videos("Singles")

    assert [v["title"] for v in videos] == ["C third", "A second", "B first"]


def test_the_download_is_asked_for_the_resolution_and_connections_from_settings(
    harness: Harness, client: TestClient
) -> None:
    harness.change_settings(max_resolution=1080, connections_per_video=6)

    harness.download("aaaaaaaaaaa", "Lecture")

    assert Placeholder.read(harness.singles / "Lecture.mp4") == Placeholder(
        video_id="aaaaaaaaaaa", max_height=1080, connections=6
    )


def test_a_failed_download_leaves_no_video_behind(harness: Harness, client: TestClient) -> None:
    video = harness.video_source.add_video("aaaaaaaaaaa", "Lecture", failure="Private video")

    job = harness.submit(video.url)

    assert job["videos"] == [
        {
            "video_id": "aaaaaaaaaaa",
            "title": "Lecture",
            "collection": "Singles",
            "status": "failed",
            "progress": None,
            "file": None,
            "error": "Private video",
            "failure": "error",
        }
    ]
    assert visible_files(harness.singles) == []
    assert not (harness.singles / ".partial").exists()
    assert client.get("/api/collections").json() == [
        {"name": "Singles", "kind": "singles", "video_count": 0}
    ]


def test_an_unfinished_download_is_never_listed_as_a_video(
    harness: Harness, client: TestClient
) -> None:
    work = harness.singles / ".partial" / "aaaaaaaaaaa"
    work.mkdir(parents=True)
    (work / "video.mp4").write_bytes(b"half")

    assert client.get("/api/collections/Singles/videos").json() == []
    assert client.get("/api/collections").json() == [
        {"name": "Singles", "kind": "singles", "video_count": 0}
    ]


def test_a_url_that_resolves_to_nothing_is_rejected(client: TestClient) -> None:
    response = client.post("/api/jobs", json={"url": "https://www.youtube.com/watch?v=missing0000"})

    assert response.status_code == 422
    assert "Nothing found" in response.json()["detail"]
