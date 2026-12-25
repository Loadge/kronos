"""Backup and restore — full data portability.

GET  /api/backup   → download a self-contained JSON snapshot
POST /api/restore  → wipe current entries and reimport from snapshot

The backup format is intentionally simple (version 13):
{
  "version": 13,
  "exported_at": "<ISO-8601 UTC>",
  "settings": { "daily_target_hours": 8.0, "cumulative_start_date": "2025-01-01" },
  "entries": [
    { "date": "2025-03-10", "day_type": "work", "fraction": 1.0,
      "start_time": "09:00", "end_time": "17:30",
      "notes": null, "breaks": [{"break_minutes": 60, "start_time": null, "end_time": null}] },
    ...
  ],
  "plans": [
    { "date": "2025-12-24", "day_type": "vacation", "fraction": 1.0, "notes": "Christmas" },
    ...
  ],
  "accounts": [ { "id": 1, "name": "Deutsche Bank", "currency": "EUR", "kind": "bank", ... } ],
  "income_sources": [ { "id": 1, "name": "ACME", "hourly_rate": 90.0, "currency": "USD", ... } ],
  "freelance_blocks": [ { "date": "2026-03-02", "source_id": 1, "minutes": 120, ... } ],
  "freelance_tax_years": [ { "year": 2026, "salary_annual": 55000.0, ... } ],
  "freelance_payouts": [ { "source_id": 1, "week_start": "2026-03-02", "amount": 900.0, ... } ],
  "freelance_projects": [ { "id": 1, "source_id": 1, "name": "Reviews", "rules": [ ... ] } ],
  "freelance_tasks": [ { "id": 1, "project_id": 1, "name": "task A",
                         "started_at": "2026-03-02T09:00:00", "submitted_at": null, ... } ],
  "freelance_machine_spans": [ { "task_id": 1, "started_at": "2026-03-02T20:28:00",
                                 "ended_at": "2026-03-02T22:10:00", "label": null } ],
  "freelance_client_timer": [ { "source_id": 1, "date": "2026-03-02", "minutes": 98 } ],
  "freelance_expenses": [ { "date": "2026-03-31", "category": "reta", "what": "March",
                            "amount": 88.56, "paid_on": "2026-03-31", ... } ],
  "freelance_tax_payments": [ { "year": 2026, "period": "Q1", "paid_on": "2026-04-17",
                                "amount": 310.2 } ]
}

Version 13 adds what the activity cost (``freelance_expenses``), the tax payments that were made
(``freelance_tax_payments``, one per year and period: twice the same is a 422) and, on a tax year,
its ``start_date``, the day of the alta. Both lists are data, so every restore wipes them; an older
file has none, and its tax years have no start date.

Version 12 stops anything from running: there is no ``freelance_timers`` and every machine span
has its ``ended_at`` (an end typed by hand). A file of version 11 or older may still hold running
time or a machine span that never ended, and restores them by the rule of migration 0020, closed at
the moment of the restore: a machine span still running ends then; my running time becomes blocks
from its start to then, on the tasks it was on (shared when on several), split at midnight and cut
so that they never overlap a block of mine the file already has (the blocks of the file win).

Version 11 gives a task its range: ``started_at`` (when it began) and ``submitted_at`` (the moment
it was submitted; ``submitted_on`` stays and is always its date). A file of version 10 or older
restores with the rule the migration used: ``started_at`` is the earliest of the task's timed
blocks, machine spans and running time and the 00:00 of its blocks entered as hours, else 00:00
of the day of the restore; a ``submitted_on`` without a time is 23:59. A ``submitted_at`` that is
not on its ``submitted_on`` is a 422. Time already in a file is not checked against the range:
a restore gives back what was saved.

Version 10 is shared time: a block carries ``also_task_ids``, the other tasks it is shared with
besides its ``task_id`` (the first one), and my running time is a list, ``freelance_timers``, one
row per task I am on. A file of version 9 or older has the single ``freelance_timer`` instead and
still restores. An id of an unknown task, of a task of another source than the block's, the first
task again, a task twice, or a block without a first task that has others, is a 422.

Version 9 adds to every rule of ``freelance_projects`` what a task pays: ``pay_per_task`` and, when
it is on, ``on_submit``, ``on_accept``, ``hourly_rate``, ``hourly_from`` and ``hourly_cap``. A rule
that says an amount without ``pay_per_task``, or an hourly limit without ``hourly_rate``, is a 422.
A file of versions 1 to 8 has none of them: its rules are by the hour, as they always were.

Version 8 adds ``freelance_client_timer``: what the client's own timer showed for a day of a
source, typed by hand. It is data, so every restore wipes it; a row of an unknown source is a
422, and so are two rows for the same source and day. An older file has none.

Version 7 adds the tasks and removes nothing: the projects of the sources (with their ids and
their dated rules), the tasks (with their ids), ``task_id`` on a block, the machine spans and my
running time (``freelance_timer``, null when nothing runs). A restore refuses with a 422 a
project of an unknown source, a task of an unknown project, a block, a span or a timer of an
unknown task, and a block whose task belongs to another source. Tasks, spans and the timer are
data, so every restore wipes them; projects go with the sources. A file of an older version
restores none of them, and its blocks have no task.

Version 6 drops what the chains replaced: no account ``role``, no source ``default_account_id`` /
``default_from_account_id``, no payout ``sent_amount`` / ``sent_currency`` / ``from_account_id``.
A file of an older version still restores and may hold them: the role is read and ignored, a
source's defaults become its chain when the file has none for it, and a payout's sent side and
arrival become its legs when the file has none for it, by the rule the migration that dropped
those columns used. A payout's account is always its last leg's.
Accounts (where a payout landed, each with a currency, with their ids) and, on a payout, its
account, where its rate came from and the day it is of ride in version 4 as optional keys: a file
without them restores no accounts and leaves the current ones alone.
Version 5 adds the chain of accounts and the hand-made order, and removes nothing (the older keys
stay): every account and every income source carries its ``position``; a source its ``chain``,
the account ids it is usually paid through, in order; a payout its ``legs``, a list of
``{account_id, amount, fixed}`` from the first account to the last, the last being what the payout
is worth (its amount and its account's currency are the payout's own). A restore takes them as the
file says and refuses with a 422 naming the payout's week or the source's name a leg or a chain
that names an unknown account, that has more than four accounts or one twice, or a last leg that
is not the payout's amount and currency. A file without them (versions 1 to 4, or a payout without
``legs`` or with an empty list) is given them by the rule the migration used: a payout's legs from
its account, its sent side and its amount (making a "USD account" for a side that has none), a
source's chain from "Paid from" then "Paid into" (once if the same, an archived account left out),
the positions in the order shown before (the default first, then by id). So a restore never leaves
a payout without legs.
Version 4 adds the freelance payouts: what a source paid for an ISO week, in the source's
currency, with the exchange rate it was saved with; they reference the sources' ids like the
blocks do, and a file of an older version restores none (they are data, so they are wiped).
Version 3 adds the freelance side: the income sources (with their ids, which the blocks
reference), the hour blocks with the rate, currency and exchange rate they were saved with,
and the tax inputs per year; the settings gain the projection's two numbers. Version 2 added
``fraction`` to every entry — partial leave days also carry the hours worked. Older files still
restore (no fraction → whole day, no freelance → none); an older Kronos refuses a newer file
rather than silently dropping what it does not know.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, time
from datetime import date as date_

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import Response
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.database import get_session
from app.models import (  # Break imported for explicit pre-delete
    Account,
    Break,
    ClientTimerDay,
    FreelanceBlock,
    FreelanceBlockTask,
    FreelanceExpense,
    FreelancePayout,
    FreelanceProject,
    FreelanceProjectRule,
    FreelanceTask,
    FreelanceTaxPayment,
    FreelanceTaxYear,
    IncomeSource,
    MachineSpan,
    PayoutLeg,
    Plan,
    SourceAccount,
    WorkEntry,
)
from app.schemas import (
    BACKUP_VERSION,
    SUPPORTED_BACKUP_VERSIONS,
    ConfigOut,
    DailyTargetRow,
    FreelancePayoutBackup,
    RestoreIn,
)
from app.services import chains, countries, numbers, plan, task_range
from app.services import tasks as task_math
from app.services.clock import local_today
from app.services.computations import DailyTargetSchedule
from app.services.settings import (
    PROFILE_EMPLOYER,
    PROFILE_EXTRA,
    PROFILE_NAME,
    get_country,
    get_cumulative_start_date,
    get_daily_target_hours,
    get_daily_target_schedule,
    get_freelance_days_off,
    get_freelance_hours_per_week,
    get_number_format,
    get_profile,
    set_country,
    set_cumulative_start_date,
    set_daily_target_hours,
    set_daily_target_schedule,
    set_freelance_days_off,
    set_freelance_hours_per_week,
    set_number_format,
    set_profile_field,
)
from app.services.views import entry_from_body

router = APIRouter(prefix="/api", tags=["backup"])


def _refuse(message: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, message)


def _earliest_by_task(payload, timers) -> dict[int, datetime]:
    """For a file that says no start for a task (version 10 or older): the earliest moment written
    on it, by the rule of migration 0019. A timed block counts from its start, a block entered as
    hours from 00:00 of its day; machine spans and my running time from their start."""
    found: dict[int, datetime] = {}

    def note(task_id: int, moment: datetime) -> None:
        if task_id not in found or moment < found[task_id]:
            found[task_id] = moment

    for b in payload.freelance_blocks:
        moment = datetime.combine(b.date, time(0, 0))
        if b.start_time and b.end_time:
            moment = moment.replace(hour=int(b.start_time[:2]), minute=int(b.start_time[3:5]))
        for task_id in ([] if b.task_id is None else [b.task_id]) + list(b.also_task_ids):
            note(task_id, moment)
    for m in payload.freelance_machine_spans:
        note(m.task_id, m.started_at)
    for t in timers:
        note(t.task_id, t.started_at)
    return found


def _running_time_as_blocks(
    payload, timers, task_project, project_source, until: datetime
) -> list[FreelanceBlock]:
    """My running time in an older file, as the blocks it becomes: from its start to ``until``, on
    the tasks it was on (the first timer's task first, the others shared), one per day (a block
    ends at 23:59 at the latest) and cut so that none overlaps a block the file already has."""
    if not timers:
        return []
    began = timers[0].started_at
    sources = {s.id: s for s in payload.income_sources}
    source = sources[project_source[task_project[timers[0].task_id]]]
    taken: dict[date_, list[tuple[str, str]]] = {}
    for b in payload.freelance_blocks:
        if b.start_time and b.end_time:
            taken.setdefault(b.date, []).append((b.start_time, b.end_time))
    fx_of = {(b.source_id, b.date): b.fx_rate for b in payload.freelance_blocks if b.fx_rate}
    blocks = []
    for day, start, end, _ in task_math.split_at_midnight(began, until):
        for lo, hi in plan.free_gaps(start, end, taken.get(day, [])):
            blocks.append(
                FreelanceBlock(
                    links=[FreelanceBlockTask(task_id=t.task_id) for t in timers[1:]],
                    date=day,
                    source_id=source.id,
                    minutes=int(hi[:2]) * 60 + int(hi[3:]) - int(lo[:2]) * 60 - int(lo[3:]),
                    start_time=lo,
                    end_time=hi,
                    rate=source.hourly_rate,
                    currency=source.currency,
                    fx_rate=None if source.currency == "EUR" else fx_of.get((source.id, day)),
                    task_id=timers[0].task_id,
                )
            )
    return blocks


def _positions(rows: list[tuple[int, bool, int | None]]) -> dict[int, int]:
    """id -> position for a list of (id, is_default, position in the file). A file that gives
    every row its position is taken as it says; otherwise the rows are numbered from 0 in the
    order they were shown before positions existed: the default first, then by id."""
    if all(position is not None for _, _, position in rows):
        return {row_id: position for row_id, _, position in rows}
    ordered = sorted(rows, key=lambda r: (not r[1], r[0]))
    return {row_id: i for i, (row_id, _, _) in enumerate(ordered)}


def _check_legs(
    p: FreelancePayoutBackup,
    account_info: dict[int, tuple[str, bool]],
    known_accounts: set[int],
) -> None:
    """422, naming the payout's week, unless its legs (when it has any) are a chain: at most four
    known accounts, none twice, the last one being the payout's own amount and currency."""
    if not p.legs:
        return
    week = p.week_start.isoformat()
    if len(p.legs) > chains.MAX_LEGS:
        raise _refuse(f"freelance payout for week {week} has more than {chains.MAX_LEGS} legs")
    ids = [leg.account_id for leg in p.legs]
    for account_id in ids:
        if account_id not in known_accounts:
            raise _refuse(
                f"freelance payout for week {week} references unknown account {account_id}"
            )
    if len(set(ids)) != len(ids):
        raise _refuse(f"freelance payout for week {week} has the same account twice in its chain")
    last = p.legs[-1]
    if abs(last.amount - p.amount) > 1e-9:
        raise _refuse(
            f"freelance payout for week {week}: its last leg is {last.amount} "
            f"but the payout is {p.amount}"
        )
    if account_info[last.account_id][0] != p.currency:
        raise _refuse(
            f"freelance payout for week {week}: its last leg is in "
            f"{account_info[last.account_id][0]} but the payout is in {p.currency}"
        )


