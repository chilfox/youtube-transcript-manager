"""With "use YouTube subtitles" on, a Subtitle track in the video's own language becomes its
Transcript instead of the speech model's recognition."""

from __future__ import annotations

import json

from tests.conftest import Harness, visible_files
from youtube_transcript_manager.adapters import SubtitleTrack

UPLOADED_VTT = """WEBVTT
Kind: captions
Language: en

00:00:01.000 --> 00:00:03.500
Hello &amp; welcome

NOTE the next cue is styled

intro
00:00:03.500 --> 00:00:06.000 align:start position:0%
to the <i>first</i>
lecture
"""

# How YouTube serves an auto-generated track: words timed inline, each cue repeating the
# line before it, a 10 ms cue in between showing only that line, and lines of one space (\\x20).
AUTOMATIC_VTT = """WEBVTT
Kind: captions
Language: en

00:00:00.160 --> 00:00:02.270 align:start position:0%
\x20
hello<00:00:00.480><c> everyone</c>

00:00:02.270 --> 00:00:02.280 align:start position:0%
hello everyone
\x20

00:00:02.280 --> 00:00:04.990 align:start position:0%
hello everyone
today<00:00:02.800><c> we</c><00:00:03.100><c> talk</c>

00:00:04.990 --> 00:00:05.000 align:start position:0%
today we talk
\x20
"""


def _vtt(text: str) -> str:
    return f"WEBVTT\n\n00:00:00.000 --> 00:00:02.000\n{text}\n"


def _cue_text(harness: Harness, file: str = "Lecture.srt") -> str:
    return (harness.singles / file).read_text(encoding="utf-8").splitlines()[2]


def test_an_uploaded_track_in_the_videos_language_becomes_the_transcript(
    harness: Harness,
) -> None:
    video = harness.video_source.add_video(
        "aaaaaaaaaaa",
        "Lecture",
        language="en",
        subtitles={SubtitleTrack("en", automatic=False): UPLOADED_VTT},
    )

    harness.submit(video.url)

    assert (harness.singles / "Lecture.srt").read_text(encoding="utf-8") == (
        "1\n"
        "00:00:01,000 --> 00:00:03,500\n"
        "Hello & welcome\n"
        "\n"
        "2\n"
        "00:00:03,500 --> 00:00:06,000\n"
        "to the first lecture\n"
    )
    assert harness.transcriber.transcribed == []


def test_an_auto_generated_track_in_the_videos_language_becomes_the_transcript(
    harness: Harness,
) -> None:
    video = harness.video_source.add_video(
        "aaaaaaaaaaa",
        "Lecture",
        language="en-US",
        subtitles={SubtitleTrack("en", automatic=True): AUTOMATIC_VTT},
    )

    harness.submit(video.url)

    # Each spoken line appears once, for as long as YouTube shows it on its own.
    assert (harness.singles / "Lecture.srt").read_text(encoding="utf-8") == (
        "1\n"
        "00:00:00,160 --> 00:00:02,280\n"
        "hello everyone\n"
        "\n"
        "2\n"
        "00:00:02,280 --> 00:00:05,000\n"
        "today we talk\n"
    )
    assert harness.transcriber.transcribed == []


def test_a_video_of_unknown_language_is_matched_as_chinese(harness: Harness) -> None:
    video = harness.video_source.add_video(
        "aaaaaaaaaaa",
        "Lecture",
        language=None,
        subtitles={
            SubtitleTrack("en", automatic=False): _vtt("Hello everyone"),
            SubtitleTrack("zh-TW", automatic=True): _vtt("大家好"),
        },
    )

    harness.submit(video.url)

    assert _cue_text(harness) == "大家好"
    assert harness.transcriber.transcribed == []


