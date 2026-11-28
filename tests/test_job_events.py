"""The live Job stream: server-sent events the dashboard follows to show progress."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from typing import Any

from tests.conftest import GRACE_PERIOD, Harness

PLAYLIST = [(f"video{n:06d}", f"Part {n}") for n in range(1, 5)]

Event = tuple[str, int, dict[str, Any]]


def _events(lines: Iterator[str]) -> Iterator[Event]:
    """(event, id, data) for each event of a server-sent event stream."""
    fields: dict[str, str] = {}
    for line in lines:
        if line == "":
            if "data" in fields:
                yield fields.get("event", "message"), int(fields["id"]), json.loads(fields["data"])
            fields = {}
        elif not line.startswith(":"):
            name, _, value = line.partition(":")
            fields[name] = value.removeprefix(" ")


def _replay(snapshot: dict[str, Any], changes: list[Event]) -> dict[int, list[str]]:
    """Each Job's video statuses after applying `changes` to `snapshot`."""
    jobs = {job["id"]: [v["status"] for v in job["videos"]] for job in snapshot["jobs"]}
    for kind, _, data in changes:
        if kind == "job":
            jobs[data["job"]["id"]] = [v["status"] for v in data["job"]["videos"]]
        elif kind == "video":
            jobs[data["job_id"]][data["position"]] = data["video"]["status"]
    return jobs


def _until_finished(events: Iterator[Event], snapshot: dict[str, Any], job_id: int) -> list[Event]:
    """The events received until Job `job_id` has finished."""
    received: list[Event] = []
    for event in events:
        received.append(event)
        statuses = _replay(snapshot, received).get(job_id)
        if statuses is not None and all(s in ("done", "failed") for s in statuses):
            return received
    raise AssertionError("the stream ended")


def test_the_stream_starts_with_every_job_then_reports_each_change_once_in_order(
    live: Harness,
) -> None:
    earlier = live.download("aaaaaaaaaaa", "Earlier")
    live.change_settings(concurrent_downloads=2, transcription_workers=2)
    playlist = live.video_source.add_playlist("PL123", "Course", PLAYLIST)
    gates = []
    for video_id, _ in PLAYLIST:
        gates.append(live.video_source.hold(video_id))
        live.video_source.videos[video_id].held_at = 0.5

    with live.client.stream("GET", "/api/events") as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        events = _events(response.iter_lines())
        kind, snapshot_id, snapshot = next(events)
        job = live.start(playlist.url)
        for gate in gates:
            gate.open()
        received = _until_finished(events, snapshot, job["id"])

    assert kind == "snapshot"
    assert snapshot["seq"] == snapshot_id
    assert [(j["id"], j["videos"][0]["status"]) for j in snapshot["jobs"]] == [
        (earlier["id"], "done")
    ]
    # Each change exactly once, numbered on from the snapshot without a gap.
    assert [seq for _, seq, _ in received] == list(
        range(snapshot_id + 1, snapshot_id + 1 + len(received))
    )
    assert [(received[0][0], received[0][2]["job"]["id"])] == [("job", job["id"])]
    for position in range(4):
        history = [
            (data["video"]["status"], data["video"]["progress"])
            for kind, _, data in received
            if kind == "video" and data["position"] == position
        ]
        assert history == [
            ("downloading", 0),
            ("downloading", 50),
            ("downloading", 100),
            ("downloaded", None),
            ("transcribing", None),
            ("done", None),
        ]


def test_a_client_that_connects_mid_job_starts_from_its_current_state(live: Harness) -> None:
    playlist = live.video_source.add_playlist("PL123", "Course", PLAYLIST[:2])
    gate = live.video_source.hold(PLAYLIST[1][0])
    job = live.start(playlist.url)
    live.wait_for(lambda: live.statuses(job) == ["done", "downloading"], "the first video")

    with live.client.stream("GET", "/api/events") as response:
        events = _events(response.iter_lines())
        _, _, snapshot = next(events)
        gate.open()
        _until_finished(events, snapshot, job["id"])

    [snapshot_job] = snapshot["jobs"]
    assert [(v["status"], v["progress"]) for v in snapshot_job["videos"]] == [
        ("done", None),
        ("downloading", 25),
    ]


def test_open_streams_end_as_soon_as_the_server_stops(live: Harness) -> None:
    with live.client.stream("GET", "/api/events") as response:
        events = _events(response.iter_lines())
        assert next(events)[0] == "snapshot"
        started = time.monotonic()

        live.stop_server()

        assert list(events) == []
    # Rather than after the server's grace period for open requests.
    assert time.monotonic() - started < GRACE_PERIOD / 2
