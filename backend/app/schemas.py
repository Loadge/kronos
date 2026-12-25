"""Pydantic schemas for the HTTP API."""

from __future__ import annotations

from datetime import date as date_
from datetime import datetime as datetime_
from datetime import timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.config import TIMEZONE
from app.models import DayType
from app.services.computations import minutes_between
from app.services.currencies import CODES as CURRENCY_CODES

HHMM = Annotated[
    str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$", min_length=5, max_length=5)
]


class BreakIn(BaseModel):
    break_minutes: int | None = Field(default=None, ge=1, le=12 * 60)
    start_time: HHMM | None = None
    end_time: HHMM | None = None

    @model_validator(mode="after")
    def _resolve_minutes(self):
        if self.start_time and self.end_time:
            computed = minutes_between(self.start_time, self.end_time)
            if computed <= 0:
                raise ValueError("break end_time must be after start_time")
            self.break_minutes = computed
        elif self.break_minutes is None:
            raise ValueError("provide break_minutes or both start_time and end_time")
        return self


class BreakOut(BaseModel):
    id: int
    break_minutes: int
    start_time: str | None
    end_time: str | None

    model_config = ConfigDict(from_attributes=True)


class _LeaveHoursMixin(BaseModel):
    """``leave_hours`` as the human alternative to ``fraction``.

    People say "3h of vacation", not "0.375 of the day". A request may carry either;
    the server turns hours into the fraction using the target in force on that date
    (see ``services.leave``), so callers never need the schedule.
    Both at once is ambiguous and rejected; on a work day hours mean nothing.
    """

    leave_hours: float | None = Field(default=None, gt=0, le=24)

    @model_validator(mode="after")
    def _one_or_the_other(self):
        if self.leave_hours is not None:
            if "fraction" in self.model_fields_set:
                raise ValueError("give either fraction or leave_hours, not both")
            if getattr(self, "day_type", None) is DayType.WORK:
                raise ValueError("work days have no leave_hours")
        return self

    @property
    def hours_pending(self) -> bool:
        """True while ``leave_hours`` still has to be turned into a fraction."""
        return self.leave_hours is not None


class _EntryBody(_LeaveHoursMixin):
    """Shared fields + cross-field validation for create / update payloads."""

    day_type: DayType = DayType.WORK
    # Share of the day covered by ``day_type``. Always 1.0 for work days;
    # 0 < fraction < 1 is partial leave, whose start/end/breaks are the hours worked
    # in the rest of the day.
    fraction: float = Field(default=1.0, gt=0, le=1)
    start_time: HHMM | None = None
    end_time: HHMM | None = None
    notes: str | None = None
    breaks: list[BreakIn] = Field(default_factory=list)

    @property
    def is_partial(self) -> bool:
        # With hours still unresolved the day is treated as partial: the times it may
        # carry are checked now, and the whole-day rules again once the fraction is known.
        return self.day_type is not DayType.WORK and (self.fraction < 1.0 or self.hours_pending)

    def _check_times(self, *, required: bool) -> None:
        """Start/end/break rules shared by work days and the worked part of a partial
        leave day. ``required`` — a work day must at least have started."""
        if not self.start_time:
            if required:
                raise ValueError("work days require start_time")
            if self.end_time:
                raise ValueError("end_time requires start_time")
            if self.breaks:
                raise ValueError("cannot add breaks without start_time and end_time")
            return
        if self.end_time:
            # Complete entry: validate span vs breaks.
            span = minutes_between(self.start_time, self.end_time)
            break_sum = sum(b.break_minutes for b in self.breaks)
            if break_sum > span:
                raise ValueError(f"total breaks ({break_sum}min) exceed work span ({span}min)")
        elif self.breaks:
            # In-progress entry (no end_time yet): breaks not allowed yet.
            raise ValueError("cannot add breaks without end_time")

    @model_validator(mode="after")
    def _check_day_type_rules(self):
        if self.day_type is DayType.WORK:
            if self.fraction != 1.0:
                raise ValueError("work days have no fraction (it is always 1.0)")
            self._check_times(required=True)
        elif self.is_partial:
            # Partial leave: the hours worked in the rest of the day are optional
            # (net 0 without them, like an in-progress work day).
            self._check_times(required=False)
        else:
            # Whole-day vacation / sick / holiday / flex — no time fields, no breaks
            if self.start_time is not None or self.end_time is not None:
                raise ValueError(f"{self.day_type.value} days must not have start_time or end_time")
            if self.breaks:
                raise ValueError(f"{self.day_type.value} days must not have breaks")
        return self


class EntryIn(_EntryBody):
    date: date_


class EntryUpdate(_EntryBody):
    """Body for PUT /api/entries/{date} — same shape minus `date` (URL path)."""


class ClockInIn(BaseModel):
    """Body for POST /api/clock/in — start today's work day now.

    Everything is optional: the server stamps its own wall clock (in ``TZ``) unless
    ``at`` is given, on ``date`` (default today). ``dry_run`` returns the entry it
    would create without writing it.
    """

    date: date_ | None = None
    at: HHMM | None = None
    notes: str | None = None
    dry_run: bool = False


class ClockOutIn(BaseModel):
    """Body for POST /api/clock/out — finish the started day with the end time now.

    ``breaks`` are set on the way out (a started day cannot carry them yet); ``notes``
    replaces the note only when present in the body.
    """

    date: date_ | None = None
    at: HHMM | None = None
    breaks: list[BreakIn] = Field(default_factory=list)
    notes: str | None = None
    dry_run: bool = False


class EntryOut(BaseModel):
    date: date_
    day_type: DayType
    fraction: float  # share of the day that is `day_type`; 1.0 for work and whole-day leave
    leave_hours: float  # fraction × that date's target; 0 for work days
    start_time: str | None
    end_time: str | None
    notes: str | None
    breaks: list[BreakOut]
    total_break_minutes: int
    net_hours: float
    target_hours: float
    surplus_hours: float


class EntryPreviewOut(EntryOut):
    """What POST /api/entries/preview would have written: the day as the API would
    return it, plus whether the date is already taken (a create would 409)."""

    exists: bool


class PeriodSummaryOut(BaseModel):
    net_hours: float
    target_hours: float
    work_days: float  # fractional: a 3h-off day is 0.62 work + 0.38 off
    non_work_days: float
    surplus_hours: float


