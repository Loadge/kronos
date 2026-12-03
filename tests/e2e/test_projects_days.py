# ruff: noqa: E501
"""E2E: projects, tasks and money blocks on the two screens that make and use them.

Options is where a source's projects and their tasks are made; Days is where a block is logged to a
project or a task, and where money is logged with one press. A Kronos with no project looks and works
exactly as it did: the first class pins that, before anything else. What the server answers is read
back through the API, so a test does not take the page's word for what it wrote.
"""

from __future__ import annotations

import datetime

import httpx
import pytest

from .conftest import wait_until

pytestmark = pytest.mark.e2e

TODAY = datetime.date.today().isoformat()
PICKER = ".fl-card select[aria-label='Source, project and task']"
SOURCE_PICKER = ".fl-card select[aria-label='Income source']"
PROJECT_KEYS = {"project_id", "task_id"}


def _wipe(base_url: str) -> None:
    with httpx.Client(base_url=base_url) as c:
        c.delete("/api/data")
        for p in c.get("/api/freelance/projects").json():
            c.delete(f"/api/freelance/projects/{p['id']}")
        for s in c.get("/api/freelance/sources").json():
            c.delete(f"/api/freelance/sources/{s['id']}")


@pytest.fixture(autouse=True)
def _clean(base_url):
    _wipe(base_url)
    yield
    _wipe(base_url)


def _post(base_url: str, path: str, body: dict) -> dict:
    with httpx.Client(base_url=base_url) as c:
        r = c.post(path, json=body)
        assert r.status_code == 201, r.text
        return r.json()


def _put(base_url: str, path: str, body: dict) -> dict:
    with httpx.Client(base_url=base_url) as c:
        r = c.put(path, json=body)
        assert r.status_code == 200, r.text
        return r.json()


def _get(base_url: str, path: str):
    with httpx.Client(base_url=base_url) as c:
        r = c.get(path)
        assert r.status_code == 200, r.text
        return r.json()


def _blocks(base_url: str) -> list[dict]:
    return _get(base_url, "/api/freelance/blocks")


def _source(base_url, name="Northwind", rate=60, currency="EUR") -> int:
    body = {"name": name, "hourly_rate": rate, "currency": currency}
    return _post(base_url, "/api/freelance/sources", body)["id"]


def _project(base_url, source_id, name, **extra) -> dict:
    mode = extra.pop("pay_mode", "blocks")
    body = {"source_id": source_id, "name": name, "pay_mode": mode} | extra
    return _post(base_url, "/api/freelance/projects", body)


def _task(base_url, project_id, name) -> dict:
    return _post(base_url, f"/api/freelance/projects/{project_id}/tasks", {"name": name})


CUTS = [{"label": "Finished", "amount": 100}, {"label": "Accepted", "amount": 400}]


def _world(base_url) -> dict:
    """Northwind (EUR, the default source) with a project paid by blocks, one open task and one
    closed, and a project paid by the hour; Local (EUR) with no project at all."""
    nw = _source(base_url, "Northwind", 60)
    local = _source(base_url, "Local", 40)
    cr = _project(base_url, nw, "Code reviews", shortcuts=CUTS, min_hours=4, target_hours=6)
    advice = _project(base_url, nw, "Advisory", pay_mode="hourly", hourly_rate=95)
    atlas = _task(base_url, cr["id"], "atlas-api")
    harbor = _task(base_url, cr["id"], "harbor-ui")
    _put(base_url, f"/api/freelance/tasks/{harbor['id']}", {"closed_on": TODAY})
    return {"nw": nw, "local": local, "cr": cr["id"], "advice": advice["id"],
            "atlas": atlas["id"], "harbor": harbor["id"]}  # fmt: skip


