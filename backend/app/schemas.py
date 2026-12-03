"""Pydantic schemas for the HTTP API."""

from __future__ import annotations

from datetime import date as date_
from datetime import datetime as datetime_
from datetime import timedelta
from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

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


# 7: projects (with shortcuts) and tasks; a block's project, task, kind, fixed amount and label;
# a payout's arrival day;
# 6: no account role, no default accounts of a source, no sent side of a payout: the chains say it;
# 5: chains of accounts (legs, source chains, positions); 4: freelance payouts;
# 3: freelance (income sources, hour blocks, tax years);
# 2: entries carry `fraction`; 1: whole days only
BACKUP_VERSION = 7
SUPPORTED_BACKUP_VERSIONS = (1, 2, 3, 4, 5, 6, 7)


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
    # Version 7. A file of an older version has none.
    freelance_projects: list[FreelanceProjectBackup] = Field(default_factory=list)
    freelance_tasks: list[FreelanceTaskBackup] = Field(default_factory=list)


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

    def _is_money(self) -> bool:
        """A money block has no duration to resolve; the subclasses that can be one say so."""
        return False

    @model_validator(mode="after")
    def _resolve(self):
        if self._is_money():
            return self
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


BLOCK_KINDS = ("time", "money")
BlockKind = Annotated[str, StringConstraints(pattern=r"^(" + "|".join(BLOCK_KINDS) + r")$")]
MAX_MONEY = 10_000_000


class _BlockBody(_BlockDuration):
    """What a block body shares: the day, the source, what it is for, and its kind.

    A ``time`` block is hours (or a start and an end) at a rate. A ``money`` block is an
    ``amount`` with no hours, start, end or rate. ``task_id`` alone is enough to say the project.
    """

    date: date_
    source_id: int
    notes: str | None = None
    rate: float | None = Field(default=None, gt=0, le=100000)
    fx_rate: float | None = Field(default=None, gt=0)
    project_id: int | None = None
    task_id: int | None = None
    amount: float | None = Field(default=None, gt=0, le=MAX_MONEY)
    label: str | None = Field(default=None, max_length=40)

    def _kind(self) -> str:
        raise NotImplementedError

    def _is_money(self) -> bool:
        return self._kind() == "money"

    @model_validator(mode="after")
    def _kind_rules(self):
        if self._is_money():
            if (
                self.hours is not None
                or self.start_time is not None
                or self.end_time is not None
                or self.rate is not None
            ):
                raise ValueError("a money block has no hours, start, end or rate")
            if self.amount is None:
                raise ValueError("a money block needs an amount")
        elif self.amount is not None:
            raise ValueError("amount is for a money block; a time block is hours at a rate")
        return self


class FreelanceBlockIn(_BlockBody):
    """Body for POST /api/freelance/blocks.

    The rate and currency are the source's unless ``rate`` is given (a one-off price); for a block
    of a project, the project's rate when it is paid by the hour and none when it is paid by blocks.
    A USD block takes the ECB rate of its date unless ``fx_rate`` is given; ``fx_rate`` on a EUR
    block is ignored.
    """

    kind: BlockKind = "time"

    def _kind(self) -> str:
        return self.kind


class FreelanceBlockUpdate(_BlockBody):
    """Body for PUT /api/freelance/blocks/{id}: the same, the date included.

    The stored rate and currency stay unless ``rate`` is given or the source or the project
    changes (then the new owner's rate applies); the stored ``fx_rate`` stays unless given. The
    project, the task and the label stay when left out and are cleared when given as null. The
    kind cannot change: left out, it is the stored one (told by ``amount`` being there or not).
    """

    kind: BlockKind | None = None

    def _kind(self) -> str:
        if self.kind is not None:
            return self.kind
        return "money" if self.amount is not None else "time"


class FreelanceBlockOut(BaseModel):
    id: int
    date: date_
    source_id: int
    source_name: str
    minutes: int
    hours: float
    start_time: str | None
    end_time: str | None
    notes: str | None
    rate: float
    currency: str
    fx_rate: float | None  # USD per EUR on the block's date; None for EUR or when unknown
    amount: float  # in the block's currency, to the cent
    amount_eur: float | None  # None for a USD block without a rate
    effective_eur: float | None  # what counts: its share of the week's payout, else amount_eur
    payout_id: int | None  # the payout of its source and week, when there is one
    project_id: int | None
    project_name: str | None
    task_id: int | None
    task_name: str | None
    kind: str  # 'time' or 'money'; for a money block `amount` is its fixed amount, hours are 0
    label: str | None