class DashboardOut(BaseModel):
    today: date_
    week: PeriodSummaryOut
    month: PeriodSummaryOut
    cumulative: PeriodSummaryOut
    cumulative_start_date: date_
    daily_target_hours: float
    work_week_days: list[int]
    vacation_budget_days: float
    vacation_days_used: float  # sum of vacation fractions this year
    # Time-off drafts after today, this year (dates without a real entry): the forecast
    # subtracts these instead of assuming the whole remaining budget will be taken.
    planned_days_remaining: float = 0.0
    planned_flex_hours: float = 0.0


class CumulativePointOut(BaseModel):
    date: date_
    surplus_hours: float  # running balance after this day's entry


class CumulativeSeriesOut(BaseModel):
    """The cumulative balance day by day within one year — the dashboard's trajectory."""

    year: int | None  # None for the whole history (`all=true`)
    start: date_  # effective cumulative start for that year (Jan 1 when reset_annually)
    opening: float  # balance carried into the year from `start`; 0 when `start` is in the year
    points: list[CumulativePointOut]  # one per logged day, ascending


class StreaksOut(BaseModel):
    logging_streak: int
    on_target_streak: int
    total_logged_days: int


class MonthlyBreakdownRow(BaseModel):
    year: int
    month: int
    label: str  # "2026-04"
    net_hours: float
    target_hours: float
    surplus_hours: float
    work_days: float
    non_work_days: float


class RecordEntry(BaseModel):
    date: date_
    net_hours: float


class RecordMonth(BaseModel):
    year: int
    month: int
    label: str
    net_hours: float
    surplus_hours: float


class RecordYear(BaseModel):
    year: int
    label: str
    net_hours: float
    surplus_hours: float


class RecordsOut(BaseModel):
    longest_work_day: RecordEntry | None
    shortest_work_day: RecordEntry | None
    longest_month: RecordMonth | None
    most_surplus_month: RecordMonth | None
    most_deficit_month: RecordMonth | None
    longest_positive_streak: int
    best_year: RecordYear | None
    worst_year: RecordYear | None


class YearlyBreakdownRow(BaseModel):
    year: int
    label: str
    net_hours: float
    target_hours: float
    surplus_hours: float
    work_days: float
    non_work_days: float


class YoYPeriod(BaseModel):
    label: str
    net_hours: float
    target_hours: float
    surplus_hours: float
    work_days: float


class YoYOut(BaseModel):
    this_year: YoYPeriod
    last_year: YoYPeriod


class DailyTargetRow(BaseModel):
    effective_from: date_
    hours: float = Field(..., gt=0, le=24)


class DailyTargetScheduleOut(BaseModel):
    rows: list[DailyTargetRow]


class DailyTargetScheduleIn(BaseModel):
    rows: list[DailyTargetRow] = Field(..., min_length=1)


class ConfigOut(BaseModel):
    daily_target_hours: float  # the CURRENT effective target (latest schedule row)
    # Full date-effective timeline; empty in old backups → derive from daily_target_hours.
    daily_target_schedule: list[DailyTargetRow] = Field(default_factory=list)
    cumulative_start_date: date_
    reset_annually: bool = False  # default keeps old backup files valid
    work_week_days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4])
    vacation_budget_days: float = 0  # contracts come in halves (22.5); any multiple of 0.5
    default_start_time: str = "09:00"
    default_end_time: str = "17:00"
    holiday_country: str = ""  # ISO 3166-1 alpha-2; "" = none chosen
    holiday_region: str = ""  # ISO 3166-2 subdivision, e.g. "ES-MD"; "" = national only
    country: str = "ES"  # ISO 3166-1 alpha-2: picks the tax module and the holidays' default
    number_format: str = "en-US"  # BCP 47 tag: en-US 1,234.56 · es-ES 1.234,56 · fr-FR · de-CH
    # read-only: nothing logged and no country chosen yet (Settings may suggest one)
    new_database: bool = False
    # Profile printed on the timesheet; all optional.
    profile_name: str = ""
    profile_employer: str = ""
    profile_extra: str = ""  # employee number, team, contract… one free line
    # Freelance projection (Freelance tab): planned hours a week, days off a year.
    freelance_hours_per_week: float = 0
    freelance_days_off: float = 0


class ConfigIn(BaseModel):
    daily_target_hours: float | None = Field(default=None, gt=0, le=24)
    cumulative_start_date: date_ | None = None
    reset_annually: bool | None = None
    work_week_days: list[int] | None = None
    vacation_budget_days: float | None = Field(default=None, ge=0, multiple_of=0.5)
    default_start_time: HHMM | None = None
    default_end_time: HHMM | None = None
    holiday_country: str | None = None
    holiday_region: str | None = None
    country: str | None = None
    number_format: str | None = None
    profile_name: str | None = Field(default=None, max_length=120)
    profile_employer: str | None = Field(default=None, max_length=120)
    profile_extra: str | None = Field(default=None, max_length=160)
    freelance_hours_per_week: float | None = Field(default=None, ge=0, le=168)
    freelance_days_off: float | None = Field(default=None, ge=0, le=366)


# 13: the expenses, the tax payments and the day of the alta;
# 12: nothing runs: no running time (``freelance_timers``), every machine span closed;
# 11: a task's range (``started_at``, ``submitted_at``);
# 10: shared time (a block's other tasks, several running tasks);
# 9: what a task pays (six fields on a rule); 8: the client timer's totals;
# 7: projects, tasks, machine spans and my running time;
# 6: no account role, no default accounts of a source, no sent side of a payout: the chains say it;
# 5: chains of accounts (legs, source chains, positions); 4: freelance payouts;
# 3: freelance (income sources, hour blocks, tax years);
# 2: entries carry `fraction`; 1: whole days only
BACKUP_VERSION = 13
SUPPORTED_BACKUP_VERSIONS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13)


class PlanIn(BaseModel):
    """One drafted leave day (backup format, and the shape PlanBatchIn expands to)."""

    date: date_
    day_type: DayType
    fraction: float = Field(default=1.0, gt=0, le=1)
    notes: str | None = None

    @model_validator(mode="after")
    def _plannable(self):
        if not self.day_type.is_plannable:
            raise ValueError("only vacation, holiday and flex can be planned")
        return self


