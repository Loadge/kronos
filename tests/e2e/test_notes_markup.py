"""E2E: the markup of a note cannot leave the note.

Notes are drawn with ``x-html`` (bold, italics, code and links). A note can come from a CLI token,
a CSV import or a restored file, so its text is not trusted: a quote in a link must not close the
``href`` and add attributes of its own (Alpine runs an ``x-init`` it finds in ``x-html``).
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.e2e

MAIN = "Alpine.$data(document.querySelector('main'))"
EVIL = (
    'see [the doc](https://example.org/a" x-init="window.__pwned = 1" '
    'onmouseover="window.__pwned = 2") and **this**'
)


def _drawn(page, text: str) -> dict:
    """What renderMarkdown makes of `text`, drawn the way x-html draws it."""
    return page.evaluate(
        """(text) => {
            const data = Alpine.$data(document.querySelector('main'));
            const box = document.createElement('div');
            box.setAttribute('x-html', 'note');
            const html = JSON.stringify(data.renderMarkdown(text));
            box.setAttribute('x-data', '{ note: ' + html + ' }');
            document.body.appendChild(box);
            Alpine.initTree(box);
            const links = [...box.querySelectorAll('a')].map(a => ({
                attrs: [...a.attributes].map(x => x.name).sort(),
                href: a.getAttribute('href'),
            }));
            return { links, strong: box.querySelectorAll('strong').length };
        }""",
        text,
    )


def test_a_quote_in_a_link_stays_inside_its_href(page, base_url):
    page.goto(f"{base_url}/#days")
    page.wait_for_function(f"!!{MAIN}")
    drawn = _drawn(page, EVIL)
    page.wait_for_timeout(200)  # anything Alpine would init has run by now
    assert page.evaluate("window.__pwned") is None
    assert drawn["strong"] == 1
    for link in drawn["links"]:
        assert link["attrs"] == ["href", "rel", "target"], link
        assert link["href"].startswith("https://example.org/a")


def test_a_plain_link_still_works(page, base_url):
    page.goto(f"{base_url}/#days")
    page.wait_for_function(f"!!{MAIN}")
    drawn = _drawn(page, "[docs](https://example.org/x?a=1&b=2)")
    assert drawn["links"] == [
        {"attrs": ["href", "rel", "target"], "href": "https://example.org/x?a=1&b=2"}
    ]