# ---------- projects and tasks -------------------------------------------------------

PayMode = Annotated[str, StringConstraints(pattern=r"^(hourly|blocks)$")]
Verdict = Annotated[str, StringConstraints(pattern=r"^(accepted|rejected|given_up)$")]
MAX_SHORTCUTS = 8


def _clean_name(value: str) -> str:
    value = value.strip()
    if not 1 <= len(value) <= 100:
        raise ValueError("name must be 1 to 100 characters")
    return value


class ShortcutIn(BaseModel):
    """An amount a project offers as a button for a money block."""

    label: str = Field(..., min_length=1, max_length=40)
    amount: float = Field(..., gt=0, le=MAX_MONEY)

    @field_validator("label")
    @classmethod
    def _label(cls, value: str) -> str:
        value = value.strip()
        if not 1 <= len(value) <= 40:
            raise ValueError("label must be 1 to 40 characters")
        return value


class ShortcutOut(BaseModel):
    label: str
    amount: float


class _ProjectHours(BaseModel):
    min_hours: float | None = Field(default=None, gt=0, le=1000)
    target_hours: float | None = Field(default=None, gt=0, le=1000)

    @model_validator(mode="after")
    def _min_below_target(self):
        if (
            self.min_hours is not None
            and self.target_hours is not None
            and self.min_hours > self.target_hours
        ):
            raise ValueError("min_hours cannot be above target_hours")
        return self


class FreelanceProjectIn(_ProjectHours):
    """Body for POST /api/freelance/projects: a piece of work under a source, paid by the hour
    (``hourly_rate`` needed) or by blocks of money (no rate)."""

    source_id: int
    name: str = Field(..., min_length=1, max_length=100)
    pay_mode: PayMode
    hourly_rate: float | None = Field(default=None, gt=0, le=100000)
    shortcuts: list[ShortcutIn] = Field(default_factory=list, max_length=MAX_SHORTCUTS)

    _name = field_validator("name")(_clean_name)

    @model_validator(mode="after")
    def _rate_goes_with_the_mode(self):
        if self.pay_mode == "hourly" and self.hourly_rate is None:
            raise ValueError("a project paid by the hour needs an hourly_rate")
        if self.pay_mode == "blocks" and self.hourly_rate is not None:
            raise ValueError("a project paid by blocks has no hourly_rate")
        return self


class FreelanceProjectUpdate(_ProjectHours):
    """Body for PUT /api/freelance/projects/{id}. A field left out is kept; ``min_hours`` and
    ``target_hours`` given as null are cleared; ``shortcuts`` given replaces the list. The source
    cannot change. What the new pay mode and rate must be together is checked against the stored
    project."""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    pay_mode: PayMode | None = None
    hourly_rate: float | None = Field(default=None, gt=0, le=100000)
    archived: bool | None = None
    shortcuts: list[ShortcutIn] | None = Field(default=None, max_length=MAX_SHORTCUTS)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str | None) -> str | None:
        return None if value is None else _clean_name(value)


class FreelanceTotals(BaseModel):
    """What a set of blocks adds up to, through the one rule that counts freelance money."""

    blocks: int
    minutes: int
    hours: float
    amount: float  # the blocks' own estimates, in the source's currency
    amount_eur: float | None  # their estimates in euros; None when one has no rate
    effective_eur: float | None  # what counts (a paid week counts its share); None when missing
    eur_per_hour: float | None  # effective_eur over the hours; None without either


class FreelanceTaskIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)

    _name = field_validator("name")(_clean_name)


class FreelanceTaskUpdate(BaseModel):
    """Body for PUT /api/freelance/tasks/{id}. ``closed_on`` a date closes the task, null reopens it
    and clears the verdict; a verdict needs a closed task."""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    closed_on: date_ | None = None
    verdict: Verdict | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str | None) -> str | None:
        return None if value is None else _clean_name(value)


class FreelanceTaskOut(FreelanceTotals):
    id: int
    project_id: int
    name: str
    closed_on: date_ | None
    verdict: str | None
    is_open: bool
    position: int


