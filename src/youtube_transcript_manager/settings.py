"""Settings store: loads and saves the settings document, applies defaults, and
validates updates into readable messages."""

from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError

DEFAULT_LIBRARY_ROOT = Path.home() / "Movies" / "YouTube Transcript Manager"


def _absolute_folder(value: str) -> str:
    path = Path(value).expanduser()
    if not value or not path.is_absolute():
        raise ValueError("not absolute")
    return str(path)


PositiveCount = Annotated[int, Field(gt=0)]


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    library_root: Annotated[str, AfterValidator(_absolute_folder)]
    max_resolution: Literal[480, 720, 1080]
    use_youtube_subtitles: bool
    concurrent_downloads: PositiveCount
    connections_per_video: PositiveCount
    transcription_workers: PositiveCount


_DEFAULTS: dict[str, Any] = {
    "max_resolution": 720,
    "use_youtube_subtitles": True,
    "concurrent_downloads": 3,
    "connections_per_video": 4,
    "transcription_workers": 1,
}

_RULES: dict[str, str] = {
    "library_root": "must be an absolute folder path",
    "max_resolution": "must be one of 480, 720, 1080",
    "use_youtube_subtitles": "must be true or false",
    "concurrent_downloads": "must be a positive whole number",
    "connections_per_video": "must be a positive whole number",
    "transcription_workers": "must be a positive whole number",
}


class InvalidSettingsError(Exception):
    """Submitted settings break a rule. `fields` maps each offending field to a message
    meant for the user; `str()` joins them into one sentence."""

    def __init__(self, fields: dict[str, str]) -> None:
        self.fields = fields
        super().__init__(_join(fields))


class SettingsDocumentError(Exception):
    """The settings document on disk cannot be read as settings."""


def _problems(error: ValidationError) -> dict[str, str]:
    problems: dict[str, str] = {}
    for item in error.errors():
        field = ".".join(str(part) for part in item["loc"]) or "settings"
        if item["type"] == "missing":
            rule = "is required"
        elif item["type"] == "extra_forbidden":
            rule = "is not a known setting"
        else:
            rule = _RULES.get(field, item["msg"])
        problems.setdefault(field, rule)
    return problems


def _join(problems: dict[str, str]) -> str:
    return "; ".join(f"{field}: {rule}" for field, rule in problems.items())


class SettingsStore:
    """Owns the settings document. A missing document, or missing fields in it, take
    defaults; updates are validated whole and saved atomically."""

    def __init__(self, path: Path, default_library_root: Path = DEFAULT_LIBRARY_ROOT) -> None:
        self._path = path
        self._defaults = {**_DEFAULTS, "library_root": str(default_library_root)}
        self._lock = threading.Lock()
        self._current = self._load()

    def get(self) -> Settings:
        return self._current

    def update(self, submitted: object) -> Settings:
        """Replace all settings. Raises InvalidSettingsError, leaving settings unchanged."""
        try:
            settings = Settings.model_validate(submitted)
        except ValidationError as exc:
            raise InvalidSettingsError(_problems(exc)) from exc
        with self._lock:
            self._write(settings)
            self._current = settings
        return settings

    def _load(self) -> Settings:
        stored: dict[str, Any] = {}
        if self._path.exists():
            try:
                loaded = json.loads(self._path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise SettingsDocumentError(f"Cannot read {self._path}: {exc}") from exc
            if not isinstance(loaded, dict):
                raise SettingsDocumentError(f"{self._path} must contain a JSON object")
            stored = loaded
        try:
            return Settings.model_validate({**self._defaults, **stored})
        except ValidationError as exc:
            raise SettingsDocumentError(
                f"Invalid settings in {self._path}: {_join(_problems(exc))}"
            ) from exc

    def _write(self, settings: Settings) -> None:
        # Write a sibling temp file and rename it, so a crash never leaves half a document.
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self._path.parent, prefix=".settings-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(settings.model_dump(mode="json"), f, indent=2, ensure_ascii=False)
                f.write("\n")
            Path(tmp).replace(self._path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