def test_a_simplified_chinese_track_reads_as_taiwanese_traditional(harness: Harness) -> None:
    video = harness.video_source.add_video(
        "aaaaaaaaaaa",
        "Lecture",
        language="zh-CN",
        subtitles={
            SubtitleTrack("zh-Hans", automatic=False): _vtt("这个软件的内存和信息网络，鼠标")
        },
    )

    harness.submit(video.url)

    assert _cue_text(harness) == "這個軟體的記憶體和資訊網路，滑鼠"


def test_an_uploaded_track_is_preferred_to_an_auto_generated_one(harness: Harness) -> None:
    video = harness.video_source.add_video(
        "aaaaaaaaaaa",
        "Lecture",
        language="zh",
        subtitles={
            SubtitleTrack("zh-TW", automatic=True): _vtt("自動字幕"),
            SubtitleTrack("zh", automatic=False): _vtt("上傳字幕"),
        },
    )

    harness.submit(video.url)

    assert _cue_text(harness) == "上傳字幕"


def test_tracks_in_other_languages_are_ignored(harness: Harness) -> None:
    video = harness.video_source.add_video(
        "aaaaaaaaaaa",
        "Lecture",
        language="zh-TW",
        subtitles={
            SubtitleTrack("en", automatic=False): _vtt("Hello everyone"),
            SubtitleTrack("ja", automatic=True): _vtt("皆さん"),
        },
    )

    harness.submit(video.url)

    assert _cue_text(harness) == "大家好"  # what the fake speech model hears
    assert len(harness.transcriber.transcribed) == 1


def test_with_the_setting_off_the_speech_model_is_always_used(harness: Harness) -> None:
    harness.change_settings(use_youtube_subtitles=False)
    video = harness.video_source.add_video(
        "aaaaaaaaaaa",
        "Lecture",
        language="zh",
        subtitles={SubtitleTrack("zh", automatic=False): _vtt("上傳字幕")},
    )

    harness.submit(video.url)

    assert _cue_text(harness) == "大家好"
    [video_listed] = harness.videos("Singles")
    assert video_listed["transcript_source"] == "speech_model"


def test_a_track_that_cannot_be_fetched_falls_back_to_the_speech_model(
    harness: Harness,
) -> None:
    video = harness.video_source.add_video(
        "aaaaaaaaaaa",
        "Lecture",
        language="zh",
        subtitles={SubtitleTrack("zh", automatic=False): _vtt("上傳字幕")},
    )
    video.subtitle_failure = "HTTP Error 429: Too Many Requests"

    job = harness.submit(video.url)

    assert job["videos"][0]["status"] == "done"
    assert _cue_text(harness) == "大家好"


def test_the_metadata_and_dashboard_show_youtube_as_the_transcript_source(
    harness: Harness,
) -> None:
    video = harness.video_source.add_video(
        "aaaaaaaaaaa",
        "Lecture",
        language="zh",
        subtitles={SubtitleTrack("zh", automatic=True): _vtt("大家好")},
    )

    harness.submit(video.url)

    assert visible_files(harness.singles) == ["Lecture.mp4", "Lecture.srt"]
    metadata = json.loads((harness.singles / ".ytm-collection.json").read_text())
    assert metadata["videos"][0]["transcript_source"] == "youtube"
    [listed] = harness.videos("Singles")
    assert (listed["has_transcript"], listed["transcript_source"]) == (True, "youtube")


def test_resubmitting_a_video_without_a_transcript_can_use_its_youtube_track(
    harness: Harness,
) -> None:
    harness.transcriber.failure = "out of memory"
    harness.change_settings(use_youtube_subtitles=False)
    video = harness.video_source.add_video(
        "aaaaaaaaaaa",
        "Lecture",
        language="zh",
        subtitles={SubtitleTrack("zh", automatic=False): _vtt("上傳字幕")},
    )
    harness.submit(video.url)
    harness.change_settings(use_youtube_subtitles=True)

    job = harness.submit(video.url)

    assert job["videos"][0]["status"] == "done"
    assert _cue_text(harness) == "上傳字幕"