def _open_day(page, base_url, iso=TODAY) -> None:
    page.goto(f"{base_url}/#days")
    page.wait_for_selector(".log-cal-day:not(.log-cal-pad)", timeout=5000)
    page.evaluate(f"Alpine.$data(document.querySelector('main')).openDayInLog('{iso}')")
    page.wait_for_selector(f".log-cal-day[aria-label='{iso}'][aria-pressed='true']", timeout=5000)
    page.wait_for_selector("[data-testid='freelance-panel']", timeout=5000)


def _pick(page, label: str) -> None:
    page.locator(PICKER).select_option(label=label)
    page.wait_for_function(
        "([sel, want]) => document.querySelector(sel).selectedOptions[0]?.textContent === want",
        arg=[PICKER, label],
        timeout=3000,
    )


def _picked(page) -> str:
    return page.locator(PICKER).evaluate("s => s.selectedOptions[0].textContent")


def _options(page) -> list[tuple[str, list[str]]]:
    return page.locator(PICKER).evaluate(
        "s => [...s.querySelectorAll('optgroup')].map(g => [g.label, [...g.querySelectorAll('option')].map(o => o.textContent)])"
    )


def _settings(page, base_url) -> None:
    page.add_init_script("localStorage.setItem('k-settings-group', 'freelance')")
    page.goto(f"{base_url}/#settings")
    page.wait_for_selector("#settings-sources .src-item", timeout=5000)


def _say(locator) -> str:
    """What a locator says, as one line and as typed (inner_text would apply the page's upper case)."""
    return " ".join((locator.first.text_content() or "").split())


def _api_blocks_without_ids(base_url) -> list[dict]:
    return [{k: v for k, v in b.items() if k != "id"} for b in _blocks(base_url)]


# ── the card with no project is the card it always was ───────────────────────


class TestNoProjectNothingChanges:
    def test_the_card_is_todays_card_and_its_request_has_no_project(self, page, base_url):
        _source(base_url, "Local", 60)
        _source(base_url, "Side jobs", 40)
        sent = []
        page.on(
            "request",
            lambda r: (
                sent.append(r.post_data_json)
                if r.method == "POST" and r.url.endswith("/api/freelance/blocks")
                else None
            ),
        )
        _open_day(page, base_url)
        assert _say(page.locator(".fl-field--src .fl-lbl")) == "Source"
        assert page.locator("label.fl-field--src", has_text="For").count() == 0
        select = page.locator(SOURCE_PICKER)
        assert select.locator("option").all_inner_texts() == [
            "Local · €60.00/h",
            "Side jobs · €40.00/h",
        ]
        assert page.locator(f"{SOURCE_PICKER} optgroup").count() == 0
        assert page.locator(PICKER).count() == 0
        assert page.locator("[data-testid='fl-money']").count() == 0
        assert page.get_by_role("button", name="Other amount").count() == 0
        assert page.locator(".fl-for").count() == 0
        # one block through the card: no project key goes out
        page.locator(".fl-submit").click()
        page.wait_for_selector(".fl-block", timeout=5000)
        assert len(sent) == 1
        assert set(sent[0]) == {"date", "source_id", "notes", "hours"}, sent[0]
        assert page.locator(".fl-block .fl-src").inner_text() == "Local"
        assert "€60.00" in page.locator(".fl-block .fl-amt").inner_text()

    def test_options_show_only_an_add_project_under_each_source(self, page, base_url):
        src = _source(base_url, "Local", 60)
        _settings(page, base_url)
        list_ = page.locator(f".prj-list[data-source='{src}']")
        assert list_.inner_text().strip() == "+ Add project"
        assert list_.locator(".prj-item").count() == 1


# ── Options: the projects of a source ────────────────────────────────────────