class RestoreIn(BaseModel):
    """Body for POST /api/restore.

    ``entries`` are validated with the same rules as EntryIn so bad data
    (e.g. a work day with no times) is rejected before touching the DB.
    ``settings`` is optional — omit to keep the current target / start-date.
    Version 1 files (no ``fraction``) load as whole days; files without ``plans``
    simply restore none.
    """

    version: int
    settings: ConfigOut | None = None
    entries: list[EntryIn] = Field(default_factory=list)
    plans: list[PlanIn] = Field(default_factory=list)
    # Version 3 (payouts: 4; accounts are optional keys of a version 4 file). Older files
    # simply have none; sources and accounts
    # keep their ids so blocks and payouts find them.
    accounts: list[AccountBackup] = Field(default_factory=list)
    income_sources: list[IncomeSourceBackup] = Field(default_factory=list)
    freelance_blocks: list[FreelanceBlockBackup] = Field(default_factory=list)
    freelance_tax_years: list[FreelanceTaxYearIn] = Field(default_factory=list)
    freelance_payouts: list[FreelancePayoutBackup] = Field(default_factory=list)
    # Version 7: projects (with their rules), tasks, machine spans and my running time. An older
    # file has none, and its blocks have no task.
    freelance_projects: list[FreelanceProjectBackup] = Field(default_factory=list)
    freelance_tasks: list[FreelanceTaskBackup] = Field(default_factory=list)
    freelance_machine_spans: list[MachineSpanBackup] = Field(default_factory=list)
    # Version 13: what the activity cost and the tax payments made. An older file has none.
    freelance_expenses: list[ExpenseBackup] = Field(default_factory=list)
    freelance_tax_payments: list[TaxPaymentBackup] = Field(default_factory=list)
    # Versions 10 and 11: one row per task I am on; a file of version 9 or older has the single
    # ``freelance_timer`` instead. Version 12 writes none. A file that has running time restores
    # it as blocks up to the moment of the restore: nothing runs any more.
    freelance_timers: list[FreelanceTimerBackup] = Field(default_factory=list)
    freelance_timer: FreelanceTimerBackup | None = (
        None  # read from version 9 and older; not written
    )
    # Version 8: the client timer's totals, typed per source and day.
    freelance_client_timer: list[ClientTimerBackup] = Field(default_factory=list)


class CountryOut(BaseModel):
    code: str
    name: str


class HolidayImportOut(BaseModel):
    imported: list[date_]
    skipped: list[date_]


class HolidayPreviewOut(BaseModel):
    date: date_
    name: str
    regional: bool  # False = national (global), True = regional (matched the region)
    exists: bool  # a work/other entry already occupies this date → import will skip it


class CsvImportIn(BaseModel):
    """Body for POST /api/import/csv — the raw text of a Kronos CSV export.

    The file is read client-side (like restore) and posted as a string, so the
    app needs no multipart/form-data dependency.
    """

    content: str


class ImportResultOut(BaseModel):
    imported: list[date_]
    skipped: list[date_]
    errors: list[str]


class BatchEntryIn(_LeaveHoursMixin):
    """Body for POST /api/entries/batch — log the same non-work day type across multiple dates.

    ``fraction`` (default 1.0, whole days) applies to every date; the batch UI doesn't
    expose it, but the time-off planner and API users can pencil in partial days.
    ``leave_hours`` instead resolves per date against that date's target. ``notes``
    goes on every created day.
    """

    dates: list[date_] = Field(..., min_length=1)
    day_type: DayType
    fraction: float = Field(default=1.0, gt=0, le=1)
    notes: str | None = None

    @model_validator(mode="after")
    def _no_work(self):
        if self.day_type is DayType.WORK:
            raise ValueError("batch logging only supports non-work day types")
        return self


class BatchResultOut(BaseModel):
    created: list[date_]
    skipped: list[date_]


# ---------- time-off planner ----------------------------------------------


class PlanBatchIn(_LeaveHoursMixin):
    """Body for POST /api/plans — draft the same leave across many dates.

    A date that already has a draft is re-drafted (type / fraction / notes replaced);
    a date with a real entry is skipped, like batch logging. ``leave_hours`` resolves
    per date like it does for entries.
    """

    dates: list[date_] = Field(..., min_length=1)
    day_type: DayType
    fraction: float = Field(default=1.0, gt=0, le=1)
    notes: str | None = None

    @model_validator(mode="after")
    def _plannable(self):
        if not self.day_type.is_plannable:
            raise ValueError("only vacation, holiday and flex can be planned")
        return self


class PlanBatchResultOut(BaseModel):
    drafted: list[date_]
    replaced: list[date_]
    skipped: list[date_]  # a real entry occupies the date


class PlanUpdate(BaseModel):
    """Body for PUT /api/plans/{date} — change a draft's type, share or note."""

    day_type: DayType | None = None
    fraction: float | None = Field(default=None, gt=0, le=1)
    notes: str | None = None

    @model_validator(mode="after")
    def _plannable(self):
        if self.day_type is not None and not self.day_type.is_plannable:
            raise ValueError("only vacation, holiday and flex can be planned")
        return self


class PlanOut(BaseModel):
    date: date_
    day_type: DayType
    fraction: float
    leave_hours: float  # fraction × that date's target
    notes: str | None
    exists: bool  # a real entry now occupies the date — commit will skip it


class PlanCommitIn(BaseModel):
    dates: list[date_] = Field(..., min_length=1)


class PlanCommitOut(BaseModel):
    created: list[date_]
    skipped: list[date_]  # had a real entry already; the draft is dropped
    missing: list[date_]  # no draft on that date


class ProjectionOut(BaseModel):
    """Where the cumulative balance lands at the end of ``year`` given the drafts."""

    year: int
    today: date_
    horizon: date_  # Dec 31 of the year
    balance_today: (
        float  # cumulative surplus as of today, from the start that applies to the horizon
    )
    pace_per_day: float  # average surplus per work day so far (what "at my pace" assumes)
    on_target: float  # balance at the horizon if every open day lands on target
    at_pace: float  # ... if every open day adds pace_per_day
    scheduled_days_left: float
    open_days_left: float
    drafted_days: float
    drafted_flex_hours: float
    vacation_budget_days: float
    vacation_used_days: float  # real vacation entries in the year, past and future
    vacation_drafted_days: float  # vacation drafts in the year without a real entry
    vacation_remaining_after_plan: float


