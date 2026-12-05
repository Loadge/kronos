"""Projects, tasks and their time.

A source has projects, a project has dated rules and tasks, and a task collects time of two kinds:
mine (ordinary freelance blocks that carry the task) and its machine's (``MachineSpan``). The
figures of a task come from ``services.tasks`` and are live: my running time and a running machine
span are counted up to now.

    /api/freelance/projects            the projects and their rules
    /api/freelance/tasks               the tasks, with their figures
    /api/freelance/tasks/{id}/here     I am on this task from now (or ``at``); the others stop,
                                       unless ``also``: then I am on this one too
    /api/freelance/tasks/{id}/my-time  write my time of the past on the task, over what is there
    /api/freelance/timer               my running time; POST /timer/stop turns it into blocks
    /api/freelance/tasks/{id}/machine/ start, seen, end: the task's machine
    /api/freelance/machine-spans/{id}  correct or delete a span afterwards
    /api/freelance/tasks/{id}/machine-spans   write a span of the past as it was, in one call
    /api/freelance/spans               every span between two days, mine and the machines'
    /api/freelance/tasks/{id}/submit   and /verdict, /reopen: what happened to the task
    /api/freelance/tasks/{id}/log      every span of the task, in order
    /api/freelance/client-timer        the client timer's total of a day, typed, and the gap
    /api/freelance/bench               all of the above for one day, read in one go

Every moment is the wall clock in the app's time zone, to the minute (``services.clock``), so a
bot in another zone and the browser agree on when something started.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_session
from app.models import (
    ClientTimerDay,
    FreelanceBlock,
    FreelanceBlockTask,
    FreelanceProject,
    FreelanceProjectRule,
    FreelanceTask,
    FreelanceTimer,
    IncomeSource,
    MachineSpan,
)
from app.routers.freelance import (
    also_out,
    block_rows,
    overlap_message,
    overlapping_block,
    refuse_over_running_time,
)
from app.schemas import (
    AtIn,
    BenchBlockOut,
    BenchOut,
    ClientTimerIn,
    ClientTimerOut,
    FreelanceBlockOut,
    FreelanceProjectIn,
    FreelanceProjectOut,
    FreelanceProjectUpdate,
    FreelanceTaskIn,
    FreelanceTaskOut,
    FreelanceTaskUpdate,
    HereIn,
    MachineEndIn,
    MachineSpanOut,
    MachineSpanUpdate,
    MachineStartIn,
    MyTimeBlockOut,
    MyTimeCut,
    MyTimeIn,
    ProjectRuleIn,
    ProjectRuleOut,
    SpanOut,
    StopIn,
    SubmitIn,
    TaskBlockOut,
    TaskLogRow,
    TaskPayEventOut,
    TaskPayOut,
    TimerOut,
    TimerStopOut,
    TimerTaskOut,
    VerdictIn,
)
from app.services import currencies, freelance, task_range
from app.services import tasks as task_figures

router = APIRouter(prefix="/api/freelance", tags=["tasks"])

# A moment may run a little ahead of the server's clock (a phone a minute fast), not more.
FUTURE_SLACK = task_range.SLACK
_now = task_range.now_minute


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


def _timers(session: Session) -> list[FreelanceTimer]:
    """The tasks I am on right now, the one I have been on longest first. They all started the
    current stretch together."""
    return list(session.scalars(select(FreelanceTimer).order_by(FreelanceTimer.id)))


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
    for timer in session.scalars(select(FreelanceTimer)):
        if timer.task_id in task_ids:
            session.delete(timer)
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


def _block_row(b: FreelanceBlock) -> TaskBlockOut:
    return TaskBlockOut(
        id=b.id,
        date=b.date,
        start_time=b.start_time,
        end_time=b.end_time,
        minutes=b.minutes,
        notes=b.notes,
        task_name=None if b.task is None else b.task.name,
        also=also_out(b),
    )


def _span_out(m: MachineSpan, now: datetime) -> MachineSpanOut:
    counted_to = m.ended_at or max(now, m.started_at)
    return MachineSpanOut(
        id=m.id,
        task_id=m.task_id,
        started_at=m.started_at,
        last_seen_at=m.last_seen_at,
        noticed_at=m.noticed_at,
        ended_at=m.ended_at,
        end_source=m.end_source,
        label=m.label,
        running=m.is_running,
        counted_to=counted_to,
        minutes=task_figures.join_minutes([(m.started_at, counted_to)]),
    )


def task_out(
    session: Session, task: FreelanceTask, now: datetime | None = None
) -> FreelanceTaskOut:
    now = now or _now()
    timer = next((t for t in _timers(session) if t.task_id == task.id), None)
    mine = timer is not None
    blocks = sorted(task.all_blocks, key=lambda b: (b.date, b.start_time or "", b.id))
    project = task.project
    rule = project.rule_on(task.submitted_on or now.date())
    counts_machine = bool(rule.counts_machine) if rule else False
    min_hours = rule.min_hours if rule else None
    target_hours = rule.target_hours if rule else None
    f = freelance.task_time(task, rule, now, timer.started_at if mine else None)
    pay = _pay_out(task, rule, f)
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
        counts_machine=counts_machine,
        min_hours=min_hours,
        target_hours=target_hours,
        my_minutes=f.my_minutes,
        machine_minutes=f.machine_minutes,
        task_minutes=f.task_minutes,
        left_to_min=f.left_to_min,
        left_to_target=f.left_to_target,
        under_minimum=bool(f.left_to_min),
        running_since=timer.started_at if mine else None,
        machine_running=any(m.is_running for m in task.machine_spans),
        blocks=[_block_row(b) for b in blocks],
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


@router.put("/tasks/{task_id}", response_model=FreelanceTaskOut)
def rename_task(
    task_id: int, body: FreelanceTaskUpdate, session: Session = Depends(get_session)
) -> FreelanceTaskOut:
    """Rename the task and/or move the start of its range. Earlier is always fine; later than the
    earliest thing written on the task is a 422."""
    task = _task_or_404(session, task_id)
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise _refuse("a task needs a name")
        _refuse_duplicate_task(session, task.project_id, name, own_id=task.id)
    if body.started_at is not None and body.started_at != task.started_at:
        timer = next((t for t in _timers(session) if t.task_id == task.id), None)
        task_range.refuse_start(task, body.started_at, timer, _now())
        task.started_at = body.started_at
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
    then its machine spans and the blocks that are only its own go with it, a block shared with
    other tasks stays on them (the next one becomes its first), and my running time on it stops
    without becoming a block. ``GET /tasks/{id}`` lists what goes: its ``blocks`` (those with no
    ``also`` and no other first task) and its ``machine_spans``."""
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
    for timer in _timers(session):
        if timer.task_id == task.id:
            session.delete(timer)
    session.delete(task)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------- my running time -------------------------------------------------------------


