"""Projects, tasks and their time.

A source has projects, a project has dated rules and tasks, and a task collects time of two kinds:
mine (ordinary freelance blocks that carry the task) and its machine's (``MachineSpan``). Nothing
runs: time is written by hand as closed blocks and spans, in the past or ahead of now. The part
up to now counts (hours, money, my clock); the part ahead is a plan and counts nothing until the
clock passes it (``services.plan``). The figures of a task come from ``services.tasks``.

    /api/freelance/projects            the projects and their rules
    /api/freelance/tasks               the tasks, with their figures
    /api/freelance/tasks/{id}/my-time  write my time on the task, over what is there
    /api/freelance/blocks/{id}/split   cut a block of mine in two
    /api/freelance/blocks/{id}/to-machine   a block of mine becomes a machine span of a task
    /api/freelance/tasks/{id}/machine-spans   write a machine span (overlaps of the task merge)
    /api/freelance/machine-spans/{id}  correct, cut, delete a span, or make it a block of mine
    /api/freelance/spans               every span between two days, mine and the machines'
    /api/freelance/tasks/{id}/submit   and /verdict, /reopen: what happened to the task
    /api/freelance/tasks/{id}/log      every span of the task, in order
    /api/freelance/client-timer        the client timer's total of a day, typed, and the gap
    /api/freelance/bench               the tasks, their blocks and spans between two days

Every moment is the wall clock in the app's time zone, to the minute (``services.clock``), so a
bot in another zone and the browser agree on when something started.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_session
from app.models import (
    ClientTimerDay,
    FreelanceBlock,
    FreelanceBlockTask,
    FreelancePayout,
    FreelanceProject,
    FreelanceProjectRule,
    FreelanceTask,
    IncomeSource,
    MachineSpan,
)
from app.routers.freelance import (
    _task_or_422,
    also_out,
    block_out,
    block_rows,
    fx_for,
    overlap_message,
    overlapping_block,
    rates_due,
)
from app.schemas import (
    AtIn,
    BenchBlockOut,
    BenchOut,
    BenchTaskOut,
    ClientTimerIn,
    ClientTimerOut,
    FreelanceBlockOut,
    FreelanceProjectIn,
    FreelanceProjectOut,
    FreelanceProjectUpdate,
    FreelanceTaskIn,
    FreelanceTaskOut,
    FreelanceTaskUpdate,
    MachineSpanIn,
    MachineSpanOut,
    MyTimeBlockOut,
    MyTimeCut,
    MyTimeIn,
    ProjectRuleIn,
    ProjectRuleOut,
    SpanOut,
    SubmitIn,
    TaskBlockOut,
    TaskLogRow,
    TaskPayEventOut,
    TaskPayOut,
    ToMachineIn,
    ToMachineOut,
    VerdictIn,
)
from app.services import currencies, freelance, plan, task_range
from app.services import tasks as task_figures

router = APIRouter(prefix="/api/freelance", tags=["tasks"], dependencies=[Depends(rates_due)])

# A moment may run a little ahead of the server's clock (a phone a minute fast), not more. It
# bounds the moment a task is submitted at, and the start of a task; time written on a task may
# be as far ahead as it likes.
FUTURE_SLACK = task_range.SLACK
_now = task_range.now_minute

# What an end typed by hand is called in ``freelance_machine_spans.end_source``: every span written
# now has it.
TYPED = "typed"


def _conflict(message: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, message)


def _refuse(message: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, message)


def _moment(at: datetime | None, now: datetime) -> datetime:
    """``at`` when given, else now; never later than now."""
    if at is None:
        return now
    if at > now + FUTURE_SLACK:
        raise _refuse(f"{at.isoformat(timespec='minutes')} has not happened yet")
    return at


def _project_or_404(session: Session, project_id: int) -> FreelanceProject:
    project = session.get(FreelanceProject, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "project not found")
    return project


def _task_or_404(session: Session, task_id: int) -> FreelanceTask:
    task = session.get(FreelanceTask, task_id)
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "task not found")
    return task


def _span_or_404(session: Session, span_id: int) -> MachineSpan:
    span = session.get(MachineSpan, span_id)
    if span is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "machine span not found")
    return span


def _has_time(session: Session, task_ids: list[int]) -> bool:
    """Whether any of the tasks has a block (first or shared) or a machine span."""
    if not task_ids:
        return False
    blocks = session.scalar(
        select(func.count()).select_from(FreelanceBlock).where(FreelanceBlock.task_id.in_(task_ids))
    ) or session.scalar(
        select(func.count())
        .select_from(FreelanceBlockTask)
        .where(FreelanceBlockTask.task_id.in_(task_ids))
    )
    spans = session.scalar(
        select(func.count()).select_from(MachineSpan).where(MachineSpan.task_id.in_(task_ids))
    )
    return bool(blocks or spans)


# ---------- projects --------------------------------------------------------------------


def _project_out(p: FreelanceProject) -> FreelanceProjectOut:
    return FreelanceProjectOut(
        id=p.id,
        source_id=p.source_id,
        source_name=p.source.name,
        name=p.name,
        archived=bool(p.archived),
        position=p.position,
        rules=[
            ProjectRuleOut(
                id=r.id,
                valid_from=r.valid_from,
                counts_machine=bool(r.counts_machine),
                min_hours=r.min_hours,
                target_hours=r.target_hours,
                pay_per_task=bool(r.pay_per_task),
                on_submit=r.on_submit,
                on_accept=r.on_accept,
                hourly_rate=r.hourly_rate,
                hourly_from=r.hourly_from,
                hourly_cap=r.hourly_cap,
            )
            for r in p.rules
        ],
        tasks=len(p.tasks),
    )


def _refuse_duplicate_project(
    session: Session, source_id: int, name: str, own_id: int | None = None
) -> None:
    clash = session.scalars(
        select(FreelanceProject).where(
            FreelanceProject.source_id == source_id,
            func.lower(FreelanceProject.name) == name.lower(),
        )
    ).first()
    if clash is not None and clash.id != own_id:
        raise _conflict(f"this source already has a project named {clash.name!r}")


@router.get("/projects", response_model=list[FreelanceProjectOut])
def list_projects(
    source_id: int | None = None, session: Session = Depends(get_session)
) -> list[FreelanceProjectOut]:
    stmt = select(FreelanceProject).order_by(
        FreelanceProject.source_id, FreelanceProject.position, FreelanceProject.id
    )
    if source_id is not None:
        stmt = stmt.where(FreelanceProject.source_id == source_id)
    return [_project_out(p) for p in session.scalars(stmt)]


@router.post("/projects", response_model=FreelanceProjectOut, status_code=status.HTTP_201_CREATED)
def create_project(
    body: FreelanceProjectIn, session: Session = Depends(get_session)
) -> FreelanceProjectOut:
    if session.get(IncomeSource, body.source_id) is None:
        raise _refuse("unknown income source")
    name = body.name.strip()
    if not name:
        raise _refuse("a project needs a name")
    _refuse_duplicate_project(session, body.source_id, name)
    last = session.scalar(
        select(func.max(FreelanceProject.position)).where(
            FreelanceProject.source_id == body.source_id
        )
    )
    rule = body.rule or ProjectRuleIn(valid_from=_now().date())
    project = FreelanceProject(
        source_id=body.source_id,
        name=name,
        position=0 if last is None else last + 1,
        rules=[
            FreelanceProjectRule(
                valid_from=rule.valid_from,
                counts_machine=rule.counts_machine,
                min_hours=rule.min_hours,
                target_hours=rule.target_hours,
                pay_per_task=rule.pay_per_task,
                on_submit=rule.on_submit,
                on_accept=rule.on_accept,
                hourly_rate=rule.hourly_rate,
                hourly_from=rule.hourly_from,
                hourly_cap=rule.hourly_cap,
            )
        ],
    )
    session.add(project)
    session.commit()
    session.refresh(project)
    return _project_out(project)


@router.put("/projects/{project_id}", response_model=FreelanceProjectOut)
def update_project(
    project_id: int, body: FreelanceProjectUpdate, session: Session = Depends(get_session)
) -> FreelanceProjectOut:
    project = _project_or_404(session, project_id)
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise _refuse("a project needs a name")
        _refuse_duplicate_project(session, project.source_id, name, own_id=project.id)
        project.name = name
    if body.archived is not None:
        project.archived = body.archived
    session.commit()
    session.refresh(project)
    return _project_out(project)


@router.delete("/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(project_id: int, session: Session = Depends(get_session)) -> Response:
    """Delete a project whose tasks hold no time. One with time is a 409: archive it."""
    project = _project_or_404(session, project_id)
    task_ids = [t.id for t in project.tasks]
    if _has_time(session, task_ids):
        raise _conflict("this project has tasks with time; archive it instead of deleting it")
    session.delete(project)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/projects/{project_id}/rules", response_model=FreelanceProjectOut)
def set_rule(
    project_id: int, body: ProjectRuleIn, session: Session = Depends(get_session)
) -> FreelanceProjectOut:
    """Add the rule that starts on ``valid_from``, or rewrite the one that already starts then.
    The rules of other dates stay, which is what keeps the history."""
    project = _project_or_404(session, project_id)
    rule = next((r for r in project.rules if r.valid_from == body.valid_from), None)
    if rule is None:
        rule = FreelanceProjectRule(valid_from=body.valid_from)
        project.rules.append(rule)
    rule.counts_machine = body.counts_machine
    rule.min_hours = body.min_hours
    rule.target_hours = body.target_hours
    rule.pay_per_task = body.pay_per_task
    rule.on_submit = body.on_submit
    rule.on_accept = body.on_accept
    rule.hourly_rate = body.hourly_rate
    rule.hourly_from = body.hourly_from
    rule.hourly_cap = body.hourly_cap
    session.commit()
    session.refresh(project)
    return _project_out(project)


@router.delete("/projects/{project_id}/rules/{rule_id}", response_model=FreelanceProjectOut)
def delete_rule(
    project_id: int, rule_id: int, session: Session = Depends(get_session)
) -> FreelanceProjectOut:
    project = _project_or_404(session, project_id)
    rule = next((r for r in project.rules if r.id == rule_id), None)
    if rule is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "rule not found")
    if len(project.rules) == 1:
        raise _conflict("a project keeps at least one rule; change it instead")
    project.rules.remove(rule)
    session.commit()
    session.refresh(project)
    return _project_out(project)


# ---------- tasks -----------------------------------------------------------------------


def _at(day: date, hhmm: str) -> datetime:
    return datetime(day.year, day.month, day.day, int(hhmm[:2]), int(hhmm[3:]))


def _task_ids(b: FreelanceBlock) -> list[int]:
    return [t.id for t in b.tasks]


def _block_row(b: FreelanceBlock, now: datetime) -> TaskBlockOut:
    return TaskBlockOut(
        id=b.id,
        date=b.date,
        start_time=b.start_time,
        end_time=b.end_time,
        minutes=b.minutes,
        counted_minutes=b.counted_minutes(now),
        planned=b.is_planned(now),
        notes=b.notes,
        task_name=None if b.task is None else b.task.name,
        also=also_out(b),
        task_ids=_task_ids(b),
    )


def _span_out(m: MachineSpan, now: datetime, merged: list[int] | None = None) -> MachineSpanOut:
    return MachineSpanOut(
        id=m.id,
        task_id=m.task_id,
        started_at=m.started_at,
        ended_at=m.ended_at,
        label=m.label,
        minutes=task_figures.join_minutes([(m.started_at, m.ended_at)]),
        counted_minutes=plan.counted_minutes(m.started_at, m.ended_at, now),
        planned=plan.is_planned(m.started_at, now),
        merged=merged or [],
    )


def _task_state(task: FreelanceTask, now: datetime):
    """The rule a task is counted by, its figures at ``now`` and what it pays."""
    rule = task.project.rule_on(task.submitted_on or now.date())
    f = freelance.task_time(task, rule, now)
    return rule, f, _pay_out(task, rule, f)


def _minutes_of_hours(hours: float | None) -> int | None:
    return None if hours is None else round(hours * 60)


def task_out(
    session: Session, task: FreelanceTask, now: datetime | None = None
) -> FreelanceTaskOut:
    now = now or _now()
    blocks = sorted(task.all_blocks, key=lambda b: (b.date, b.start_time or "", b.id))
    project = task.project
    rule, f, pay = _task_state(task, now)
    return FreelanceTaskOut(
        id=task.id,
        project_id=project.id,
        project_name=project.name,
        source_id=project.source_id,
        source_name=project.source.name,
        name=task.name,
        state=task.state,
        started_at=task.started_at,
        submitted_at=task.submitted_at,
        submitted_on=task.submitted_on,
        verdict=task.verdict,
        verdict_on=task.verdict_on,
        position=task.position,
        counts_machine=bool(rule.counts_machine) if rule else False,
        min_hours=rule.min_hours if rule else None,
        target_hours=rule.target_hours if rule else None,
        my_minutes=f.my_minutes,
        machine_minutes=f.machine_minutes,
        task_minutes=f.task_minutes,
        planned_my_minutes=f.planned_my_minutes,
        planned_machine_minutes=f.planned_machine_minutes,
        left_to_min=f.left_to_min,
        left_to_target=f.left_to_target,
        under_minimum=bool(f.left_to_min),
        blocks=[_block_row(b, now) for b in blocks],
        machine_spans=[_span_out(m, now) for m in task.machine_spans],
        pay=pay,
    )


def _pay_out(task: FreelanceTask, rule, f: task_figures.Figures) -> TaskPayOut:
    """What the task pays: the events of its per-task rule, or what its blocks bill by the
    hour."""
    currency = task.project.source.currency
    p = freelance.task_pay_of(task, rule, f)
    if rule is not None and rule.pay_per_task:
        return TaskPayOut(
            per_task=True,
            currency=currency,
            earned=p.earned,
            pending=p.pending,
            unpaid_reason=p.unpaid_reason,
            per_hour_of_mine=p.per_hour_of_mine,
            events=[
                TaskPayEventOut(
                    date=e.date,
                    kind=e.kind,
                    amount=e.amount,
                    amount_eur=freelance.amount_eur_on(e.amount, currency, e.date),
                )
                for e in p.events
            ],
        )
    # A shared block bills once, and to its first task: the others show the hours, not the money.
    earned = currencies.quantize(sum(b.amount for b in task.first_blocks), currency)
    per_hour = round(earned / (f.my_minutes / 60.0), 2) if earned and f.my_minutes else None
    return TaskPayOut(
        per_task=False,
        currency=currency,
        earned=earned,
        pending=0.0,
        unpaid_reason=None,
        per_hour_of_mine=per_hour,
        events=[],
    )


def _refuse_duplicate_task(
    session: Session, project_id: int, name: str, own_id: int | None = None
) -> None:
    clash = session.scalars(
        select(FreelanceTask).where(
            FreelanceTask.project_id == project_id, func.lower(FreelanceTask.name) == name.lower()
        )
    ).first()
    if clash is not None and clash.id != own_id:
        raise _conflict(f"this project already has a task named {clash.name!r}")


@router.get("/tasks", response_model=list[FreelanceTaskOut])
def list_tasks(
    state: str = Query(
        "active",
        pattern="^(active|open|submitted|closed|all)$",
        description="active: open or awaiting a verdict; closed: with a verdict",
    ),
    project_id: int | None = None,
    session: Session = Depends(get_session),
) -> list[FreelanceTaskOut]:
    stmt = select(FreelanceTask).order_by(
        FreelanceTask.project_id, FreelanceTask.position, FreelanceTask.id
    )
    if project_id is not None:
        stmt = stmt.where(FreelanceTask.project_id == project_id)
    wanted = {
        "active": {"open", "submitted"},
        "open": {"open"},
        "submitted": {"submitted"},
        "closed": {"accepted", "rejected", "given_up"},
    }.get(state)
    now = _now()
    return [
        task_out(session, t, now)
        for t in session.scalars(stmt)
        if wanted is None or t.state in wanted
    ]


@router.post("/tasks", response_model=FreelanceTaskOut, status_code=status.HTTP_201_CREATED)
def create_task(body: FreelanceTaskIn, session: Session = Depends(get_session)) -> FreelanceTaskOut:
    project = session.get(FreelanceProject, body.project_id)
    if project is None:
        raise _refuse("unknown project")
    name = body.name.strip()
    if not name:
        raise _refuse("a task needs a name")
    _refuse_duplicate_task(session, project.id, name)
    last = session.scalar(
        select(func.max(FreelanceTask.position)).where(FreelanceTask.project_id == project.id)
    )
    now = _now()
    started = _moment(body.started_at, now)
    task = FreelanceTask(
        project_id=project.id,
        name=name,
        position=0 if last is None else last + 1,
        started_at=started,
    )
    session.add(task)
    session.commit()
    session.refresh(task)
    return task_out(session, task)


@router.get("/tasks/{task_id}", response_model=FreelanceTaskOut)
def get_task(task_id: int, session: Session = Depends(get_session)) -> FreelanceTaskOut:
    return task_out(session, _task_or_404(session, task_id))


def _refuse_submitted_at(task: FreelanceTask, at: datetime, now: datetime) -> None:
    """Correcting when a submitted task was submitted: as ``submit`` would allow it."""
    if at > now + FUTURE_SLACK:
        raise _refuse(f"{at.isoformat(timespec='minutes')} has not happened yet")
    last = task_range.last_span_end(task)
    if last is not None and at < last:
        raise _refuse(
            f"{task.name!r} has time until {task_range.text(last)}: "
            "it cannot be submitted before that"
        )
    if at < task.started_at:
        raise _refuse(
            f"{task.name!r} starts at {task_range.text(task.started_at)}: "
            "it cannot be submitted before that"
        )


@router.put("/tasks/{task_id}", response_model=FreelanceTaskOut)
def rename_task(
    task_id: int, body: FreelanceTaskUpdate, session: Session = Depends(get_session)
) -> FreelanceTaskOut:
    """Rename the task, move the start of its range and/or correct when it was submitted. An
    earlier start is always fine; later than the earliest thing written on the task is a 422. A
    submission moment follows the rules of ``submit`` (a task never submitted is a 409)."""
    task = _task_or_404(session, task_id)
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise _refuse("a task needs a name")
        _refuse_duplicate_task(session, task.project_id, name, own_id=task.id)
    now = _now()
    if body.submitted_at is not None and task.submitted_at is None:
        raise _conflict(f"{task.name!r} has not been submitted")
    if body.started_at is not None and body.started_at != task.started_at:
        # moving both together: the start is checked without the old submission in the way, and
        # the pair is checked below
        kept = task.submitted_at
        if body.submitted_at is not None:
            task.submitted_at = None
        task_range.refuse_start(task, body.started_at, now)
        task.started_at = body.started_at
        task.submitted_at = kept
    if body.submitted_at is not None and body.submitted_at != task.submitted_at:
        _refuse_submitted_at(task, body.submitted_at, now)
        task.submitted_at = body.submitted_at
        task.submitted_on = body.submitted_at.date()
    if body.name is not None:
        task.name = name
    session.commit()
    session.refresh(task)
    return task_out(session, task)


@router.delete("/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_task(
    task_id: int, with_time: bool = False, session: Session = Depends(get_session)
) -> Response:
    """Delete a task. One with blocks or machine spans is a 409, unless ``with_time`` is true:
    then its machine spans and the blocks that are only its own go with it, and a block shared
    with other tasks stays on them (the next one becomes its first). ``GET /tasks/{id}`` lists
    what goes: its ``blocks`` (those with no ``also`` and no other first task) and its
    ``machine_spans``."""
    task = _task_or_404(session, task_id)
    if _has_time(session, [task.id]):
        if not with_time:
            raise _conflict("this task has time logged to it; it cannot be deleted")
        for span in list(task.machine_spans):
            session.delete(span)
        for block in task.all_blocks:
            block.remove_task(task.id)
            if not block.tasks:
                session.delete(block)
        session.flush()
        session.expire(task)
    session.delete(task)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------- my time, over what is there ------------------------------------------------------


def _minute_of(hhmm: str) -> int:
    return int(hhmm[:2]) * 60 + int(hhmm[3:])


def _hhmm(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"


def _copy_of(b: FreelanceBlock, start: str, end: str) -> FreelanceBlock:
    """A piece cut off ``b``: the same source, tasks, note, rate and exchange rate."""
    return FreelanceBlock(
        date=b.date,
        source_id=b.source_id,
        minutes=_minute_of(end) - _minute_of(start),
        start_time=start,
        end_time=end,
        notes=b.notes,
        rate=b.rate,
        currency=b.currency,
        fx_rate=b.fx_rate,
        task_id=b.task_id,
        links=[FreelanceBlockTask(task_id=ln.task_id) for ln in b.links],
    )


def _new_block(
    task: FreelanceTask, day: date, start: str, end: str, notes: str | None
) -> FreelanceBlock:
    """A block of mine on ``task`` from ``start`` to ``end`` of ``day``, at its source's rate and
    the exchange rate of the day (asked once, now)."""
    source = task.project.source
    fx_rate = None if source.currency == "EUR" else fx_for(source.currency, day)
    return FreelanceBlock(
        date=day,
        source_id=source.id,
        minutes=_minute_of(end) - _minute_of(start),
        start_time=start,
        end_time=end,
        notes=(notes or "").strip() or None,
        rate=source.hourly_rate,
        currency=source.currency,
        fx_rate=fx_rate,
        task_id=task.id,
    )


def _write_my_time_day(
    session: Session,
    task: FreelanceTask,
    day: date,
    start: str,
    end: str,
    share: bool,
    notes: str | None,
    out: list[tuple[FreelanceBlock, str, list[FreelanceBlock]]],
) -> None:
    """My time on ``task`` from ``start`` to ``end`` of one day, appended to ``out`` as
    (block, what happened to it, the pieces cut off it). Writes into the session, never commits."""
    source = task.project.source
    in_the_way = [
        b
        for b in session.scalars(
            select(FreelanceBlock)
            .where(FreelanceBlock.date == day)
            .order_by(FreelanceBlock.start_time, FreelanceBlock.id)
        )
        if b.start_time and b.end_time and start < b.end_time and b.start_time < end
    ]
    if not share:
        same = [b for b in in_the_way if (b.start_time, b.end_time) == (start, end)]
        same = [b for b in same if any(t.id == task.id for t in b.tasks)]
        if same:
            out.append((same[0], "kept", []))
            return
        if in_the_way:
            raise _refuse(overlap_message(in_the_way[0]))
        in_the_way = []
    for b in in_the_way:
        if b.source_id != source.id:
            raise _refuse(f"a block of another income source is in the way: {overlap_message(b)}")

    covered: list[tuple[str, str]] = []
    for b in in_the_way:
        lo, hi = max(b.start_time, start), min(b.end_time, end)
        covered.append((lo, hi))
        if any(t.id == task.id for t in b.tasks):
            out.append((b, "kept", []))
            continue
        cut: list[FreelanceBlock] = []
        if b.start_time < start:
            cut.append(_copy_of(b, b.start_time, start))
        if b.end_time > end:
            cut.append(_copy_of(b, end, b.end_time))
        session.add_all(cut)
        b.start_time, b.end_time = lo, hi
        b.minutes = _minute_of(hi) - _minute_of(lo)
        b.add_task(task)
        out.append((b, "shared", cut))

    gaps: list[tuple[str, str]] = []
    cursor = start
    for lo, hi in sorted(covered):
        if lo > cursor:
            gaps.append((cursor, lo))
        cursor = max(cursor, hi)
    if cursor < end:
        gaps.append((cursor, end))
    for lo, hi in gaps:
        block = _new_block(task, day, lo, hi, notes)
        session.add(block)
        out.append((block, "added", []))


@router.post("/tasks/{task_id}/my-time", response_model=list[MyTimeBlockOut])
def my_time(
    task_id: int, body: MyTimeIn, session: Session = Depends(get_session)
) -> list[MyTimeBlockOut]:
    """Write my time on the task from ``start`` to ``end`` (cut at midnight), in one transaction:
    nothing is written when it is refused. It may lie ahead of now: it is a plan until its time
    comes. Without ``share`` a block of mine in the way is a 422, except one of this task with
    exactly these times, which is kept. With ``share`` every block that overlaps is cut where it
    sticks out and its part inside gains this task; what no block covers becomes new blocks of
    this task. Repeating the call changes nothing. Answers the blocks that now cover the span,
    oldest first."""
    task = _task_or_404(session, task_id)
    task_range.refuse_outside(task, body.start, body.end)
    written: list[tuple[FreelanceBlock, str, list[FreelanceBlock]]] = []
    try:
        for day, start, end, _ in task_figures.split_at_midnight(body.start, body.end):
            _write_my_time_day(session, task, day, start, end, body.share, body.notes, written)
        session.flush()
    except HTTPException:
        session.rollback()
        raise
    session.commit()
    written.sort(key=lambda w: (w[0].date, w[0].start_time or "", w[0].id))
    rows = block_rows(session, [b for b, _, _ in written])
    return [
        MyTimeBlockOut(
            **row.model_dump(),
            action=action,
            cut=[MyTimeCut(id=c.id, start_time=c.start_time, end_time=c.end_time) for c in cut],
        )
        for row, (_, action, cut) in zip(rows, written, strict=True)
    ]


# ---------- cutting a span in two ---------------------------------------------------------


def _cut_point(start: datetime, end: datetime, at: datetime | None, what: str) -> datetime:
    """Where ``what`` (a block or a span from ``start`` to ``end``) is cut: ``at``, which must lie
    strictly inside it, or its middle rounded to 5 minutes. A middle that rounds onto an edge
    falls back to the middle in whole minutes; when even that leaves a half without a minute the
    cut is refused."""
    if at is not None:
        if not start < at < end:
            raise _refuse(
                f"{at.isoformat(sep=' ', timespec='minutes')} is not inside {what} "
                f"({start.isoformat(sep=' ', timespec='minutes')} to "
                f"{end.isoformat(sep=' ', timespec='minutes')})"
            )
        return at
    total = int((end - start).total_seconds() // 60)
    # The middle is base + total / 2 minutes of the start's day, rounded half up to a multiple of 5.
    base = start.hour * 60 + start.minute
    mid = (2 * base + total + 5) // 10 * 5
    rounded = datetime.combine(start.date(), time(0, 0)) + timedelta(minutes=mid)
    if not start < rounded < end:
        rounded = start + timedelta(minutes=total // 2)
    if not start < rounded < end:
        raise _refuse(f"{what} is too short to cut: a half would be shorter than a minute")
    return rounded


@router.post("/blocks/{block_id}/split", response_model=list[FreelanceBlockOut])
def split_block(
    block_id: int, body: AtIn, session: Session = Depends(get_session)
) -> list[FreelanceBlockOut]:
    """Cut a block of mine in two at ``at`` (its middle, to 5 minutes, when left out). The block
    keeps its id and becomes the first half; a new block is the second, on the same day with the
    same source, tasks (the shared ones too), note, rate and exchange rate. Nothing else moves, so
    no overlap or range check is needed. A block entered as hours has no times to cut."""
    block = session.get(FreelanceBlock, block_id)
    if block is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "block not found")
    if not (block.start_time and block.end_time):
        raise _refuse("this block was entered as hours and has no times to cut")
    start, end = _at(block.date, block.start_time), _at(block.date, block.end_time)
    cut = _cut_point(start, end, body.at, "the block")
    cut_text = cut.strftime("%H:%M")
    second = _copy_of(block, cut_text, block.end_time)
    block.end_time = cut_text
    block.minutes = _minute_of(cut_text) - _minute_of(block.start_time)
    session.add(second)
    session.commit()
    session.refresh(block)
    session.refresh(second)
    return block_rows(session, [block, second])


@router.post("/machine-spans/{span_id}/split", response_model=list[MachineSpanOut])
def split_span(
    span_id: int, body: AtIn, session: Session = Depends(get_session)
) -> list[MachineSpanOut]:
    """Cut a machine span in two at ``at`` (its middle, to 5 minutes, when left out). Both halves
    keep the task and the label. The first ends at the cut and the second starts there: they only
    touch, so they do not merge."""
    span = _span_or_404(session, span_id)
    cut = _cut_point(span.started_at, span.ended_at, body.at, "the machine span")
    second = MachineSpan(
        task_id=span.task_id,
        started_at=cut,
        ended_at=span.ended_at,
        end_source=TYPED,
        label=span.label,
    )
    span.ended_at, span.end_source = cut, TYPED
    session.add(second)
    session.commit()
    session.refresh(span)
    session.refresh(second)
    now = _now()
    return [_span_out(span, now), _span_out(second, now)]


# ---------- the machine: spans written by hand --------------------------------------------


def merge_spans(session: Session, span: MachineSpan) -> list[int]:
    """Make ``span`` (flushed, with its new times) the one span of its task that covers all it
    overlaps. Every other span of the task that overlaps it, and every one that overlaps what that
    grows into (a chain of three ends as one), is swallowed: ``span`` runs from the earliest start
    to the latest end and keeps its id. Spans that only touch stay apart. The label of ``span``
    wins; without one it takes the first label of what it swallowed, in order of start. Returns the
    ids swallowed."""
    others = [
        (m.id, (m.started_at, m.ended_at))
        for m in session.scalars(
            select(MachineSpan).where(
                MachineSpan.task_id == span.task_id, MachineSpan.id != span.id
            )
        )
    ]
    (start, end), ids = plan.absorb((span.started_at, span.ended_at), others)
    if not ids:
        return []
    swallowed = [session.get(MachineSpan, i) for i in ids]
    if span.label is None:
        span.label = next((m.label for m in swallowed if m.label), None)
    span.started_at, span.ended_at = start, end
    for m in swallowed:
        session.delete(m)
    session.flush()
    return ids


@router.post(
    "/tasks/{task_id}/machine-spans",
    response_model=MachineSpanOut,
    status_code=status.HTTP_201_CREATED,
)
def create_span(
    task_id: int, body: MachineSpanIn, session: Session = Depends(get_session)
) -> MachineSpanOut:
    """Write a machine span of the task, closed, in the past or ahead of now (a plan). A span of
    the same task that overlaps it, strictly, becomes one with it: the answer's ``merged`` says
    which ids were swallowed. A span that only touches another stays apart."""
    task = _task_or_404(session, task_id)
    task_range.refuse_outside(task, body.started_at, body.ended_at)
    span = MachineSpan(
        task_id=task.id,
        started_at=body.started_at,
        ended_at=body.ended_at,
        end_source=TYPED,
        label=(body.label or "").strip() or None,
    )
    session.add(span)
    session.flush()
    merged = merge_spans(session, span)
    session.commit()
    session.refresh(span)
    return _span_out(span, _now(), merged)


@router.get("/spans", response_model=list[SpanOut])
def list_spans(
    from_: date = Query(..., alias="from"),
    to: date | None = None,
    session: Session = Depends(get_session),
) -> list[SpanOut]:
    """Every span that touches the days ``from`` to ``to`` (one day when ``to`` is left out),
    oldest first: my blocks, with or without a task, and the machine spans of every task,
    whatever its state. What an agent reads to check the time it wrote. ``planned`` marks a span
    that starts at or after now; ``counted_minutes`` is the part of it up to now."""
    to = to or from_
    if to < from_:
        raise _refuse("to must not be before from")
    now = _now()
    lo = datetime(from_.year, from_.month, from_.day)
    hi = datetime(to.year, to.month, to.day) + timedelta(days=1)
    out: list[SpanOut] = []
    for b in session.scalars(
        select(FreelanceBlock).where(FreelanceBlock.date >= from_, FreelanceBlock.date <= to)
    ):
        timed = bool(b.start_time and b.end_time)
        out.append(
            SpanOut(
                id=f"b{b.id}",
                kind="me",
                date=b.date,
                start=_at(b.date, b.start_time) if timed else None,
                end=_at(b.date, b.end_time) if timed else None,
                minutes=b.minutes,
                counted_minutes=b.counted_minutes(now),
                planned=b.is_planned(now),
                source_id=b.source_id,
                source_name=b.source.name,
                project_name=None if b.task is None else b.task.project.name,
                task_id=b.task_id,
                task_name=None if b.task is None else b.task.name,
                label=None,
                notes=b.notes,
                also=also_out(b),
            )
        )
    for m in session.scalars(select(MachineSpan).where(MachineSpan.started_at < hi)):
        if m.ended_at < lo:
            continue
        project = m.task.project
        shown = _span_out(m, now)
        out.append(
            SpanOut(
                id=f"m{m.id}",
                kind="machine",
                date=m.started_at.date(),
                start=m.started_at,
                end=m.ended_at,
                minutes=shown.minutes,
                counted_minutes=shown.counted_minutes,
                planned=shown.planned,
                source_id=project.source_id,
                source_name=project.source.name,
                project_name=project.name,
                task_id=m.task_id,
                task_name=m.task.name,
                label=m.label,
                notes=None,
            )
        )
    out.sort(key=lambda s: (s.start or datetime(s.date.year, s.date.month, s.date.day), s.id))
    return out


@router.put("/machine-spans/{span_id}", response_model=MachineSpanOut)
def update_span(
    span_id: int, body: MachineSpanIn, session: Session = Depends(get_session)
) -> MachineSpanOut:
    """Correct a span afterwards: it becomes exactly what the body says (moved, resized,
    relabelled). It keeps its id and swallows the spans of its task it now overlaps (``merged``)."""
    span = _span_or_404(session, span_id)
    # Only a span that moves is checked, so a label can still be fixed on an older one.
    if (body.started_at, body.ended_at) != (span.started_at, span.ended_at):
        task_range.refuse_outside(span.task, body.started_at, body.ended_at)
    span.started_at = body.started_at
    span.ended_at = body.ended_at
    span.end_source = TYPED
    span.label = (body.label or "").strip() or None
    session.flush()
    merged = merge_spans(session, span)
    session.commit()
    session.refresh(span)
    return _span_out(span, _now(), merged)


@router.delete("/machine-spans/{span_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_span(span_id: int, session: Session = Depends(get_session)) -> Response:
    session.delete(_span_or_404(session, span_id))
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------- the same time as mine, or as the machine's ---------------------------------------


@router.post("/blocks/{block_id}/to-machine", response_model=ToMachineOut)
def block_to_machine(
    block_id: int, body: ToMachineIn, session: Session = Depends(get_session)
) -> ToMachineOut:
    """The block of mine becomes a machine span of ``task_id`` (its first task when left out), over
    the same times, merging with the spans of that task it overlaps. A block shared with other
    tasks goes to one task and stays on the others; a block that was only on that task is gone.
    A block with no task can become a machine span of any task of its source. A block entered as
    hours has no times to become a span. One transaction: a refusal changes nothing."""
    block = session.get(FreelanceBlock, block_id)
    if block is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "block not found")
    if not (block.start_time and block.end_time):
        raise _refuse("this block was entered as hours and has no times to become a machine span")
    tasks = block.tasks
    if body.task_id is None:
        if not tasks:
            raise _refuse("this block has no task: say which task its machine span is of")
        task = tasks[0]
    elif tasks:
        task = next((t for t in tasks if t.id == body.task_id), None)
        if task is None:
            raise _refuse("the block is not on that task")
    else:
        task = _task_or_422(session, body.task_id, block.source)
    start, end = _at(block.date, block.start_time), _at(block.date, block.end_time)
    task_range.refuse_outside(task, start, end)
    span = MachineSpan(
        task_id=task.id,
        started_at=start,
        ended_at=end,
        end_source=TYPED,
        label=(block.notes or "").strip()[:40] or None,  # the note goes along, as far as it fits
    )
    session.add(span)
    session.flush()
    merged = merge_spans(session, span)
    kept: FreelanceBlock | None = block
    block.remove_task(task.id)
    if not block.tasks:
        session.delete(block)
        kept = None
    session.commit()
    session.refresh(span)
    if kept is not None:
        session.refresh(kept)
    now = _now()
    return ToMachineOut(
        span=_span_out(span, now, merged),
        block=None if kept is None else block_out(kept, None),
    )


@router.post("/machine-spans/{span_id}/to-mine", response_model=list[FreelanceBlockOut])
def span_to_mine(span_id: int, session: Session = Depends(get_session)) -> list[FreelanceBlockOut]:
    """The machine span becomes time of mine on its task: a block over the same times, or one block
    per day when it crosses midnight (a block holds one day, ends at 23:59 at most, so the minute
    of each midnight is lost, as in ``my-time``). The span's label becomes the note. Refused when
    any of it would overlap a block of mine, whatever its task. One transaction: a refusal changes
    nothing, and the span stays."""
    span = _span_or_404(session, span_id)
    task = span.task
    pieces = task_figures.split_at_midnight(span.started_at, span.ended_at)
    if not pieces:
        raise _refuse("this span is too short to become a block of mine (at least a minute)")
    for day, start, end, _ in pieces:
        other = overlapping_block(session, day, start, end)
        if other is not None:
            raise _refuse(overlap_message(other))
    blocks = [_new_block(task, day, start, end, span.label) for day, start, end, _ in pieces]
    session.add_all(blocks)
    session.delete(span)
    session.commit()
    for b in blocks:
        session.refresh(b)
    return block_rows(session, blocks)


# ---------- what happened to the task ---------------------------------------------------


@router.post("/tasks/{task_id}/submit", response_model=FreelanceTaskOut)
def submit_task(
    task_id: int, body: SubmitIn, session: Session = Depends(get_session)
) -> FreelanceTaskOut:
    """Mark the task as submitted at ``at``, or on ``on`` (today: now; another day: that day at
    23:59), or now. It cannot be submitted in the future, nor before its last block or span ends:
    a task with blocks or spans ahead of the moment of submission has plans after it, and is
    refused until they are moved or removed. A task under its minimum is submitted all the same:
    the answer says so in ``under_minimum``."""
    task = _task_or_404(session, task_id)
    if task.state != "open":
        raise _conflict(f"{task.name!r} is already {task.state.replace('_', ' ')}")
    now = _now()
    if body.at is not None:
        at = body.at
    elif body.on is not None and body.on != now.date():
        at = datetime.combine(body.on, time(23, 59))
    else:
        at = now
    at = _moment(at, now)
    last = task_range.last_span_end(task)
    if last is not None and at < last:
        if last > now:
            raise _refuse(
                f"{task.name!r} has planned blocks after it: time until {task_range.text(last)}; "
                "move or remove them first"
            )
        raise _refuse(
            f"{task.name!r} has time until {task_range.text(last)}: "
            "it cannot be submitted before that"
        )
    if at < task.started_at:
        raise _refuse(
            f"{task.name!r} starts at {task_range.text(task.started_at)}: "
            "it cannot be submitted before that"
        )
    task.submitted_at = at
    task.submitted_on = at.date()
    session.commit()
    session.refresh(task)
    return task_out(session, task, now)


@router.post("/tasks/{task_id}/verdict", response_model=FreelanceTaskOut)
def set_verdict(
    task_id: int, body: VerdictIn, session: Session = Depends(get_session)
) -> FreelanceTaskOut:
    """Accepted or rejected, for a submitted task; given up, for any task without a verdict."""
    task = _task_or_404(session, task_id)
    if task.verdict:
        raise _conflict(f"{task.name!r} is already {task.verdict.replace('_', ' ')}")
    if body.verdict != "given_up" and task.submitted_on is None:
        raise _conflict(f"{task.name!r} has not been submitted")
    now = _now()
    task.verdict = body.verdict
    task.verdict_on = body.on or now.date()
    session.commit()
    session.refresh(task)
    return task_out(session, task, now)


@router.post("/tasks/{task_id}/reopen", response_model=FreelanceTaskOut)
def reopen_task(task_id: int, session: Session = Depends(get_session)) -> FreelanceTaskOut:
    """One step back: a verdict is taken off; without one, the submission is."""
    task = _task_or_404(session, task_id)
    if task.verdict:
        task.verdict = None
        task.verdict_on = None
    elif task.submitted_on:
        task.submitted_on = None
        task.submitted_at = None
    else:
        raise _conflict(f"{task.name!r} is open already")
    session.commit()
    session.refresh(task)
    return task_out(session, task)


@router.get("/tasks/{task_id}/log", response_model=list[TaskLogRow])
def task_log(task_id: int, session: Session = Depends(get_session)) -> list[TaskLogRow]:
    """Every span of the task, oldest first: my blocks and the machine's."""
    task = _task_or_404(session, task_id)
    now = _now()
    rows: list[TaskLogRow] = []
    for b in task.all_blocks:
        timed = bool(b.start_time and b.end_time)
        rows.append(
            TaskLogRow(
                kind="me",
                date=b.date,
                start=_at(b.date, b.start_time) if timed else None,
                end=_at(b.date, b.end_time) if timed else None,
                minutes=b.minutes,
                counted_minutes=b.counted_minutes(now),
                planned=b.is_planned(now),
                label=b.notes,
                task_name=None if b.task is None else b.task.name,
                also=also_out(b),
            )
        )
    for m in task.machine_spans:
        out = _span_out(m, now)
        rows.append(
            TaskLogRow(
                kind="machine",
                date=m.started_at.date(),
                start=m.started_at,
                end=m.ended_at,
                minutes=out.minutes,
                counted_minutes=out.counted_minutes,
                planned=out.planned,
                label=m.label,
            )
        )
    rows.sort(key=lambda r: (r.start or datetime(r.date.year, r.date.month, r.date.day), r.kind))
    return rows


