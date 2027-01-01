"""The browser tests live on one day, `SUITE_NOW` of tests/e2e/conftest.py: with the real date, a
hundred of them went red on the first of January, when the year has no past days to seed."""

from __future__ import annotations

import re
from pathlib import Path

E2E = Path(__file__).resolve().parent.parent / "e2e"
REAL_DAY = re.compile(r"\bdate\.today\(\)|\bdatetime\.now\(|\bdatetime\.utcnow\(")


def test_no_browser_test_asks_the_machine_what_day_it_is():
    asked = []
    for path in sorted(E2E.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "def base_url(real_clock_server)" in text:
            continue  # the command line does ask its machine, and its server is on the real day
        asked += [
            f"{path.name}:{n}: {line.strip()}"
            for n, line in enumerate(text.splitlines(), 1)
            if REAL_DAY.search(line) and not line.lstrip().startswith("#")
        ]
    assert not asked, "use suite_today():\n" + "\n".join(asked)


def test_the_search_can_fail():
    assert REAL_DAY.search("TODAY = datetime.date.today()")
    assert REAL_DAY.search("now = datetime.now(UTC)")