def _stretch_blocks(
    session: Session, timers: list[FreelanceTimer], at: datetime
) -> list[FreelanceBlock]:
    """The stretch I have been on ``timers`` since it started, up to ``at``, as blocks: one per
    calendar day. The first task of each is the one I have been on longest (the lowest timer id),
    the others ride along as shared. Nothing is made when it ends in the minute it started."""
    began = timers[0].started_at
    names = " + ".join(repr(t.task.name) for t in timers)
    if at < began:
        raise _refuse(
            f"the time on {names} started at {began.isoformat(timespec='minutes')}; "
            "it cannot stop before that"
        )
    task = timers[0].task
    source = task.project.source
    for t in timers:  # the stretch is time on every task I was on: it must fit each range
        task_range.refuse_outside(t.task, began, at)
    blocks = []
    for day, start, end, minutes in task_figures.split_at_midnight(began, at):
        other = overlapping_block(session, day, start, end)
        if other is not None:
            raise _conflict(f"the time on {names} cannot stop there: {overlap_message(other)}")
        fx_rate = None
        if source.currency != "EUR":
            answer = currencies.rate_for(source.currency, day)
            fx_rate = answer["per_eur"] if answer["available"] else None
        block = FreelanceBlock(
            date=day,
            source_id=source.id,
            minutes=minutes,
            start_time=start,
            end_time=end,
            rate=source.hourly_rate,
            currency=source.currency,
            fx_rate=fx_rate,
            task_id=task.id,
            links=[FreelanceBlockTask(task_id=t.task_id) for t in timers[1:]],
        )
        session.add(block)
        blocks.append(block)
    session.flush()
    return blocks