class TemplateBreakOut(BaseModel):
    break_minutes: int
    start_time: str | None
    end_time: str | None


class TemplateIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    start_time: HHMM
    end_time: HHMM
    breaks: list[BreakIn] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_span(self):
        span = minutes_between(self.start_time, self.end_time)
        break_sum = sum(b.break_minutes for b in self.breaks)
        if break_sum > span:
            raise ValueError(f"total breaks ({break_sum}min) exceed work span ({span}min)")
        return self


class TemplateOut(BaseModel):
    id: int
    name: str
    start_time: str
    end_time: str
    breaks: list[TemplateBreakOut]
    position: int  # where it stands in the list, 0 first


class OrderIn(BaseModel):
    """The wanted order of a list: every id of it, each once."""

    ids: list[int]


# ---------- freelance -------------------------------------------------------

Currency = Annotated[str, StringConstraints(pattern=r"^(" + "|".join(CURRENCY_CODES) + r")$")]
ACCOUNT_KINDS = ("bank", "wallet", "cash", "other")
AccountKind = Annotated[str, StringConstraints(pattern=r"^(" + "|".join(ACCOUNT_KINDS) + r")$")]


def _clean_account_name(value: str) -> str:
    value = value.strip()
    if not 1 <= len(value) <= 60:
        raise ValueError("name must be 1 to 60 characters")
    return value


class AccountIn(BaseModel):
    """Where the money lands: a name, a currency and a kind."""

    name: str
    currency: Currency
    kind: AccountKind = "bank"
    is_default: bool = False
    archived: bool = False

    _name = field_validator("name")(_clean_account_name)


class AccountUpdate(BaseModel):
    name: str | None = None
    currency: Currency | None = None
    kind: AccountKind | None = None
    is_default: bool | None = None
    archived: bool | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str | None) -> str | None:
        return None if value is None else _clean_account_name(value)


class AccountOut(BaseModel):
    id: int
    name: str
    currency: str
    kind: str
    is_default: bool
    archived: bool
    created_at: datetime_
    payouts: int  # how many payouts have it in their legs (one in use is archived, not deleted)
    position: int  # where it stands in the list, 0 first


class AccountBackup(AccountIn):
    """An account as the backup carries it: with its id, which the payouts reference."""

    id: int
    created_at: datetime_ | None = None
    position: int | None = None  # version 5; a file without it takes the order shown today


class IncomeSourceIn(BaseModel):
    """A client or activity: its name, hourly rate and currency. One source is the default."""

    name: str = Field(..., min_length=1, max_length=100)
    hourly_rate: float = Field(..., gt=0, le=100000)
    currency: Currency = "EUR"
    is_default: bool = False
    archived: bool = False
    chain: list[int] | None = None  # account ids in order, 0 to 4; the accounts it is paid through


class IncomeSourceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    hourly_rate: float | None = Field(default=None, gt=0, le=100000)
    currency: Currency | None = None
    is_default: bool | None = None
    archived: bool | None = None
    chain: list[int] | None = None  # leave it out to keep it; [] empties it


class IncomeSourceOut(BaseModel):
    id: int
    name: str
    hourly_rate: float
    currency: str
    is_default: bool
    archived: bool
    chain: list[int]  # the account ids it is usually paid through, in order
    blocks: int  # how many blocks bill to it (a source with blocks is archived, not deleted)
    position: int  # where it stands in the list, 0 first


class IncomeSourceBackup(BaseModel):
    """A source as the backup carries it: with its id, which the blocks reference."""

    id: int
    name: str = Field(..., min_length=1, max_length=100)
    hourly_rate: float = Field(..., gt=0)
    currency: Currency = "EUR"
    is_default: bool = False
    archived: bool = False
    # Read from a file of version 5 or older, which says the usual accounts here; never written.
    default_account_id: int | None = None
    default_from_account_id: int | None = None
    position: int | None = None  # version 5; a file without it takes the order shown today
    chain: list[int] | None = (
        None  # version 5 and later: account ids in order; absent: built from the defaults
    )


class _BlockDuration(BaseModel):
    """``hours`` or a start and an end (which also fix the hours); not neither, not a
    contradiction."""

    hours: float | None = Field(default=None, gt=0, le=24)
    start_time: HHMM | None = None
    end_time: HHMM | None = None

    @model_validator(mode="after")
    def _resolve(self):
        if (self.start_time is None) != (self.end_time is None):
            raise ValueError("give both start_time and end_time, or neither")
        if self.start_time and self.end_time:
            span = minutes_between(self.start_time, self.end_time)
            if span <= 0:
                raise ValueError("end_time must be after start_time")
            from_times = span / 60.0
            if self.hours is not None and abs(self.hours - from_times) > 1 / 60:
                raise ValueError("hours do not match the start and end times")
            self.hours = from_times
        elif self.hours is None:
            raise ValueError("give hours, or a start and an end")
        return self

    @property
    def minutes(self) -> int:
        return int(round(self.hours * 60))


class FreelanceBlockIn(_BlockDuration):
    """Body for POST /api/freelance/blocks.

    The rate and currency are the source's unless ``rate`` is given (a one-off price). A USD
    block takes the ECB rate of its date unless ``fx_rate`` is given; ``fx_rate`` on a EUR
    block is ignored.
    """

    date: date_
    source_id: int
    notes: str | None = None
    rate: float | None = Field(default=None, gt=0, le=100000)
    fx_rate: float | None = Field(default=None, gt=0)
    task_id: int | None = None  # a task of a project of this source


class FreelanceBlockUpdate(_BlockDuration):
    """Body for PUT /api/freelance/blocks/{id}: the same, the date included.

    The stored rate and currency stay unless ``rate`` is given or the source changes (then
    the new source's rate applies); the stored ``fx_rate`` stays unless given. The task stays
    too unless ``task_id`` is in the body: a task id moves the block to it, null takes it off its
    task. A body without it that changes the source of a block with a task is refused.
    """

    date: date_
    source_id: int
    notes: str | None = None
    rate: float | None = Field(default=None, gt=0, le=100000)
    fx_rate: float | None = Field(default=None, gt=0)
    task_id: int | None = None


class AlsoTask(BaseModel):
    """One of the other tasks a block is shared with."""

    task_id: int
    task_name: str


