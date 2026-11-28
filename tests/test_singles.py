"""Videos submitted on their own land in the Singles Collection."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.conftest import Harness
from youtube_transcript_manager.adapters import DownloadOptions


def _singles(harness: Harness) -> Path:
    return harness.default_library_root / "Singles"


def _submit(client: TestClient, url: str) -> dict[str, object]:
    response = client.post("/api/jobs", json={"url": url})
    assert response.status_code == 200, response.text
    body: dict[str, object] = response.json()
    return body


def _visible_files(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if not p.name.startswith("."))


def test_a_submitted_video_is_downloaded_into_singles_named_by_its_title(
    harness: Harness, client: TestClient
) -> None:
    video = harness.video_source.add_video("dQw4w9WgXcQ", "機器學習 第一講")

    job = _submit(client, video.url)

    assert (_singles(harness) / "機器學習 第一講.mp4").read_bytes() == video.content
    assert job["videos"] == [
        {
            "video_id": "dQw4w9WgXcQ",
            "title": "機器學習 第一講",
            "collection": "Singles",
            "status": "done",
            "file": "機器學習 第一講.mp4",
            "error": None,
        }
    ]


def test_the_dashboard_lists_singles_with_its_video_count_and_videos(
    harness: Harness, client: TestClient
) -> None:
    video = harness.video_source.add_video("dQw4w9WgXcQ", "Lecture 1")
    _submit(client, video.url)

    collections = client.get("/api/collections").json()
    videos = client.get("/api/collections/Singles/videos").json()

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
    video = harness.video_source.add_video("dQw4w9WgXcQ", "Lecture: 1")
    _submit(client, video.url)

    metadata = json.loads((_singles(harness) / ".ytm-collection.json").read_text())

    assert metadata["format"] == 1
    assert metadata["kind"] == "singles"
    [record] = metadata["videos"]
    assert record["id"] == "dQw4w9WgXcQ"
    assert record["title"] == "Lecture: 1"
    assert record["url"] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert record["file"] == "Lecture： 1.mp4"
    assert record["index"] is None
    assert record["transcript_source"] is None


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

    _submit(client, video.url)

    assert _visible_files(_singles(harness)) == [file]
    [listed] = client.get("/api/collections/Singles/videos").json()
    assert listed["title"] == title


def test_a_very_long_chinese_title_is_cut_to_fit_the_file_name_limit(
    harness: Harness, client: TestClient
) -> None:
    video = harness.video_source.add_video("abcdefghijk", "機" * 200)

    _submit(client, video.url)

    [name] = _visible_files(_singles(harness))
    assert name.startswith("機機機")
    assert name.endswith(".mp4")
    assert len(name.encode()) <= 255


def test_different_videos_with_the_same_title_get_distinct_names(
    harness: Harness, client: TestClient
) -> None:
    first = harness.video_source.add_video("aaaaaaaaaaa", "Lecture")
    second = harness.video_source.add_video("bbbbbbbbbbb", "Lecture")
    third = harness.video_source.add_video("ccccccccccc", "lecture")

    for video in (first, second, third):
        _submit(client, video.url)

    singles = _singles(harness)
    assert _visible_files(singles) == ["Lecture (2).mp4", "Lecture.mp4", "lecture (3).mp4"]
    assert (singles / "Lecture.mp4").read_bytes() == first.content
    assert (singles / "Lecture (2).mp4").read_bytes() == second.content
    assert (singles / "lecture (3).mp4").read_bytes() == third.content


def test_submitting_a_video_already_in_singles_does_not_download_it_again(
    harness: Harness, client: TestClient
) -> None:
    video = harness.video_source.add_video("aaaaaaaaaaa", "Lecture")
    _submit(client, video.url)

    job = _submit(client, video.url)

    assert len(harness.video_source.downloads) == 1
    assert _visible_files(_singles(harness)) == ["Lecture.mp4"]
    assert job["videos"] == [
        {
            "video_id": "aaaaaaaaaaa",
            "title": "Lecture",
            "collection": "Singles",
            "status": "done",
            "file": "Lecture.mp4",
            "error": None,
        }
    ]


def test_singles_are_listed_newest_download_first(harness: Harness, client: TestClient) -> None:
    for video_id, title in [("aaaaaaaaaaa", "B first"), ("bbbbbbbbbbb", "A second")]:
        _submit(client, harness.video_source.add_video(video_id, title).url)
    # Re-submitting does not count as a new download.
    _submit(client, harness.video_source.videos["aaaaaaaaaaa"].url)
    _submit(client, harness.video_source.add_video("ccccccccccc", "C third").url)

    videos = client.get("/api/collections/Singles/videos").json()

    assert [v["title"] for v in videos] == ["C third", "A second", "B first"]


def test_the_download_is_asked_for_the_max_resolution_from_settings(
    harness: Harness, client: TestClient
) -> None:
    settings = client.get("/api/settings").json()
    client.put(
        "/api/settings", json={**settings, "max_resolution": 1080, "connections_per_video": 6}
    )
    video = harness.video_source.add_video("aaaaaaaaaaa", "Lecture")

    _submit(client, video.url)

    [call] = harness.video_source.downloads
    assert call.options == DownloadOptions(max_height=1080, connections=6)


def test_a_failed_download_leaves_no_video_behind(harness: Harness, client: TestClient) -> None:
    video = harness.video_source.add_video("aaaaaaaaaaa", "Lecture", failure="Private video")

    job = _submit(client, video.url)

    assert job["videos"] == [
        {
            "video_id": "aaaaaaaaaaa",
            "title": "Lecture",
            "collection": "Singles",
            "status": "failed",
            "file": None,
            "error": "Private video",
        }
    ]
    assert _visible_files(_singles(harness)) == []
    assert not (_singles(harness) / ".partial").exists()
    assert client.get("/api/collections").json() == [
        {"name": "Singles", "kind": "singles", "video_count": 0}
    ]


def test_an_unfinished_download_is_never_listed_as_a_video(
    harness: Harness, client: TestClient
) -> None:
    work = _singles(harness) / ".partial" / "aaaaaaaaaaa"
    work.mkdir(parents=True)
    (work / "video.mp4").write_bytes(b"half")

    assert client.get("/api/collections/Singles/videos").json() == []
    assert client.get("/api/collections").json() == [
        {"name": "Singles", "kind": "singles", "video_count": 0}
    ]


def test_a_url_that_resolves_to_nothing_is_rejected(client: TestClient) -> None:
    response = client.post("/api/jobs", json={"url": "https://www.youtube.com/watch?v=missing"})

    assert response.status_code == 422
    assert "Nothing found" in response.json()["detail"]
