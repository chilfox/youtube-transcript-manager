"""Playlists become Linked Collections, named and ordered by playlist position."""

from __future__ import annotations

import json
from pathlib import Path

from tests.conftest import Harness, visible_files
from tests.fakes import Placeholder

COURSE = [("aaaaaaaaaaa", "Intro: why ML"), ("bbbbbbbbbbb", "Regression"), ("ccccccccccc", "Trees")]


def test_a_playlist_becomes_a_collection_named_after_it_with_videos_numbered_by_position(
    harness: Harness,
) -> None:
    playlist = harness.video_source.add_playlist("PL123", "ML 2026: Basics", COURSE)

    job = harness.submit(playlist.url)

    course = harness.collection("ML 2026： Basics")
    assert visible_files(course) == [
        "001 - Intro： why ML.mp4",
        "001 - Intro： why ML.srt",
        "002 - Regression.mp4",
        "002 - Regression.srt",
        "003 - Trees.mp4",
        "003 - Trees.srt",
    ]
    assert Placeholder.read(course / "002 - Regression.mp4").video_id == "bbbbbbbbbbb"
    assert [(v["video_id"], v["collection"], v["status"], v["file"]) for v in job["videos"]] == [
        ("aaaaaaaaaaa", "ML 2026： Basics", "done", "001 - Intro： why ML.mp4"),
        ("bbbbbbbbbbb", "ML 2026： Basics", "done", "002 - Regression.mp4"),
        ("ccccccccccc", "ML 2026： Basics", "done", "003 - Trees.mp4"),
    ]


def test_a_watch_url_carrying_a_playlist_is_treated_as_the_playlist(harness: Harness) -> None:
    harness.video_source.add_playlist("PL123", "Course", COURSE)

    job = harness.submit("https://www.youtube.com/watch?v=bbbbbbbbbbb&list=PL123&index=2")

    assert [v["video_id"] for v in job["videos"]] == ["aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"]
    assert len(visible_files(harness.collection("Course"))) == 6
    assert not harness.singles.exists()


def test_the_collection_metadata_records_the_playlist_and_each_video(harness: Harness) -> None:
    playlist = harness.video_source.add_playlist("PL123", "Course", COURSE[:2])

    harness.submit(playlist.url)

    metadata = json.loads((harness.collection("Course") / ".ytm-collection.json").read_text())
    assert metadata["playlist"] == {
        "id": "PL123",
        "title": "Course",
        "url": "https://www.youtube.com/playlist?list=PL123",
    }
    assert [
        (r["id"], r["index"], r["title"], r["file"], r["transcript_source"])
        # Recorded as each finishes, which with concurrent downloads is in no fixed order.
        for r in sorted(metadata["videos"], key=lambda r: r["index"])
    ] == [
        ("aaaaaaaaaaa", 1, "Intro: why ML", "001 - Intro： why ML.mp4", "speech_model"),
        ("bbbbbbbbbbb", 2, "Regression", "002 - Regression.mp4", "speech_model"),
    ]


def test_the_dashboard_lists_a_playlist_collection_as_linked_with_videos_in_playlist_order(
    harness: Harness,
) -> None:
    # Titles sort the opposite way from positions, and positions past 9 sort wrongly as text.
    videos = [(f"video{n:06d}", f"{chr(ord('Z') - n)} lecture") for n in range(12)]
    playlist = harness.video_source.add_playlist("PL123", "Course", videos)
    harness.submit(playlist.url)

    collections = harness.client.get("/api/collections").json()
    listed = harness.videos("Course")

    assert collections == [{"name": "Course", "kind": "linked", "video_count": 12}]
    assert [v["index"] for v in listed] == list(range(1, 13))
    assert [v["video_id"] for v in listed] == [video_id for video_id, _ in videos]


def test_videos_with_the_same_title_in_one_playlist_get_distinct_names(harness: Harness) -> None:
    lectures = [("aaaaaaaaaaa", "Lecture"), ("bbbbbbbbbbb", "Lecture")]
    playlist = harness.video_source.add_playlist("PL123", "Course", lectures)

    harness.submit(playlist.url)

    course = harness.collection("Course")
    assert _videos_in(course) == ["001 - Lecture.mp4", "002 - Lecture.mp4"]
    assert Placeholder.read(course / "002 - Lecture.mp4").video_id == "bbbbbbbbbbb"


def test_a_video_listed_twice_in_a_playlist_yields_one_file_at_its_first_position(
    harness: Harness,
) -> None:
    playlist = harness.video_source.add_playlist(
        "PL123", "Course", [COURSE[0], COURSE[1], COURSE[0], COURSE[2]]
    )

    job = harness.submit(playlist.url)

    assert _videos_in(harness.collection("Course")) == [
        "001 - Intro： why ML.mp4",
        "002 - Regression.mp4",
        "004 - Trees.mp4",
    ]
    assert [v["video_id"] for v in job["videos"]] == ["aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"]
    # Each video once; downloads run concurrently, so in no particular order.
    assert sorted(harness.video_source.downloaded) == ["aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"]


def test_positions_beyond_999_keep_all_their_digits(harness: Harness) -> None:
    videos = [(f"video{n:06d}", f"Part {n}") for n in range(1, 1001)]
    # Only the last two download, which keeps the test quick.
    for video_id, title in videos[:998]:
        harness.video_source.add_video(video_id, title, failure="Video unavailable")
    playlist = harness.video_source.add_playlist("PL123", "Long", videos)

    harness.submit(playlist.url)

    course = harness.collection("Long")
    assert (course / "999 - Part 999.mp4").is_file()
    assert (course / "1000 - Part 1000.mp4").is_file()
    assert [v["index"] for v in harness.videos("Long")][-2:] == [999, 1000]