class FreelanceBlockOut(BaseModel):
    id: int
    date: date_
    source_id: int
    source_name: str
    minutes: int  # the whole block
    hours: float
    counted_minutes: int  # the part of it that is up to now: what the totals count
    planned: bool  # it starts at or after now: a plan, counts nothing yet
    start_time: str | None
    end_time: str | None
    notes: str | None
    rate: float
    currency: str
    fx_rate: float | None  # USD per EUR on the block's date; None for EUR or when unknown
    amount: float  # in the block's currency, to the cent, for the part that counts now
    amount_eur: float | None  # None for a USD block without a rate
    effective_eur: float | None  # what counts: its share of the week's payout, else amount_eur
    payout_id: int | None  # the payout of its source and week, when there is one
    task_id: int | None = None
    task_name: str | None = None
    project_name: str | None = None
    also: list[AlsoTask] = Field(default_factory=list)  # the other tasks it is shared with


class FreelanceBlockBackup(BaseModel):
    date: date_
    source_id: int
    minutes: int = Field(..., gt=0, le=24 * 60)
    start_time: HHMM | None = None
    end_time: HHMM | None = None
    notes: str | None = None
    rate: float = Field(..., gt=0)
    currency: Currency = "EUR"
    fx_rate: float | None = Field(default=None, gt=0)
    task_id: int | None = None  # version 7
    also_task_ids: list[int] = Field(default_factory=list)  # version 10


# ---------- projects, tasks and their time ----------------------------------------------


def _to_local_minute(value: datetime_) -> datetime_:
    """A moment as Kronos stores it: the wall clock in the app's time zone, to the minute, with
    no zone attached. A value that carries a zone is moved to the app's first."""
    if value.tzinfo is not None:
        value = value.astimezone(ZoneInfo(TIMEZONE)).replace(tzinfo=None)
    return value.replace(second=0, microsecond=0)


LocalMinute = Annotated[datetime_, AfterValidator(_to_local_minute)]
Verdict = Literal["accepted", "rejected", "given_up"]
EndSource = Literal["file", "seen", "typed"]


class ProjectRuleIn(BaseModel):
    """How the time of a project's tasks counts from ``valid_from`` on."""

    valid_from: date_
    counts_machine: bool = False
    min_hours: float | None = Field(default=None, gt=0, le=1000)
    target_hours: float | None = Field(default=None, gt=0, le=1000)
    # What a task pays (amounts in the source's currency). Off: the hours bill at the source's
    # rate and the five fields below must be null.
    pay_per_task: bool = False
    on_submit: float | None = Field(default=None, ge=0, le=1e9)
    on_accept: float | None = Field(default=None, ge=0, le=1e9)
    hourly_rate: float | None = Field(default=None, gt=0, le=1e9)
    hourly_from: float | None = Field(default=None, ge=0, le=1000)
    hourly_cap: float | None = Field(default=None, gt=0, le=1000)

    @model_validator(mode="after")
    def _min_under_target(self):
        if (
            self.min_hours is not None
            and self.target_hours is not None
            and self.min_hours > self.target_hours
        ):
            raise ValueError("min_hours cannot be above target_hours")
        return self

    @model_validator(mode="after")
    def _pay_shape(self):
        parts = (
            self.on_submit,
            self.on_accept,
            self.hourly_rate,
            self.hourly_from,
            self.hourly_cap,
        )
        if not self.pay_per_task and any(x is not None for x in parts):
            raise ValueError("amounts and an hourly part need pay_per_task to be on")
        if self.hourly_rate is None and (
            self.hourly_from is not None or self.hourly_cap is not None
        ):
            raise ValueError("hourly_from and hourly_cap need an hourly_rate")
        if self.hourly_cap is not None and self.hourly_cap <= (self.hourly_from or 0):
            raise ValueError("hourly_cap must be above hourly_from")
        return self


class ProjectRuleOut(ProjectRuleIn):
    id: int


class FreelanceProjectIn(BaseModel):
    """Body for POST /api/freelance/projects. Without ``rule`` the project starts with one that
    counts only my time and sets no hours, from today."""

    source_id: int
    name: str = Field(..., min_length=1, max_length=100)
    rule: ProjectRuleIn | None = None


class FreelanceProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    archived: bool | None = None


class FreelanceProjectOut(BaseModel):
    id: int
    source_id: int
    source_name: str
    name: str
    archived: bool
    position: int
    rules: list[ProjectRuleOut]
    tasks: int  # how many tasks it has


class FreelanceTaskIn(BaseModel):
    """A new task. It starts now unless ``started_at`` says when it began."""

    project_id: int
    name: str = Field(..., min_length=1, max_length=100)
    started_at: LocalMinute | None = None


class FreelanceTaskUpdate(BaseModel):
    """Rename the task, move the start of its range and/or correct when it was submitted; at
    least one of them."""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    started_at: LocalMinute | None = None
    submitted_at: LocalMinute | None = None

    @model_validator(mode="after")
    def _something(self):
        if self.name is None and self.started_at is None and self.submitted_at is None:
            raise ValueError("give a name, a started_at or a submitted_at")
        return self


class TaskBlockOut(BaseModel):
    """One block of mine on a task, as the task shows it."""

    id: int
    date: date_
    start_time: str | None
    end_time: str | None
    minutes: int  # the whole block
    counted_minutes: int  # the part of it that is up to now
    planned: bool  # it starts at or after now: a plan
    notes: str | None
    task_name: str | None = None  # its first task
    also: list[AlsoTask] = Field(default_factory=list)  # the other tasks it is shared with
    task_ids: list[int] = Field(default_factory=list)  # every task it is on, the first first


class MachineSpanOut(BaseModel):
    """A machine span: closed, written by hand, in the past or ahead of now. ``merged`` lists the
    spans of the same task that the write swallowed because they overlapped it (empty on a read)."""

    id: int
    task_id: int
    started_at: datetime_
    ended_at: datetime_
    label: str | None
    minutes: int  # the whole span
    counted_minutes: int  # the part of it that is up to now
    planned: bool  # it starts at or after now: a plan
    merged: list[int] = Field(default_factory=list)


