"""What a submitted URL may be, and what submitting the URL of an active Job does."""

from __future__ import annotations

import pytest

from tests.conftest import Harness
from youtube_transcript_manager.adapters import VideoSourceError

NOT_YOUTUBE = "Not a YouTube URL. Paste the link to a YouTube video or playlist."
UNSUPPORTED_PAGE = (
    "Only YouTube videos and playlists can be downloaded, not channels, searches or other pages."
)


@pytest.mark.parametrize(
    ("url", "detail"),
    [
        ("", NOT_YOUTUBE),
        ("lecture one", NOT_YOUTUBE),
        ("https://vimeo.com/123456", NOT_YOUTUBE),
        ("ftp://www.youtube.com/watch?v=aaaaaaaaaaa", NOT_YOUTUBE),
        ("https://www.youtube.com.example.com/watch?v=aaaaaaaaaaa", NOT_YOUTUBE),
        ("https://www.youtube.com/@SomeChannel", UNSUPPORTED_PAGE),
        ("https://www.youtube.com/channel/UCabcdefghijklmnopqrstuv", UNSUPPORTED_PAGE),
        ("https://www.youtube.com/results?search_query=machine+learning", UNSUPPORTED_PAGE),
        ("https://www.youtube.com/", UNSUPPORTED_PAGE),
        ("https://www.youtube.com/watch?v=tooshort", UNSUPPORTED_PAGE),
        ("https://www.youtube.com/playlist", UNSUPPORTED_PAGE),
        ("https://youtu.be/", UNSUPPORTED_PAGE),
    ],
)
def test_a_url_that_is_not_a_youtube_video_or_playlist_is_rejected_without_a_job(
    harness: Harness, url: str, detail: str
) -> None:
    response = harness.client.post("/api/jobs", json={"url": url})

    assert response.status_code == 422
    assert response.json() == {"detail": detail}
    assert harness.client.get("/api/jobs").json() == []
    # Rejected at once, without asking YouTube.
    assert harness.video_source.resolved == []


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/watch?v=aaaaaaaaaaa",
        "https://www.youtube.com/watch?v=aaaaaaaaaaa&t=42s&si=xyz",
        "http://youtube.com/watch?feature=share&v=aaaaaaaaaaa",
        "https://m.youtube.com/watch?v=aaaaaaaaaaa",
        "https://music.youtube.com/watch?v=aaaaaaaaaaa",
        "https://youtu.be/aaaaaaaaaaa?si=xyz",
        "https://www.youtube.com/shorts/aaaaaaaaaaa",
        "https://www.youtube.com/live/aaaaaaaaaaa",
        "https://www.youtube.com/embed/aaaaaaaaaaa",
        "www.youtube.com/watch?v=aaaaaaaaaaa",
        "  youtu.be/aaaaaaaaaaa  ",
    ],
)
def test_every_kind_of_video_url_is_accepted_as_that_video(harness: Harness, url: str) -> None:
    video = harness.video_source.add_video("aaaaaaaaaaa", "Lecture")

    job = harness.submit(url)

    assert (job["url"], job["collection"], job["videos"][0]["status"]) == (
        video.url,
        "Singles",
        "done",
    )


@pytest.mark.parametrize(
    ("url", "resolved"),
    [
        (
            "https://www.youtube.com/playlist?list=PL123",
            "https://www.youtube.com/playlist?list=PL123",
        ),
        ("youtube.com/playlist?list=PL123&si=xyz", "https://www.youtube.com/playlist?list=PL123"),
        (
            "https://www.youtube.com/watch?v=video000002&list=PL123&index=2",
            "https://www.youtube.com/watch?v=video000002&list=PL123",
        ),
        (
            "https://youtu.be/video000002?list=PL123",
            "https://www.youtube.com/watch?v=video000002&list=PL123",
        ),
    ],
)
def test_every_kind_of_playlist_url_is_accepted_as_that_playlist(
    harness: Harness, url: str, resolved: str
) -> None:
    harness.video_source.add_playlist(
        "PL123", "Course", [("video000001", "Part 1"), ("video000002", "Part 2")]
    )

    job = harness.submit(url)

    assert (job["url"], job["collection"], harness.statuses(job)) == (
        resolved,
        "Course",
        ["done", "done"],
    )
    assert harness.video_source.resolved == [resolved]


def test_submitting_the_url_of_an_active_job_returns_that_job_with_a_notice(
    harness: Harness,
) -> None:
    video = harness.video_source.add_video("aaaaaaaaaaa", "Lecture")
    gate = harness.video_source.hold(video.id)
    first = harness.start(video.url)
    assert first["notice"] is None

    again = harness.start("https://youtu.be/aaaaaaaaaaa?t=10")

    assert again["id"] == first["id"]
    assert again["notice"] == "Lecture is already in progress, so no new Job was started."
    assert [job["id"] for job in harness.client.get("/api/jobs").json()] == [first["id"]]
    gate.open()
    harness.wait_until_finished(first)
    assert harness.video_source.downloaded == ["aaaaaaaaaaa"]


def test_an_active_playlist_job_is_found_from_any_of_its_urls_and_by_update(
    harness: Harness,
) -> None:
    playlist = harness.video_source.add_playlist(
        "PL123", "Course", [("video000001", "Part 1"), ("video000002", "Part 2")]
    )
    gate = harness.video_source.hold("video000002")
    first = harness.start(playlist.url)

    from_watch_url = harness.start("https://www.youtube.com/watch?v=video000001&list=PL123")
    update = harness.client.post("/api/collections/Course/update").json()

    assert (from_watch_url["id"], update["id"]) == (first["id"], first["id"])
    assert update["notice"] == "Course is already in progress, so no new Job was started."
    gate.open()
    harness.wait_until_finished(first)
    assert len(harness.client.get("/api/jobs").json()) == 1


def test_a_finished_jobs_url_starts_a_new_job(harness: Harness) -> None:
    video = harness.video_source.add_video("aaaaaaaaaaa", "Lecture")
    first = harness.submit(video.url)

    second = harness.start(video.url)

    assert (second["id"] != first["id"], second["notice"]) == (True, None)


@pytest.mark.parametrize(
    ("failure", "status"),
    [
        (VideoSourceError("Could not reach YouTube (a network problem).", "temporary"), 503),
        (VideoSourceError("This playlist does not exist or is private.", "unavailable"), 422),
        (VideoSourceError("Unsupported URL", "error"), 422),
    ],
)
def test_a_url_that_cannot_be_resolved_says_whether_trying_again_could_help(
    harness: Harness, failure: VideoSourceError, status: int
) -> None:
    harness.video_source.resolve_failure = failure

    response = harness.client.post("/api/jobs", json={"url": "https://youtu.be/aaaaaaaaaaa"})

    assert response.status_code == status
    assert response.json() == {"detail": str(failure), "failure": failure.kind}
    assert harness.client.get("/api/jobs").json() == []


def test_a_url_that_could_not_be_resolved_for_now_starts_its_job_when_submitted_again(
    harness: Harness,
) -> None:
    video = harness.video_source.add_video("aaaaaaaaaaa", "Lecture")
    harness.video_source.resolve_failure = VideoSourceError("Could not reach YouTube.", "temporary")
    assert harness.client.post("/api/jobs", json={"url": video.url}).status_code == 503
    harness.video_source.resolve_failure = None

    job = harness.submit(video.url)

    assert job["videos"][0]["status"] == "done"