class TestOptions:
    def test_make_a_project_of_each_kind_and_a_task(self, page, base_url):
        src = _source(base_url, "Northwind", 95, "USD")
        _settings(page, base_url)
        box = page.locator(f".prj-list[data-source='{src}']")

        # by blocks (the form opens on it): two shortcuts, paid from 4h, target 6h
        box.get_by_role("button", name="Add project to Northwind").click()
        form = box.locator(".prj-form")
        form.get_by_label("Project name").fill("Code reviews")
        form.get_by_label("Shortcut name").first.fill("Finished")
        form.get_by_label("Shortcut amount").first.fill("100")
        form.get_by_role("button", name="+ Add shortcut").click()
        form.get_by_label("Shortcut name").nth(1).fill("Accepted")
        form.get_by_label("Shortcut amount").nth(1).fill("400")
        form.get_by_label("Paid from hours").fill("4")
        form.get_by_label("Target hours").fill("6")
        form.get_by_role("button", name="Add", exact=True).click()
        page.wait_for_selector(".prj-block", timeout=5000)
        projects = wait_until(page, lambda: _get(base_url, "/api/freelance/projects"), "project 1")
        p = projects[0]
        assert (p["name"], p["pay_mode"], p["hourly_rate"]) == ("Code reviews", "blocks", None)
        assert (p["min_hours"], p["target_hours"]) == (4, 6)
        assert [(c["label"], c["amount"]) for c in p["shortcuts"]] == [
            ("Finished", 100),
            ("Accepted", 400),
        ]
        line = _say(box.locator(".prj-item"))
        assert (
            "paid by blocks" in line and "Finished $100.00" in line and "Accepted $400.00" in line
        )
        assert "min 4h · target 6h" in line
        assert page.locator(".prj-form").count() == 0

        # by the hour: a rate, no shortcuts
        box.get_by_role("button", name="Add project to Northwind").click()
        form = box.locator(".prj-form")
        form.get_by_label("Project name").fill("Advisory")
        form.get_by_role("radio", name="By the hour").click()
        assert form.get_by_label("Shortcut name").count() == 0
        form.get_by_label("Project hourly rate").fill("95")
        form.get_by_role("button", name="Add", exact=True).click()
        page.wait_for_function(
            "() => document.querySelectorAll('.prj-block').length === 2", timeout=5000
        )
        hourly = _get(base_url, "/api/freelance/projects")[1]
        assert (hourly["name"], hourly["pay_mode"], hourly["hourly_rate"]) == (
            "Advisory",
            "hourly",
            95,
        )
        assert hourly["shortcuts"] == [] and hourly["min_hours"] is None
        second = _say(box.locator(".prj-block").nth(1).locator(".prj-item"))
        assert "by the hour" in second and "$95.00/h" in second and "min" not in second

        # a task under the first project
        first = box.locator(".prj-block").first
        first.get_by_role("button", name="Add task to Code reviews").click()
        first.get_by_label("Task name").fill("atlas-api")
        first.get_by_role("button", name="Add", exact=True).click()
        page.wait_for_selector(".task-item", timeout=5000)
        tasks = _get(base_url, "/api/freelance/projects")[0]["tasks"]
        assert [t["name"] for t in tasks] == ["atlas-api"]
        assert page.locator(".task-form").count() == 0

    def test_a_task_is_closed_reopened_and_deleted(self, page, base_url):
        src = _source(base_url)
        pj = _project(base_url, src, "Code reviews")
        t = _task(base_url, pj["id"], "atlas-api")
        _settings(page, base_url)
        item = page.locator(f".task-item[data-task='{t['id']}']")
        item.get_by_role("button", name="Close atlas-api").click()
        page.wait_for_selector(f".task-item.is-closed[data-task='{t['id']}']", timeout=5000)
        task = _get(base_url, "/api/freelance/projects")[0]["tasks"][0]
        assert task["closed_on"] == TODAY and task["verdict"] is None
        assert item.locator(".task-tag").inner_text().lower() == "closed"
        item.get_by_role("button", name="Reopen atlas-api").click()
        page.wait_for_selector(f".task-item:not(.is-closed)[data-task='{t['id']}']", timeout=5000)
        assert _get(base_url, "/api/freelance/projects")[0]["tasks"][0]["closed_on"] is None
        page.once("dialog", lambda d: d.accept())
        item.get_by_role("button", name="Delete atlas-api").click()
        page.wait_for_selector(".task-item", state="detached", timeout=5000)
        assert _get(base_url, "/api/freelance/projects")[0]["tasks"] == []

    def test_a_project_with_blocks_is_archived_and_one_without_is_deleted(self, page, base_url):
        src = _source(base_url)
        used = _project(base_url, src, "Used")
        _project(base_url, src, "Unused")
        _post(base_url, "/api/freelance/blocks",
              {"date": TODAY, "source_id": src, "project_id": used["id"], "hours": 1})  # fmt: skip
        _settings(page, base_url)
        box = page.locator(f".prj-block[data-project='{used['id']}']")
        assert box.get_by_role("button", name="Delete Used").count() == 0
        box.get_by_role("button", name="Archive Used").click()
        page.wait_for_selector(f".prj-block.is-archived[data-project='{used['id']}']", timeout=5000)
        assert "archived" in _say(box.locator(".prj-item")).lower()
        assert _get(base_url, "/api/freelance/projects")[0]["archived"] is True
        box.get_by_role("button", name="Unarchive Used").click()
        page.wait_for_selector(".prj-block.is-archived", state="detached", timeout=5000)
        other = page.locator(".prj-block", has_text="Unused")
        assert other.get_by_role("button", name="Archive Unused").count() == 0
        page.once("dialog", lambda d: d.accept())
        other.get_by_role("button", name="Delete Unused").click()
        page.wait_for_function(
            "() => document.querySelectorAll('.prj-block').length === 1", timeout=5000
        )
        assert [p["name"] for p in _get(base_url, "/api/freelance/projects")] == ["Used"]

    def test_a_project_is_edited_in_place_and_a_refusal_shows_its_message(self, page, base_url):
        src = _source(base_url)
        _project(base_url, src, "Alpha", shortcuts=CUTS)
        _project(base_url, src, "Beta", pay_mode="hourly", hourly_rate=50)
        _settings(page, base_url)
        box = page.locator(".prj-block", has_text="Alpha")
        box.get_by_role("button", name="Edit Alpha").click()
        form = page.locator(".prj-form")
        assert form.get_by_label("Project name").input_value() == "Alpha"
        assert (
            form.get_by_label("Shortcut name").all()
            and form.get_by_label("Shortcut name").first.input_value() == "Finished"
        )
        assert form.get_by_role("button", name="Save").is_visible()
        # the name of the other project: the server says no and the page says why
        form.get_by_label("Project name").fill("beta")
        form.get_by_role("button", name="Save").click()
        page.wait_for_selector(
            ".error-banner:has-text('already has a project with that name')", timeout=5000
        )
        assert _get(base_url, "/api/freelance/projects")[0]["name"] == "Alpha"
        form.get_by_label("Project name").fill("Alpha two")
        form.get_by_role("button", name="Save").click()
        page.wait_for_selector(".prj-form", state="detached", timeout=5000)
        assert _get(base_url, "/api/freelance/projects")[0]["name"] == "Alpha two"


