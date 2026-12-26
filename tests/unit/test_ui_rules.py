"""The rules of UI_GUIDE.md that can be checked by reading the source.

A rule that only lives in a document drifts: these fail the build when a template brings back a
pattern the guide retired, so the next page cannot quietly go its own way.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = sorted((ROOT / "backend" / "app" / "templates").glob("_tab_*.html"))
INDEX = ROOT / "backend" / "app" / "templates" / "index.html"
STYLES = ROOT / "backend" / "static" / "styles.css"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _pages() -> dict[str, str]:
    return {p.name: _read(p) for p in [*TEMPLATES, INDEX]}


def test_the_pages_were_found():
    # a guard for the guards: an empty glob would make every check below pass for nothing
    assert len(TEMPLATES) >= 7


def test_no_export_block_at_the_bottom_of_a_page():
    for name, src in _pages().items():
        assert 'class="an-export"' not in src, f"{name}: exports live in the page head"
        assert not re.search(r"<h2[^>]*>\s*Export\s*</h2>", src), f"{name}: no Export heading"


def test_export_buttons_use_the_short_names():
    for name, src in _pages().items():
        for old in (
            "Download CSV",
            "Download JSON",
            "Download freelance CSV",
            "Download payouts CSV",
        ):
            assert old not in src, (
                f"{name}: '{old}' is now 'CSV', 'JSON', 'Freelance CSV', 'Payouts CSV'"
            )


def test_the_year_exports_are_one_menu_in_the_head():
    src = _pages()["_tab_analytics.html"]
    head = src[src.index('<header class="page-head">') : src.index("</header>")]
    assert head.count('role="menu"') == 1, "one Export menu"
    assert head.count('aria-haspopup="menu"') == 1
    items = re.findall(r'<a href="([^"]+)" role="menuitem"[^>]*\bdownload\b', head)
    assert items == [
        "/api/export.csv",
        "/api/export.json",
        "/api/freelance/export.csv",
        "/api/freelance/payouts.csv",
    ]
    assert 'class="head-btn" download' not in head, "no loose export button next to the menu"


def test_one_primary_button_look():
    for name, src in _pages().items():
        assert "log-submit-btn" not in src, f"{name}: primary buttons are btn-action"
        assert "btn-action-ghost" not in src, f"{name}: secondary openers are 'secondary outline'"
    css = _read(STYLES)
    assert ".log-submit-btn" not in css and "btn-action-ghost" not in css


def test_money_in_templates_has_cents():
    # fmtMoney0 (no cents) is for the labels inside charts, which live in app.js
    for name, src in _pages().items():
        assert "fmtMoney0(" not in src, f"{name}: use fmtMoney (cents) outside a chart"


def test_numbers_are_not_formatted_by_hand_in_templates():
    for name, src in _pages().items():
        assert ".toFixed(" not in src, f"{name}: use fmtHours, formatSurplus, fmtMoney or pct"
        assert "toLocaleString(" not in src, f"{name}: use the shared formatters"


def test_the_removed_hints_stay_removed():
    gone = [
        "hover a day · click to open it in Log",
        "for the range shown",
        "Billed · ",
        "hourly ⇄ daily ⇄ net yearly",
        "nothing yet",
        "Vacation after this plan",
        "scheduled days still open",
        "Note for new drafts (optional)",
        "Everything that moves data in bulk",
        "awaiting payout",  # Weeks: only a paid row carries a badge
    ]
    for name, src in _pages().items():
        # the text may survive inside an HTML comment or a title="" tooltip, not as visible text
        visible = re.sub(r"<!--.*?-->", "", src, flags=re.S)
        visible = re.sub(r'title="[^"]*"', "", visible)
        for text in gone:
            assert text not in visible, f"{name}: hint '{text}' was removed on purpose"


def test_page_level_titles_are_h2():
    # a title outside a card is an h2 (UI_GUIDE.md, "Titles, hints and empty states")
    for name in ("_tab_freelance.html", "_tab_plan.html"):
        src = _read(next(p for p in TEMPLATES if p.name == name))
        assert not re.search(r"<h3[^>]*>\s*Modelo 130", src), name
        assert not re.search(r"<h3[^>]*>\s*Upcoming time off", src), name


def test_a_hint_under_a_setting_is_a_help_chip_not_a_line():
    # UI_GUIDE.md, "Titles, hints and empty states": in Settings the hint is a "?" beside the label
    src = _read(next(p for p in TEMPLATES if p.name == "_tab_settings.html"))
    assert 'class="srow-key' in src  # a guard for the guard: the rows are still there
    assert "qhelp(" in src
    under_a_key = re.search(
        r'class="srow-key[^>]*>(?:(?!</(?:label|span|div)>).)*?<small', src, flags=re.S
    )
    assert under_a_key is None, "a setting's hint goes in qhelp(), not in a <small> under its label"


ICONS = ROOT / "backend" / "app" / "templates" / "_icons.html"
KINDS = ("work", "vacation", "sick", "holiday", "flex")


def _drawn() -> dict[str, str]:
    """Every file that draws something on a page: all the templates and the app's own scripts."""
    files = [*ICONS.parent.glob("*.html"), *STYLES.parent.glob("*.js")]
    return {p.name: _read(p) for p in files}


def test_the_marks_are_kronos_own_and_never_an_emoji():
    # the roller coaster is the joke behind the logo, not a mark
    colour = re.compile("[\U0001f000-\U0001faff\u26a1]")
    for name, src in _drawn().items():
        found = set(colour.findall(src)) - {"\U0001f3a2"}
        assert not found, f"{name}: {found}: draw it with a symbol of _icons.html"


def test_every_icon_that_is_asked_for_by_name_exists():
    symbols = set(re.findall(r'<symbol id="ic-([a-z0-9-]+)"', _read(ICONS)))
    assert set(KINDS) <= symbols
    asked = {
        (name, icon)
        for name, src in _drawn().items()
        for icon in re.findall(
            r"""(?:mark|icon)\('([a-z0-9-]+)'\)|#ic-([a-z][a-z0-9-]*)["']""", src
        )
        for icon in icon
        if icon
    }
    assert len(asked) > 20  # a guard for the guard
    assert not {(name, icon) for name, icon in asked if icon not in symbols}


def test_every_kind_of_day_has_its_own_icon_and_colour():
    icons = _read(ICONS)
    bodies = [re.search(rf'<symbol id="ic-{k}".*?</symbol>', icons, re.S).group(0) for k in KINDS]
    assert len({b.split(">", 1)[1] for b in bodies}) == len(KINDS)


def test_every_colour_and_size_that_is_asked_for_by_name_exists():
    """`background: var(--k-card)` with no `--k-card` is no background at all, and nothing says so:
    the toast let the page be read through it. A `var()` with a fallback may be set elsewhere."""
    static = ROOT / "backend" / "static"
    pages = (ROOT / "backend" / "app" / "templates").rglob("*.html")
    source = {
        p.name: re.sub(r"/\*.*?\*/", "", _read(p), flags=re.S)
        for p in [*static.glob("*.css"), *static.glob("*.js"), *pages]
    }
    text = "\n".join(source.values())
    known = set(re.findall(r"""(--[a-zA-Z][\w-]*)['"]?\s*:""", text))
    known |= set(re.findall(r"""setProperty\(\s*['"](--[\w-]+)""", text))
    asked = {
        (name, var)
        for name, s in source.items()
        for var in re.findall(r"var\(\s*(--[\w-]+)\s*\)", s)
    }
    assert len(asked) > 40, "the check reads the style sheet"
    assert sorted((n, v) for n, v in asked if v not in known) == []
