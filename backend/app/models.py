"""SQLAlchemy ORM models."""

from __future__ import annotations

from datetime import UTC, datetime
from datetime import date as date_
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    literal_column,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base
from .services import plan


class DayType(StrEnum):
    WORK = "work"
    VACATION = "vacation"
    SICK = "sick"
    HOLIDAY = "holiday"
    FLEX = "flex"

    @property
    def is_work(self) -> bool:
        return self is DayType.WORK

    @property
    def drains_pool(self) -> bool:
        """True for day types that consume accrued surplus hours (flex days)."""
        return self is DayType.FLEX

    @property
    def is_plannable(self) -> bool:
        """Leave you decide in advance: vacation, holiday, flex — not sick, not work."""
        return self in (DayType.VACATION, DayType.HOLIDAY, DayType.FLEX)


class WorkEntry(Base):
    __tablename__ = "work_entries"

    date: Mapped[date_] = mapped_column(Date, primary_key=True)
    day_type: Mapped[str] = mapped_column(String(16), nullable=False, default=DayType.WORK.value)
    # The share of the day that ``day_type`` covers. 1.0 for every work day and
    # for whole-day leave; 0 < f < 1 for partial leave (3h of vacation on an 8h day is
    # 0.375), in which case start/end/breaks hold the hours worked in the rest of the day.
    # Stored as a fraction rather than hours so a whole day stays whole even if the
    # target timeline is edited later.
    fraction: Mapped[float] = mapped_column(
        Float, nullable=False, default=1.0, server_default="1.0"
    )
    start_time: Mapped[str | None] = mapped_column(String(5), nullable=True)
    end_time: Mapped[str | None] = mapped_column(String(5), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    breaks: Mapped[list[Break]] = relationship(
        back_populates="entry",
        cascade="all, delete-orphan",
        order_by="Break.id",
        lazy="selectin",
    )

    def __init__(self, **kwargs) -> None:
        # Column defaults only apply at INSERT; the computations read ``fraction`` on
        # transient objects too (tests, seed), so make it a float from construction.
        kwargs.setdefault("fraction", 1.0)
        super().__init__(**kwargs)

    @property
    def total_break_minutes(self) -> int:
        return sum(b.break_minutes for b in self.breaks)

    @property
    def is_partial(self) -> bool:
        """True for a leave entry that covers only part of the day (the rest was worked)."""
        return self.day_type != DayType.WORK.value and self.fraction < 1.0


class Break(Base):
    __tablename__ = "breaks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    entry_date: Mapped[date_] = mapped_column(
        Date,
        ForeignKey("work_entries.date", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    break_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    start_time: Mapped[str | None] = mapped_column(String(5), nullable=True)
    end_time: Mapped[str | None] = mapped_column(String(5), nullable=True)

    entry: Mapped[WorkEntry] = relationship(back_populates="breaks")


class Setting(Base):
    """Key-value configuration editable through the API."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(256), nullable=False)


class Plan(Base):
    """A drafted (not yet real) leave day for the time-off planner.

    Same shape as the leave part of a WorkEntry so committing is a straight copy. A
    draft never blocks a real entry on its date: the entry wins, the draft is shown as
    "already logged" until dismissed or committed (which just drops it).
    """

    __tablename__ = "plans"

    date: Mapped[date_] = mapped_column(Date, primary_key=True)
    day_type: Mapped[str] = mapped_column(String(16), nullable=False)
    fraction: Mapped[float] = mapped_column(
        Float, nullable=False, default=1.0, server_default="1.0"
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    def __init__(self, **kwargs) -> None:
        kwargs.setdefault("fraction", 1.0)
        super().__init__(**kwargs)


class Template(Base):
    """Named work-day template (start/end times + breaks). Stored server-side."""

    __tablename__ = "templates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    start_time: Mapped[str] = mapped_column(String(5), nullable=False)
    end_time: Mapped[str] = mapped_column(String(5), nullable=False)
    breaks: Mapped[str] = mapped_column(Text, nullable=False, default="[]")  # JSON
    # Where it stands in the list, set by hand with the handle (0 first).
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")


# ---------- freelance ------------------------------------------------------


class Account(Base):
    """Where the money lands: a bank account, a wallet, cash. Each has one currency.

    A payout paid into an account is in the account's currency, whatever its source bills in.
    At most one account is the default; one with payouts cannot be deleted (it is archived) nor
    change currency.
    """

    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False, default="bank")
    is_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    archived: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    # Where it stands in the list and in every picker, set by hand with the handle (0 first).
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    payouts: Mapped[list[FreelancePayout]] = relationship(back_populates="account")


class IncomeSource(Base):
    """A client or activity freelance hours are billed to: a name, an hourly rate and a currency.

    One source is the default the Log form preselects. A source with blocks cannot be deleted
    (its blocks would lose their label): it is archived instead, which only hides it from the
    picker. Blocks snapshot the rate and currency when they are saved, so editing a source
    never rewrites the past.
    """

    __tablename__ = "income_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    hourly_rate: Mapped[float] = mapped_column(Float, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="EUR")
    is_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    archived: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    # Where it stands in the list and in every picker, set by hand with the handle (0 first).
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    blocks: Mapped[list[FreelanceBlock]] = relationship(back_populates="source")
    payouts: Mapped[list[FreelancePayout]] = relationship(back_populates="source")
    # The pieces of work it pays for, each with its own rules and tasks.
    projects: Mapped[list[FreelanceProject]] = relationship(
        back_populates="source",
        cascade="all, delete-orphan",
        order_by="FreelanceProject.position",
    )
    # The accounts it is usually paid through, in order (none to four of them).
    chain: Mapped[list[SourceAccount]] = relationship(
        back_populates="source",
        cascade="all, delete-orphan",
        order_by="SourceAccount.position",
    )


class SourceAccount(Base):
    """One account of the chain a source is usually paid through: ``position`` 0 is where the
    money goes first, the last one is where it ends. A new payout of the source starts with this
    chain; a saved payout keeps its own (``PayoutLeg``), whatever happens here afterwards."""

    __tablename__ = "income_source_accounts"
    __table_args__ = (
        UniqueConstraint("source_id", "position", name="uq_income_source_accounts_position"),
        UniqueConstraint("source_id", "account_id", name="uq_income_source_accounts_account"),
        CheckConstraint("position BETWEEN 0 AND 3", name="ck_income_source_accounts_position"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("income_sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    account_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )

    source: Mapped[IncomeSource] = relationship(back_populates="chain")
    account: Mapped[Account] = relationship()


class FreelanceBlock(Base):
    """Hours worked as a freelancer: several per day if need be, each billed to one source.

    Independent of ``work_entries`` on purpose: a block never touches the employee's target,
    balance, streaks or the printable timesheet, and a Saturday of freelance work needs no
    employee entry. ``minutes`` is the duration (exact, unlike a float of hours); a block
    entered as a start and an end keeps them too. ``rate`` / ``currency`` are the source's
    at save time; ``fx_rate`` is the ECB's USD per EUR on the block's date (None for EUR, or
    when no rate was available), taken once and never fetched again.
    """

    __tablename__ = "freelance_blocks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    date: Mapped[date_] = mapped_column(Date, nullable=False, index=True)
    source_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("income_sources.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    start_time: Mapped[str | None] = mapped_column(String(5), nullable=True)
    end_time: Mapped[str | None] = mapped_column(String(5), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    rate: Mapped[float] = mapped_column(Float, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    fx_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    # The task the hours were for, when there is one. A task with blocks cannot be deleted.
    task_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("freelance_tasks.id", ondelete="RESTRICT"), nullable=True, index=True
    )

    source: Mapped[IncomeSource] = relationship(back_populates="blocks", lazy="joined")
    task: Mapped[FreelanceTask | None] = relationship(back_populates="first_blocks")
    # The other tasks the block is shared with, in the order they were added. Written only
    # through ``add_task`` / ``remove_task`` so a task is never on a block twice.
    links: Mapped[list[FreelanceBlockTask]] = relationship(
        back_populates="block",
        cascade="all, delete-orphan",
        order_by=literal_column("freelance_block_tasks.rowid"),
    )

    @property
    def also(self) -> list[FreelanceTask]:
        """The other tasks the block is shared with (not the first one)."""
        return [ln.task for ln in self.links]

    @property
    def tasks(self) -> list[FreelanceTask]:
        """Every task the block belongs to: the first one, then the others."""
        return ([self.task] if self.task is not None else []) + self.also

    def add_task(self, task: FreelanceTask) -> None:
        """One more task on the block: its first when it had none. Already on it changes nothing."""
        if self.task_id is None:
            self.task_id = task.id
            self.task = task
        elif task.id != self.task_id and all(ln.task_id != task.id for ln in self.links):
            self.links.append(FreelanceBlockTask(task=task, task_id=task.id))

    def remove_task(self, task_id: int) -> bool:
        """Take one task off the block: when it was the first, the next one becomes first.
        False when the block had not that task."""
        if task_id == self.task_id:
            if self.links:
                nxt = self.links.pop(0)
                self.task_id, self.task = nxt.task_id, nxt.task
            else:
                self.task_id, self.task = None, None
            return True
        for ln in self.links:
            if ln.task_id == task_id:
                self.links.remove(ln)
                return True
        return False

    def set_tasks(self, tasks: list[FreelanceTask]) -> None:
        """Make the block's tasks exactly these, in this order."""
        self.links.clear()
        self.task, self.task_id = None, None
        for t in tasks:
            self.add_task(t)

    @property
    def hours(self) -> float:
        return round(self.minutes / 60.0, 4)

    def counted_minutes(self, now: datetime | None = None) -> int:
        """The minutes of the block that count at ``now`` (the clock's now when left out): the
        part up to now. A block wholly ahead counts nothing. The one reading behind every total."""
        return plan.block_counted_minutes(
            self.date, self.start_time, self.end_time, self.minutes, now or _now_minute()
        )

    def is_planned(self, now: datetime | None = None) -> bool:
        """The block starts at or after ``now``: it is a plan and counts nothing yet."""
        return plan.block_is_planned(self.date, self.start_time, now or _now_minute())

    @property
    def pays_per_task(self) -> bool:
        """Whether the block's task is paid by its project's per-task rule, which bills the task
        and not its hours: the rule in force on the day the task was submitted (today while it
        is open)."""
        task = self.task
        if task is None:
            return False
        rule = task.rule_in_force()
        return bool(rule and rule.pay_per_task)

    @property
    def amount(self) -> float:
        """What the block bills by the hour, in its own currency (unrounded), for the part of it
        that counts now: a block ahead bills nothing yet. A block of a task that is paid per task
        bills nothing by itself: its minutes still count as hours, and the money is the task's
        (``services.tasks.task_pay``)."""
        if self.pays_per_task:
            return 0.0
        return self.rate * self.counted_minutes() / 60.0

    @property
    def amount_eur(self) -> float | None:
        """The block in euros: as is for EUR, divided by the day's USD-per-EUR rate for USD;
        None for a USD block without a rate (the summaries count it as missing)."""
        if self.currency == "EUR":
            return self.amount
        if self.fx_rate:
            return self.amount / self.fx_rate
        return None


class FreelanceBlockTask(Base):
    """A task a block is shared with besides its first one: my time on two tasks at once is still
    one block, counted whole by each of its tasks and once by my clock."""

    __tablename__ = "freelance_block_tasks"

    block_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("freelance_blocks.id", ondelete="CASCADE"), primary_key=True
    )
    task_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("freelance_tasks.id", ondelete="RESTRICT"),
        primary_key=True,
        index=True,
    )

    block: Mapped[FreelanceBlock] = relationship(back_populates="links")
    task: Mapped[FreelanceTask] = relationship(back_populates="shared_links")


