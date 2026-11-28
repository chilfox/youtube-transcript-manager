"""Jobs run in the background as a pipeline: concurrent downloads feeding transcription
workers, shared by every Job, limited by the Settings, and reported per video."""

from __future__ import annotations

from tests.conftest import Harness
from tests.fakes import Placeholder

PLAYLIST = [(f"video{n:06d}", f"Part {n}") for n in range(1, 7)]


def _files(n: int) -> str:
    return f"{n:03d} - Part {n}.mp4"


def test_a_submitted_job_is_returned_at_once_with_its_videos_queued(harness: Harness) -> None:
    video = harness.video_source.add_video("aaaaaaaaaaa", "Lecture")
    gate = harness.video_source.hold(video.id)

    job = harness.start(video.url)

    assert job["title"] == "Lecture"
    assert job["collection"] == "Singles"
    assert job["url"] == video.url
    assert [(v["video_id"], v["status"]) for v in job["videos"]] == [("aaaaaaaaaaa", "queued")]
    gate.open()
    assert harness.wait_until_finished(job)["videos"][0]["status"] == "done"


def test_a_download_reports_its_percentage(harness: Harness) -> None:
    video = harness.video_source.add_video("aaaaaaaaaaa", "Lecture")
    gate = harness.video_source.hold(video.id)
    video.held_at = 0.375

    job = harness.start(video.url)

    harness.wait_for(lambda: harness.job(job["id"])["videos"][0]["progress"] == 37, "37%")
    assert harness.statuses(job) == ["downloading"]
    gate.open()
    finished = harness.wait_until_finished(job)
    assert (finished["videos"][0]["status"], finished["videos"][0]["progress"]) == ("done", None)


def test_active_downloads_never_exceed_the_setting(harness: Harness) -> None:
    harness.change_settings(concurrent_downloads=2)
    playlist = harness.video_source.add_playlist("PL123", "Course", PLAYLIST)
    gates = [harness.video_source.hold(video_id) for video_id, _ in PLAYLIST]

    job = harness.start(playlist.url)

    harness.wait_for(lambda: harness.video_source.in_flight.now == 2, "two downloads")
    # The first two run; the rest wait their turn rather than start.
    assert harness.statuses(job) == ["downloading"] * 2 + ["queued"] * 4
    for gate in gates:
        gate.open()
    harness.wait_until_finished(job)
    assert harness.video_source.in_flight.most == 2
    assert sorted(harness.video_source.downloaded) == [video_id for video_id, _ in PLAYLIST]


def test_a_video_is_transcribed_while_others_in_its_job_are_still_downloading(
    harness: Harness,
) -> None:
    playlist = harness.video_source.add_playlist("PL123", "Course", PLAYLIST[:2])
    gate = harness.video_source.hold(PLAYLIST[1][0])

    job = harness.start(playlist.url)

    # The second download is held, so it is still in flight when the first is done.
    harness.wait_for(lambda: harness.statuses(job) == ["done", "downloading"], "the first video")
    assert (harness.collection("Course") / "001 - Part 1.srt").is_file()
    gate.open()
    assert harness.statuses(harness.wait_until_finished(job)) == ["done", "done"]


def test_transcription_runs_on_the_configured_workers_each_loading_the_model_once(
    harness: Harness,
) -> None:
    harness.change_settings(transcription_workers=2)
    playlist = harness.video_source.add_playlist("PL123", "Course", PLAYLIST)
    gates = [harness.transcriber.hold(_files(n)) for n in range(1, 7)]

    job = harness.start(playlist.url)

    # Everything downloads, but only two transcribe; the rest wait for a worker.
    harness.wait_for(
        lambda: sorted(harness.statuses(job)) == ["downloaded"] * 4 + ["transcribing"] * 2,
        "four videos to wait for a worker",
    )
    assert harness.transcriber.in_flight.now == 2
    for gate in gates:
        gate.open()
    harness.wait_until_finished(job)
    assert harness.transcriber.in_flight.most == 2
    assert len(harness.transcriber.transcribed) == 6
    assert harness.models_loaded == 2


def test_raising_the_download_limit_starts_waiting_downloads_without_a_restart(
    harness: Harness,
) -> None:
    harness.change_settings(concurrent_downloads=1)
    playlist = harness.video_source.add_playlist("PL123", "Course", PLAYLIST[:3])
    gates = [harness.video_source.hold(video_id) for video_id, _ in PLAYLIST[:3]]
    job = harness.start(playlist.url)
    harness.wait_for(lambda: harness.video_source.in_flight.now == 1, "one download")

    harness.change_settings(concurrent_downloads=3)

    harness.wait_for(lambda: harness.video_source.in_flight.now == 3, "three downloads")
    for gate in gates:
        gate.open()
    harness.wait_until_finished(job)


def test_lowering_the_download_limit_applies_to_downloads_started_afterwards(
    harness: Harness,
) -> None:
    playlist = harness.video_source.add_playlist("PL123", "Course", PLAYLIST)
    gates = {video_id: harness.video_source.hold(video_id) for video_id, _ in PLAYLIST}
    job = harness.start(playlist.url)
    harness.wait_for(lambda: harness.video_source.in_flight.now == 3, "three downloads")

    harness.change_settings(concurrent_downloads=1)
    for video_id, _ in PLAYLIST[:3]:
        gates[video_id].open()
    harness.wait_for(lambda: harness.statuses(job)[:3] == ["done"] * 3, "the first three")

    # The running three finished; from then on one at a time.
    harness.wait_for(lambda: harness.video_source.in_flight.now == 1, "one download")
    assert harness.statuses(job)[3:] == ["downloading", "queued", "queued"]
    for video_id, _ in PLAYLIST[3:]:
        gates[video_id].open()
    harness.wait_until_finished(job)