def _end_stretch(
    session: Session,
    timers: list[FreelanceTimer],
    at: datetime,
    leave: set[int] | None = None,
) -> list[FreelanceBlock]:
    """Close the stretch of ``timers`` at ``at`` into blocks. The tasks in ``leave`` (all of them
    when None) stop; the others go on, their stretch starting again at ``at``."""
    blocks = _stretch_blocks(session, timers, at)
    for timer in timers:
        if leave is None or timer.task_id in leave:
            session.delete(timer)
        else:
            timer.started_at = at
    session.flush()
    return blocks


def _timer_out(timers: list[FreelanceTimer], now: datetime) -> TimerOut:
    first = timers[0]
    return TimerOut(
        task_id=first.task_id,
        task_name=first.task.name,
        project_name=first.task.project.name,
        started_at=first.started_at,
        minutes=task_figures.join_minutes([(first.started_at, now)]),
        tasks=[
            TimerTaskOut(task_id=t.task_id, task_name=t.task.name, project_name=t.task.project.name)
            for t in timers
        ],
    )


@router.get("/timer", response_model=TimerOut | None)
def read_timer(session: Session = Depends(get_session)) -> TimerOut | None:
    """My running time, or null when I am on no task."""
    timers = _timers(session)
    return None if not timers else _timer_out(timers, _now())


@router.post("/tasks/{task_id}/here", response_model=FreelanceTaskOut)
def here(task_id: int, body: HereIn, session: Session = Depends(get_session)) -> FreelanceTaskOut:
    """I am on this task from now (or ``at``). Without ``also`` every other task I was on stops
    at that same moment; with it I am on this one too. What I was on until then becomes blocks:
    one per day, shared by the tasks I was on. Being on this task already (and on it alone, or
    with ``also``) changes nothing."""
    task = _task_or_404(session, task_id)
    now = _now()
    timers = _timers(session)
    here_already = any(t.task_id == task.id for t in timers)
    if here_already and (body.also or len(timers) == 1):
        return task_out(session, task, now)
    if task.state != "open":
        raise _conflict(f"{task.name!r} is {task.state.replace('_', ' ')}; reopen it first")
    at = _moment(body.at, now)
    task_range.refuse_outside(task, at, at, now)
    if body.also and timers and timers[0].task.project.source_id != task.project.source_id:
        raise _conflict(
            f"{task.name!r} belongs to another income source than the tasks I am on "
            f"({timers[0].task.project.source.name!r}): my time cannot be on both at once"
        )
    if here_already:  # only this one: the others leave
        _end_stretch(session, timers, at, leave={t.task_id for t in timers if t.task_id != task.id})
    else:
        if timers:
            _end_stretch(session, timers, at, leave=set() if body.also else None)
        session.add(FreelanceTimer(task_id=task.id, started_at=at))
    session.commit()
    session.refresh(task)
    return task_out(session, task, now)


def _leave(session: Session, task_ids: set[int] | None, at: datetime) -> list[FreelanceBlock]:
    """The tasks ``task_ids`` (every one when None) that I am on stop at ``at``; the stretch
    becomes blocks. Nothing happens when I am on none of them."""
    timers = _timers(session)
    if not timers or (task_ids is not None and not any(t.task_id in task_ids for t in timers)):
        return []
    return _end_stretch(session, timers, at, leave=task_ids)


@router.post("/timer/stop", response_model=TimerStopOut)
def stop_timer(body: StopIn, session: Session = Depends(get_session)) -> TimerStopOut:
    """I left the tasks I was on, now or at ``at``: the time becomes blocks. With ``task_id`` I
    leave only that task and the others go on from that moment."""
    timers = _timers(session)
    if not timers:
        raise _conflict("no time is running")
    if body.task_id is not None and all(t.task_id != body.task_id for t in timers):
        raise _conflict("I am not on that task")
    now = _now()
    task = next(t.task for t in timers if body.task_id in (None, t.task_id))
    blocks = _end_stretch(
        session,
        timers,
        _moment(body.at, now),
        leave=None if body.task_id is None else {body.task_id},
    )
    session.commit()
    session.refresh(task)
    return TimerStopOut(task=task_out(session, task, now), blocks=[_block_row(b) for b in blocks])


