"""E2E: Plan and Settings say less.

Plan: the Balance card keeps its figure and the selector, its sentence sits behind a "?"; the two
cards of drafted days are one "Drafted" card; the note for new drafts is a "+ Add note" opener.
Settings: a hint moves behind a "?" (a warning stays in the page), each action of the Fun zone has
one line, the title has no "· Employee" and the sub-index can be read.
Dates are the next Monday to Thursday, so they are always in the future and never in the past.
"""

from __future__ import annotations

import datetime
import re

import httpx
import pytest
from playwright.sync_api import expect

from .conftest import settled

pytestmark = pytest.mark.e2e

PHONE = {"width": 375, "height": 800}


# ── Plan ─────────────────────────────────────────────────────────────────────────────────────


def _next_days() -> list[str]:
    """Monday to Thursday of next week."""
    today = datetime.date.today()
    monday = today + datetime.timedelta(days=7 - today.weekday())
    return [(monday + datetime.timedelta(days=i)).isoformat() for i in range(4)]


def _reset(base_url: str, budget: float = 20) -> None:
    with httpx.Client(base_url=base_url) as c:
        c.delete("/api/data")
        c.put("/api/config", json={"daily_target_hours": 8, "vacation_budget_days": budget})


@pytest.fixture(autouse=True)
def _clean(base_url):
    yield
    _reset(base_url)


def _draft(base_url: str, dates: list[str], day_type: str, **extra) -> None:
    with httpx.Client(base_url=base_url) as c:
        body = {"dates": dates, "day_type": day_type, **extra}
        assert c.post("/api/plans", json=body).status_code == 200


def _open_plan(page, base_url: str, *, wait_pips: bool = False):
    """The Plan tab on the year of the drafts (the end of December drafts into the next year)."""
    page.goto(f"{base_url}/#plan")
    page.wait_for_selector(".plan-stats .plan-stat", timeout=5000)
    year = int(_next_days()[0][:4])
    if year != datetime.date.today().year:
        with page.expect_response(f"**/api/plans/projection?year={year}"):
            page.locator("button[aria-label='Next year']").click()
        expect(page.locator("nav[aria-label='Plan year'] .year-step-v")).to_have_text(str(year))
    if wait_pips:
        page.wait_for_selector("[data-testid=plan-pips-drafted] .pip", timeout=5000)
    settled(page)


def _drafted_card(page):
    return page.locator(".plan-stat", has=page.locator("h3", has_text="Drafted"))


class TestPlanBalance:
    def test_the_card_keeps_the_figure_and_the_selector_and_says_nothing_else(self, page, base_url):
        _reset(base_url)
        _open_plan(page, base_url)
        card = page.locator(".plan-stat--balance")
        expect(card.locator(".metric")).to_be_visible()
        expect(card.get_by_role("radio")).to_have_count(2)
        expect(card.get_by_role("radio", name="On target")).to_be_visible()
        expect(card.get_by_role("radio", name="At my pace")).to_be_visible()
        # the sentence is not in the card any more, in either mode
        for mode in ("On target", "At my pace"):
            card.get_by_role("radio", name=mode).click()
            for sentence in ("open days land on target", "per work day", "it would be", "today"):
                assert sentence not in card.inner_text(), (mode, sentence)

    def test_the_sentence_sits_behind_a_question_mark_that_follows_the_selector(
        self, page, base_url
    ):
        _reset(base_url)
        _draft(base_url, _next_days()[3:], "flex")
        _open_plan(page, base_url, wait_pips=True)
        card = page.locator(".plan-stat--balance")
        chip = card.locator(".q-chip")
        expect(chip).to_have_count(1)
        assert chip.inner_text().strip() == "?"
        card.get_by_role("radio", name="On target").click()
        on_target = chip.get_attribute("data-tip")
        assert "open days land on target" in on_target and "flex drafted" in on_target
        assert "\n" not in on_target
        card.get_by_role("radio", name="At my pace").click()
        page.wait_for_function(
            "() => document.querySelector('.plan-stat--balance .q-chip')"
            ".dataset.tip.includes('per work day')",
            timeout=5000,
        )
        at_pace = chip.get_attribute("data-tip")
        assert "open days" in at_pace and "\n" not in at_pace
        # a name for a screen reader that carries the same sentence
        assert at_pace in chip.get_attribute("aria-label")

    def test_the_question_mark_opens_by_click_and_by_keyboard_and_shuts_on_escape(
        self, page, base_url
    ):
        _reset(base_url)
        _open_plan(page, base_url)
        chip = page.locator(".plan-stat--balance .q-chip")
        chip.focus()
        page.keyboard.press("Enter")
        expect(chip).to_have_class(OPEN)
        after = chip.evaluate("el => getComputedStyle(el, '::after').content")
        assert "land on target" in after, after
        page.keyboard.press("Escape")
        expect(chip).not_to_have_class(OPEN)
        chip.click()
        expect(chip).to_have_class(OPEN)
        page.locator("h2", has_text="Plan").click()  # a click elsewhere shuts it
        expect(chip).not_to_have_class(OPEN)