def test_new_connection_and_worker_settings_apply_to_later_videos(harness: Harness) -> None:
    harness.change_settings(concurrent_downloads=1, connections_per_video=2)
    playlist = harness.video_source.add_playlist("PL123", "Course", PLAYLIST[:2])
    gate = harness.video_source.hold(PLAYLIST[0][0])
    job = harness.start(playlist.url)
    harness.wait_for(lambda: harness.video_source.in_flight.now == 1, "the first download")

    harness.change_settings(connections_per_video=8, transcription_workers=3)
    gate.open()
    harness.wait_until_finished(job)

    course = harness.collection("Course")
    assert Placeholder.read(course / _files(1)).connections == 2
    assert Placeholder.read(course / _files(2)).connections == 8


def test_lowering_the_worker_count_stops_a_surplus_worker_as_soon_as_it_finishes(
    harness: Harness,
) -> None:
    harness.change_settings(transcription_workers=2)
    playlist = harness.video_source.add_playlist("PL123", "Course", PLAYLIST[:2])
    gates = [harness.transcriber.hold(_files(n)) for n in (1, 2)]
    job = harness.start(playlist.url)
    harness.wait_for(lambda: harness.transcriber.in_flight.now == 2, "two transcriptions")

    harness.change_settings(transcription_workers=1)
    gates[0].open()

    # One worker is enough now, so the one that finished frees its memory at once.
    harness.wait_for(lambda: harness.statuses(job)[0] == "done", "the first video")
    workers = harness.workers
    assert workers is not None
    harness.wait_for(lambda: workers.now == 1, "one worker to remain")
    gates[1].open()
    harness.wait_until_finished(job)
    assert workers.now == 1


def test_jobs_queued_back_to_back_share_the_download_slots(harness: Harness) -> None:
    harness.change_settings(concurrent_downloads=1)
    first = harness.video_source.add_video("aaaaaaaaaaa", "First")
    second = harness.video_source.add_video("bbbbbbbbbbb", "Second")
    first_gate = harness.video_source.hold(first.id)
    second_gate = harness.video_source.hold(second.id)

    first_job = harness.start(first.url)
    second_job = harness.start(second.url)

    harness.wait_for(lambda: harness.statuses(first_job) == ["downloading"], "the first Job")
    assert harness.statuses(second_job) == ["queued"]
    first_gate.open()
    harness.wait_for(lambda: harness.statuses(second_job) == ["downloading"], "the second Job")
    second_gate.open()
    harness.wait_until_finished(second_job)
    assert harness.video_source.in_flight.most == 1


def test_jobs_share_the_transcription_workers(harness: Harness) -> None:
    harness.change_settings(transcription_workers=1)
    gates = [harness.transcriber.hold(name) for name in ("First.mp4", "Second.mp4")]

    jobs = [
        harness.start(harness.video_source.add_video(video_id, title).url)
        for video_id, title in [("aaaaaaaaaaa", "First"), ("bbbbbbbbbbb", "Second")]
    ]

    harness.wait_for(lambda: harness.transcriber.in_flight.now == 1, "a transcription")
    harness.wait_for(
        lambda: (
            sorted(harness.statuses(jobs[0]) + harness.statuses(jobs[1]))
            == ["downloaded", "transcribing"]
        ),
        "one video to wait for the worker",
    )
    for gate in gates:
        gate.open()
    for job in jobs:
        harness.wait_until_finished(job)
    assert harness.transcriber.in_flight.most == 1
    assert harness.models_loaded == 1


def test_a_video_submitted_again_while_in_progress_is_downloaded_once(harness: Harness) -> None:
    video = harness.video_source.add_video("aaaaaaaaaaa", "Lecture")
    gate = harness.video_source.hold(video.id)
    first = harness.start(video.url)
    harness.wait_for(lambda: harness.statuses(first) == ["downloading"], "the download")

    second = harness.start(video.url)

    assert harness.statuses(second) == ["queued"]
    gate.open()
    for job in (first, second):
        [result] = harness.wait_until_finished(job)["videos"]
        assert (result["status"], result["file"]) == ("done", "Lecture.mp4")
    assert harness.video_source.downloaded == ["aaaaaaaaaaa"]
    assert len(harness.transcriber.transcribed) == 1


def test_the_api_lists_every_job_with_its_videos(harness: Harness) -> None:
    first = harness.download("aaaaaaaaaaa", "First")
    second = harness.download("bbbbbbbbbbb", "Second")

    jobs = harness.client.get("/api/jobs").json()

    assert [(j["id"], j["title"], [v["status"] for v in j["videos"]]) for j in jobs] == [
        (first["id"], "First", ["done"]),
        (second["id"], "Second", ["done"]),
    ]
    assert harness.client.get("/api/jobs/999").status_code == 404


def test_an_unexpected_error_fails_the_video_instead_of_stalling_the_job(
    harness: Harness,
) -> None:
    video = harness.video_source.add_video("aaaaaaaaaaa", "Lecture")

    def crash() -> None:
        raise RuntimeError("Metal crashed")

    harness.transcriber.after = crash

    job = harness.submit(video.url)

    [result] = job["videos"]
    assert result["status"] == "failed"
    assert "Metal crashed" in result["error"]
    # The pipeline carries on with later work.
    harness.transcriber.after = None
    assert harness.download("bbbbbbbbbbb", "Next")["videos"][0]["status"] == "done"