class MachineSpanIn(BaseModel):
    """Body for writing a machine span (POST /tasks/{id}/machine-spans, PUT /machine-spans/{id}):
    the span as it should be, closed, in the past or ahead of now."""

    started_at: LocalMinute
    ended_at: LocalMinute
    label: str | None = Field(default=None, max_length=40)

    @model_validator(mode="after")
    def _shape(self):
        if self.ended_at < self.started_at:
            raise ValueError("ended_at must not be before started_at")
        return self


class ToMachineIn(BaseModel):
    """Body for POST /blocks/{id}/to-machine: the task the block becomes a machine span of (the
    block's first task when left out)."""

    task_id: int | None = None


class ToMachineOut(BaseModel):
    """The machine span a block became, and the block as it stands (null when it was only on that
    task, so nothing of it is left)."""

    span: MachineSpanOut
    block: FreelanceBlockOut | None


class TaskPayEventOut(BaseModel):
    date: date_
    kind: Literal["submit", "hourly", "accept"]
    amount: float  # in the source's currency
    amount_eur: float | None  # at the rate of the event's date; null without one


class TaskPayOut(BaseModel):
    """What the task pays. For a rule by the hour: ``per_task`` false, ``earned`` what its blocks
    bill, no events and nothing pending. For a rule per task: the events its state has produced
    and what acceptance would still add."""

    per_task: bool
    currency: str
    earned: float
    pending: float
    unpaid_reason: str | None
    per_hour_of_mine: float | None  # earned / my hours; null when either is zero
    events: list[TaskPayEventOut]


class FreelanceTaskOut(BaseModel):
    """A task with its figures, which are the part of its time that is up to now. What is ahead of
    now is a plan: it counts nothing, and is reported apart (``planned_my_minutes``,
    ``planned_machine_minutes``)."""

    id: int
    project_id: int
    project_name: str
    source_id: int
    source_name: str
    name: str
    state: str  # open, submitted, accepted, rejected, given_up
    started_at: datetime_  # the range of the task: from here ...
    submitted_at: datetime_ | None  # ... to here; an open task has no end
    submitted_on: date_ | None
    verdict: str | None
    verdict_on: date_ | None
    position: int
    counts_machine: bool
    min_hours: float | None
    target_hours: float | None
    my_minutes: int
    machine_minutes: int
    task_minutes: int
    planned_my_minutes: int  # my time ahead of now: counts nothing yet
    planned_machine_minutes: int
    left_to_min: int | None
    left_to_target: int | None
    under_minimum: bool  # there is a minimum and the task has not reached it
    blocks: list[TaskBlockOut]
    machine_spans: list[MachineSpanOut]
    pay: TaskPayOut


class AtIn(BaseModel):
    """A moment, or now when it is left out."""

    at: LocalMinute | None = None


class MyTimeIn(BaseModel):
    """Body for POST /tasks/{id}/my-time: my time on the task from ``start`` to ``end``.
    ``share`` true lets it sit over blocks of mine that are already there (they gain the task)."""

    start: LocalMinute
    end: LocalMinute
    share: bool = False
    notes: str | None = None

    @model_validator(mode="after")
    def _order(self):
        if self.end <= self.start:
            raise ValueError("end must be after start")
        return self


class ClientTimerIn(BaseModel):
    """Body for PUT /api/freelance/client-timer: what the client's timer showed for a day of a
    source. ``minutes`` null takes the typed figure away."""

    source_id: int
    date: date_
    minutes: int | None = Field(default=None, ge=0, le=24 * 60)


class ClientTimerOut(BaseModel):
    """A day of a source: the client timer's total as typed (null when none was), my clock of
    that day for the source (its blocks, up to now) and the gap, typed minus mine."""

    source_id: int
    source_name: str
    date: date_
    minutes: int | None
    my_minutes: int
    gap: int | None


class MyTimeCut(BaseModel):
    """A piece cut off a block that stuck out of the span: it stays a block of its own."""

    id: int
    start_time: str
    end_time: str


class MyTimeBlockOut(FreelanceBlockOut):
    """A block that now covers the span. ``action``: 'added' (new), 'kept' (already there,
    nothing changed) or 'shared' (it gained the task; ``cut`` lists the pieces cut off where it
    stuck out)."""

    action: Literal["added", "kept", "shared"]
    cut: list[MyTimeCut] = Field(default_factory=list)


class BenchBlockOut(BaseModel):
    """A block of mine as the bench draws it, with every task it is on (``task_ids``, the first
    first; empty for a block with no task). ``planned``: it starts at or after now."""

    id: int
    date: date_
    source_id: int
    start_time: str | None
    end_time: str | None
    minutes: int  # the whole block
    counted_minutes: int  # the part up to now
    planned: bool
    task_id: int | None  # its first task
    task_name: str | None
    notes: str | None
    also: list[AlsoTask] = Field(default_factory=list)  # the other tasks it is shared with
    task_ids: list[int] = Field(default_factory=list)


class BenchTaskOut(BaseModel):
    """A task of the bench: its figure (what counts against the target, up to now), what it pays
    and, between ``from`` and ``to``, its blocks of mine and its machine spans."""

    id: int
    name: str
    project_id: int
    project_name: str
    source_id: int
    source_name: str
    position: int  # where it sits among the tasks of its project: the page's colour index
    state: str  # open, submitted, accepted, rejected, given_up
    started_at: datetime_
    submitted_at: datetime_ | None
    verdict: str | None
    verdict_on: date_ | None
    counted_minutes: int  # the task's figure: my time and, by the rule, the machine's, up to now
    my_minutes: int
    machine_minutes: int
    planned_my_minutes: int
    planned_machine_minutes: int
    target_minutes: int | None
    minimum_minutes: int | None
    under_minimum: bool
    pays: float  # the task's rows of GET /task-money added up (0 until it pays something)
    currency: str
    pay: TaskPayOut
    blocks: list[BenchBlockOut]
    machine_spans: list[MachineSpanOut]


class BenchOut(BaseModel):
    """Everything the bench draws, read in one go so the page and the server agree on now.

    ``tasks`` are the open ones and the ones submitted between ``from`` and ``to``. Their blocks
    and spans are the ones that touch those days; ``loose_blocks`` are my blocks of those days that
    are on no task."""

    model_config = ConfigDict(populate_by_name=True)

    now: datetime_
    from_: date_ = Field(alias="from")
    to: date_
    tasks: list[BenchTaskOut]
    loose_blocks: list[BenchBlockOut]
    projects: list[FreelanceProjectOut]