class TestPlanDrafted:
    def test_two_cards_not_three_and_no_vacation_card(self, page, base_url):
        _reset(base_url)
        _open_plan(page, base_url)
        expect(page.locator(".plan-stat")).to_have_count(2)
        titles = [t.strip() for t in page.locator(".plan-stat h3").all_inner_texts()]
        assert titles[1] == "Drafted" and "Vacation after this plan" not in " ".join(titles)

    def test_no_drafts_is_an_empty_state(self, page, base_url):
        _reset(base_url, budget=0)
        _open_plan(page, base_url)
        card = _drafted_card(page)
        assert card.locator(".metric").inner_text().split() == ["0", "days"]
        expect(card.locator(".pip")).to_have_count(0)
        assert card.get_by_test_id("plan-drafted-kinds").inner_text().strip() == "No drafts yet"

    def test_drafts_of_one_kind(self, page, base_url):
        _reset(base_url)
        _draft(base_url, _next_days()[:3], "vacation")
        _open_plan(page, base_url, wait_pips=True)
        card = _drafted_card(page)
        assert card.locator(".metric").inner_text().split() == ["3", "days"]
        assert card.get_by_test_id("plan-drafted-kinds").inner_text().strip() == "3 vacation"
        classes = card.locator(".pip").evaluate_all("els => els.map(e => e.className)")
        assert len(classes) == 3 and all("vacation" in c for c in classes), classes

    def test_a_single_day_is_one_day(self, page, base_url):
        _reset(base_url)
        _draft(base_url, _next_days()[:1], "holiday")
        _open_plan(page, base_url, wait_pips=True)
        card = _drafted_card(page)
        assert card.locator(".metric").inner_text().split() == ["1", "day"]
        assert card.get_by_test_id("plan-drafted-kinds").inner_text().strip() == "1 holiday"

    def test_mixed_kinds_show_each_count_and_each_colour(self, page, base_url):
        _reset(base_url)
        days = _next_days()
        _draft(base_url, days[:3], "vacation")
        _draft(base_url, days[3:], "flex")
        _open_plan(page, base_url, wait_pips=True)
        card = _drafted_card(page)
        assert card.locator(".metric").inner_text().split() == ["4", "days"]
        assert (
            card.get_by_test_id("plan-drafted-kinds").inner_text().strip() == "3 vacation · 1 flex"
        )
        got = card.locator(".pip").evaluate_all(
            """els => els.map(i => {
              const t = ['vacation', 'holiday', 'flex'].find(k => i.classList.contains(k));
              const probe = document.createElement('i');
              probe.style.color = `var(--k-${t})`;
              document.body.append(probe);
              const want = getComputedStyle(probe).color;
              probe.remove();
              return [t, getComputedStyle(i).borderTopColor, want];
            })"""
        )
        assert [t for t, _, _ in got] == ["vacation"] * 3 + ["flex"], got
        assert all(border == want for _, border, want in got), got

    def test_a_half_day_counts_half(self, page, base_url):
        _reset(base_url)
        days = _next_days()
        _draft(base_url, days[:1], "vacation")
        _draft(base_url, days[1:2], "holiday", fraction=0.5)
        _open_plan(page, base_url, wait_pips=True)
        card = _drafted_card(page)
        assert card.locator(".metric").inner_text().split() == ["1.5", "days"]
        assert (
            card.get_by_test_id("plan-drafted-kinds").inner_text().strip()
            == "1 vacation · 0.5 holiday"
        )

    def test_a_budget_shows_what_is_left_and_no_link(self, page, base_url):
        _reset(base_url, budget=20)
        _draft(base_url, _next_days()[:3], "vacation")
        _open_plan(page, base_url, wait_pips=True)
        card = _drafted_card(page)
        assert card.get_by_test_id("plan-drafted-budget").inner_text().strip() == (
            "17 of 20 vacation days left"
        )
        expect(card.get_by_role("link")).to_have_count(0)

    def test_a_budget_overrun_reads_as_a_deficit(self, page, base_url):
        _reset(base_url, budget=2)
        _draft(base_url, _next_days()[:3], "vacation")
        _open_plan(page, base_url, wait_pips=True)
        line = _drafted_card(page).get_by_test_id("plan-drafted-budget")
        assert line.inner_text().strip().endswith("of 2 vacation days left")
        assert line.locator(".deficit").count() == 1

    def test_no_budget_offers_the_setting_and_the_link_goes_there(self, page, base_url):
        _reset(base_url, budget=0)
        _draft(base_url, _next_days()[:3], "vacation")
        _open_plan(page, base_url, wait_pips=True)
        card = _drafted_card(page)
        link = card.get_by_role("link", name="Set a vacation budget")
        expect(link).to_have_count(1)
        assert "left" not in card.get_by_test_id("plan-drafted-budget").inner_text()
        link.click()
        page.wait_for_url("**/#settings", timeout=5000)

    def test_flex_only_with_a_budget_still_says_how_much_vacation_is_left(self, page, base_url):
        _reset(base_url, budget=20)
        _draft(base_url, _next_days()[3:], "flex")
        _open_plan(page, base_url, wait_pips=True)
        card = _drafted_card(page)
        assert card.get_by_test_id("plan-drafted-kinds").inner_text().strip() == "1 flex"
        assert card.get_by_test_id("plan-drafted-budget").inner_text().strip() == (
            "20 of 20 vacation days left"
        )

    def test_the_cards_stack_on_a_phone_with_no_sideways_scroll(self, page, base_url):
        _reset(base_url)
        _draft(base_url, _next_days()[:3], "vacation")
        page.set_viewport_size(PHONE)
        _open_plan(page, base_url, wait_pips=True)
        cards = page.locator(".plan-stat").evaluate_all(
            "els => els.map(e => { const r = e.getBoundingClientRect();"
            " return { top: r.top, left: r.left, right: r.right }; })"
        )
        assert len(cards) == 2
        assert cards[0]["top"] < cards[1]["top"] and cards[0]["left"] == cards[1]["left"], cards
        assert all(c["right"] <= 375 for c in cards), cards
        assert (
            page.evaluate(
                "() => document.documentElement.scrollWidth - document.documentElement.clientWidth"
            )
            <= 0
        )