# ── Days: the "For" picker ───────────────────────────────────────────────────


class TestPicker:
    def test_groups_options_order_and_default(self, page, base_url):
        w = _world(base_url)
        _project(base_url, w["nw"], "Old audit")  # archived below
        old = _get(base_url, "/api/freelance/projects")[-1]
        _put(base_url, f"/api/freelance/projects/{old['id']}", {"archived": True})
        retired = _source(base_url, "Retired", 10)
        _put(base_url, f"/api/freelance/sources/{retired}", {"archived": True})
        _open_day(page, base_url)
        assert _say(page.locator(".fl-field--src .fl-lbl")) == "For"
        assert _options(page) == [
            ["Northwind", ["Code reviews › atlas-api", "Code reviews, no task", "Advisory · €95.00/h", "No project · €60.00/h"]],
            ["Local", ["Local · €40.00/h"]],
        ]  # fmt: skip
        assert _picked(page) == "No project · €60.00/h"

    def test_the_picker_stays_where_it_was_after_adding_a_block(self, page, base_url):
        _world(base_url)
        _open_day(page, base_url)
        _pick(page, "Code reviews › atlas-api")
        page.locator(".fl-submit").click()
        page.wait_for_selector(".fl-block", timeout=5000)
        assert _picked(page) == "Code reviews › atlas-api"
        page.locator(".fl-submit").click()
        page.wait_for_function(
            "() => document.querySelectorAll('.fl-block').length === 2", timeout=5000
        )
        assert _picked(page) == "Code reviews › atlas-api"

    def test_hours_on_a_task_bill_nothing_and_hours_on_an_hourly_project_bill_its_rate(
        self, page, base_url
    ):
        w = _world(base_url)
        _open_day(page, base_url)
        _pick(page, "Code reviews › atlas-api")
        assert (
            page.locator(".fl-preview:visible").inner_text().strip()
            == "1h toward atlas-api, no money"
        )
        page.locator(".fl-submit").click()
        page.wait_for_selector(".fl-block", timeout=5000)
        row = page.locator(".fl-block").first
        assert "› Code reviews › atlas-api" in row.inner_text()
        assert row.locator(".fl-amt").inner_text() == "no money"
        b = _blocks(base_url)[0]
        assert (b["project_id"], b["task_id"], b["kind"], b["rate"]) == (
            w["cr"],
            w["atlas"],
            "time",
            0,
        )
        _pick(page, "Advisory · €95.00/h")
        assert (
            page.locator(".fl-preview:visible").inner_text().replace("\n", " ").strip()
            == "≈ €95.00 at €95.00/h"
        )
        _pick(page, "No project · €60.00/h")
        assert "€60.00 at €60.00/h" in page.locator(".fl-preview:visible").inner_text()

    def test_a_closed_task_leaves_the_picker_and_stays_on_its_own_block(self, page, base_url):
        w = _world(base_url)
        _post(base_url, "/api/freelance/blocks",
              {"date": TODAY, "source_id": w["nw"], "project_id": w["cr"], "task_id": w["atlas"], "hours": 2})  # fmt: skip
        _put(base_url, f"/api/freelance/tasks/{w['atlas']}", {"closed_on": TODAY})
        _open_day(page, base_url)
        assert "Code reviews › atlas-api" not in _options(page)[0][1]
        assert "› Code reviews › atlas-api" in page.locator(".fl-block").inner_text()
        page.locator(".fl-block .fl-icon").first.click()
        page.wait_for_selector(".fl-card--editing", timeout=3000)
        assert _picked(page) == "Code reviews › atlas-api (closed)"
        page.get_by_role("button", name="Cancel").click()
        page.wait_for_selector(".fl-card--editing", state="detached", timeout=3000)
        assert not any("atlas-api" in o for o in _options(page)[0][1])


