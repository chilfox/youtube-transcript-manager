from __future__ import annotations

from pathlib import Path

import pytest

from tests.conftest import Harness

INDEX = "<!doctype html><title>dashboard</title>"


@pytest.fixture
def dashboard(harness: Harness, tmp_path: Path) -> Harness:
    static = tmp_path / "dist"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text(INDEX)
    (static / "assets" / "app.js").write_text("console.log('app')")
    harness.static_dir = static
    return harness


def test_the_dashboard_is_served_at_the_root(dashboard: Harness) -> None:
    response = dashboard.client.get("/")

    assert response.status_code == 200
    assert response.text == INDEX


def test_built_assets_are_served(dashboard: Harness) -> None:
    response = dashboard.client.get("/assets/app.js")

    assert response.status_code == 200
    assert response.text == "console.log('app')"


def test_dashboard_routes_fall_back_to_the_dashboard(dashboard: Harness) -> None:
    response = dashboard.client.get("/settings")

    assert response.status_code == 200
    assert response.text == INDEX


def test_unknown_api_paths_are_not_answered_with_the_dashboard(dashboard: Harness) -> None:
    response = dashboard.client.get("/api/nothing-here")

    assert response.status_code == 404