class TestPlanNote:
    def test_the_note_is_an_opener_until_it_is_pressed(self, page, base_url):
        _reset(base_url)
        _open_plan(page, base_url)
        expect(page.get_by_role("button", name="+ Add note")).to_be_visible()
        expect(page.locator(".plan-note")).to_be_hidden()

    def test_pressing_it_opens_and_focuses_the_field(self, page, base_url):
        _reset(base_url)
        _open_plan(page, base_url)
        page.get_by_role("button", name="+ Add note").click()
        field = page.get_by_label("Note for new drafts")
        expect(field).to_be_visible()
        expect(field).to_be_focused()
        expect(page.get_by_role("button", name="+ Add note")).to_be_hidden()

    def test_opened_and_left_empty_it_shuts_and_saves_nothing(self, page, base_url):
        _reset(base_url)
        days = _next_days()
        page.set_viewport_size({"width": 1280, "height": 1100})
        _open_plan(page, base_url)
        page.get_by_role("button", name="+ Add note").click()
        expect(page.get_by_label("Note for new drafts")).to_be_focused()
        page.locator("h2", has_text="Plan").click()  # leave the field
        expect(page.locator(".plan-note")).to_be_hidden()
        expect(page.get_by_role("button", name="+ Add note")).to_be_visible()
        # a draft made now carries no note
        page.locator(f"button.log-cal-day[aria-label='{days[0]}']").click()
        page.wait_for_selector(".plan-table tr", timeout=5000)
        with httpx.Client(base_url=base_url) as c:
            assert [p["notes"] for p in c.get("/api/plans").json()] == [None]

    def test_escape_on_an_empty_field_shuts_it(self, page, base_url):
        _reset(base_url)
        _open_plan(page, base_url)
        page.get_by_role("button", name="+ Add note").click()
        expect(page.get_by_label("Note for new drafts")).to_be_focused()
        page.keyboard.press("Escape")
        expect(page.locator(".plan-note")).to_be_hidden()
        expect(page.get_by_role("button", name="+ Add note")).to_be_visible()

    def test_with_text_it_stays_open_and_the_draft_takes_it(self, page, base_url):
        _reset(base_url)
        days = _next_days()
        _open_plan(page, base_url)
        page.get_by_role("button", name="+ Add note").click()
        page.get_by_label("Note for new drafts").fill("long weekend")
        page.locator("h2", has_text="Plan").click()  # leave the field with text in it
        expect(page.get_by_label("Note for new drafts")).to_be_visible()
        expect(page.get_by_role("button", name="+ Add note")).to_be_hidden()
        page.locator(f"button.log-cal-day[aria-label='{days[0]}']").click()
        page.wait_for_selector(".plan-table tr", timeout=5000)
        with httpx.Client(base_url=base_url) as c:
            assert [p["notes"] for p in c.get("/api/plans").json()] == ["long weekend"]

    def test_clearing_the_text_and_leaving_shuts_it_again(self, page, base_url):
        _reset(base_url)
        _open_plan(page, base_url)
        page.get_by_role("button", name="+ Add note").click()
        field = page.get_by_label("Note for new drafts")
        field.fill("x")
        field.fill("")
        page.locator("h2", has_text="Plan").click()
        expect(page.locator(".plan-note")).to_be_hidden()

    def test_the_opener_works_from_the_keyboard(self, page, base_url):
        _reset(base_url)
        _open_plan(page, base_url)
        page.get_by_role("button", name="+ Add note").focus()
        page.keyboard.press("Enter")
        expect(page.get_by_label("Note for new drafts")).to_be_focused()