# ---------- my time of the past, over what is there ----------------------------------------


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
        refuse_over_running_time(session, day, hi)
        fx_rate = None
        if source.currency != "EUR":
            answer = currencies.rate_for(source.currency, day)
            fx_rate = answer["per_eur"] if answer["available"] else None
        block = FreelanceBlock(
            date=day,
            source_id=source.id,
            minutes=_minute_of(hi) - _minute_of(lo),
            start_time=lo,
            end_time=hi,
            notes=(notes or "").strip() or None,
            rate=source.hourly_rate,
            currency=source.currency,
            fx_rate=fx_rate,
            task_id=task.id,
        )
        session.add(block)
        out.append((block, "added", []))


@router.post("/tasks/{task_id}/my-time", response_model=list[MyTimeBlockOut])
def my_time(
    task_id: int, body: MyTimeIn, session: Session = Depends(get_session)
) -> list[MyTimeBlockOut]:
    """Write my time on the task from ``start`` to ``end`` (cut at midnight), in one transaction:
    nothing is written when it is refused. Without ``share`` a block of mine in the way is a 422,
    except one of this task with exactly these times, which is kept. With ``share`` every block
    that overlaps is cut where it sticks out and its part inside gains this task; what no block
    covers becomes new blocks of this task. Repeating the call changes nothing. Answers the blocks
    that now cover the span, oldest first."""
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
    """Cut a finished machine span in two at ``at`` (its middle, to 5 minutes, when left out).
    Both halves keep the task and the label. The first ends at the cut, as an end typed by hand;
    the second starts there and keeps the original end and how it was known. A span that is still
    running is a 409: end it first."""
    span = _span_or_404(session, span_id)
    if span.ended_at is None:
        raise _conflict(f"this machine span is still running on {span.task.name!r}; end it first")
    cut = _cut_point(span.started_at, span.ended_at, body.at, "the machine span")
    if any(m.started_at == cut and m.label == span.label for m in span.task.machine_spans):
        which = f" labelled {span.label!r}" if span.label else ""
        raise _conflict(
            f"{span.task.name!r} already has a machine span{which} that starts at "
            f"{cut.isoformat(sep=' ', timespec='minutes')}"
        )
    second = MachineSpan(
        task_id=span.task_id,
        started_at=cut,
        ended_at=span.ended_at,
        end_source=span.end_source,
        last_seen_at=span.last_seen_at if span.last_seen_at and span.last_seen_at >= cut else None,
        noticed_at=span.noticed_at,
        label=span.label,
    )
    if span.last_seen_at is not None and span.last_seen_at > cut:
        span.last_seen_at = None
    span.ended_at, span.end_source, span.noticed_at = cut, "typed", cut
    session.add(second)
    session.commit()
    session.refresh(span)
    session.refresh(second)
    now = _now()
    return [_span_out(span, now), _span_out(second, now)]


# ---------- the machine -----------------------------------------------------------------


def _running_span(task: FreelanceTask, label: str | None) -> MachineSpan:
    """The running span an action on the task's machine means: the only one, or the one with
    ``label`` when several run."""
    running = [m for m in task.machine_spans if m.is_running]
    if label is not None:
        running = [m for m in running if (m.label or "") == label]
    if not running:
        raise _conflict(f"no machine is running on {task.name!r}")
    if len(running) > 1:
        labels = ", ".join(repr(m.label or "") for m in running)
        raise _conflict(f"several machines run on {task.name!r} ({labels}); say which with `label`")
    return running[0]


@router.post(
    "/tasks/{task_id}/machine/start",
    response_model=MachineSpanOut,
    status_code=status.HTTP_201_CREATED,
)
def machine_start(
    task_id: int, body: MachineStartIn, session: Session = Depends(get_session)
) -> MachineSpanOut:
    task = _task_or_404(session, task_id)
    if task.state != "open":
        raise _conflict(f"{task.name!r} is {task.state.replace('_', ' ')}; reopen it first")
    now = _now()
    label = (body.label or "").strip() or None
    if any(m.is_running and (m.label or None) == label for m in task.machine_spans):
        raise _conflict(
            f"a machine {'labelled ' + repr(label) + ' ' if label else ''}"
            f"is already running on {task.name!r}"
        )
    began = _moment(body.at, now)
    task_range.refuse_outside(task, began, None, now)
    span = MachineSpan(task_id=task.id, started_at=began, label=label)
    session.add(span)
    session.commit()
    session.refresh(span)
    return _span_out(span, now)