class FreelanceProjectOut(FreelanceTotals):
    id: int
    source_id: int
    source_name: str
    currency: str  # the source's
    name: str
    pay_mode: str
    hourly_rate: float | None
    min_hours: float | None
    target_hours: float | None
    archived: bool
    position: int
    shortcuts: list[ShortcutOut]
    tasks: list[FreelanceTaskOut]


class FreelanceBlockBackup(BaseModel):
    """A block as the backup carries it. A time block has minutes above zero, no fixed amount and a
    rate of zero or more (zero: the snapshot of a project paid by blocks); a money block has
    0 minutes and a fixed amount above zero. A file before version 7 has only time blocks."""

    date: date_
    source_id: int
    minutes: int = Field(..., ge=0, le=24 * 60)
    start_time: HHMM | None = None
    end_time: HHMM | None = None
    notes: str | None = None
    rate: float = Field(..., ge=0)
    currency: Currency = "EUR"
    fx_rate: float | None = Field(default=None, gt=0)
    # Version 7. Absent: a time block with no project or task.
    project_id: int | None = None
    task_id: int | None = None
    kind: Annotated[str, StringConstraints(pattern=r"^(time|money)$")] = "time"
    fixed_amount: float | None = None
    label: str | None = Field(default=None, max_length=40)

    @model_validator(mode="after")
    def _shape_of_its_kind(self):
        day = self.date.isoformat()
        if self.kind == "time":
            if self.minutes <= 0:
                raise ValueError(f"freelance block on {day} is a time block with no minutes")
            if self.fixed_amount is not None:
                raise ValueError(f"freelance block on {day} is a time block with a fixed amount")
        else:
            if self.minutes != 0:
                raise ValueError(f"freelance block on {day} is a money block with minutes")
            if self.fixed_amount is None or self.fixed_amount <= 0:
                raise ValueError(
                    f"freelance block on {day} is a money block without a fixed amount above zero"
                )
        return self


class ShortcutBackup(BaseModel):
    label: str = Field(..., min_length=1, max_length=40)
    amount: float = Field(..., gt=0)


class FreelanceProjectBackup(BaseModel):
    """A project as the backup carries it (version 7): with its id, which tasks and blocks
    reference, and its shortcuts in order."""

    id: int
    source_id: int
    name: str = Field(..., min_length=1, max_length=100)
    pay_mode: PayMode
    hourly_rate: float | None = Field(default=None, gt=0)
    min_hours: float | None = Field(default=None, gt=0)
    target_hours: float | None = Field(default=None, gt=0)
    archived: bool = False
    position: int = 0
    shortcuts: list[ShortcutBackup] = Field(default_factory=list)

    @model_validator(mode="after")
    def _shape_of_its_mode(self):
        if self.pay_mode == "hourly" and self.hourly_rate is None:
            raise ValueError(f"project {self.name!r} is paid by the hour and has no hourly_rate")
        if self.pay_mode == "blocks" and self.hourly_rate is not None:
            raise ValueError(f"project {self.name!r} is paid by blocks and has an hourly_rate")
        if (
            self.min_hours is not None
            and self.target_hours is not None
            and self.min_hours > self.target_hours
        ):
            raise ValueError(f"project {self.name!r} has min_hours above target_hours")
        return self


class FreelanceTaskBackup(BaseModel):
    """A task as the backup carries it (version 7)."""

    id: int
    project_id: int
    name: str = Field(..., min_length=1, max_length=100)
    closed_on: date_ | None = None
    verdict: Verdict | None = None
    position: int = 0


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
    Sunday); its rate is the ECB's or CoinGecko's of that day. ``arrived_on`` is the day the money
    arrived, when it differs from the week's Sunday: it is stored, and its rate beats ``paid_on``'s
    (left out on an update it keeps the stored one; null clears it). ``eur_amount`` is what it was
    worth in euros, typed by hand: it beats any rate. A field this model does not know is
    ignored, never stored.
    """

    source_id: int
    week_start: date_
    note: str | None = None
    paid_on: date_ | None = None
    arrived_on: date_ | None = None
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
    arrived_on: date_ | None  # the day the money arrived, when it was typed; its rate is used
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
    arrived_on: date_ | None = None  # version 7: the day the money arrived, when it was typed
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
