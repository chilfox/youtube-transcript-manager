"""The `ytm` console command: start the server on localhost and open the dashboard."""

from __future__ import annotations

import argparse
import sys
import threading
import time
import webbrowser
from pathlib import Path

import uvicorn

from youtube_transcript_manager.adapters import Adapters, MacOpener, Segment, VideoSource
from youtube_transcript_manager.app import create_app
from youtube_transcript_manager.settings import SettingsDocumentError

HOST = "127.0.0.1"
PORT = 8765
SETTINGS_FILENAME = "settings.json"


class _PendingVideoSource(VideoSource):
    """Placeholder until the yt-dlp Video source lands."""


class _PendingTranscriber:
    """Placeholder until the mlx-whisper Transcriber lands."""

    def transcribe(self, media: Path) -> list[Segment]:
        raise NotImplementedError("local transcription is not available yet")


def production_adapters() -> Adapters:
    return Adapters(
        video_source=_PendingVideoSource(),
        transcriber_factory=_PendingTranscriber,
        opener=MacOpener(),
    )


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="ytm", description="Start the YouTube Transcript Manager dashboard."
    )
    parser.add_argument(
        "--project-dir",
        type=Path,
        default=Path.cwd(),
        help="folder holding settings.json and frontend/dist (default: current folder)",
    )
    parser.add_argument(
        "--no-browser", action="store_true", help="do not open the dashboard in a browser"
    )
    return parser.parse_args(argv)


def _open_browser_when_ready(server: uvicorn.Server, url: str) -> None:
    def wait_then_open() -> None:
        while not server.started:
            if server.should_exit:
                return
            time.sleep(0.05)
        webbrowser.open(url)

    threading.Thread(target=wait_then_open, daemon=True).start()


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    project_dir: Path = args.project_dir.resolve()
    static_dir = project_dir / "frontend" / "dist"
    if not (static_dir / "index.html").is_file():
        sys.exit(
            f"The dashboard is not built ({static_dir} is missing).\n"
            "Build it with: pnpm --dir frontend install && pnpm --dir frontend build"
        )

    try:
        app = create_app(
            settings_path=project_dir / SETTINGS_FILENAME,
            adapters=production_adapters(),
            static_dir=static_dir,
        )
    except SettingsDocumentError as exc:
        sys.exit(str(exc))

    server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=PORT))
    url = f"http://{HOST}:{PORT}/"
    if not args.no_browser:
        _open_browser_when_ready(server, url)
    print(f"YouTube Transcript Manager running at {url}")
    server.run()