class ClientTimerBackup(BaseModel):
    source_id: int
    date: date_
    minutes: int = Field(..., ge=0, le=24 * 60)


class SubmitIn(BaseModel):
    """When the task was submitted: ``at`` a moment, or ``on`` a day (today: now; another day: that
    day at 23:59), or now when both are left out."""

    at: LocalMinute | None = None
    on: date_ | None = None

    @model_validator(mode="after")
    def _one(self):
        if self.at is not None and self.on is not None:
            raise ValueError("give at or on, not both")
        return self


class VerdictIn(BaseModel):
    verdict: Verdict
    on: date_ | None = None  # today when left out


class TaskLogRow(BaseModel):
    """One line of a task's log: a block of mine or a machine span."""

    kind: Literal["me", "machine"]
    date: date_
    start: datetime_ | None  # None for a block entered as hours
    end: datetime_ | None  # None for a block entered as hours
    minutes: int  # the whole span
    counted_minutes: int  # the part up to now
    planned: bool  # it starts at or after now
    label: str | None
    task_name: str | None = None  # a block's first task
    also: list[AlsoTask] = Field(default_factory=list)  # a block's other tasks


class SpanOut(BaseModel):
    """One span of time as an agent reads it back: a block of mine (``id`` 'b12') or a machine
    span ('m7'), with the task it belongs to, if any. ``start`` and ``end`` are null for a block
    entered as hours. ``minutes`` is the whole span, ``counted_minutes`` the part up to now and
    ``planned`` says it starts at or after now."""

    id: str
    kind: Literal["me", "machine"]
    date: date_  # the day it starts on
    start: datetime_ | None
    end: datetime_ | None
    minutes: int
    counted_minutes: int
    planned: bool
    source_id: int
    source_name: str
    project_name: str | None
    task_id: int | None
    task_name: str | None
    label: str | None  # a machine span's label
    notes: str | None  # a block's note
    also: list[AlsoTask] = Field(default_factory=list)  # a block's other tasks


class ProjectRuleBackup(ProjectRuleIn):
    pass


class FreelanceProjectBackup(BaseModel):
    id: int
    source_id: int
    name: str = Field(..., min_length=1, max_length=100)
    archived: bool = False
    position: int = 0
    rules: list[ProjectRuleBackup] = Field(default_factory=list)


class FreelanceTaskBackup(BaseModel):
    id: int
    project_id: int
    name: str = Field(..., min_length=1, max_length=100)
    started_at: LocalMinute | None = None  # version 11; older files: worked out on restore
    submitted_on: date_ | None = None
    submitted_at: LocalMinute | None = None  # version 11
    verdict: Verdict | None = None
    verdict_on: date_ | None = None
    position: int = 0

    @model_validator(mode="after")
    def _verdict_has_its_day(self):
        if (self.verdict is None) != (self.verdict_on is None):
            raise ValueError("a verdict and the day it was known go together")
        return self


class MachineSpanBackup(BaseModel):
    """A machine span. Version 12 writes ``task_id``, ``started_at``, ``ended_at`` and ``label``;
    the rest is what an older file says. An older file may hold a span that was still running
    (no ``ended_at``): a restore closes it at the moment of the restore."""

    task_id: int
    started_at: LocalMinute
    last_seen_at: LocalMinute | None = None
    noticed_at: LocalMinute | None = None
    ended_at: LocalMinute | None = None
    end_source: EndSource | None = None
    label: str | None = Field(default=None, max_length=40)

    @model_validator(mode="after")
    def _shape(self):
        if self.ended_at is None and self.end_source is not None:
            raise ValueError("an end_source needs the ended_at it says how was known")
        if self.ended_at is not None and self.ended_at < self.started_at:
            raise ValueError("ended_at must not be before started_at")
        return self


class FreelanceTimerBackup(BaseModel):
    task_id: int
    started_at: LocalMinute


def _must_be_monday(value: date_) -> date_:
    if value.weekday() != 0:
        raise ValueError("week_start must be a Monday")
    return value


class PayoutLegIn(BaseModel):
    """One account of a payout's chain. Without ``amount`` it is worked out (the first leg from
    what the week billed, any other from the leg before it) and stored not fixed; with one it is
    stored as given, ``fixed`` (true unless the client says otherwise) being the client's word
    that the number was typed rather than a suggestion it showed."""

    account_id: int
    amount: float | None = Field(default=None, gt=0)
    fixed: bool | None = None

    @model_validator(mode="after")
    def _fixed_needs_an_amount(self):
        if self.amount is None and self.fixed:
            raise ValueError("a fixed leg needs its amount")
        return self


class PayoutLegOut(BaseModel):
    position: int
    account_id: int
    account_name: str
    currency: str  # the account's
    amount: float
    fixed: bool  # typed by hand; otherwise worked out from the leg before it


class FreelancePayoutIn(BaseModel):
    """Body for POST / PUT /api/freelance/payouts: what a source paid for one week.

    ``legs`` (1 to 4 accounts, in order, none twice) is the chain the money went through; the last
    one is what the payout is worth. ``paid_on`` is the day the money landed (default: the week's
    Sunday); its rate is the ECB's or CoinGecko's of that day. ``eur_amount`` is what it was
    worth in euros, typed by hand: it beats any rate. A field this model does not know is
    ignored, never stored.
    """

    source_id: int
    week_start: date_
    note: str | None = None
    paid_on: date_ | None = None
    eur_amount: float | None = Field(default=None, gt=0)
    legs: list[PayoutLegIn]

    _monday = field_validator("week_start")(_must_be_monday)


class FreelancePayoutOut(BaseModel):
    id: int
    source_id: int
    week_start: date_
    week_end: date_  # the Sunday
    amount: float
    currency: str
    fx_rate: float | None  # units of `currency` per EUR; None for EUR or when unknown
    note: str | None
    amount_eur: float | None  # to the cent; None for a payout without a rate
    blocks: int  # the source's blocks in that week
    minutes: int
    estimate_eur: float | None  # their estimates added up; None when one has no rate
    estimate_amount: float  # the same in the source's currency
    account_id: int | None
    account_name: str | None
    rate_source: str | None  # ECB, CoinGecko or manual; None for EUR
    rate_date: date_ | None
    billed_amount: float  # the week's estimate in the source's currency
    billed_currency: str
    billed_eur: float | None  # that estimate at the ECB rate of rate_date
    fx_cost_eur: float | None  # billed_eur - amount_eur: the difference from billed
    effective_rate: float | None  # source units per EUR actually obtained
    legs: list[PayoutLegOut]  # the chain the money went through; the last is what it is worth
    gap: float | None  # first leg - billed, in `gap_currency`; None without blocks or a rate
    gap_currency: str  # the billed currency


