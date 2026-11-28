"""Opt-in checks that the yt-dlp Video source works against real YouTube.

Run with `uv run pytest --integration`. YouTube rate-limits rapid requests with a bot
check, so this makes as few requests as it can: one resolve and one download.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from youtube_transcript_manager.adapters import DownloadOptions, SingleVideo
from youtube_transcript_manager.youtube import YtDlpVideoSource

pytestmark = pytest.mark.integration

# "Me at the zoo": 19 seconds, public, with uploaded subtitles in many languages.
VIDEO_ID = "jNQXAC9IVRw"


def _codecs(file: Path) -> list[str]:
    ffprobe = shutil.which("ffprobe")
    assert ffprobe is not None, "ffprobe is needed to check the downloaded codecs"
    probe = subprocess.run(
        [ffprobe, "-v", "error", "-show_streams", "-of", "json", str(file)],
        capture_output=True,
        check=True,
        text=True,
    )
    return sorted(s["codec_name"] for s in json.loads(probe.stdout)["streams"])


def test_the_real_video_source_resolves_and_downloads_a_short_video(tmp_path: Path) -> None:
    source = YtDlpVideoSource()
    url = f"https://www.youtube.com/watch?v={VIDEO_ID}"

    resolved = source.resolve(url)
    progress: list[float] = []
    downloaded = source.download(
        VIDEO_ID, tmp_path, DownloadOptions(max_height=480, connections=2), progress.append
    )

    assert isinstance(resolved, SingleVideo)
    assert resolved.video.id == VIDEO_ID
    assert resolved.video.title == "Me at the zoo"
    assert downloaded.file.parent == tmp_path
    assert downloaded.file.suffix == ".mp4"
    assert _codecs(downloaded.file) == ["aac", "h264"]
    assert progress and progress[-1] == 1.0
    assert progress == sorted(progress)
    assert downloaded.details.id == VIDEO_ID
    assert any(not track.automatic for track in downloaded.details.subtitle_tracks)
