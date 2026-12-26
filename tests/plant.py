"""Plant one-line bugs and prove the tests catch each one (the ayuntamiento's `plantar-fallos`).

Each phase adds its plants to PLANTS and keeps the old ones, so the list goes on proving
that the tests still bite. Only unit and API tests: e2e is too slow to run once per plant.
Run: python tests/plant.py [name ...] (all of them by default).
Exit 0 when every plant went red; 1 when one stayed green or its text did not match once.
"""

import hashlib
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent

TASK_PAY = ["tests/unit/test_task_pay.py", "tests/api/test_task_pay.py"]
FLOW = "tests/api/test_flow.py"
COSTS = "tests/api/test_expenses.py"

# name: (file, exact text, the bug that replaces it, tests that must go red)
PLANTS = {
    # The e2e suite split between jobs: a test that no job runs would never fail.
    "e2e-share-loses-a-test": (
        "tests/shares.py",
        "if i % total == index - 1]",
        "if i % total == index]",
        ["tests/unit/test_shares.py"],
    ),
    # Pay per task: a task that reaches its minimum hours exactly is paid.
    "task-minimum-is-reached": (
        "backend/app/services/tasks.py",
        "task_minutes < round(min_hours * 60)",
        "task_minutes <= round(min_hours * 60)",
        TASK_PAY,
    ),
    # Pay per task: an accepted task is paid on the verdict day, not when it was submitted.
    "task-paid-on-verdict-day": (
        "backend/app/services/tasks.py",
        'add(verdict_on, "accept", on_accept)',
        'add(submitted_on, "accept", on_accept)',
        TASK_PAY,
    ),
    # Pay per task: a block of a project paid per task earns nothing by the hour.
    "task-block-earns-no-hours": (
        "backend/app/models.py",
        "        if self.pays_per_task:\n            return 0.0\n",
        "        if False:\n            return 0.0\n",
        TASK_PAY,
    ),
    # A week already paid out is not billed again.
    "paid-week-not-billed-twice": (
        "backend/app/services/freelance.py",
        "or (source.id, monday_of(e.date)) in paid_weeks",
        "or False",
        TASK_PAY,
    ),
    # IRPF by brackets: each slice of the base at its own rate, not the whole base at each.
    "tax-slice-per-bracket": (
        "backend/app/services/tax.py",
        "total += (top - lower) * rate",
        "total += top * rate",
        ["tests/unit/test_tax.py"],
    ),
    # Net hours take the breaks off the span.
    "net-minutes-less-breaks": (
        "backend/app/services/computations.py",
        "return max(gross - total_break_minutes, 0)",
        "return max(gross, 0)",
        ["tests/unit/test_computations.py"],
    ),
    # Partial leave: the day's target is what is left after the leave, not the leave itself.
    "partial-leave-target": (
        "backend/app/services/computations.py",
        "round(full_target * (1.0 - leave_fraction(entry)), 4)",
        "round(full_target * leave_fraction(entry), 4)",
        ["tests/unit/test_partial_day.py", "tests/unit/test_computations.py"],
    ),
    # Exchange rate of a day: the last one published on or before it, that day included.
    "fx-rate-of-that-day": (
        "backend/app/services/fx.py",
        "days = [d for d in series if d <= on]",
        "days = [d for d in series if d < on]",
        ["tests/api/test_fx.py", "tests/api/test_fx_currencies.py"],
    ),
    # The month of the alta counts by its days, charged with the next one.
    "alta-day-ignored": (
        "backend/app/services/tax.py",
        "part = 0.0 if start.day == 1 else min(30, _month_end(start).day - start.day + 1) / 30",
        "part = 0.0",
        ["tests/unit/test_flow.py", f"{FLOW}::TestTheYearOfTheAlta"],
    ),
    # The tarifa plana is twelve full months, not thirteen.
    "flat-year-one-month-more": (
        "backend/app/services/tax.py",
        "nth < r.tarifa_plana_months)",
        "nth <= r.tarifa_plana_months)",
        ["tests/unit/test_flow.py"],
    ),
    # A purchase written off in parts counts its days, not its price.
    "write-off-whole-price": (
        "backend/app/services/tax.py",
        "return 0.0 if days <= 0 else min(amount, amount * rate * days / 365)",
        "return 0.0 if days <= 0 else amount",
        ["tests/unit/test_flow.py", f"{FLOW}::TestTheYearOfTheAlta"],
    ),
    # ... and the year after counts only its own days.
    "write-off-counts-last-year-again": (
        "backend/app/services/flow.py",
        "until, r.write_off_rate) - before",
        "until, r.write_off_rate)",
        [f"{FLOW}::TestTheQuarters"],
    ),
    # A 130 takes off what the earlier ones really paid, not what was worked out.
    "paid-130-not-taken-off": (
        "backend/app/services/tax.py",
        "earlier += payment if really is None else really",
        "earlier += payment",
        [f"{FLOW}::TestTheQuarters"],
    ),
    # A deadline on a weekend is the Monday after.
    "deadline-on-a-weekend": (
        "backend/app/services/tax.py",
        "return d + timedelta(days=7 - d.weekday()) if d.weekday() >= 5 else d",
        "return d",
        ["tests/unit/test_flow.py", f"{FLOW}::TestTheYearAskedFor"],
    ),
    # The last day of a deadline is still in time.
    "late-on-the-last-day": (
        "backend/app/services/flow.py",
        "deadline is not None and today > deadline",
        "deadline is not None and today >= deadline",
        [f"{FLOW}::TestTheYearAskedFor"],
    ),
    # A RETA expense covers its month: the cuota is not expected on top of it.
    "written-reta-expected-again": (
        "backend/app/services/flow.py",
        "        if m in written:\n            continue\n",
        "",
        [f"{FLOW}::TestTheReta::test_marking_them_paid_in_any_order"],
    ),
    # The return is what the 130s leave of the share, not the share again.
    "return-not-less-the-130s": (
        "backend/app/services/flow.py",
        "rest = max(0.0, money(held - in_quarters))",
        "rest = held",
        [f"{FLOW}::TestTheYearOfTheAlta"],
    ),
    # What last year left unpaid is shown and adds to no total.
    "carried-in-the-total": (
        "backend/app/services/flow.py",
        '"total": held,',
        '"total": money(held + sum(i["amount"] for i in carried_tax)),',
        [f"{FLOW}::TestCarried"],
    ),
    # The RETA goes to the state: it is in Tax, and it is not a cost of the work.
    "reta-is-spending": (
        "backend/app/services/flow.py",
        '(fees if c.category == "reta" else rest)',
        '(fees if c.category == "RETA" else rest)',
        [f"{FLOW}::TestTheReta", f"{FLOW}::TestCarried"],
    ),
    # The tramo of the RETA takes off this year's part of what was bought in earlier years.
    "tramo-without-older-purchases": (
        "backend/app/services/flow.py",
        "            older=older,\n",
        "",
        [FLOW],
    ),
    # The same expense in capitals is the same one, with an accent too.
    "twin-in-capitals": (
        "backend/app/routers/freelance_costs.py",
        "if row.what.casefold() in {what.casefold() for what in alike}:",
        "if row.what in set(alike):",
        [COSTS],
    ),
    # In another country an expense without a name has no Spanish one.
    "spanish-names-abroad": (
        "backend/app/routers/freelance_costs.py",
        'if get_country(session) == "ES" else LABELS_ABROAD',
        "if get_country(session) else LABELS_ABROAD",
        [COSTS],
    ),
    # The same expense twice is refused.
    "expense-twice": (
        "backend/app/routers/freelance_costs.py",
        "if row.what.casefold() in {what.casefold() for what in alike}:",
        "if False:",
        [f"{COSTS}::TestTheSameTwice::test_the_same_one_is_a_conflict"],
    ),
    # A quarter is paid after its last day, not on it.
    "tax-paid-on-the-last-day": (
        "backend/app/routers/freelance_costs.py",
        "if body.paid_on <= end:",
        "if body.paid_on < end:",
        [f"{COSTS}::TestPayingATax"],
    ),
    # The wipe takes the expenses and the tax payments too.
    "wipe-keeps-the-expenses": (
        "backend/app/routers/admin.py",
        "    session.execute(delete(FreelanceExpense))\n"
        "    session.execute(delete(FreelanceTaxPayment))\n"
        "    session.commit()\n",
        "    session.commit()\n",
        [f"{COSTS}::TestTheWipe"],
    ),
    # The day of the alta is in the backup.
    "backup-loses-the-alta": (
        "backend/app/routers/backup.py",
        "                start_date=t.start_date,\n",
        "",
        [f"{COSTS}::TestTheBackup"],
    ),
}