# ---------- the client's timer and the bench --------------------------------------------


def _my_minutes(session: Session, source_id: int, day: date, now: datetime) -> int:
    """My clock of ``day`` for a source: its blocks, the part of each up to now."""
    return sum(
        b.counted_minutes(now)
        for b in session.scalars(
            select(FreelanceBlock).where(
                FreelanceBlock.source_id == source_id, FreelanceBlock.date == day
            )
        )
    )


def _client_timer_out(
    session: Session, source: IncomeSource, day: date, typed: int | None, now: datetime
) -> ClientTimerOut:
    mine = _my_minutes(session, source.id, day, now)
    return ClientTimerOut(
        source_id=source.id,
        source_name=source.name,
        date=day,
        minutes=typed,
        my_minutes=mine,
        gap=None if typed is None else typed - mine,
    )


def _typed(session: Session, source_id: int, day: date) -> ClientTimerDay | None:
    return session.scalars(
        select(ClientTimerDay).where(
            ClientTimerDay.source_id == source_id, ClientTimerDay.date == day
        )
    ).first()


@router.get("/client-timer", response_model=list[ClientTimerOut])
def list_client_timer(
    from_: date | None = Query(None, alias="from"),
    to: date | None = None,
    session: Session = Depends(get_session),
) -> list[ClientTimerOut]:
    """The days with a typed total, oldest first, each with my clock and the gap."""
    stmt = select(ClientTimerDay).order_by(ClientTimerDay.date, ClientTimerDay.source_id)
    if from_:
        stmt = stmt.where(ClientTimerDay.date >= from_)
    if to:
        stmt = stmt.where(ClientTimerDay.date <= to)
    now = _now()
    return [
        _client_timer_out(session, session.get(IncomeSource, c.source_id), c.date, c.minutes, now)
        for c in session.scalars(stmt)
    ]


