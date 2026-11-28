"""App factory: wires the modules and adapters behind a thin HTTP API."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from youtube_transcript_manager.adapters import Adapters
from youtube_transcript_manager.settings import (
    DEFAULT_LIBRARY_ROOT,
    InvalidSettingsError,
    Settings,
    SettingsStore,
)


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
    app.state.adapters = adapters

    @app.exception_handler(InvalidSettingsError)
    async def invalid_settings(_: Request, exc: InvalidSettingsError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc), "fields": exc.fields})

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
