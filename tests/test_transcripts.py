"""Every downloaded video gets a Transcript: a same-named `.srt` next to it, recognised by
the speech model and converted to Traditional Chinese with Taiwanese phrasing."""

from __future__ import annotations

import errno
import os

import pytest

from tests.conftest import Harness, visible_files
from youtube_transcript_manager.adapters import Segment


def test_a_downloaded_video_gets_a_same_named_srt_next_to_it(harness: Harness) -> None:
    harness.transcriber.segments = [
        Segment(0.0, 2.5, "大家好"),
        Segment(2.5, 6.04, "今天講 gradient descent"),
    ]

    harness.download("aaaaaaaaaaa", "Lecture: 1")

    assert visible_files(harness.singles) == ["Lecture： 1.mp4", "Lecture： 1.srt"]
    assert (harness.singles / "Lecture： 1.srt").read_text(encoding="utf-8") == (
        "1\n"
        "00:00:00,000 --> 00:00:02,500\n"
        "大家好\n"
        "\n"
        "2\n"
        "00:00:02,500 --> 00:00:06,040\n"
        "今天講 gradient descent\n"
    )


def test_simplified_chinese_from_the_speech_model_reads_as_taiwanese_traditional(
    harness: Harness,
) -> None:
    harness.transcriber.segments = [
        Segment(0.0, 3.0, "这个软件的内存和信息网络，鼠标 视频 程序 优化")
    ]

    harness.download("aaaaaaaaaaa", "Lecture")

    srt = (harness.singles / "Lecture.srt").read_text(encoding="utf-8")
    assert srt.splitlines()[2] == "這個軟體的記憶體和資訊網路，滑鼠 影片 程式 最佳化"


def test_cues_stay_valid_subtitles_whatever_the_speech_model_returns(harness: Harness) -> None:
    harness.transcriber.segments = [
        Segment(0.0, 1.0, "  "),
        Segment(1.0, 4.2, " 第一行\n\n第二行 "),
        Segment(4.2, 4.2, "(掌聲)"),
        Segment(3725.5, 3729.0049, "最後"),
    ]

    harness.download("aaaaaaaaaaa", "Lecture")

    # Silence is dropped and numbering stays continuous; a blank line inside a cue would
    # end it early, so cue text is one line; a cue is never shorter than it can be read.
    assert (harness.singles / "Lecture.srt").read_text(encoding="utf-8") == (
        "1\n"
        "00:00:01,000 --> 00:00:04,200\n"
        "第一行 第二行\n"
        "\n"
        "2\n"
        "00:00:04,200 --> 00:00:05,200\n"
        "(掌聲)\n"
        "\n"
        "3\n"
        "01:02:05,500 --> 01:02:09,005\n"
        "最後\n"
    )


def test_the_dashboard_shows_the_transcript_and_its_source(harness: Harness) -> None:
    harness.transcriber.segments = [Segment(0.0, 2.0, "大家好")]

    harness.download("aaaaaaaaaaa", "Lecture")

    [video] = harness.videos("Singles")
    assert (video["has_transcript"], video["transcript_source"]) == (True, "speech_model")


def test_a_failed_transcription_keeps_the_video_and_reports_why(harness: Harness) -> None:
    harness.transcriber.failure = "ffmpeg could not read the audio"

    job = harness.download("aaaaaaaaaaa", "Lecture")

    [result] = job["videos"]
    assert (result["status"], result["file"]) == ("failed", "Lecture.mp4")
    assert "ffmpeg could not read the audio" in result["error"]
    assert visible_files(harness.singles) == ["Lecture.mp4"]
    [video] = harness.videos("Singles")
    assert (video["has_transcript"], video["transcript_source"]) == (False, None)


def test_resubmitting_a_video_without_a_transcript_transcribes_it_again(
    harness: Harness,
) -> None:
    harness.transcriber.failure = "out of memory"
    harness.download("aaaaaaaaaaa", "Lecture")
    harness.transcriber.failure = None

    job = harness.download("aaaaaaaaaaa", "Lecture")

    assert job["videos"][0]["status"] == "done"
    assert visible_files(harness.singles) == ["Lecture.mp4", "Lecture.srt"]


def test_resubmitting_a_video_that_has_a_transcript_does_not_transcribe_it_again(
    harness: Harness,
) -> None:
    harness.download("aaaaaaaaaaa", "Lecture")
    harness.transcriber.transcribed.clear()

    harness.download("aaaaaaaaaaa", "Lecture")

    assert harness.transcriber.transcribed == []


def test_an_interrupted_transcript_write_leaves_no_transcript_behind(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    def disk_full(fd: int) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    # The disk fills up once the speech model is done, while the Transcript is written.
    harness.transcriber.after = lambda: monkeypatch.setattr(os, "fsync", disk_full)

    job = harness.download("aaaaaaaaaaa", "Lecture")

    assert job["videos"][0]["status"] == "failed"
    assert "No space left on device" in job["videos"][0]["error"]
    assert sorted(p.name for p in harness.singles.iterdir()) == [
        ".ytm-collection.json",
        "Lecture.mp4",
    ]
    [video] = harness.videos("Singles")
    assert video["has_transcript"] is False