@router.put("/client-timer", response_model=ClientTimerOut)
def set_client_timer(
    body: ClientTimerIn, session: Session = Depends(get_session)
) -> ClientTimerOut:
    """Type what the client's timer showed for a day of a source; ``minutes`` null takes it away."""
    source = session.get(IncomeSource, body.source_id)
    if source is None:
        raise _refuse("unknown income source")
    row = _typed(session, source.id, body.date)
    if body.minutes is None:
        if row is not None:
            session.delete(row)
    elif row is None:
        session.add(ClientTimerDay(source_id=source.id, date=body.date, minutes=body.minutes))
    else:
        row.minutes = body.minutes
    session.commit()
    return _client_timer_out(session, source, body.date, body.minutes, _now())


def _bench_block(b: FreelanceBlock, now: datetime) -> BenchBlockOut:
    return BenchBlockOut(
        id=b.id,
        date=b.date,
        source_id=b.source_id,
        start_time=b.start_time,
        end_time=b.end_time,
        minutes=b.minutes,
        counted_minutes=b.counted_minutes(now),
        planned=b.is_planned(now),
        task_id=b.task_id,
        task_name=None if b.task is None else b.task.name,
        notes=b.notes,
        also=also_out(b),
        task_ids=_task_ids(b),
    )


def _task_money_by_task(session: Session) -> dict[int, float]:
    """What each task's rows of ``GET /task-money`` add up to: the same lines."""
    paid_weeks = {(p.source_id, p.week_start) for p in session.scalars(select(FreelancePayout))}
    pays: dict[int, float] = defaultdict(float)
    for ln in freelance.task_lines(session, date.min, date.max, paid_weeks):
        pays[ln.task_id] += ln.amount
    return pays


