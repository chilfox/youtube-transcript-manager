"""App factory: wires the modules and adapters behind a thin HTTP API."""

from __future__ import annotations

import asyncio
import dataclasses
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import Body, FastAPI, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, ConfigDict

from youtube_transcript_manager.adapters import Adapters
from youtube_transcript_manager.job_board import Change, Job, Snapshot
from youtube_transcript_manager.jobs import (
    Jobs,
    NotRetryableError,
    Submitted,
    UnresolvedSubmissionError,
    UnsupportedSubmissionError,
)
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


@dataclass(frozen=True)
class SubmittedJob(Job):
    """A submission's Job. `notice` is set when the URL's Job was already active, so it
    was returned rather than a new one started."""

    notice: str | None = None

    @classmethod
    def of(cls, submitted: Submitted) -> SubmittedJob:
        job = submitted.job
        values = {f.name: getattr(job, f.name) for f in dataclasses.fields(job)}
        return cls(**values, notice=submitted.notice)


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
    library = Library(lambda: Path(store.get().library_root))
    jobs = Jobs(library, adapters.video_source, store.get, adapters.transcription_worker)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        jobs.start()
        yield
        stop(app)

    app = FastAPI(title="YouTube Transcript Manager", lifespan=lifespan)
    app.state.jobs = jobs

    @app.exception_handler(InvalidSettingsError)
    async def invalid_settings(_: Request, exc: InvalidSettingsError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc), "fields": exc.fields})

    @app.exception_handler(UnsupportedSubmissionError)
    async def unsupported(_: Request, exc: UnsupportedSubmissionError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(UnresolvedSubmissionError)
    async def unresolved(_: Request, exc: UnresolvedSubmissionError) -> JSONResponse:
        # A temporary failure is the server's to recover from, not a bad URL.
        status = 503 if exc.kind == "temporary" else 422
        return JSONResponse(status_code=status, content={"detail": str(exc), "failure": exc.kind})

    @app.exception_handler(NotRetryableError)
    async def not_retryable(_: Request, exc: NotRetryableError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(NotFoundError)
    async def not_found(_: Request, exc: NotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.post("/api/jobs")
    def submit(submission: Submission) -> SubmittedJob:
        return SubmittedJob.of(jobs.submit(submission.url))

    @app.get("/api/jobs")
    def list_jobs() -> list[Job]:
        return jobs.board.jobs()

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: int) -> Job:
        job = jobs.board.job(job_id)
        if job is None:
            raise NotFoundError(f"No Job {job_id}")
        return job

    @app.post("/api/jobs/{job_id}/videos/{position}/retry")
    def retry_video(job_id: int, position: int) -> Job:
        """Work on a failed video of a Job again; `position` is its 0-based place in it."""
        return jobs.retry(job_id, position)

    @app.get("/api/events", response_class=EventSourceResponse)
    async def job_events() -> AsyncIterator[ServerSentEvent]:
        """Every Job as a `snapshot` event, then each change to them as a `job` (a new Job)
        or `video` (a video's new state) event, in order. Event ids count the changes: the
        snapshot's is the last change it includes."""
        loop = asyncio.get_running_loop()
        changes: asyncio.Queue[Change | None] = asyncio.Queue()
        snapshot, unsubscribe = jobs.board.subscribe(
            lambda change: loop.call_soon_threadsafe(changes.put_nowait, change)
        )
        try:
            yield _event(snapshot)
            while (change := await changes.get()) is not None:
                yield _event(change)
        finally:
            unsubscribe()

    @app.get("/api/collections")
    def list_collections() -> list[CollectionSummary]:
        return library.collections()

    @app.post("/api/collections/{collection}/update")
    def update_collection(collection: str) -> SubmittedJob:
        return SubmittedJob.of(jobs.update(collection))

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
        settings = store.update(submitted)
        jobs.settings_changed()
        return settings

    if static_dir is not None:
        _serve_dashboard(app, static_dir)

    return app


def stop(app: FastAPI) -> None:
    """Stop the tool: start no more work, stop the transcription workers and end every
    open Job stream (`/api/events`). The app's lifespan does this when the server stops.
    A server that waits for open requests before it ends the lifespan, as uvicorn does,
    must call it as soon as it is asked to stop: Job streams never end by themselves.
    Calling it again does nothing."""
    jobs: Jobs = app.state.jobs
    jobs.close()


def _event(item: Snapshot | Change) -> ServerSentEvent:
    return ServerSentEvent(event=item.event, id=str(item.seq), data=jsonable_encoder(item))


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
