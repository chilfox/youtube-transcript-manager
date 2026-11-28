"""Browser smoke test: the built dashboard against the backend with fake adapters.

Needs the dashboard built (`pnpm --dir frontend build`) and Playwright's Chromium
(`uv run playwright install chromium`).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests.conftest import Harness

DIST = Path(__file__).resolve().parents[1] / "frontend" / "dist"

pytestmark = pytest.mark.skipif(
    not (DIST / "index.html").is_file(),
    reason="the dashboard is not built; run `pnpm --dir frontend build`",
)


@pytest.fixture
def dashboard(live: Harness) -> Harness:
    live.static_dir = DIST
    return live


def test_a_submitted_video_shows_its_progress_and_then_appears_in_its_collection(
    dashboard: Harness, page: Page
) -> None:
    video = dashboard.video_source.add_video("aaaaaaaaaaa", "機器學習 第一講")
    gate = dashboard.video_source.hold(video.id)
    video.held_at = 0.4
    page.goto(dashboard.base_url)

    page.get_by_label("YouTube URL").fill(video.url)
    page.get_by_role("button", name="Download").click()

    jobs = page.get_by_role("list", name="Jobs")
    row = jobs.get_by_role("listitem").filter(has_text="機器學習 第一講").first
    expect(row.get_by_role("progressbar", name="Downloading 40%")).to_be_visible()
    expect(row.get_by_text("40%")).to_be_visible()

    gate.open()

    expect(row.get_by_text("Done")).to_be_visible()
    singles = page.get_by_role("link", name=re.compile(r"^Singles\s*1 video"))
    expect(singles).to_be_visible()
    singles.click()
    expect(page.get_by_role("button", name=re.compile("機器學習 第一講"))).to_be_visible()
