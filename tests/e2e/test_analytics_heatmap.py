"""E2E: Year at a glance heatmap — the grid under the month labels.

Each column of the heatmap is a calendar week *within its own month* (see
app.js:heatmapCells). The week numbers that used to sit under the month labels are gone: the grid
is seven day rows and one row of month labels, and the day cells did not move for it.
"""

from __future__ import annotations

import httpx
import pytest

pytestmark = pytest.mark.e2e

YEAR = 2026


def _seed(base_url: str, entries: list[dict]) -> None:
    with httpx.Client(base_url=base_url) as c:
        for body in entries:
            r = c.post("/api/entries", json=body)
            assert r.status_code == 201, f"seed failed: {r.text}"


def _wipe(base_url: str) -> None:
    with httpx.Client(base_url=base_url) as c:
        c.delete("/api/data")


class TestHeatmapGrid:
    @pytest.fixture(autouse=True)
    def _clean(self, base_url):
        _wipe(base_url)
        yield
        _wipe(base_url)

    def _open(self, page, base_url: str) -> None:
        _seed(
            base_url,
            [
                {
                    "date": f"{YEAR}-01-05",
                    "day_type": "work",
                    "start_time": "09:00",
                    "end_time": "17:00",
                    "breaks": [{"break_minutes": 60}],
                }
            ],
        )
        page.goto(f"{base_url}/#year")
        page.wait_for_load_state("networkidle")
        page.wait_for_selector(".hm-cell", timeout=5000)
        # the year stepper in the page head: step until it shows YEAR
        for _ in range(10):
            shown = int(page.locator(".page-head .year-step-v").inner_text())
            if shown == YEAR:
                break
            arrow = "Previous year" if shown > YEAR else "Next year"
            page.locator(f".page-head button[aria-label='{arrow}']").click()
            page.wait_for_function(
                "s => document.querySelector('.page-head .year-step-v').innerText !== s",
                arg=str(shown),
            )

    def test_there_are_no_week_numbers_and_every_day_is_still_drawn(self, page, base_url):
        self._open(page, base_url)
        assert page.locator(".an-glance .hm-week-label").count() == 0
        assert page.locator(".an-glance .hm-month-label").count() == 12
        assert page.locator(".an-glance .hm-cell").count() == 365

    def test_the_grid_is_seven_day_rows_and_the_month_row(self, page, base_url):
        self._open(page, base_url)
        rows = page.locator(".an-glance .heatmap").evaluate(
            "el => getComputedStyle(el).gridTemplateRows.split(' ').length"
        )
        assert rows == 8, rows

    def test_a_day_cell_is_13px_square(self, page, base_url):
        self._open(page, base_url)
        cell = page.locator(".an-glance .hm-cell").first
        assert cell.evaluate("el => getComputedStyle(el).height") == "13px"
        assert cell.evaluate("el => getComputedStyle(el).width") == "13px"

    def test_the_cells_do_not_move_for_the_missing_row(self, page, base_url):
        """The month labels sit right under the last day row, and a click lands on its day."""
        self._open(page, base_url)
        got = page.evaluate(
            """() => {
              const q = s => document.querySelector('.an-glance ' + s).getBoundingClientRect();
              const first = q('.hm-cell[data-date="2026-01-05"]');
              const label = q('.hm-month-label');
              const last = [...document.querySelectorAll('.an-glance .hm-cell')]
                .reduce((a, c) => Math.max(a, c.getBoundingClientRect().bottom), 0);
              return { first: [first.width, first.height], gap: label.top - last };
            }"""
        )
        assert got["first"] == [13, 13], got
        assert 0 <= got["gap"] <= 8, got  # the label row follows the last day row, nothing between
        cell = page.locator('.an-glance .hm-cell[data-date="2026-01-05"]')
        cell.click()
        page.wait_for_function("location.hash === '#days'", timeout=3000)