@router.post("/tasks/{task_id}/machine/seen", response_model=MachineSpanOut)
def machine_seen(
    task_id: int,
    body: AtIn,
    label: str | None = None,
    session: Session = Depends(get_session),
) -> MachineSpanOut:
    """The task's machine was seen running, now or at ``at``."""
    task = _task_or_404(session, task_id)
    span = _running_span(task, label)
    now = _now()
    at = _moment(body.at, now)
    if at < span.started_at:
        raise _refuse("it cannot be seen running before it started")
    if span.last_seen_at is None or at > span.last_seen_at:
        span.last_seen_at = at
    session.commit()
    session.refresh(span)
    return _span_out(span, now)


@router.post("/tasks/{task_id}/machine/end", response_model=MachineSpanOut)
def machine_end(
    task_id: int,
    body: MachineEndIn,
    label: str | None = None,
    session: Session = Depends(get_session),
) -> MachineSpanOut:
    """End the task's running machine span. Where its time stops depends on ``source``: the
    last time it was seen running, the time of the last file its turn wrote, or a typed time
    (now by default). What comes after that moment is a pause and counts nothing."""
    task = _task_or_404(session, task_id)
    span = _running_span(task, label)
    now = _now()
    if body.source == "seen":
        if span.last_seen_at is None:
            raise _refuse("it was never seen running; give a time instead")
        ended = span.last_seen_at
    else:
        ended = _moment(body.at, now)
    if ended < span.started_at:
        raise _refuse("it cannot end before it started")
    task_range.refuse_outside(task, span.started_at, ended, now)
    span.ended_at = ended
    span.end_source = body.source
    span.noticed_at = _moment(body.noticed_at, now)
    session.commit()
    session.refresh(span)
    return _span_out(span, now)


@router.post(
    "/tasks/{task_id}/machine-spans",
    response_model=MachineSpanOut,
    status_code=status.HTTP_201_CREATED,
)
def create_span(
    task_id: int, body: MachineSpanUpdate, session: Session = Depends(get_session)
) -> MachineSpanOut:
    """Write a machine span as it was, finished or still running: for time that is rebuilt
    afterwards, where ``machine/start`` and ``machine/end`` would be two calls and a running
    span in between. A span of the same task with the same start and the same label is a 409, so a
    write that is repeated does not double the time, and two machines that started in the same
    minute are told apart by their labels."""
    task = _task_or_404(session, task_id)
    now = _now()
    for moment in (body.started_at, body.ended_at, body.last_seen_at, body.noticed_at):
        _moment(moment, now)
    label = (body.label or "").strip() or None
    task_range.refuse_outside(task, body.started_at, body.ended_at, now)
    if any(m.started_at == body.started_at and m.label == label for m in task.machine_spans):
        which = f" labelled {label!r}" if label else ""
        raise _conflict(
            f"{task.name!r} already has a machine span{which} that starts at "
            f"{body.started_at.isoformat(sep=' ', timespec='minutes')}"
        )
    span = MachineSpan(
        task_id=task.id,
        started_at=body.started_at,
        ended_at=body.ended_at,
        end_source=body.end_source,
        last_seen_at=body.last_seen_at,
        noticed_at=body.noticed_at,
        label=(body.label or "").strip() or None,
    )
    session.add(span)
    session.commit()
    session.refresh(span)
    return _span_out(span, now)