def test_a_playlist_titled_singles_does_not_land_in_the_singles_collection(
    harness: Harness,
) -> None:
    harness.download("zzzzzzzzzzz", "Alone")
    playlist = harness.video_source.add_playlist("PL123", "singles", COURSE[:1])

    job = harness.submit(playlist.url)

    assert [v["collection"] for v in job["videos"]] == ["singles (2)"]
    assert visible_files(harness.singles) == ["Alone.mp4", "Alone.srt"]
    assert [c["name"] for c in harness.client.get("/api/collections").json()] == [
        "Singles",
        "singles (2)",
    ]


def test_a_playlist_does_not_take_over_a_folder_of_the_same_name(harness: Harness) -> None:
    # Made while the tool runs, so startup does not transcribe it.
    harness.client  # noqa: B018 (starts the tool)
    mine = harness.collection("Course")
    mine.mkdir(parents=True)
    (mine / "Talk.mp4").write_bytes(b"video")
    playlist = harness.video_source.add_playlist("PL123", "Course", COURSE[:1])

    harness.submit(playlist.url)

    assert visible_files(mine) == ["Talk.mp4"]
    assert _videos_in(harness.collection("Course (2)")) == ["001 - Intro： why ML.mp4"]


def test_a_playlist_renamed_on_youtube_still_maps_to_its_collection(harness: Harness) -> None:
    playlist = harness.video_source.add_playlist("PL123", "ML 2026", COURSE[:2])
    harness.submit(playlist.url)
    playlist.title = "Machine Learning 2026 (full course)"
    playlist.video_ids.append(harness.video_source.add_video(*COURSE[2]).id)

    job = harness.submit(playlist.url)

    assert {v["collection"] for v in job["videos"]} == {"ML 2026"}
    assert [c["name"] for c in harness.client.get("/api/collections").json()] == ["ML 2026"]
    assert _videos_in(harness.collection("ML 2026"))[-1] == "003 - Trees.mp4"
    metadata = json.loads((harness.collection("ML 2026") / ".ytm-collection.json").read_text())
    assert metadata["playlist"]["title"] == "Machine Learning 2026 (full course)"


def test_a_collection_renamed_in_finder_is_still_found_by_its_playlist(harness: Harness) -> None:
    playlist = harness.video_source.add_playlist("PL123", "Course", COURSE[:1])
    harness.submit(playlist.url)
    harness.collection("Course").rename(harness.collection("My course"))

    job = harness.submit(playlist.url)

    assert [v["collection"] for v in job["videos"]] == ["My course"]
    assert not harness.collection("Course").exists()
    assert harness.video_source.downloaded == ["aaaaaaaaaaa"]


def test_resubmitting_a_playlist_downloads_only_the_missing_videos(harness: Harness) -> None:
    playlist = harness.video_source.add_playlist("PL123", "Course", COURSE)
    harness.submit(playlist.url)
    course = harness.collection("Course")
    (course / "002 - Regression.mp4").unlink()
    (course / "002 - Regression.srt").unlink()
    untouched = (course / "001 - Intro： why ML.mp4").stat().st_mtime_ns
    harness.video_source.downloaded.clear()

    job = harness.submit(playlist.url)

    assert harness.video_source.downloaded == ["bbbbbbbbbbb"]
    assert [v["status"] for v in job["videos"]] == ["done", "done", "done"]
    assert len(visible_files(course)) == 6
    assert (course / "001 - Intro： why ML.mp4").stat().st_mtime_ns == untouched


def test_resubmitting_a_playlist_transcribes_videos_that_have_no_transcript(
    harness: Harness,
) -> None:
    playlist = harness.video_source.add_playlist("PL123", "Course", COURSE)
    harness.submit(playlist.url)
    course = harness.collection("Course")
    (course / "003 - Trees.srt").unlink()
    harness.transcriber.transcribed.clear()

    harness.submit(playlist.url)

    assert harness.transcriber.transcribed == [course / "003 - Trees.mp4"]
    assert (course / "003 - Trees.srt").is_file()


def test_update_reruns_a_linked_collection_from_its_playlist(harness: Harness) -> None:
    playlist = harness.video_source.add_playlist("PL123", "Course", COURSE[:2])
    harness.submit(playlist.url)
    (harness.collection("Course") / "001 - Intro： why ML.srt").unlink()
    playlist.video_ids.append(harness.video_source.add_video(*COURSE[2]).id)
    harness.video_source.downloaded.clear()
    harness.transcriber.transcribed.clear()

    job = harness.update("Course")

    course = harness.collection("Course")
    assert job["url"] == "https://www.youtube.com/playlist?list=PL123"
    assert [v["video_id"] for v in job["videos"]] == ["aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"]
    assert harness.video_source.downloaded == ["ccccccccccc"]
    assert sorted(harness.transcriber.transcribed) == [
        course / "001 - Intro： why ML.mp4",
        course / "003 - Trees.mp4",
    ]


def test_only_linked_collections_can_be_updated(harness: Harness) -> None:
    harness.download("aaaaaaaaaaa", "Alone")
    (harness.collection("Mine")).mkdir()

    for name in ("Singles", "Mine"):
        response = harness.client.post(f"/api/collections/{name}/update")
        assert response.status_code == 422, name
        assert "playlist" in response.json()["detail"]
    assert harness.client.post("/api/collections/Nope/update").status_code == 404


def _videos_in(collection: Path) -> list[str]:
    return [f for f in visible_files(collection) if f.endswith(".mp4")]