# ── Days: money ──────────────────────────────────────────────────────────────


def _chip(page, text: str):
    return page.locator("[data-testid='fl-money'] button.fl-cut", has_text=text)


class TestMoney:
    def test_the_row_shows_the_shortcuts_of_the_picked_project_and_always_other_amount(
        self, page, base_url
    ):
        _world(base_url)
        _open_day(page, base_url)
        row = page.locator("[data-testid='fl-money']")
        assert _say(row.locator(".fl-lbl")) == "Money"
        assert row.locator("button").all_inner_texts() == [
            "Other amount"
        ]  # no project picked: no shortcut
        _pick(page, "Code reviews › atlas-api")
        assert [t.replace("\n", " ") for t in row.locator("button").all_inner_texts()] == [
            "Finished €100.00", "Accepted €400.00", "Other amount"]  # fmt: skip
        _pick(page, "Advisory · €95.00/h")
        assert row.locator("button").all_inner_texts() == ["Other amount"]

    def test_the_chip_shows_the_currency_of_its_source(self, page, base_url):
        usd = _source(base_url, "Overseas", 80, "USD")
        _project(base_url, usd, "Audits", shortcuts=CUTS)
        _open_day(page, base_url)
        _pick(page, "Audits, no task")
        assert _say(_chip(page, "Finished")) == "Finished $100.00"

    def test_one_press_writes_one_block_with_its_owner_and_undo_removes_it(self, page, base_url):
        w = _world(base_url)
        sent = []
        page.on(
            "request",
            lambda r: (
                sent.append(r.post_data_json)
                if r.method == "POST" and r.url.endswith("/api/freelance/blocks")
                else None
            ),
        )
        _open_day(page, base_url)
        _pick(page, "Code reviews › atlas-api")
        _chip(page, "Finished").click()
        page.wait_for_selector(
            ".save-ribbon.ribbon-show:has-text('Finished €100.00 added to atlas-api')", timeout=5000
        )
        got = _blocks(base_url)
        assert len(got) == 1 and len(sent) == 1
        b = got[0]
        assert (b["date"], b["source_id"], b["project_id"], b["task_id"]) == (
            TODAY,
            w["nw"],
            w["cr"],
            w["atlas"],
        )
        assert (b["kind"], b["amount"], b["label"], b["hours"]) == ("money", 100, "Finished", 0)
        # the block is in the day's list, with its coin and its amount; the day's total moved
        row = page.locator(".fl-block")
        row.first.wait_for(timeout=5000)  # the API has the block before the page has drawn it
        assert row.count() == 1
        text = row.inner_text()
        assert "› Code reviews › atlas-api" in text and "Finished" in text and "€100.00" in text
        assert row.locator(".fl-coin-kind").count() == 1 and row.locator(".fl-stepper").count() == 0
        assert "€100.00" in page.locator(".fl-total").inner_text()
        # the coin flew and "+€100.00" floated up from the card
        assert page.locator(".fl-float").inner_text() == "+€100.00"
        # Undo takes the same block away
        page.locator(".ribbon-action").click()
        wait_until(page, lambda: _blocks(base_url) == [], "the block to go")
        page.wait_for_selector(".fl-block", state="detached", timeout=5000)

    def test_two_presses_write_two_blocks_and_each_press_writes_once(self, page, base_url):
        _world(base_url)
        sent = []
        page.on(
            "request",
            lambda r: (
                sent.append(r.post_data_json)
                if r.method == "POST" and r.url.endswith("/api/freelance/blocks")
                else None
            ),
        )
        _open_day(page, base_url)
        _pick(page, "Code reviews › atlas-api")
        _chip(page, "Finished").click()
        _chip(page, "Finished").click()  # waits for the chip to answer, then presses it again
        wait_until(page, lambda: len(_blocks(base_url)) == 2, "two blocks")
        page.wait_for_function(
            "() => document.querySelectorAll('.fl-block').length === 2", timeout=5000
        )
        assert len(sent) == 2
        assert {b["amount"] for b in _blocks(base_url)} == {100}

    def test_a_chip_is_inert_while_its_request_is_out(self, page, base_url):
        _world(base_url)
        held = []
        _open_day(page, base_url)
        _pick(page, "Code reviews › atlas-api")

        def hold_it(route):
            held.append(route)  # the request waits here until the test lets it go

        page.route(
            "**/api/freelance/blocks",
            lambda route: hold_it(route) if route.request.method == "POST" else route.continue_(),
        )
        _chip(page, "Finished").click()
        wait_until(page, lambda: held, "the request to be out")
        assert _chip(page, "Finished").is_disabled() and _chip(page, "Accepted").is_disabled()
        held[0].continue_()
        page.wait_for_function(
            "() => !document.querySelector('[data-testid=fl-money] button.fl-cut').disabled",
            timeout=5000,
        )
        assert len(_blocks(base_url)) == 1

    def test_other_amount_writes_a_block_for_any_pick(self, page, base_url):
        w = _world(base_url)
        _open_day(page, base_url)
        # no project picked: the source itself
        page.get_by_role("button", name="Other amount").click()
        page.get_by_label("Money amount", exact=True).fill("25")
        page.get_by_label("Money amount label").fill("Tip")
        page.get_by_role("button", name="Add", exact=True).click()
        wait_until(page, lambda: len(_blocks(base_url)) == 1, "the first block")
        b = _blocks(base_url)[0]
        assert (
            b["kind"],
            b["amount"],
            b["label"],
            b["project_id"],
            b["task_id"],
            b["source_id"],
        ) == ("money", 25, "Tip", None, None, w["nw"])
        page.wait_for_selector("[data-testid='fl-money'] input", state="detached", timeout=3000)
        # a project picked: the same fields, no label
        _pick(page, "Advisory · €95.00/h")
        page.get_by_role("button", name="Other amount").click()
        page.get_by_label("Money amount", exact=True).fill("12.5")
        page.get_by_label("Money amount", exact=True).press("Enter")
        wait_until(page, lambda: len(_blocks(base_url)) == 2, "the second block")
        b = _blocks(base_url)[1]
        assert (b["amount"], b["label"], b["project_id"]) == (12.5, None, w["advice"])
        # the API has the block before the ribbon is up: wait for it
        page.wait_for_selector(
            ".save-ribbon.ribbon-show:has-text('Money €12.50 added to Advisory')", timeout=5000
        )

    def test_no_coin_and_no_float_with_reduced_motion(self, page, base_url):
        _world(base_url)
        page.emulate_media(reduced_motion="reduce")
        _open_day(page, base_url)
        _pick(page, "Code reviews › atlas-api")
        _chip(page, "Finished").click()
        page.wait_for_selector(
            ".save-ribbon.ribbon-show:has-text('added to atlas-api')", timeout=5000
        )
        assert page.locator(".coin-fly").count() == 0 and page.locator(".fl-float").count() == 0

    def test_a_money_block_is_edited_with_an_amount_and_a_label_and_keeps_its_kind(
        self, page, base_url
    ):
        w = _world(base_url)
        made = _post(base_url, "/api/freelance/blocks",
                     {"date": TODAY, "source_id": w["nw"], "project_id": w["cr"], "task_id": w["atlas"],
                      "kind": "money", "amount": 100, "label": "Finished"})  # fmt: skip
        _open_day(page, base_url)
        page.locator(".fl-block .fl-icon").first.click()
        page.wait_for_selector(".fl-card--editing", timeout=3000)
        editor = page.locator(".fl-editor")
        assert editor.locator(".fl-stepper").count() == 0 and editor.locator(".fl-by").count() == 0
        assert editor.get_by_label("Amount", exact=True).input_value() == "100"
        assert editor.get_by_label("Money label").input_value() == "Finished"
        assert page.locator("[data-testid='fl-money']").count() == 0
        editor.get_by_label("Amount", exact=True).fill("150")
        editor.get_by_label("Money label").fill("Accepted")
        assert "€150.00" in page.locator(".fl-preview:visible").inner_text()
        page.get_by_role("button", name="Save block").click()
        page.wait_for_selector(".fl-card--editing", state="detached", timeout=5000)
        b = _get(base_url, f"/api/freelance/blocks/{made['id']}")
        assert (b["kind"], b["amount"], b["label"], b["task_id"], b["project_id"]) == (
            "money",
            150,
            "Accepted",
            w["atlas"],
            w["cr"],
        )
        assert "Accepted" in page.locator(".fl-block").inner_text()

    def test_a_time_block_is_edited_with_the_picker(self, page, base_url):
        w = _world(base_url)
        made = _post(base_url, "/api/freelance/blocks",
                     {"date": TODAY, "source_id": w["nw"], "hours": 1})  # fmt: skip
        _open_day(page, base_url)
        page.locator(".fl-block .fl-icon").first.click()
        page.wait_for_selector(".fl-card--editing", timeout=3000)
        assert page.locator(".fl-editor .fl-stepper").count() == 1
        _pick(page, "Advisory · €95.00/h")
        page.get_by_role("button", name="Save block").click()
        page.wait_for_selector(".fl-card--editing", state="detached", timeout=5000)
        b = _get(base_url, f"/api/freelance/blocks/{made['id']}")
        assert (b["project_id"], b["task_id"], b["rate"], b["kind"]) == (
            w["advice"],
            None,
            95,
            "time",
        )

    def test_remove_and_undo_put_back_the_same_block_with_every_field(self, page, base_url):
        w = _world(base_url)
        _post(base_url, "/api/freelance/blocks",
              {"date": TODAY, "source_id": w["nw"], "project_id": w["cr"], "task_id": w["atlas"],
               "kind": "money", "amount": 100, "label": "Finished", "notes": "milestone"})  # fmt: skip
        _post(base_url, "/api/freelance/blocks",
              {"date": TODAY, "source_id": w["nw"], "project_id": w["cr"], "task_id": w["atlas"],
               "start_time": "09:00", "end_time": "10:30", "notes": "first pass"})  # fmt: skip
        _post(base_url, "/api/freelance/blocks",
              {"date": TODAY, "source_id": w["nw"], "project_id": w["advice"], "hours": 2})  # fmt: skip
        before = sorted(_api_blocks_without_ids(base_url), key=repr)
        assert len(before) == 3
        _open_day(page, base_url)
        for which in ("Finished", "first pass", "Advisory"):
            row = page.locator(".fl-block", has_text=which).first
            row.locator(".fl-icon--x").click()
            page.wait_for_selector(".ribbon-action:has-text('Undo')", timeout=5000)
            wait_until(
                page,
                lambda which=which: len(_blocks(base_url)) < 3 or which == "x",
                "the block to go",
            )
            page.locator(".ribbon-action").click()
            wait_until(page, lambda: len(_blocks(base_url)) == 3, "the block to come back")
        after = sorted(_api_blocks_without_ids(base_url), key=repr)
        assert after == before


