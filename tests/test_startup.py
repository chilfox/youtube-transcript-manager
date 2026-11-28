"""What starting the tool does with what an interrupted run left behind: unfinished
downloads are removed, and videos without a Transcript are transcribed."""

from __future__ import annotations

from tests.conftest import Harness, visible_files
from youtube_transcript_manager.adapters import SubtitleTrack

VTT = "WEBVTT\n\n00:00:00.000 --> 00:00:02.000\n大家好\n"


def _interrupted_download(harness: Harness, collection: str, video_id: str) -> None:
    """What a download killed mid-way leaves in its Collection's hidden work folder."""
    work = harness.collection(collection) / ".partial" / video_id
    work.mkdir(parents=True)
    (work / "video.f136.mp4.part").write_bytes(b"half")
    (work / "video.f140.m4a").write_bytes(b"audio")
    (work / "video.temp.mp4").write_bytes(b"merging")


def test_leftover_partial_downloads_are_removed_on_startup_and_never_listed(
    harness: Harness,
) -> None:
    _interrupted_download(harness, "Singles", "aaaaaaaaaaa")
    _interrupted_download(harness, "Course", "video000001")
    _interrupted_download(harness, "Course", "video000002")
    # An interrupted Transcript write, too.
    (harness.collection("Course") / ".001 - Part 1.srt.x1y2z3.tmp").write_text("1\n")

    harness.restart()

    for name in ("Singles", "Course"):
        assert sorted(p.name for p in harness.collection(name).iterdir()) == []
        assert harness.videos(name) == []
    assert {
        (c["name"], c["video_count"]) for c in harness.client.get("/api/collections").json()
    } == {
        ("Singles", 0),
        ("Course", 0),
    }


def test_a_video_interrupted_mid_download_is_downloaded_whole_when_submitted_again(
    harness: Harness,
) -> None:
    _interrupted_download(harness, "Singles", "aaaaaaaaaaa")
    video = harness.video_source.add_video("aaaaaaaaaaa", "Lecture")

    harness.restart()
    job = harness.submit(video.url)

    assert job["videos"][0]["status"] == "done"
    assert visible_files(harness.singles) == ["Lecture.mp4", "Lecture.srt"]
    assert not (harness.singles / ".partial").exists()


def _without_transcripts(harness: Harness) -> None:
    """A library whose videos lost their Transcripts to a run that stopped: Singles has one
    video, the Course playlist two, and only Part 2 has its Transcript."""
    harness.video_source.add_video("aaaaaaaaaaa", "Lecture")
    harness.video_source.add_playlist(
        "PL123", "Course", [("video000001", "Part 1"), ("video000002", "Part 2")]
    )
    harness.transcriber.failure = "The tool was stopped"
    harness.submit(harness.video_source.videos["aaaaaaaaaaa"].url)
    harness.submit(harness.video_source.playlists["PL123"].url)
    harness.transcriber.failure = None
    harness.update("Course")
    (harness.collection("Course") / "001 - Part 1.srt").unlink()
    harness.stop()


def test_on_startup_every_video_without_a_transcript_is_queued_for_transcription(
    harness: Harness,
) -> None:
    _without_transcripts(harness)
    # A video added in Finder, which the tool never downloaded.
    (harness.collection("Course") / "Extra.mp4").write_bytes(b"home movie")
    transcribed_before = len(harness.transcriber.transcribed)

    harness.restart()

    jobs = harness.client.get("/api/jobs").json()
    assert [(j["url"], j["title"], j["collection"]) for j in jobs] == [
        (None, "Transcripts for Singles", "Singles"),
        (None, "Transcripts for Course", "Course"),
    ]
    finished = [harness.wait_until_finished(job) for job in jobs]
    assert [
        [(v["video_id"], v["title"], v["status"], v["file"]) for v in j["videos"]] for j in finished
    ] == [
        [("aaaaaaaaaaa", "Lecture", "done", "Lecture.mp4")],
        [
            ("video000001", "Part 1", "done", "001 - Part 1.mp4"),
            (None, "Extra", "done", "Extra.mp4"),
        ],
    ]
    assert visible_files(harness.collection("Course")) == [
        "001 - Part 1.mp4",
        "001 - Part 1.srt",
        "002 - Part 2.mp4",
        "002 - Part 2.srt",
        "Extra.mp4",
        "Extra.srt",
    ]
    assert visible_files(harness.singles) == ["Lecture.mp4", "Lecture.srt"]
    assert sorted(p.name for p in harness.transcriber.transcribed[transcribed_before:]) == [
        "001 - Part 1.mp4",
        "Extra.mp4",
        "Lecture.mp4",
    ]
    # Nothing was downloaded again.
    assert sorted(harness.video_source.downloaded) == ["aaaaaaaaaaa", "video000001", "video000002"]