@router.get("/bench", response_model=BenchOut, response_model_by_alias=True)
def bench(
    from_: date | None = Query(None, alias="from"),
    to: date | None = None,
    session: Session = Depends(get_session),
) -> BenchOut:
    """What the bench draws between two days: every task that is open, or was submitted in the
    range, each with its figure, what it pays and the blocks of mine and machine spans that touch
    the range. Without ``from`` it starts at the earliest open task's start (14 days back when
    none is open); without ``to`` it ends 7 days after today. ``planned`` marks what starts at or
    after now."""
    now = _now()
    all_tasks = list(session.scalars(select(FreelanceTask)))
    if from_ is None:
        starts = [t.started_at.date() for t in all_tasks if t.state == "open"]
        from_ = min(starts) if starts else now.date() - timedelta(days=14)
    to = to or now.date() + timedelta(days=7)
    if to < from_:
        raise _refuse("to must not be before from")
    lo = datetime.combine(from_, time(0, 0))
    hi = datetime.combine(to, time(0, 0)) + timedelta(days=1)

    def listed(t: FreelanceTask) -> bool:
        if t.state == "open":
            return True
        return t.submitted_on is not None and from_ <= t.submitted_on <= to

    tasks = sorted(
        (t for t in all_tasks if listed(t)),
        key=lambda t: (t.state != "open", t.project_id, t.position, t.id),
    )
    pays = _task_money_by_task(session)
    out: list[BenchTaskOut] = []
    for t in tasks:
        rule, f, pay = _task_state(t, now)
        blocks = sorted(
            (b for b in t.all_blocks if from_ <= b.date <= to),
            key=lambda b: (b.date, b.start_time or "", b.id),
        )
        spans = [m for m in t.machine_spans if m.started_at < hi and m.ended_at >= lo]
        out.append(
            BenchTaskOut(
                id=t.id,
                name=t.name,
                project_id=t.project_id,
                project_name=t.project.name,
                source_id=t.project.source_id,
                source_name=t.project.source.name,
                position=t.position,
                state=t.state,
                started_at=t.started_at,
                submitted_at=t.submitted_at,
                verdict=t.verdict,
                verdict_on=t.verdict_on,
                counted_minutes=f.task_minutes,
                my_minutes=f.my_minutes,
                machine_minutes=f.machine_minutes,
                planned_my_minutes=f.planned_my_minutes,
                planned_machine_minutes=f.planned_machine_minutes,
                target_minutes=_minutes_of_hours(rule.target_hours if rule else None),
                minimum_minutes=_minutes_of_hours(rule.min_hours if rule else None),
                under_minimum=bool(f.left_to_min),
                pays=round(pays.get(t.id, 0.0), 8),
                currency=t.project.source.currency,
                pay=pay,
                blocks=[_bench_block(b, now) for b in blocks],
                machine_spans=[_span_out(m, now) for m in spans],
            )
        )
    loose = session.scalars(
        select(FreelanceBlock)
        .where(FreelanceBlock.date >= from_, FreelanceBlock.date <= to)
        .order_by(FreelanceBlock.date, FreelanceBlock.start_time, FreelanceBlock.id)
    )
    projects = session.scalars(
        select(FreelanceProject).order_by(
            FreelanceProject.source_id, FreelanceProject.position, FreelanceProject.id
        )
    )
    return BenchOut(
        now=now,
        from_=from_,
        to=to,
        tasks=out,
        loose_blocks=[_bench_block(b, now) for b in loose if not b.tasks],
        projects=[_project_out(p) for p in projects],
    )