# ── nothing else trips on a block with no hours and no times ─────────────────


def test_a_money_block_does_not_trip_the_other_pages(page, base_url):
    """The day ribbon, the week strip, the heatmap, Weeks and the Freelance tab with a block of 0 hours."""
    w = _world(base_url)
    _post(base_url, "/api/freelance/blocks",
          {"date": TODAY, "source_id": w["nw"], "project_id": w["cr"], "task_id": w["atlas"],
           "kind": "money", "amount": 100, "label": "Finished"})  # fmt: skip
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on(
        "console",
        lambda m: errors.append(m.text) if m.type == "error" and "404" not in m.text else None,
    )
    _open_day(page, base_url)
    page.wait_for_selector(".dr", timeout=5000)
    page.goto(f"{base_url}/#dashboard")
    page.wait_for_selector("[data-testid='freelance-card']", timeout=5000)
    page.goto(f"{base_url}/#year")
    page.wait_for_selector("main .page-head", timeout=5000)
    page.goto(f"{base_url}/#weeks")
    page.wait_for_selector("main .page-head", timeout=5000)
    page.get_by_role("radio", name="Freelance").click()
    page.wait_for_selector("tr.blk, .wk-row", timeout=5000)
    page.goto(f"{base_url}/#freelance")
    page.wait_for_selector("main .page-head", timeout=5000)
    assert errors == []