@router.get("/backup")
def download_backup(session: Session = Depends(get_session)) -> Response:
    """Return a self-contained JSON snapshot as a file download."""
    settings = ConfigOut(
        daily_target_hours=get_daily_target_hours(session),
        daily_target_schedule=[
            DailyTargetRow(effective_from=eff, hours=hours)
            for eff, hours in get_daily_target_schedule(session).rows
        ],
        cumulative_start_date=get_cumulative_start_date(session),
        country=get_country(session),
        number_format=get_number_format(session),
        freelance_hours_per_week=get_freelance_hours_per_week(session),
        freelance_days_off=get_freelance_days_off(session),
        **get_profile(session),
    )

    rows = session.scalars(select(WorkEntry).order_by(WorkEntry.date)).all()
    entries = [
        {
            "date": e.date.isoformat(),
            "day_type": e.day_type,
            "fraction": e.fraction,
            "start_time": e.start_time,
            "end_time": e.end_time,
            "notes": e.notes,
            # A break keeps its time range when it was entered as one (older files only
            # have the minutes; they restore as untimed breaks).
            "breaks": [
                {
                    "break_minutes": b.break_minutes,
                    "start_time": b.start_time,
                    "end_time": b.end_time,
                }
                for b in e.breaks
            ],
        }
        for e in rows
    ]

    plans = [
        {
            "date": p.date.isoformat(),
            "day_type": p.day_type,
            "fraction": p.fraction,
            "notes": p.notes,
        }
        for p in session.scalars(select(Plan).order_by(Plan.date))
    ]

    accounts = [
        {
            "id": a.id,
            "name": a.name,
            "currency": a.currency,
            "kind": a.kind,
            "is_default": bool(a.is_default),
            "archived": bool(a.archived),
            "created_at": a.created_at.isoformat(),
            "position": a.position,
        }
        for a in session.scalars(select(Account).order_by(Account.id))
    ]
    income_sources = [
        {
            "id": s.id,
            "name": s.name,
            "hourly_rate": s.hourly_rate,
            "currency": s.currency,
            "is_default": bool(s.is_default),
            "archived": bool(s.archived),
            "position": s.position,
            "chain": [link.account_id for link in s.chain],
        }
        for s in session.scalars(select(IncomeSource).order_by(IncomeSource.id))
    ]
    freelance_blocks = [
        {
            "date": b.date.isoformat(),
            "source_id": b.source_id,
            "minutes": b.minutes,
            "start_time": b.start_time,
            "end_time": b.end_time,
            "notes": b.notes,
            "rate": b.rate,
            "currency": b.currency,
            "fx_rate": b.fx_rate,
            "task_id": b.task_id,
            "also_task_ids": [ln.task_id for ln in b.links],
        }
        for b in session.scalars(
            select(FreelanceBlock).order_by(FreelanceBlock.date, FreelanceBlock.id)
        )
    ]
    freelance_projects = [
        {
            "id": pr.id,
            "source_id": pr.source_id,
            "name": pr.name,
            "archived": bool(pr.archived),
            "position": pr.position,
            "rules": [
                {
                    "valid_from": r.valid_from.isoformat(),
                    "counts_machine": bool(r.counts_machine),
                    "min_hours": r.min_hours,
                    "target_hours": r.target_hours,
                    "pay_per_task": bool(r.pay_per_task),
                    "on_submit": r.on_submit,
                    "on_accept": r.on_accept,
                    "hourly_rate": r.hourly_rate,
                    "hourly_from": r.hourly_from,
                    "hourly_cap": r.hourly_cap,
                }
                for r in pr.rules
            ],
        }
        for pr in session.scalars(select(FreelanceProject).order_by(FreelanceProject.id))
    ]
    freelance_tasks = [
        {
            "id": t.id,
            "project_id": t.project_id,
            "name": t.name,
            "started_at": t.started_at.isoformat(),
            "submitted_on": None if t.submitted_on is None else t.submitted_on.isoformat(),
            "submitted_at": None if t.submitted_at is None else t.submitted_at.isoformat(),
            "verdict": t.verdict,
            "verdict_on": None if t.verdict_on is None else t.verdict_on.isoformat(),
            "position": t.position,
        }
        for t in session.scalars(select(FreelanceTask).order_by(FreelanceTask.id))
    ]
    freelance_machine_spans = [
        {
            "task_id": m.task_id,
            "started_at": m.started_at.isoformat(),
            "ended_at": m.ended_at.isoformat(),
            "label": m.label,
        }
        for m in session.scalars(
            select(MachineSpan).order_by(MachineSpan.started_at, MachineSpan.id)
        )
    ]
    freelance_client_timer = [
        {"source_id": c.source_id, "date": c.date.isoformat(), "minutes": c.minutes}
        for c in session.scalars(
            select(ClientTimerDay).order_by(ClientTimerDay.date, ClientTimerDay.source_id)
        )
    ]
    freelance_payouts = [
        {
            "source_id": p.source_id,
            "week_start": p.week_start.isoformat(),
            "amount": p.amount,
            "currency": p.currency,
            "fx_rate": p.fx_rate,
            "note": p.note,
            "account_id": p.account_id,
            "rate_source": p.rate_source,
            "rate_date": None if p.rate_date is None else p.rate_date.isoformat(),
            "legs": [
                {"account_id": leg.account_id, "amount": leg.amount, "fixed": bool(leg.fixed)}
                for leg in p.legs
            ],
        }
        for p in session.scalars(
            select(FreelancePayout).order_by(FreelancePayout.week_start, FreelancePayout.id)
        )
    ]
    freelance_tax_years = [
        {
            "year": t.year,
            "salary_annual": t.salary_annual,
            "tarifa_plana": bool(t.tarifa_plana),
            "inicio_actividad": bool(t.inicio_actividad),
            "set_aside_share": t.set_aside_share,
            "gestoria_annual": t.gestoria_annual,
            "other_expenses": t.other_expenses,
            "start_date": None if t.start_date is None else t.start_date.isoformat(),
        }
        for t in session.scalars(select(FreelanceTaxYear).order_by(FreelanceTaxYear.year))
    ]
    freelance_expenses = [
        {
            "date": e.date.isoformat(),
            "category": e.category,
            "what": e.what,
            "amount": e.amount,
            "paid_on": None if e.paid_on is None else e.paid_on.isoformat(),
            "deductible_share": e.deductible_share,
            "spread": bool(e.spread),
        }
        for e in session.scalars(
            select(FreelanceExpense).order_by(FreelanceExpense.date, FreelanceExpense.id)
        )
    ]
    freelance_tax_payments = [
        {
            "year": p.year,
            "period": p.period,
            "paid_on": p.paid_on.isoformat(),
            "amount": p.amount,
        }
        for p in session.scalars(
            select(FreelanceTaxPayment).order_by(
                FreelanceTaxPayment.year, FreelanceTaxPayment.period
            )
        )
    ]

    payload = {
        "version": BACKUP_VERSION,
        "exported_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "settings": settings.model_dump(mode="json", exclude={"new_database"}),
        "entries": entries,
        "plans": plans,
        "accounts": accounts,
        "income_sources": income_sources,
        "freelance_blocks": freelance_blocks,
        "freelance_tax_years": freelance_tax_years,
        "freelance_payouts": freelance_payouts,
        "freelance_projects": freelance_projects,
        "freelance_tasks": freelance_tasks,
        "freelance_machine_spans": freelance_machine_spans,
        "freelance_client_timer": freelance_client_timer,
        "freelance_expenses": freelance_expenses,
        "freelance_tax_payments": freelance_tax_payments,
    }

    filename = f"kronos_backup_{date_.today().isoformat()}.json"
    return Response(
        content=json.dumps(payload, indent=2, ensure_ascii=False),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/restore", status_code=200)
def restore_backup(
    payload: RestoreIn,
    session: Session = Depends(get_session),
) -> dict[str, int]:
    """Wipe the current entry set and reimport from a backup payload.

    Settings are also restored when ``payload.settings`` is present.
    Entries are validated by the same rules as the normal create endpoint
    (Pydantic raises 422 before we touch the DB if anything is invalid).
    """
    if payload.version not in SUPPORTED_BACKUP_VERSIONS:
        supported = ", ".join(str(v) for v in SUPPORTED_BACKUP_VERSIONS)
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"unsupported backup version {payload.version!r}; supported: {supported}",
        )

    # Delete breaks first, then entries.  We do this explicitly rather than
    # relying on the FK ondelete=CASCADE so the operation is correct even in
    # environments where PRAGMA foreign_keys is not set (e.g. the test engine).
    session.execute(delete(Break))
    session.execute(delete(WorkEntry))
    session.execute(delete(Plan))
    # What hangs from a task goes before the tasks: tasks and spans are data.
    session.execute(delete(ClientTimerDay))
    session.execute(delete(MachineSpan))
    session.execute(delete(FreelanceBlockTask))
    session.execute(delete(FreelanceBlock))
    session.execute(delete(FreelanceTask))
    # The legs go before their payouts, for the same reason as the breaks above.
    session.execute(delete(PayoutLeg))
    session.execute(delete(FreelancePayout))
    session.execute(delete(FreelanceExpense))
    session.execute(delete(FreelanceTaxPayment))
    # Sources and tax years are settings-like, but a file with freelance data replaces
    # them (its blocks reference its sources' ids); a file without leaves them alone.
    has_freelance = bool(
        payload.accounts
        or payload.income_sources
        or payload.freelance_blocks
        or payload.freelance_tax_years
        or payload.freelance_payouts
        or payload.freelance_projects
    )
    if has_freelance:
        # Projects go with their sources (a file's projects reference its sources' ids).
        session.execute(delete(FreelanceProjectRule))
        session.execute(delete(FreelanceProject))
        session.execute(delete(FreelanceTaxYear))
        session.execute(delete(SourceAccount))
        session.execute(delete(IncomeSource))
    if payload.accounts:
        session.execute(delete(Account))
    session.flush()

    known_sources = {s.id for s in payload.income_sources}
    known_accounts = {a.id for a in payload.accounts}
    if not payload.accounts:  # an older file: the accounts stay, and so may be referenced
        known_accounts = set(session.scalars(select(Account.id)))
    names = [a.name.casefold() for a in payload.accounts]
    if len(set(names)) != len(names):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "two accounts in the file share a name"
        )
    for s in payload.income_sources:
        if s.default_account_id is not None and s.default_account_id not in known_accounts:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"source {s.name!r} references unknown account {s.default_account_id}",
            )
        if (
            s.default_from_account_id is not None
            and s.default_from_account_id not in known_accounts
        ):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"source {s.name!r} references unknown account {s.default_from_account_id}",
            )
    # What each account is, to check a chain against: the file's accounts, or (a file without
    # any) the ones the database keeps.
    if payload.accounts:
        account_info = {a.id: (a.currency, a.archived) for a in payload.accounts}
    else:
        account_info = {
            i: (currency, bool(archived))
            for i, currency, archived in session.execute(
                select(Account.id, Account.currency, Account.archived)
            )
        }
    usable = {i for i, (_, archived) in account_info.items() if not archived}
    source_chains: dict[int, list[int]] = {}
    for s in payload.income_sources:
        if s.chain is None:  # an older file: "Paid from", then "Paid into"
            source_chains[s.id] = chains.chain_from_defaults(
                s.default_from_account_id, s.default_account_id, usable
            )
            continue
        if len(s.chain) > chains.MAX_LEGS:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"source {s.name!r} has more than {chains.MAX_LEGS} accounts in its chain",
            )
        if len(set(s.chain)) != len(s.chain):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"source {s.name!r} has the same account twice in its chain",
            )
        for account_id in s.chain:
            if account_id not in known_accounts:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    f"source {s.name!r} references unknown account {account_id}",
                )
        source_chains[s.id] = list(s.chain)
    for b in payload.freelance_blocks:
        if b.source_id not in known_sources:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"freelance block on {b.date.isoformat()} references unknown source {b.source_id}",
            )
    project_source: dict[int, int] = {}
    for pr in payload.freelance_projects:
        if pr.source_id not in known_sources:
            raise _refuse(f"project {pr.name!r} references unknown source {pr.source_id}")
        if pr.id in project_source:
            raise _refuse(f"two projects in the file share the id {pr.id}")
        if len({r.valid_from for r in pr.rules}) != len(pr.rules):
            raise _refuse(f"project {pr.name!r} has two rules that start on the same day")
        project_source[pr.id] = pr.source_id
    if not has_freelance:  # the sources stay, and so do their projects
        project_source = dict(
            session.execute(select(FreelanceProject.id, FreelanceProject.source_id)).all()
        )
    task_project: dict[int, int] = {}
    for t in payload.freelance_tasks:
        if t.project_id not in project_source:
            raise _refuse(f"task {t.name!r} references unknown project {t.project_id}")
        if t.id in task_project:
            raise _refuse(f"two tasks in the file share the id {t.id}")
        task_project[t.id] = t.project_id
    for b in payload.freelance_blocks:
        if b.task_id is None:
            continue
        if b.task_id not in task_project:
            raise _refuse(
                f"freelance block on {b.date.isoformat()} references unknown task {b.task_id}"
            )
        if project_source[task_project[b.task_id]] != b.source_id:
            raise _refuse(
                f"freelance block on {b.date.isoformat()} is billed to a source "
                f"its task {b.task_id} does not belong to"
            )
    for b in payload.freelance_blocks:
        if not b.also_task_ids:
            continue
        if b.task_id is None:
            raise _refuse(
                f"freelance block on {b.date.isoformat()} is shared but has no first task"
            )
        if len(set(b.also_task_ids)) != len(b.also_task_ids) or b.task_id in b.also_task_ids:
            raise _refuse(f"freelance block on {b.date.isoformat()} has a task twice")
        for task_id in b.also_task_ids:
            if task_id not in task_project:
                raise _refuse(
                    f"freelance block on {b.date.isoformat()} references unknown task {task_id}"
                )
            if project_source[task_project[task_id]] != b.source_id:
                raise _refuse(
                    f"freelance block on {b.date.isoformat()} is billed to a source "
                    f"its task {task_id} does not belong to"
                )
    for m in payload.freelance_machine_spans:
        if m.task_id not in task_project:
            raise _refuse(
                f"machine span of {m.started_at.isoformat()} references unknown task {m.task_id}"
            )
    # A file of version 9 or older says the one task I am on as ``freelance_timer``.
    timers = list(payload.freelance_timers)
    if payload.freelance_timer is not None:
        timers.append(payload.freelance_timer)
    for t in timers:
        if t.task_id not in task_project:
            raise _refuse(f"the running time references unknown task {t.task_id}")
    if len({t.task_id for t in timers}) != len(timers):
        raise _refuse("the running time has a task twice")
    if len({project_source[task_project[t.task_id]] for t in timers}) > 1:
        raise _refuse("the running time is on tasks of different income sources")
    typed_days: set[tuple[int, object]] = set()
    for c in payload.freelance_client_timer:
        if c.source_id not in known_sources:
            raise _refuse(
                f"client timer total of {c.date.isoformat()} references unknown income "
                f"source {c.source_id}"
            )
        if (c.source_id, c.date) in typed_days:
            raise _refuse(
                f"two client timer totals for source {c.source_id} on {c.date.isoformat()}"
            )
        typed_days.add((c.source_id, c.date))
    for p in payload.freelance_payouts:
        if p.source_id not in known_sources:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"freelance payout for week {p.week_start.isoformat()} "
                f"references unknown source {p.source_id}",
            )
        if p.account_id is not None and p.account_id not in known_accounts:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"freelance payout for week {p.week_start.isoformat()} "
                f"references unknown account {p.account_id}",
            )
        if p.from_account_id is not None and p.from_account_id not in known_accounts:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"freelance payout for week {p.week_start.isoformat()} "
                f"references unknown account {p.from_account_id}",
            )
        _check_legs(p, account_info, known_accounts)
    # Positions as the file says; a file without them keeps the order shown before: the default
    # first, then by id.
    account_positions = _positions([(a.id, a.is_default, a.position) for a in payload.accounts])
    source_positions = _positions(
        [(s.id, s.is_default, s.position) for s in payload.income_sources]
    )
    for a in payload.accounts:
        session.add(
            Account(
                id=a.id,
                name=a.name,
                currency=a.currency,
                kind=a.kind,
                is_default=a.is_default,
                archived=a.archived,
                position=account_positions[a.id],
                **({} if a.created_at is None else {"created_at": a.created_at}),
            )
        )
    session.flush()
    for s in payload.income_sources:
        session.add(
            IncomeSource(
                id=s.id,
                name=s.name,
                hourly_rate=s.hourly_rate,
                currency=s.currency,
                is_default=s.is_default,
                archived=s.archived,
                position=source_positions[s.id],
                chain=[
                    SourceAccount(position=i, account_id=account_id)
                    for i, account_id in enumerate(source_chains[s.id])
                ],
            )
        )
    session.flush()
    for pr in payload.freelance_projects:
        session.add(
            FreelanceProject(
                id=pr.id,
                source_id=pr.source_id,
                name=pr.name,
                archived=pr.archived,
                position=pr.position,
                rules=[
                    FreelanceProjectRule(
                        valid_from=r.valid_from,
                        counts_machine=r.counts_machine,
                        min_hours=r.min_hours,
                        target_hours=r.target_hours,
                        pay_per_task=r.pay_per_task,
                        on_submit=r.on_submit,
                        on_accept=r.on_accept,
                        hourly_rate=r.hourly_rate,
                        hourly_from=r.hourly_from,
                        hourly_cap=r.hourly_cap,
                    )
                    for r in pr.rules
                ],
            )
        )
    session.flush()
    earliest = _earliest_by_task(payload, timers)
    restore_day = datetime.combine(local_today(), time(0, 0))
    for t in payload.freelance_tasks:
        submitted_at, submitted_on = t.submitted_at, t.submitted_on
        if submitted_at is not None and submitted_on not in (None, submitted_at.date()):
            raise _refuse(f"task {t.name!r} was submitted at a moment that is not on its day")
        if submitted_at is None and submitted_on is not None:
            submitted_at = datetime.combine(submitted_on, time(23, 59))
        if submitted_at is not None:
            submitted_on = submitted_at.date()
        # As the migration: with no time written on it, a task starts today, or at 00:00 of the
        # day it was submitted when that is earlier, so that its range never ends before it begins.
        fallback = restore_day
        if submitted_on is not None:
            fallback = min(restore_day, datetime.combine(submitted_on, time(0, 0)))
        session.add(
            FreelanceTask(
                id=t.id,
                project_id=t.project_id,
                name=t.name,
                started_at=t.started_at or earliest.get(t.id, fallback),
                submitted_on=submitted_on,
                submitted_at=submitted_at,
                verdict=t.verdict,
                verdict_on=t.verdict_on,
                position=t.position,
            )
        )
    session.flush()
    # Nothing runs any more: what an older file says is still running ends at the moment of the
    # restore (the rule of migration 0020).
    closed_at = task_range.now_minute()
    for m in payload.freelance_machine_spans:
        ended_at = m.ended_at if m.ended_at is not None else max(closed_at, m.started_at)
        session.add(
            MachineSpan(
                task_id=m.task_id,
                started_at=m.started_at,
                last_seen_at=m.last_seen_at,
                noticed_at=m.noticed_at,
                ended_at=ended_at,
                end_source=m.end_source or "typed",
                label=m.label,
            )
        )
    for c in payload.freelance_client_timer:
        session.add(ClientTimerDay(source_id=c.source_id, date=c.date, minutes=c.minutes))
    for block in _running_time_as_blocks(payload, timers, task_project, project_source, closed_at):
        session.add(block)
    for b in payload.freelance_blocks:
        session.add(
            FreelanceBlock(
                links=[FreelanceBlockTask(task_id=task_id) for task_id in b.also_task_ids],
                date=b.date,
                source_id=b.source_id,
                minutes=b.minutes,
                start_time=b.start_time,
                end_time=b.end_time,
                notes=b.notes,
                rate=b.rate,
                currency=b.currency,
                fx_rate=b.fx_rate,
                task_id=b.task_id,
            )
        )
    restored: list[tuple[FreelancePayout, FreelancePayoutBackup]] = []
    for p in payload.freelance_payouts:
        payout = FreelancePayout(
            source_id=p.source_id,
            week_start=p.week_start,
            amount=p.amount,
            currency=p.currency,
            fx_rate=p.fx_rate,
            note=p.note,
            account_id=p.account_id,
            rate_source=p.rate_source,
            rate_date=p.rate_date,
        )
        payout.legs.extend(
            PayoutLeg(position=i, account_id=leg.account_id, amount=leg.amount, fixed=leg.fixed)
            for i, leg in enumerate(p.legs or [])
        )
        session.add(payout)
        restored.append((payout, p))
    session.flush()
    # A payout the file gives no legs (an older file, or none written) gets them from what the
    # file says of its arrival and its sent side, in the order the file lists them: a restore
    # never leaves a payout without a chain. The payout's account is its last leg's.
    for payout, p in restored:
        if p.legs:
            payout.account_id = p.legs[-1].account_id
        else:
            chains.legs_from_sides(
                session, payout, p.sent_amount, p.sent_currency, p.from_account_id
            )
    for t in payload.freelance_tax_years:
        session.add(
            FreelanceTaxYear(
                year=t.year,
                salary_annual=t.salary_annual,
                tarifa_plana=t.tarifa_plana,
                inicio_actividad=t.inicio_actividad,
                set_aside_share=t.set_aside_share,
                gestoria_annual=t.gestoria_annual,
                other_expenses=t.other_expenses,
                start_date=t.start_date,
            )
        )
    for e in payload.freelance_expenses:
        session.add(FreelanceExpense(**e.model_dump()))
    periods = [(p.year, p.period) for p in payload.freelance_tax_payments]
    if len(set(periods)) != len(periods):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "two tax payments in the file for one period"
        )
    for p in payload.freelance_tax_payments:
        session.add(FreelanceTaxPayment(**p.model_dump()))

    for entry_in in payload.entries:
        session.add(entry_from_body(entry_in.date, entry_in))

    for plan_in in payload.plans:
        session.add(
            Plan(
                date=plan_in.date,
                day_type=plan_in.day_type.value,
                fraction=plan_in.fraction,
                notes=plan_in.notes,
            )
        )

    if payload.settings:
        set_cumulative_start_date(session, payload.settings.cumulative_start_date)
        # Prefer the full date-effective timeline; older backups without one fall back
        # to the single value (restored non-destructively via set_daily_target_hours).
        if payload.settings.daily_target_schedule:
            set_daily_target_schedule(
                session,
                DailyTargetSchedule.from_rows(
                    [(r.effective_from, r.hours) for r in payload.settings.daily_target_schedule]
                ),
            )
        else:
            set_daily_target_hours(session, payload.settings.daily_target_hours)
        # Profile lines ride in the settings too; older files simply have none.
        set_profile_field(session, PROFILE_NAME, payload.settings.profile_name)
        set_profile_field(session, PROFILE_EMPLOYER, payload.settings.profile_employer)
        set_profile_field(session, PROFILE_EXTRA, payload.settings.profile_extra)
        set_freelance_hours_per_week(session, payload.settings.freelance_hours_per_week)
        set_freelance_days_off(session, payload.settings.freelance_days_off)
        # Region and format: a file from before them keeps the ones the database has.
        given = payload.settings.model_fields_set
        if "country" in given and countries.valid(payload.settings.country):
            set_country(session, payload.settings.country)
        if "number_format" in given and numbers.valid(payload.settings.number_format):
            set_number_format(session, payload.settings.number_format)

    session.commit()
    return {"restored_entries": len(payload.entries)}
