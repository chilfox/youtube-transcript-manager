"""The `ytm` console command: start the server on localhost and open the dashboard."""

from __future__ import annotations

import argparse
import sys
import threading
import time
import webbrowser
from pathlib import Path
from types import FrameType
from typing import Any

import uvicorn
from fastapi import FastAPI

from youtube_transcript_manager.adapters import Adapters, MacOpener
from youtube_transcript_manager.app import create_app, stop
from youtube_transcript_manager.settings import SettingsDocumentError
from youtube_transcript_manager.speech import BreezeTranscriber
from youtube_transcript_manager.transcription_workers import ProcessWorker
from youtube_transcript_manager.youtube import YtDlpVideoSource

HOST = "127.0.0.1"
PORT = 8765
SETTINGS_FILENAME = "settings.json"
# Seconds a stopping server waits for open requests.
SHUTDOWN_GRACE = 2


def production_adapters() -> Adapters:
    return Adapters(
        video_source=YtDlpVideoSource(),
        # Each worker is a process of its own that loads the model once (see
        # transcription_workers), so the server never decodes speech itself.
        transcription_worker=lambda: ProcessWorker(BreezeTranscriber),
        opener=MacOpener(),
    )


class Server(uvicorn.Server):
    """A uvicorn server for the tool's app that stops the tool as soon as it is asked to
    stop (see `app.stop`), rather than when its open Job streams have ended: they never
    end by themselves, so uvicorn would wait for them until its grace period ran out."""

    def __init__(self, app: FastAPI, **config: Any) -> None:
        super().__init__(uvicorn.Config(app, **config))
        self._app = app

    def handle_exit(self, sig: int, frame: FrameType | None) -> None:
        # On a thread of its own: the signal handler may have interrupted code that holds
        # a lock stopping needs.
        threading.Thread(target=stop, args=(self._app,), daemon=True).start()
        super().handle_exit(sig, frame)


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

    server = Server(app, host=HOST, port=PORT, timeout_graceful_shutdown=SHUTDOWN_GRACE)
    url = f"http://{HOST}:{PORT}/"
    if not args.no_browser:
        _open_browser_when_ready(server, url)
    print(f"YouTube Transcript Manager running at {url}")
    server.run()