def plant(name):
    rel, old, new, tests = PLANTS[name]
    path = ROOT / rel
    raw = path.read_bytes()
    before = hashlib.sha256(raw).hexdigest()
    text = raw.decode("utf-8")
    # A Windows checkout has CRLF: match on LF and write the file back the way it was.
    crlf = "\r\n" in text
    text = text.replace("\r\n", "\n")
    if text.count(old) != 1:
        print(f"{name}: the text appears {text.count(old)} times in {rel}, not once")
        return False
    planted = text.replace(old, new)
    if crlf:
        planted = planted.replace("\n", "\r\n")
    try:
        path.write_bytes(planted.encode("utf-8"))
        run = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "--tb=no",
                "-rf",
                "-p",
                "no:cacheprovider",
                *tests,
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    finally:
        path.write_bytes(raw)
    intact = hashlib.sha256(path.read_bytes()).hexdigest() == before
    red = run.returncode == 1  # 1 is "tests failed"; anything else did not run them
    failed = sum(line.startswith("FAILED") for line in run.stdout.splitlines())
    verdict = (
        f"red ({failed} failed)" if red else f"GREEN, the tests miss it (exit {run.returncode})"
    )
    print(f"{name}: {verdict}; {rel} intact: {intact}", flush=True)
    if not intact:
        sys.exit(f"{rel} was not restored byte for byte")
    return red


if __name__ == "__main__":
    names = sys.argv[1:] or list(PLANTS)
    sys.exit(0 if all([plant(n) for n in names]) else 1)
