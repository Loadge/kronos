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

# name: (file, exact text, the bug that replaces it, tests that must go red)
PLANTS = {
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