@router.get("/spans", response_model=list[SpanOut])
def list_spans(
    from_: date = Query(..., alias="from"),
    to: date | None = None,
    session: Session = Depends(get_session),
) -> list[SpanOut]:
    """Every span that touches the days ``from`` to ``to`` (one day when ``to`` is left out),
    oldest first: my blocks, with or without a task, and the machine spans of every task,
    whatever its state. What an agent reads to check the time it wrote."""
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
                running=False,
                source_id=b.source_id,
                source_name=b.source.name,
                project_name=None if b.task is None else b.task.project.name,
                task_id=b.task_id,
                task_name=None if b.task is None else b.task.name,
                label=None,
                end_source=None,
                notes=b.notes,
                also=also_out(b),
            )
        )
    for m in session.scalars(select(MachineSpan).where(MachineSpan.started_at < hi)):
        if (m.ended_at or now) < lo:
            continue
        project = m.task.project
        out.append(
            SpanOut(
                id=f"m{m.id}",
                kind="machine",
                date=m.started_at.date(),
                start=m.started_at,
                end=m.ended_at,
                minutes=_span_out(m, now).minutes,
                running=m.is_running,
                source_id=project.source_id,
                source_name=project.source.name,
                project_name=project.name,
                task_id=m.task_id,
                task_name=m.task.name,
                label=m.label,
                end_source=m.end_source,
                notes=None,
            )
        )
    out.sort(key=lambda s: (s.start or datetime(s.date.year, s.date.month, s.date.day), s.id))
    return out


@router.put("/machine-spans/{span_id}", response_model=MachineSpanOut)
def update_span(
    span_id: int, body: MachineSpanUpdate, session: Session = Depends(get_session)
) -> MachineSpanOut:
    """Correct a span afterwards: it becomes exactly what the body says."""
    span = _span_or_404(session, span_id)
    now = _now()
    for moment in (body.started_at, body.ended_at, body.last_seen_at, body.noticed_at):
        _moment(moment, now)
    # Only a span that moves is checked, so a label can still be fixed on an older one.
    if (body.started_at, body.ended_at) != (span.started_at, span.ended_at):
        task_range.refuse_outside(span.task, body.started_at, body.ended_at, now)
    span.started_at = body.started_at
    span.ended_at = body.ended_at
    span.end_source = body.end_source
    span.last_seen_at = body.last_seen_at
    span.noticed_at = body.noticed_at
    span.label = (body.label or "").strip() or None
    session.commit()
    session.refresh(span)
    return _span_out(span, now)


@router.delete("/machine-spans/{span_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_span(span_id: int, session: Session = Depends(get_session)) -> Response:
    session.delete(_span_or_404(session, span_id))
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------- what happened to the task ---------------------------------------------------


def _refuse_running_machine(task: FreelanceTask) -> None:
    if any(m.is_running for m in task.machine_spans):
        raise _conflict(f"a machine is still running on {task.name!r}; end it first")


def _leave_if_here(session: Session, task: FreelanceTask, now: datetime) -> None:
    _leave(session, {task.id}, now)


@router.post("/tasks/{task_id}/submit", response_model=FreelanceTaskOut)
def submit_task(
    task_id: int, body: SubmitIn, session: Session = Depends(get_session)
) -> FreelanceTaskOut:
    """Mark the task as submitted at ``at``, or on ``on`` (today: now; another day: that day at
    23:59), or now. It cannot be submitted before its last span ends, nor in the future. My running
    time on it stops at that moment. A task under its minimum is submitted all the same: the answer
    says so in ``under_minimum``."""
    task = _task_or_404(session, task_id)
    if task.state != "open":
        raise _conflict(f"{task.name!r} is already {task.state.replace('_', ' ')}")
    _refuse_running_machine(task)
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
        raise _refuse(
            f"{task.name!r} has time until {task_range.text(last)}: "
            "it cannot be submitted before that"
        )
    if at < task.started_at:
        raise _refuse(
            f"{task.name!r} starts at {task_range.text(task.started_at)}: "
            "it cannot be submitted before that"
        )
    _leave(session, {task.id}, at)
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
    _refuse_running_machine(task)
    now = _now()
    _leave_if_here(session, task, now)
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
    """Every span of the task, oldest first: my blocks, my running time and the machine's."""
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
                label=b.notes,
                running=False,
                task_name=None if b.task is None else b.task.name,
                also=also_out(b),
            )
        )
    timer = next((t for t in _timers(session) if t.task_id == task.id), None)
    if timer is not None:
        rows.append(
            TaskLogRow(
                kind="me",
                date=timer.started_at.date(),
                start=timer.started_at,
                end=None,
                minutes=task_figures.join_minutes([(timer.started_at, now)]),
                label=None,
                running=True,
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
                label=m.label,
                running=m.is_running,
            )
        )
    rows.sort(key=lambda r: (r.start or datetime(r.date.year, r.date.month, r.date.day), r.kind))
    return rows