class FreelancePayoutPreviewIn(FreelancePayoutIn):
    """Body for POST /api/freelance/payouts/preview: the body of a save, and optionally the saved
    payout it would change (``payout_id``)."""

    payout_id: int | None = None


class PayoutLegPreview(PayoutLegOut):
    """A leg as a preview answers it: one that cannot be worked out has no amount and says why."""

    amount: float | None
    problem: str | None = None


class FreelancePayoutPreview(FreelancePayoutOut):
    """What a save of the same body would answer, worked out without saving anything. The figures
    that need the last leg's amount are None while it has none."""

    id: int | None
    amount: float | None
    legs: list[PayoutLegPreview]


class PayoutLegBackup(BaseModel):
    """One leg of a payout's chain as the backup carries it, in order."""

    account_id: int
    amount: float = Field(..., gt=0)
    fixed: bool = True


class FreelancePayoutBackup(BaseModel):
    source_id: int
    week_start: date_
    amount: float = Field(..., gt=0)
    currency: Currency = "EUR"
    fx_rate: float | None = Field(default=None, gt=0)
    note: str | None = None
    account_id: int | None = None
    rate_source: str | None = None
    rate_date: date_ | None = None
    # Read from a file of version 5 or older, which says what was sent here; never written.
    sent_amount: float | None = Field(default=None, gt=0)
    sent_currency: Currency | None = None
    from_account_id: int | None = None
    # Version 5 and later. Absent or empty: the legs are built from the fields above.
    legs: list[PayoutLegBackup] | None = None

    _monday = field_validator("week_start")(_must_be_monday)


def week_end_of(week_start: date_) -> date_:
    return week_start + timedelta(days=6)


class FreelanceTaxYearIn(BaseModel):
    """The tax inputs of one year (PUT /api/freelance/tax-years/{year}; the backup)."""

    year: int = Field(..., ge=2000, le=2100)
    salary_annual: float = Field(default=0, ge=0)
    tarifa_plana: bool = False
    inicio_actividad: bool = False
    set_aside_share: float = Field(default=0.4, ge=0, le=1)
    gestoria_annual: float = Field(default=0, ge=0)
    other_expenses: float = Field(default=0, ge=0)
    start_date: date_ | None = None  # the day of the alta: the RETA counts from here


ExpenseCategory = Literal["reta", "equipment", "software", "gestoria", "internet", "other"]
TaxPeriod = Literal["Q1", "Q2", "Q3", "Q4", "year"]


class ExpenseIn(BaseModel):
    """Body for POST / PUT /api/freelance/expenses, in euros.

    ``date`` is the day it was charged or falls due, ``paid_on`` the day it was paid (null: still
    to pay). Without ``spread`` the rule decides: equipment above 300 euros is written off a part
    a year. Without ``what`` it is called after its category.
    """

    date: date_ = Field(..., ge=date_(2000, 1, 1), le=date_(2100, 12, 31))
    category: ExpenseCategory
    what: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] = ""
    amount: float = Field(..., ge=0.01, le=1e9)
    paid_on: date_ | None = None
    deductible_share: float = Field(default=1, ge=0, le=1)
    spread: bool | None = None


class ExpenseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    date: date_
    category: ExpenseCategory
    what: str
    amount: float
    paid_on: date_ | None
    deductible_share: float
    spread: bool


class ExpenseBackup(BaseModel):
    date: date_
    category: ExpenseCategory
    what: str = Field(..., min_length=1, max_length=120)
    amount: float = Field(..., gt=0)
    paid_on: date_ | None = None
    deductible_share: float = Field(default=1, ge=0, le=1)
    spread: bool = False


class TaxPaymentIn(BaseModel):
    """Body for PUT /api/freelance/tax-payments/{year}/{period}: what was paid and when. Only the
    year's return may be negative (it gave money back)."""

    paid_on: date_
    amount: float = Field(..., ge=-1e9, le=1e9)


class TaxPaymentOut(TaxPaymentIn):
    model_config = ConfigDict(from_attributes=True)

    year: int
    period: TaxPeriod


class TaxPaymentBackup(TaxPaymentIn):
    year: int = Field(..., ge=2000, le=2100)
    period: TaxPeriod

    @model_validator(mode="after")
    def _sign(self):
        if self.period != "year" and self.amount < 0:
            raise ValueError("a 130 is never negative")
        return self


class FreelanceTaxYearOut(FreelanceTaxYearIn):
    inherited_from: int | None  # the row's year when the year has no row of its own
    is_default: bool  # no row applies at all: the defaults
    fiscal_year: int  # the year of fiscal_es.json used for this year's figures
    region: str


class FreelanceCalcIn(BaseModel):
    """Body for POST /api/freelance/calc — the calculator's inputs, one field driving.

    Every assumption is on view in the calculator, so every one rides in the request; the
    server only adds the fiscal rules of the year.
    """

    year: int = Field(..., ge=2000, le=2100)
    mode: Annotated[str, StringConstraints(pattern=r"^(hourly|daily|net)$")]
    value: float = Field(..., ge=0, le=1e9)
    currency: Currency = "EUR"
    fx_rate: float | None = Field(default=None, gt=0)
    billable_days: int = Field(default=220, ge=0, le=366)
    hours_per_day: float = Field(default=8, gt=0, le=24)
    salary_annual: float = Field(default=0, ge=0)
    gestoria_annual: float = Field(default=0, ge=0)
    other_expenses: float = Field(default=0, ge=0)
    tarifa_plana: bool = False
    inicio_actividad: bool = False
    # The tax module: Spain's for "ES", the Simple one (a share set aside) for any other country.
    country: str = "ES"
    set_aside_share: float | None = Field(default=None, ge=0, le=1)

    @model_validator(mode="after")
    def _foreign_needs_a_rate(self):
        if self.currency != "EUR" and not self.fx_rate:
            raise ValueError(f"a {self.currency} rate needs fx_rate ({self.currency} per EUR)")
        return self
