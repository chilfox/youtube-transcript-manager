from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.conftest import Harness
from youtube_transcript_manager.settings import SettingsDocumentError


def test_first_launch_returns_default_settings(harness: Harness, client: TestClient) -> None:
    response = client.get("/api/settings")

    assert response.status_code == 200
    assert response.json() == {
        "library_root": str(harness.default_library_root),
        "max_resolution": 720,
        "use_youtube_subtitles": True,
        "concurrent_downloads": 3,
        "connections_per_video": 4,
        "transcription_workers": 1,
    }


def _custom_settings(harness: Harness) -> dict[str, object]:
    return {
        "library_root": str(harness.project_dir.parent / "elsewhere"),
        "max_resolution": 1080,
        "use_youtube_subtitles": False,
        "concurrent_downloads": 5,
        "connections_per_video": 8,
        "transcription_workers": 2,
    }


def test_updated_settings_are_returned_and_persist_across_restarts(
    harness: Harness, client: TestClient
) -> None:
    custom = _custom_settings(harness)

    response = client.put("/api/settings", json=custom)

    assert response.status_code == 200
    assert response.json() == custom
    assert client.get("/api/settings").json() == custom

    restarted = harness.restart()
    assert restarted.get("/api/settings").json() == custom


def test_settings_document_is_saved_in_the_project_folder(
    harness: Harness, client: TestClient
) -> None:
    custom = _custom_settings(harness)

    client.put("/api/settings", json=custom)

    assert json.loads(harness.settings_path.read_text()) == custom


@pytest.mark.parametrize(
    ("field", "value", "expected_message"),
    [
        ("max_resolution", 900, "max_resolution: must be one of 480, 720, 1080"),
        ("max_resolution", "720", "max_resolution: must be one of 480, 720, 1080"),
        ("concurrent_downloads", 0, "concurrent_downloads: must be a positive whole number"),
        ("connections_per_video", -1, "connections_per_video: must be a positive whole number"),
        ("transcription_workers", 0, "transcription_workers: must be a positive whole number"),
        ("transcription_workers", 1.5, "transcription_workers: must be a positive whole number"),
        ("use_youtube_subtitles", "yes", "use_youtube_subtitles: must be true or false"),
        ("library_root", "", "library_root: must be an absolute folder path"),
        ("library_root", "relative/videos", "library_root: must be an absolute folder path"),
    ],
)
def test_invalid_settings_are_rejected_with_a_clear_message_and_not_saved(
    harness: Harness, client: TestClient, field: str, value: object, expected_message: str
) -> None:
    before = client.get("/api/settings").json()

    response = client.put("/api/settings", json={**before, field: value})

    assert response.status_code == 422
    assert response.json()["detail"] == expected_message
    assert client.get("/api/settings").json() == before
    assert not harness.settings_path.exists()


def test_every_invalid_field_is_reported_so_the_form_can_mark_it(client: TestClient) -> None:
    settings = client.get("/api/settings").json()

    response = client.put(
        "/api/settings", json={**settings, "max_resolution": 360, "concurrent_downloads": 0}
    )

    assert response.status_code == 422
    assert response.json() == {
        "detail": "max_resolution: must be one of 480, 720, 1080; "
        "concurrent_downloads: must be a positive whole number",
        "fields": {
            "max_resolution": "must be one of 480, 720, 1080",
            "concurrent_downloads": "must be a positive whole number",
        },
    }


def test_a_missing_field_is_rejected(client: TestClient) -> None:
    settings = client.get("/api/settings").json()
    del settings["max_resolution"]

    response = client.put("/api/settings", json=settings)

    assert response.status_code == 422
    assert response.json()["detail"] == "max_resolution: is required"


def test_settings_missing_from_the_document_take_defaults(harness: Harness) -> None:
    harness.settings_path.write_text(json.dumps({"max_resolution": 480}))

    response = harness.client.get("/api/settings")

    assert response.json() == {
        "library_root": str(harness.default_library_root),
        "max_resolution": 480,
        "use_youtube_subtitles": True,
        "concurrent_downloads": 3,
        "connections_per_video": 4,
        "transcription_workers": 1,
    }


def test_an_unreadable_settings_document_stops_startup_with_a_clear_message(
    harness: Harness,
) -> None:
    harness.settings_path.write_text(json.dumps({"max_resolution": 999}))

    with pytest.raises(SettingsDocumentError, match="max_resolution: must be one of"):
        harness.client.get("/api/settings")


def test_library_root_with_tilde_is_expanded_to_the_home_folder(client: TestClient) -> None:
    settings = client.get("/api/settings").json()

    response = client.put("/api/settings", json={**settings, "library_root": "~/Lectures"})

    assert response.status_code == 200
    assert response.json()["library_root"] == str(Path.home() / "Lectures")