class FreelanceProject(Base):
    """A piece of work under an income source: the level that carries the rules and the tasks.

    The source stays who pays (its currency, its accounts, its payouts). A project says how the
    time of its tasks counts, through dated rules (``FreelanceProjectRule``). A project whose
    tasks have time cannot be deleted: it is archived instead, which hides it from the pickers.
    """

    __tablename__ = "freelance_projects"
    __table_args__ = (UniqueConstraint("source_id", "name", name="uq_freelance_projects_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("income_sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    archived: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    source: Mapped[IncomeSource] = relationship(back_populates="projects")
    rules: Mapped[list[FreelanceProjectRule]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
        order_by="FreelanceProjectRule.valid_from",
    )
    tasks: Mapped[list[FreelanceTask]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
        order_by="FreelanceTask.position",
    )

    def rule_on(self, day: date_) -> FreelanceProjectRule | None:
        """The rule in force on ``day``: the latest one that had started by then, and the
        earliest one for a day before any of them. None only for a project without rules."""
        current = None
        for rule in self.rules:  # ordered by valid_from
            if rule.valid_from <= day:
                current = rule
        if current is None and self.rules:
            current = self.rules[0]
        return current


class FreelanceProjectRule(Base):
    """How the time of a project's tasks counts, from ``valid_from`` on.

    ``counts_machine`` says whether the time a machine works on a task is part of the task's
    hours. ``min_hours`` is the mark under which a task is not paid, ``target_hours`` the hours it
    aims for; both are optional. Rules are never rewritten when a client changes its mind: a new
    row with a later date is added, so a task keeps the rule of the day it was submitted.
    """

    __tablename__ = "freelance_project_rules"
    __table_args__ = (
        UniqueConstraint("project_id", "valid_from", name="uq_freelance_project_rules_from"),
        CheckConstraint(
            "(min_hours IS NULL OR min_hours > 0) AND (target_hours IS NULL OR target_hours > 0)"
            " AND (min_hours IS NULL OR target_hours IS NULL OR min_hours <= target_hours)",
            name="ck_freelance_project_rules_hours",
        ),
        CheckConstraint(
            "(on_submit IS NULL OR on_submit >= 0) AND (on_accept IS NULL OR on_accept >= 0)"
            " AND (hourly_rate IS NULL OR hourly_rate > 0)"
            " AND (hourly_from IS NULL OR hourly_from >= 0)"
            " AND (hourly_cap IS NULL OR hourly_from IS NULL OR hourly_cap > hourly_from)"
            " AND (hourly_cap IS NULL OR hourly_cap > 0)"
            " AND ((hourly_from IS NULL AND hourly_cap IS NULL) OR hourly_rate IS NOT NULL)"
            " AND (pay_per_task = 1 OR (on_submit IS NULL AND on_accept IS NULL"
            " AND hourly_rate IS NULL AND hourly_from IS NULL AND hourly_cap IS NULL))",
            name="ck_freelance_project_rules_pay",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("freelance_projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    valid_from: Mapped[date_] = mapped_column(Date, nullable=False)
    counts_machine: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    min_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    # What a task pays. False: its hours bill at the source's rate and the five amounts below are
    # null. True: ``on_submit`` when it is submitted, ``on_accept`` when it is accepted, and
    # optionally ``hourly_rate`` for the task's hours above ``hourly_from`` and up to
    # ``hourly_cap``. All in the source's currency.
    pay_per_task: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    on_submit: Mapped[float | None] = mapped_column(Float, nullable=True)
    on_accept: Mapped[float | None] = mapped_column(Float, nullable=True)
    hourly_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    hourly_from: Mapped[float | None] = mapped_column(Float, nullable=True)
    hourly_cap: Mapped[float | None] = mapped_column(Float, nullable=True)

    project: Mapped[FreelanceProject] = relationship(back_populates="rules")


def _now_minute() -> datetime:
    """Now as a task's range stores it: local wall clock, to the minute, no zone."""
    from app.services.clock import local_now

    return local_now().replace(tzinfo=None, second=0, microsecond=0)


class FreelanceTask(Base):
    """A task of a project: the thing the hours are for.

    It is open until ``submitted_on`` is set. A ``verdict`` ('accepted', 'rejected' or
    'given_up') comes with the day it was known, ``verdict_on``. A task with blocks or machine
    spans cannot be deleted. Nothing runs: time on a task is written as closed blocks and spans,
    in the past or ahead of now.
    """

    __tablename__ = "freelance_tasks"
    __table_args__ = (
        UniqueConstraint("project_id", "name", name="uq_freelance_tasks_name"),
        CheckConstraint(
            "verdict IS NULL OR verdict IN ('accepted', 'rejected', 'given_up')",
            name="ck_freelance_tasks_verdict",
        ),
        CheckConstraint(
            "(verdict IS NULL) = (verdict_on IS NULL)", name="ck_freelance_tasks_verdict_on"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("freelance_projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    # The range of the task: it began at ``started_at`` and ends when it was submitted
    # (``submitted_at``), or now while it is open. ``submitted_on`` is always the date of
    # ``submitted_at``. Both are the local wall clock to the minute.
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now_minute)
    submitted_on: Mapped[date_ | None] = mapped_column(Date, nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    verdict: Mapped[str | None] = mapped_column(String(10), nullable=True)
    verdict_on: Mapped[date_ | None] = mapped_column(Date, nullable=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    project: Mapped[FreelanceProject] = relationship(back_populates="tasks")
    # Blocks whose first task this is, and the links of blocks shared with it. Read both through
    # ``all_blocks``: a reader of one alone loses the other's hours.
    first_blocks: Mapped[list[FreelanceBlock]] = relationship(back_populates="task")
    shared_links: Mapped[list[FreelanceBlockTask]] = relationship(back_populates="task")
    machine_spans: Mapped[list[MachineSpan]] = relationship(
        back_populates="task", order_by="MachineSpan.started_at"
    )

    @property
    def all_blocks(self) -> list[FreelanceBlock]:
        """Every block of mine on this task, the ones it is first on and the ones shared with it
        (a shared block counts whole here). The one reading behind the task's figures, log, pay,
        spans, bench and delete guards."""
        return list(self.first_blocks) + [ln.block for ln in self.shared_links]

    def rule_in_force(self, today: date_ | None = None) -> FreelanceProjectRule | None:
        """The rule this task is paid and counted by: the one in force on the day it was
        submitted, or today while it is open."""
        if today is None:
            from app.services.clock import local_today

            today = local_today()
        return self.project.rule_on(self.submitted_on or today)

    @property
    def state(self) -> str:
        """'open', 'submitted', or the verdict."""
        if self.verdict:
            return self.verdict
        return "submitted" if self.submitted_on else "open"


class ClientTimerDay(Base):
    """What the client's own timer showed for one day of one source, typed by hand.

    It is a figure to compare my clock with, never hours of its own: no total reads it.
    """

    __tablename__ = "freelance_client_timer_days"
    __table_args__ = (
        UniqueConstraint("source_id", "date", name="uq_freelance_client_timer_days_source_date"),
        CheckConstraint("minutes >= 0", name="ck_freelance_client_timer_days_minutes"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("income_sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    date: Mapped[date_] = mapped_column(Date, nullable=False)
    minutes: Mapped[int] = mapped_column(Integer, nullable=False)


class MachineSpan(Base):
    """Time a machine works on a task while I may be elsewhere (a model writing an answer, a
    build). It is never my hours; whether it counts for the task is the project's rule.

    It runs from ``started_at`` to ``ended_at`` (days apart at most), both written by hand, in the
    past or ahead of now. Nothing runs: every span has ``ended_at``. ``end_source`` is 'typed' on
    every span written now (the value of an end typed by hand). ``last_seen_at``, ``noticed_at``
    and the 'file' and 'seen' sources are what a live span once kept: the columns stay, since
    dropping them costs more than it gives, and nothing reads them. Two spans of one task never
    overlap: a write that would make them overlap merges them into the one that was written
    (``routers.tasks.merge_spans``). All the moments are the wall clock in the app's time zone,
    to the minute.
    """

    __tablename__ = "freelance_machine_spans"
    __table_args__ = (
        CheckConstraint(
            "end_source IS NULL OR end_source IN ('file', 'seen', 'typed')",
            name="ck_freelance_machine_spans_end_source",
        ),
        CheckConstraint(
            "(ended_at IS NULL) = (end_source IS NULL)", name="ck_freelance_machine_spans_ended"
        ),
        CheckConstraint(
            "ended_at IS NULL OR ended_at >= started_at", name="ck_freelance_machine_spans_order"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("freelance_tasks.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    noticed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    end_source: Mapped[str | None] = mapped_column(String(8), nullable=True)
    label: Mapped[str | None] = mapped_column(String(40), nullable=True)

    task: Mapped[FreelanceTask] = relationship(back_populates="machine_spans")


class FreelancePayout(Base):
    """What one source actually paid for one ISO week.

    The money goes through a chain of one to four accounts (``legs``). ``amount`` / ``currency`` /
    ``fx_rate`` / ``rate_source`` / ``rate_date`` are the LAST account's: what the payout is
    worth, the figures every total reads.

    ``week_start`` is the Monday. ``account_id`` is the account of the last leg and ``currency``
    that account's. ``fx_rate`` is units of that currency per EUR on the day the money landed (None
    for EUR, or when no rate was available), taken once and never fetched again; ``rate_source``
    says whose (ECB, CoinGecko, manual) and ``rate_date`` which day it is of. At most one payout
    per source and week.
    """

    __tablename__ = "freelance_payouts"
    __table_args__ = (
        UniqueConstraint("source_id", "week_start", name="uq_freelance_payouts_source_week"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("income_sources.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    week_start: Mapped[date_] = mapped_column(Date, nullable=False, index=True)
    amount: Mapped[float] = mapped_column(Float, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    fx_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    account_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    rate_source: Mapped[str | None] = mapped_column(String(12), nullable=True)
    rate_date: Mapped[date_ | None] = mapped_column(Date, nullable=True)

    source: Mapped[IncomeSource] = relationship(back_populates="payouts", lazy="joined")
    account: Mapped[Account | None] = relationship(back_populates="payouts", lazy="joined")
    legs: Mapped[list[PayoutLeg]] = relationship(
        back_populates="payout",
        cascade="all, delete-orphan",
        order_by="PayoutLeg.position",
    )

    @property
    def amount_eur(self) -> float | None:
        """The payout in euros: as is for EUR, divided by its units-per-EUR rate otherwise;
        None for a payout in another currency without a rate."""
        if self.currency == "EUR":
            return self.amount
        if self.fx_rate:
            return self.amount / self.fx_rate
        return None


class PayoutLeg(Base):
    """One account a payout's money went through. ``position`` 0 is the first; the last one holds
    what the payout is worth. ``amount`` is in the account's currency. ``fixed`` says it was typed
    by hand; otherwise it was worked out from the account before it (the first one, from what was
    billed) and follows it when that one is edited. An account is never twice in one chain."""

    __tablename__ = "freelance_payout_legs"
    __table_args__ = (
        UniqueConstraint("payout_id", "position", name="uq_freelance_payout_legs_position"),
        UniqueConstraint("payout_id", "account_id", name="uq_freelance_payout_legs_account"),
        CheckConstraint("position BETWEEN 0 AND 3", name="ck_freelance_payout_legs_position"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    payout_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("freelance_payouts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    account_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    amount: Mapped[float] = mapped_column(Float, nullable=False)
    fixed: Mapped[bool] = mapped_column(Boolean, nullable=False)

    payout: Mapped[FreelancePayout] = relationship(back_populates="legs")
    account: Mapped[Account] = relationship(lazy="joined")


class FreelanceTaxYear(Base):
    """The tax inputs of one year (Freelance → Taxes). A year without a row of its own uses
    the latest earlier one; with no rows at all the defaults apply.

    Column names match ``tax.TaxParams``' fields (hours per day is a calculator assumption,
    taken from the request). ``set_aside_share`` is the part of every payment put by for
    the tax office (0.40).
    """

    __tablename__ = "freelance_tax_years"

    year: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    salary_annual: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    tarifa_plana: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    inicio_actividad: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    set_aside_share: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.4, server_default="0.4"
    )
    gestoria_annual: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default="0"
    )
    other_expenses: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default="0"
    )


# ---------- sign-in --------------------------------------------------------
# Only used when the sign-in is on (KRONOS_AUTH). None of these tables is in the backup, and
# neither restore nor "wipe all data" touches them: who may open Kronos is not part of the data.
# Secrets that only need to be recognised (session cookies, recovery codes, CLI tokens) are
# stored as their SHA-256, never as they are; the password is an scrypt hash. The authenticator
# secret has to be kept as it is, because the server computes the expected code from it.


def _utcnow_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class AuthUser(Base):
    """The one person who may sign in. Created by the enrollment on the first visit."""

    __tablename__ = "auth_users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    # sealed with the key kept outside the database (services/secretbox.py): "v1:<key id>:…"
    totp_secret: Mapped[str] = mapped_column(String(255), nullable=False)
    # the last 30-second step a code was accepted for: a code is good once, never twice
    totp_last_step: Mapped[int | None] = mapped_column(Integer, nullable=True)
    failed_logins: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    locked_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow_naive)
    password_changed_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=_utcnow_naive
    )
    # The random, meaningless id a passkey stores for this user (WebAuthn's "user handle"),
    # made with the first passkey.
    passkey_user_handle: Mapped[bytes | None] = mapped_column(LargeBinary(64), nullable=True)


class AuthSession(Base):
    """A signed-in browser. The cookie holds a random token; this row holds its hash."""

    __tablename__ = "auth_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("auth_users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    # sent back by the page on every write (X-CSRF-Token); a forged cross-site write lacks it
    csrf_token: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow_naive)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow_naive)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    user_agent: Mapped[str | None] = mapped_column(String(200), nullable=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # "It's me" for the delicate changes: when, and how ("passkey", "password and code", …).
    # Good for a few minutes (services/auth.py, CONFIRM_FOR), then asked again.
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    confirmed_with: Mapped[str | None] = mapped_column(String(40), nullable=True)


class AuthRecoveryCode(Base):
    """A single-use code that stands in for the authenticator app (lost phone)."""

    __tablename__ = "auth_recovery_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("auth_users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AuthApiToken(Base):
    """A long-lived token for the CLI or an agent, which cannot type an authenticator code.

    Sent as ``Authorization: Bearer <token>``. Its ``scope`` is fixed when it is made: ``read``
    (reads, and the POSTs that only compute) or ``read_write`` (everything the browser can do
    with the data). No token can manage the sign-in itself (no new tokens, no password, no
    sessions).
    """

    __tablename__ = "auth_api_tokens"
    __table_args__ = (
        CheckConstraint("scope IN ('read', 'read_write')", name="ck_auth_api_tokens_scope"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("auth_users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    scope: Mapped[str] = mapped_column(
        String(16), nullable=False, default="read_write", server_default="read_write"
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    # the first characters, shown in the list so two tokens can be told apart
    prefix: Mapped[str] = mapped_column(String(24), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow_naive)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AuthPasskey(Base):
    """A passkey (WebAuthn credential): a security key such as a YubiKey, or one kept by a phone
    or a password manager. Only its public key is kept — nothing here can sign in by itself."""

    __tablename__ = "auth_passkeys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("auth_users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    credential_id: Mapped[bytes] = mapped_column(LargeBinary(1024), nullable=False, unique=True)
    # fido2's AttestedCredentialData as bytes: the AAGUID, the credential id and the public key
    credential_data: Mapped[bytes] = mapped_column(LargeBinary(4096), nullable=False)
    sign_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # the authenticator says it may be copied to other devices (a synced passkey) or not (a key)
    synced: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow_naive)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AuthChallenge(Base):
    """A passkey ceremony in progress: the challenge the browser must sign, good once, for five
    minutes. The browser holds a random handle; this row holds its hash."""

    __tablename__ = "auth_challenges"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    handle_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    purpose: Mapped[str] = mapped_column(String(16), nullable=False)  # "register" | "login"
    state: Mapped[str] = mapped_column(Text, nullable=False)  # fido2's state + the name, as JSON
    rp_id: Mapped[str] = mapped_column(String(255), nullable=False)
    origin: Mapped[str] = mapped_column(String(255), nullable=False)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow_naive)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class AuthEvent(Base):
    """One line of the access log (Settings → Access log): who came in, when, from where, with
    which browser, and every refusal with its reason. No foreign key: the log outlives a reset of
    the enrollment. Repeated anonymous noise is one row with a ``count``."""

    __tablename__ = "auth_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=_utcnow_naive, index=True
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(200), nullable=True)
    detail: Mapped[str | None] = mapped_column(String(200), nullable=True)
    session_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    count: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")


# ---------- history (the changelog, and undo) -------------------------------


class ChangeSet(Base):
    """One action of a person or a program that changed the data: a day logged, a payout
    confirmed, a setting saved, a restore. Its rows (``ChangeRow``) hold each touched row as it
    was before and after, which is what an undo puts back. Never in a backup."""

    __tablename__ = "change_sets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=_utcnow_naive, index=True
    )
    label: Mapped[str] = mapped_column(String(200), nullable=False)
    method: Mapped[str | None] = mapped_column(String(8), nullable=True)
    path: Mapped[str | None] = mapped_column(String(200), nullable=True)
    who: Mapped[str | None] = mapped_column(String(64), nullable=True)  # the user, when signed in
    via: Mapped[str | None] = mapped_column(String(120), nullable=True)  # browser, a token, …
    rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # an undo points at what it undid; what was undone points at its undo
    undoes_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    undone_by_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    undoable: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="1"
    )
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)  # why not undoable


class ChangeRow(Base):
    """One row of a table as one change set found it (``before``) and left it (``after``), as
    JSON; no ``before`` is an insert, no ``after`` a delete."""

    __tablename__ = "change_rows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    set_id: Mapped[int] = mapped_column(
        ForeignKey("change_sets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    table_name: Mapped[str] = mapped_column(String(64), nullable=False)
    pk: Mapped[str] = mapped_column(String(200), nullable=False)  # JSON of the primary key
    before: Mapped[str | None] = mapped_column(Text, nullable=True)
    after: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (Index("ix_change_rows_table_pk", "table_name", "pk"),)