# ---------- the client's timer and the bench --------------------------------------------


def _my_minutes(
    session: Session, source_id: int, day: date, timers: list[FreelanceTimer], now: datetime
) -> int:
    """My clock of ``day`` for a source: its blocks, plus the part of my running time that
    falls on that day when it runs on one of the source's tasks (once, however many tasks I am
    on: they all started together)."""
    minutes = (
        session.scalar(
            select(func.coalesce(func.sum(FreelanceBlock.minutes), 0)).where(
                FreelanceBlock.source_id == source_id, FreelanceBlock.date == day
            )
        )
        or 0
    )
    running = next((t for t in timers if t.task.project.source_id == source_id), None)
    if running is not None:
        start = datetime(day.year, day.month, day.day)
        lo, hi = max(running.started_at, start), min(now, start + timedelta(days=1))
        if hi > lo:
            minutes += task_figures.join_minutes([(lo, hi)])
    return minutes


def _client_timer_out(
    session: Session,
    source: IncomeSource,
    day: date,
    typed: int | None,
    timers: list[FreelanceTimer],
    now: datetime,
) -> ClientTimerOut:
    mine = _my_minutes(session, source.id, day, timers, now)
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
    now, timers = _now(), _timers(session)
    return [
        _client_timer_out(
            session, session.get(IncomeSource, c.source_id), c.date, c.minutes, timers, now
        )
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
    return _client_timer_out(session, source, body.date, body.minutes, _timers(session), _now())


@router.get("/bench", response_model=BenchOut)
def bench(day: date | None = None, session: Session = Depends(get_session)) -> BenchOut:
    """What the bench draws for ``day`` (today when left out)."""
    now = _now()
    day = day or now.date()
    timers = _timers(session)
    order = {"open": 0, "submitted": 1}
    tasks = sorted(
        (t for t in session.scalars(select(FreelanceTask)) if t.state in order),
        key=lambda t: (order[t.state], t.project_id, t.position, t.id),
    )
    open_tasks = [t for t in tasks if t.state == "open"]
    projects = list(
        session.scalars(
            select(FreelanceProject).order_by(
                FreelanceProject.source_id, FreelanceProject.position, FreelanceProject.id
            )
        )
    )
    first = min((t.started_at for t in tasks), default=None)
    # My lane for the whole range: every block from the day the earliest task began to today,
    # whatever its task (none included), so the page can lay out days of it.
    stmt = select(FreelanceBlock).order_by(
        FreelanceBlock.date, FreelanceBlock.start_time, FreelanceBlock.id
    )
    if first is None:  # no task to start a range: the day asked for, as before
        blocks = list(session.scalars(stmt.where(FreelanceBlock.date == day)))
    else:
        blocks = list(
            session.scalars(
                stmt.where(FreelanceBlock.date >= first.date(), FreelanceBlock.date <= now.date())
            )
        )
    sources: dict[int, IncomeSource] = {}
    for p in projects:
        if not p.archived:
            sources.setdefault(p.source_id, p.source)
    return BenchOut(
        now=now,
        day=day,
        from_=first,
        timer=None if not timers else _timer_out(timers, now),
        tasks=[task_out(session, t, now) for t in tasks],
        blocks=[
            BenchBlockOut(
                id=b.id,
                date=b.date,
                source_id=b.source_id,
                start_time=b.start_time,
                end_time=b.end_time,
                minutes=b.minutes,
                task_id=b.task_id,
                task_name=None if b.task is None else b.task.name,
                notes=b.notes,
                also=also_out(b),
            )
            for b in blocks
        ],
        projects=[_project_out(p) for p in projects],
        client_timer=[
            _client_timer_out(
                session,
                src,
                day,
                None if (row := _typed(session, src.id, day)) is None else row.minutes,
                timers,
                now,
            )
            for src in sources.values()
        ],
        all_waiting=bool(
            not timers
            and open_tasks
            and all(any(m.is_running for m in t.machine_spans) for t in open_tasks)
        ),
    )