# ── Settings ─────────────────────────────────────────────────────────────────────────────────

GROUPS = ["employee", "freelance", "general"]
OPEN = re.compile(r"\bopen\b")

# contrast of a text against the colour behind it, as the page draws it
CONTRAST = """
(el) => {
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = 1;
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  const rgba = (css) => {
    ctx.clearRect(0, 0, 1, 1);
    ctx.fillStyle = '#000'; ctx.fillStyle = css; ctx.fillRect(0, 0, 1, 1);
    const d = ctx.getImageData(0, 0, 1, 1).data;
    return [d[0], d[1], d[2], d[3] / 255];
  };
  let opacity = 1, node = el;
  while (node && node.nodeType === 1) {
    opacity *= parseFloat(getComputedStyle(node).opacity);
    node = node.parentElement;
  }
  let bg = [0, 0, 0, 0];
  node = el;
  const layers = [];
  while (node && node.nodeType === 1) {
    layers.push(rgba(getComputedStyle(node).backgroundColor));
    node = node.parentElement;
  }
  let base = [20, 18, 15];
  for (const l of layers.reverse()) base = base.map((c, i) => l[i] * l[3] + c * (1 - l[3]));
  const fg = rgba(getComputedStyle(el).color);
  const a = fg[3] * opacity;
  const mix = fg.slice(0, 3).map((c, i) => c * a + base[i] * (1 - a));
  const lin = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
  const lum = (c) => { const [r, g, b] = c.map(lin); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  const L1 = lum(mix), L2 = lum(base);
  return {
    ratio: (Math.max(L1, L2) + 0.05) / (Math.min(L1, L2) + 0.05),
    size: parseFloat(getComputedStyle(el).fontSize),
  };
}
"""


