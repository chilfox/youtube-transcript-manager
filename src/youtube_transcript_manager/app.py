"""App factory: wires the modules and adapters behind a thin HTTP API."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import Body, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict

from youtube_transcript_manager.adapters import Adapters
from youtube_transcript_manager.jobs import Job, Jobs, UnsupportedSubmissionError
from youtube_transcript_manager.library import (
    CollectionSummary,
    Library,
    NotFoundError,
    TranscriptSource,
)
from youtube_transcript_manager.settings import (
    DEFAULT_LIBRARY_ROOT,
    InvalidSettingsError,
    Settings,
    SettingsStore,
)


class Submission(BaseModel):
    url: str


class VideoOut(BaseModel):
    """A listed video: `LibraryVideo` without its filesystem path, which never leaves the
    server."""

    model_config = ConfigDict(from_attributes=True)

    # Identifies the video within its Collection (it is the file name).
    file: str
    # The YouTube id when known, for correlating with Jobs.
    video_id: str | None
    title: str
    url: str | None
    index: int | None
    added_at: datetime
    has_transcript: bool
    transcript_source: TranscriptSource | None


def create_app(
    *,
    settings_path: Path,
    adapters: Adapters,
    default_library_root: Path = DEFAULT_LIBRARY_ROOT,
    static_dir: Path | None = None,
) -> FastAPI:
    """Build the tool's server.

    `settings_path` is the settings document; the library root lives in it (falling back
    to `default_library_root`). `adapters` are the outside-world boundary, faked in tests.
    `static_dir`, when given, is the built dashboard served at `/`.
    """
    store = SettingsStore(settings_path, default_library_root=default_library_root)
    app = FastAPI(title="YouTube Transcript Manager")
    library = Library(lambda: Path(store.get().library_root))
    jobs = Jobs(library, adapters.video_source, store.get, adapters.transcriber_factory)

    @app.exception_handler(InvalidSettingsError)
    async def invalid_settings(_: Request, exc: InvalidSettingsError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc), "fields": exc.fields})

    @app.exception_handler(UnsupportedSubmissionError)
    async def unsupported(_: Request, exc: UnsupportedSubmissionError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(NotFoundError)
    async def not_found(_: Request, exc: NotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.post("/api/jobs")
    def submit(submission: Submission) -> Job:
        return jobs.submit(submission.url.strip())

    @app.get("/api/collections")
    def list_collections() -> list[CollectionSummary]:
        return library.collections()

    @app.post("/api/collections/{collection}/update")
    def update_collection(collection: str) -> Job:
        return jobs.update(collection)

    @app.get("/api/collections/{collection}/videos")
    def list_videos(collection: str) -> list[VideoOut]:
        return [VideoOut.model_validate(v) for v in library.collection(collection).videos()]

    @app.post("/api/collections/{collection}/videos/{file}/open", status_code=204)
    def open_video(collection: str, file: str) -> Response:
        # The path comes from the library listing, never from the client.
        adapters.opener.open(library.collection(collection).video(file).path)
        return Response(status_code=204)

    @app.get("/api/settings")
    def get_settings() -> Settings:
        return store.get()

    @app.put("/api/settings")
    def update_settings(submitted: Annotated[dict[str, Any], Body()]) -> Settings:
        return store.update(submitted)

    if static_dir is not None:
        _serve_dashboard(app, static_dir)

    return app


def _serve_dashboard(app: FastAPI, static_dir: Path) -> None:
    """Serve the built single-page dashboard. Must be registered after the API routes."""
    root = static_dir.resolve()
    index = root / "index.html"

    @app.get("/{path:path}", include_in_schema=False)
    def dashboard(path: str) -> FileResponse:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404)
        candidate = (root / path).resolve()
        if path and candidate.is_relative_to(root) and candidate.is_file():
            return FileResponse(candidate)
        # Client-side routes (e.g. /settings) are handled by the dashboard itself.
        return FileResponse(index)