def test_a_resumed_video_gets_its_transcript_as_it_would_have_the_first_time(
    harness: Harness,
) -> None:
    _without_transcripts(harness)
    # YouTube now offers a Subtitle track in the video's language.
    lecture = harness.video_source.videos["aaaaaaaaaaa"]
    lecture.language = "zh-TW"
    lecture.subtitles[SubtitleTrack("zh-TW", automatic=False)] = VTT

    harness.restart()

    for job in harness.client.get("/api/jobs").json():
        harness.wait_until_finished(job)
    assert (
        harness.singles / "Lecture.srt"
    ).read_text() == "1\n00:00:00,000 --> 00:00:02,000\n大家好\n"
    [video] = harness.videos("Singles")
    assert video["transcript_source"] == "youtube"


def test_resumed_videos_wait_to_transcribe_without_taking_a_new_submissions_downloads(
    harness: Harness,
) -> None:
    harness.change_settings(concurrent_downloads=2)
    _without_transcripts(harness)
    # Looking up the resumed videos' Subtitle tracks takes a while.
    lookups = [harness.video_source.hold_probe(v) for v in ("aaaaaaaaaaa", "video000001")]
    harness.restart()
    resumed = harness.client.get("/api/jobs").json()
    playlist = harness.video_source.add_playlist(
        "PL456", "New course", [("new00000001", "New 1"), ("new00000002", "New 2")]
    )
    downloads = [harness.video_source.hold(v) for v in ("new00000001", "new00000002")]

    submitted = harness.start(playlist.url)

    harness.wait_for(
        lambda: harness.statuses(submitted) == ["downloading", "downloading"],
        "both new videos to download at once",
    )
    assert [harness.statuses(job) for job in resumed] == [["downloaded"], ["downloaded"]]
    for gate in (*lookups, *downloads):
        gate.open()
    for job in (*resumed, submitted):
        assert set(harness.statuses(harness.wait_until_finished(job))) == {"done"}


def test_with_every_transcript_in_place_startup_queues_nothing(harness: Harness) -> None:
    harness.download("aaaaaaaaaaa", "Lecture")

    harness.restart()

    assert harness.client.get("/api/jobs").json() == []


def test_a_failed_resumed_transcription_can_be_retried(harness: Harness) -> None:
    _without_transcripts(harness)
    harness.transcriber.failure = "The speech model failed"
    harness.restart()
    [singles, _] = harness.client.get("/api/jobs").json()
    assert harness.statuses(harness.wait_until_finished(singles)) == ["failed"]
    harness.transcriber.failure = None

    retried = harness.client.post(f"/api/jobs/{singles['id']}/videos/0/retry")

    assert retried.status_code == 200
    assert harness.statuses(harness.wait_until_finished(singles)) == ["done"]
    assert visible_files(harness.singles) == ["Lecture.mp4", "Lecture.srt"]


def test_a_resumed_video_deleted_in_finder_before_its_retry_fails_as_an_error(
    harness: Harness,
) -> None:
    harness.singles.mkdir(parents=True)
    (harness.singles / "Home movie.mp4").write_bytes(b"mine")
    harness.transcriber.failure = "The speech model failed"
    harness.restart()
    [job] = harness.client.get("/api/jobs").json()
    harness.wait_until_finished(job)
    harness.transcriber.failure = None
    (harness.singles / "Home movie.mp4").unlink()

    assert harness.client.post(f"/api/jobs/{job['id']}/videos/0/retry").status_code == 200

    [video] = harness.wait_until_finished(job)["videos"]
    assert (video["status"], video["error"], video["failure"]) == (
        "failed",
        "The video is no longer in its Collection.",
        "error",
    )


def test_submitting_a_video_that_is_being_resumed_waits_for_it_rather_than_redoing_it(
    harness: Harness,
) -> None:
    _without_transcripts(harness)
    gate = harness.transcriber.hold("Lecture.mp4")
    transcribed_before = len(harness.transcriber.transcribed)
    harness.restart()
    [resumed, _] = harness.client.get("/api/jobs").json()
    harness.wait_for(lambda: harness.statuses(resumed) == ["transcribing"], "the resumed video")

    submitted = harness.start(harness.video_source.videos["aaaaaaaaaaa"].url)

    assert harness.statuses(submitted) == ["queued"]
    gate.open()
    for job in (resumed, submitted):
        assert harness.statuses(harness.wait_until_finished(job)) == ["done"]
    # Transcribed once, for the resumed Job; the submitted one found its Transcript.
    resumed_files = harness.transcriber.transcribed[transcribed_before:]
    assert [p.name for p in resumed_files].count("Lecture.mp4") == 1