def _open_settings(page, base_url: str, group: str = "employee") -> None:
    page.goto(f"{base_url}/#settings")
    page.evaluate(f"localStorage.setItem('k-settings-group', '{group}')")
    page.reload()
    page.wait_for_selector(".settings-cards", timeout=5000)
    page.wait_for_function(
        "g => Alpine.$data(document.querySelector('main')).settingsGroup === g",
        arg=group,
        timeout=5000,
    )
    settled(page)


def _settings_chips(page):
    return page.locator(".settings-content .q-chip:not(.holiday-note .q-chip)")


@pytest.mark.parametrize("group", GROUPS)
def test_no_hint_line_is_left_under_a_setting_or_a_card_title(page, base_url, group):
    _open_settings(page, base_url, group)
    assert page.locator(".settings-content .srow-key small").count() == 0
    assert page.locator(".settings-content .settings-card-head p").count() == 0


@pytest.mark.parametrize("group", GROUPS)
def test_every_help_has_a_name_one_short_line_and_a_keyboard_way_in(page, base_url, group):
    _open_settings(page, base_url, group)
    chips = _settings_chips(page)
    n = chips.count()
    assert n >= 1, group
    for i in range(n):
        chip = chips.nth(i)
        tip, name = chip.get_attribute("data-tip"), chip.get_attribute("aria-label")
        assert (
            chip.evaluate("e => e.tagName") == "BUTTON" and chip.get_attribute("type") == "button"
        )
        assert tip and "\n" not in tip.strip() and len(tip) <= 110, (group, i, tip)
        assert name and tip in name, (group, i, name)
        assert chip.get_attribute("title") == tip, (group, i)
    # the first and the last work from the keyboard, and Escape shuts them
    for i in {0, n - 1}:
        chip = chips.nth(i)
        chip.scroll_into_view_if_needed()
        chip.focus()
        page.keyboard.press("Enter")
        expect(chip).to_have_class(OPEN)
        page.keyboard.press("Escape")
        expect(chip).not_to_have_class(OPEN)


def test_a_help_opens_by_touch_on_a_phone(browser, base_url):
    context = browser.new_context(
        viewport=PHONE, has_touch=True, is_mobile=True, locale="en-GB", reduced_motion="reduce"
    )
    try:
        page = context.new_page()
        _open_settings(page, base_url, "employee")
        chip = page.get_by_role("button", name="Work week").first
        chip.scroll_into_view_if_needed()
        chip.tap()
        expect(chip).to_have_class(OPEN)
        content = chip.evaluate("e => getComputedStyle(e, '::after').content")
        assert "Days that count toward the target" in content, content
        # the bubble stays inside the screen
        box = chip.evaluate(
            "e => { const h = e.closest('.q-host').getBoundingClientRect();"
            " return { left: h.left, right: h.right }; }"
        )
        assert box["left"] >= 0 and box["right"] <= 375, box
        page.locator("h2", has_text="Settings").tap()  # a tap elsewhere shuts it
        expect(chip).not_to_have_class(OPEN)
    finally:
        context.close()


@pytest.mark.parametrize("group", GROUPS)
def test_a_warning_is_never_only_inside_a_tooltip(page, base_url, group):
    _open_settings(page, base_url, group)
    for tip in _settings_chips(page).evaluate_all("els => els.map(e => e.dataset.tip)"):
        low = tip.lower()
        for word in ("cannot be undone", "wipes", "wipe all", "destroy", "permanently"):
            assert word not in low, (group, tip)


def test_the_two_warnings_stay_in_the_page_in_bold(page, base_url):
    _open_settings(page, base_url, "general")
    zone = page.locator("#settings-data")
    for text in ("Restore wipes the current database first.", "This cannot be undone."):
        strong = zone.locator("strong", has_text=text)
        expect(strong).to_have_count(1)
        expect(strong).to_be_visible()
        assert int(strong.evaluate("e => getComputedStyle(e).fontWeight")) >= 600


