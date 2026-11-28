"""A video that fails is marked failed with a readable reason, the rest of its Job carries
on, and a failed video can be retried."""

from __future__ import annotations

import json
from typing import Any

import httpx2

from tests.conftest import Harness, visible_files
from tests.fakes import Placeholder
from youtube_transcript_manager.adapters import VideoSourceError

PLAYLIST = [(f"video{n:06d}", f"Part {n}") for n in range(1, 4)]


def test_one_videos_failure_leaves_the_other_videos_in_its_job_unaffected(
    harness: Harness,
) -> None:
    playlist = harness.video_source.add_playlist("PL123", "Course", PLAYLIST)
    harness.video_source.videos["video000001"].failure = "Private video"
    harness.transcriber.failures["002 - Part 2.mp4"] = "ffmpeg could not read the file"

    job = harness.submit(playlist.url)

    assert [(v["status"], v["file"], v["error"]) for v in job["videos"]] == [
        ("failed", None, "Private video"),
        ("failed", "002 - Part 2.mp4", "Transcript: ffmpeg could not read the file"),
        ("done", "003 - Part 3.mp4", None),
    ]
    assert visible_files(harness.collection("Course")) == [
        "002 - Part 2.mp4",
        "003 - Part 3.mp4",
        "003 - Part 3.srt",
    ]


def test_a_failure_says_whether_the_video_is_unavailable_or_the_problem_is_temporary(
    harness: Harness,
) -> None:
    harness.video_source.add_playlist("PL123", "Course", PLAYLIST)
    videos = harness.video_source.videos
    videos["video000001"].failure = VideoSourceError("This video is private.", "unavailable")
    videos["video000002"].failure = VideoSourceError("Could not reach YouTube.", "temporary")
    harness.transcriber.failures["003 - Part 3.mp4"] = "The speech model failed"

    job = harness.submit(harness.video_source.playlists["PL123"].url)

    assert [(v["error"], v["failure"]) for v in job["videos"]] == [
        ("This video is private.", "unavailable"),
        ("Could not reach YouTube.", "temporary"),
        ("Transcript: The speech model failed", "error"),
    ]


def _retry(harness: Harness, job: dict[str, Any], position: int = 0) -> httpx2.Response:
    return harness.client.post(f"/api/jobs/{job['id']}/videos/{position}/retry")


def test_a_failed_download_retried_gives_the_same_files_as_a_first_time_success(
    harness: Harness,
) -> None:
    video = harness.video_source.add_video("aaaaaaaaaaa", "Lecture: 1")
    video.failure = VideoSourceError("Could not reach YouTube.", "temporary")
    job = harness.submit(video.url)
    video.failure = None

    response = _retry(harness, job)

    assert response.status_code == 200, response.text
    [queued] = response.json()["videos"]
    assert (queued["status"], queued["error"], queued["failure"]) == ("queued", None, None)
    [retried] = harness.wait_until_finished(job)["videos"]
    assert (retried["status"], retried["file"]) == ("done", "Lecture： 1.mp4")
    assert visible_files(harness.singles) == ["Lecture： 1.mp4", "Lecture： 1.srt"]
    assert not (harness.singles / ".partial").exists()
    assert Placeholder.read(harness.singles / "Lecture： 1.mp4").video_id == video.id
    [record] = json.loads((harness.singles / ".ytm-collection.json").read_text())["videos"]
    assert {k: v for k, v in record.items() if k != "downloaded_at"} == {
        "id": "aaaaaaaaaaa",
        "title": "Lecture: 1",
        "url": video.url,
        "index": None,
        "file": "Lecture： 1.mp4",
        "transcript_source": "speech_model",
    }


def test_a_failed_transcription_retried_transcribes_without_downloading_again(
    harness: Harness,
) -> None:
    playlist = harness.video_source.add_playlist("PL123", "Course", PLAYLIST[:2])
    harness.transcriber.failures["002 - Part 2.mp4"] = "The speech model failed"
    job = harness.submit(playlist.url)
    del harness.transcriber.failures["002 - Part 2.mp4"]

    assert _retry(harness, job, 1).status_code == 200

    assert harness.statuses(harness.wait_until_finished(job)) == ["done", "done"]
    assert visible_files(harness.collection("Course")) == [
        "001 - Part 1.mp4",
        "001 - Part 1.srt",
        "002 - Part 2.mp4",
        "002 - Part 2.srt",
    ]
    assert sorted(harness.video_source.downloaded) == ["video000001", "video000002"]


def test_a_retried_video_another_job_is_working_on_waits_for_it(harness: Harness) -> None:
    video = harness.video_source.add_video("aaaaaaaaaaa", "Lecture", failure="Network down")
    first = harness.submit(video.url)
    video.failure = None
    gate = harness.video_source.hold(video.id)
    second = harness.start(video.url)
    harness.wait_for(lambda: harness.statuses(second) == ["downloading"], "the second Job")

    assert _retry(harness, first).status_code == 200

    assert harness.statuses(first) == ["queued"]
    gate.open()
    for job in (first, second):
        [result] = harness.wait_until_finished(job)["videos"]
        assert (result["status"], result["file"]) == ("done", "Lecture.mp4")
    # Once for the failed attempt, once for the second Job; the retry found it there.
    assert harness.video_source.downloaded == ["aaaaaaaaaaa", "aaaaaaaaaaa"]
    assert visible_files(harness.singles) == ["Lecture.mp4", "Lecture.srt"]


def test_only_a_failed_video_can_be_retried(harness: Harness) -> None:
    job = harness.download("aaaaaaaaaaa", "Lecture")

    done = _retry(harness, job)

    assert done.status_code == 409
    assert done.json()["detail"] == "Only a failed video can be retried."
    assert _retry(harness, job, 1).status_code == 404
    assert harness.client.post("/api/jobs/999/videos/0/retry").status_code == 404