def test_each_action_of_the_fun_zone_has_one_line_under_its_name(page, base_url):
    _open_settings(page, base_url, "general")
    zone = page.locator("#settings-data")
    rows = zone.locator(".fun-zone-action")
    assert rows.count() == 4
    got = []
    for i in range(4):
        row = rows.nth(i)
        name = row.locator("strong").first.inner_text().strip()
        line = row.locator("p")
        expect(line).to_have_count(1)
        got.append((name, " ".join(line.inner_text().split())))
        h = line.evaluate(
            "e => [e.getBoundingClientRect().height, parseFloat(getComputedStyle(e).lineHeight)]"
        )
        assert h[0] <= h[1] * 1.3, (name, h)  # one line, not a paragraph
    assert got == [
        ("Backup & restore", "Restore wipes the current database first."),
        ("Import CSV", "Existing dates are skipped."),
        ("Seed with sample data", "Wipes all entries first."),
        ("Wipe all data", "This cannot be undone. Settings are kept."),
    ]
    # the card has no intro under its title
    expect(zone.locator(".settings-card-head p")).to_have_count(0)


def test_the_fun_zone_lines_stay_one_line_each_on_a_phone(page, base_url):
    page.set_viewport_size(PHONE)
    _open_settings(page, base_url, "general")
    for i in range(4):
        line = page.locator("#settings-data .fun-zone-action").nth(i).locator("p")
        h = line.evaluate(
            "e => [e.getBoundingClientRect().height, parseFloat(getComputedStyle(e).lineHeight)]"
        )
        assert h[0] <= h[1] * 2.3, (i, h)  # a line of this length may wrap once at 375 px, no more


def test_seed_with_sample_data_is_still_there(page, base_url):
    _open_settings(page, base_url, "general")
    expect(page.locator("#settings-data").get_by_text("Seed with sample data")).to_be_visible()
    expect(page.get_by_role("button", name="Seed sample data…")).to_be_visible()


@pytest.mark.parametrize("group", GROUPS)
@pytest.mark.parametrize("size", [{"width": 1280, "height": 800}, PHONE], ids=["1280", "375"])
def test_the_title_has_no_group_suffix(page, base_url, group, size):
    page.set_viewport_size(size)
    _open_settings(page, base_url, group)
    head = page.locator(".settings-head h2")
    assert " ".join(head.inner_text().split()) == "Settings"
    expect(page.locator(".settings-head .page-sub")).to_have_count(0)


def test_the_sub_index_can_be_read_on_a_desktop(page, base_url):
    _open_settings(page, base_url, "employee")
    links = page.locator(".settings-group.open .settings-group-sections a")
    assert [t.strip() for t in links.all_inner_texts()] == [
        "Work",
        "Leave",
        "Holidays",
        "Profile",
        "Templates",
    ]
    for i in range(links.count()):
        got = links.nth(i).evaluate(CONTRAST)
        assert got["ratio"] >= 4.5, (i, got)
        assert got["size"] >= 13, (i, got)


def test_the_sub_index_is_not_caught_fading_in(page, base_url):
    # a fade on the list left it half-drawn in the first frames after a tab or group switch
    page.goto(f"{base_url}/#settings")
    page.wait_for_selector(".settings-group.open .settings-group-sections a", timeout=5000)
    name = page.locator(".settings-group.open .settings-group-sections").evaluate(
        "e => getComputedStyle(e).animationName"
    )
    assert name == "none", name


def test_the_sub_index_can_be_read_in_every_group(page, base_url):
    for group in ("freelance", "general"):
        _open_settings(page, base_url, group)
        links = page.locator(".settings-group.open .settings-group-sections a")
        assert links.count() >= 2, group
        for i in range(links.count()):
            got = links.nth(i).evaluate(CONTRAST)
            assert got["ratio"] >= 4.5, (group, i, got)


def test_the_sub_index_can_be_read_on_a_phone(page, base_url):
    page.set_viewport_size(PHONE)
    _open_settings(page, base_url, "employee")
    sections = page.get_by_label("Settings section", exact=True)
    expect(sections).to_be_visible()
    got = sections.evaluate(CONTRAST)
    assert got["ratio"] >= 4.5 and got["size"] >= 14, got
    names = [t.strip() for t in sections.locator("option").all_inner_texts()]
    assert names == ["Work", "Leave", "Holidays", "Profile", "Templates"]
