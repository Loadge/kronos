"""The history of changes to the data, and undo.

**What is recorded.** Every row of the data tables (``TRACKED``: days and breaks, drafts,
settings, templates, accounts, income sources and their chains, freelance blocks, payouts and
their legs, tax years, expenses, tax payments, and the tasks: projects and their rules, tasks, the
blocks they share, machine spans and the client's timer days) that a request inserts, updates or
deletes, as the database had it before and after. Never the history itself.

**How.** Row by row, where SQLAlchemy writes it, so nothing escapes:

* mapper events (``before_update`` / ``after_update`` / ``after_insert`` / ``before_delete``)
  fire for every row a flush writes, cascades and orphans included; each reads the row from the
  database, so what is kept is what was stored, not what the code meant to store;
* ``do_orm_execute`` catches the bulk statements (``delete(WorkEntry)``, an ``update(...)``):
  the rows they match are read before, and after for an update;
* a delete that the *database* cascades to children (``ON DELETE CASCADE``) is followed: the
  children are read before, and recorded as deleted if they are gone after.

**One action, one change set.** An HTTP request that writes opens a context (``RequestContext``,
set by the middleware in main.py with a label such as "Logged a day" and who did it). Every
commit of that request adds its rows to the same change set, **in the same transaction** as the
data: a request that fails and rolls back leaves no trace. A row touched twice in one set keeps
its first "before" and its last "after"; a row that ends as it began is dropped.

**Undo** puts a set's rows back as they were before it, in one transaction, and is refused —
with the reasons — unless every row is still exactly as the set left it (a later change that
touched one is named: undo that one first), and unless the result holds together: a row that the
undo removes must not be used by another (an income source with blocks), and a row it puts back
must find what it points to (the source of a block). A row put back whose id was taken since
gets a new id when nothing refers to that table's ids (a break, a template, a leg); otherwise the
undo is refused. The undo is itself a change set, so undoing it is a redo.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import Boolean, Date, DateTime, Table, and_, delete, event, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapper, Session

from app.database import Base
from app.models import (
    Account,
    Break,
    ChangeRow,
    ChangeSet,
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
    Setting,
    SourceAccount,
    Template,
    WorkEntry,
)

TRACKED_MODELS = (
    WorkEntry,
    Break,
    Setting,
    Plan,
    Template,
    Account,
    IncomeSource,
    SourceAccount,
    FreelanceBlock,
    FreelancePayout,
    PayoutLeg,
    FreelanceTaxYear,
    FreelanceExpense,
    FreelanceTaxPayment,
    FreelanceProject,
    FreelanceProjectRule,
    FreelanceTask,
    FreelanceBlockTask,
    MachineSpan,
    ClientTimerDay,
)
TRACKED: dict[str, Table] = {m.__table__.name: m.__table__ for m in TRACKED_MODELS}
# parents before children (an insert goes in this order, a delete in the reverse)
ORDER = [t.name for t in Base.metadata.sorted_tables if t.name in TRACKED]
MAX_ROWS = 100_000  # a change set bigger than this is noted but not kept, and cannot be undone
_SETS_KEPT = 5_000


def _referenced(table: Table) -> bool:
    return any(fk.column.table is table for other in TRACKED.values() for fk in other.foreign_keys)


# tables whose own id nothing points at: a row put back may take a new id if its old one is taken
def _own_int_id(table: Table) -> bool:
    cols = list(table.primary_key.columns)
    return (
        len(cols) == 1
        and cols[0].autoincrement in (True, "auto")
        and cols[0].type.python_type is int
    )


FREE_IDS = {name for name, t in TRACKED.items() if _own_int_id(t) and not _referenced(t)}


# ── the request context ──────────────────────────────────────────────────────────────────────


@dataclass
class RequestContext:
    label: str
    method: str | None = None
    path: str | None = None
    who: str | None = None
    via: str | None = None
    set_id: int | None = None
    extra: dict = field(default_factory=dict)


current: ContextVar[RequestContext | None] = ContextVar("kronos_history", default=None)

# (method, path pattern, label): what a person would call the action
_LABELS: list[tuple[str, str, str]] = [
    ("POST", r"/api/entries", "Logged a day"),
    ("POST", r"/api/entries/batch", "Logged several days"),
    ("PUT", r"/api/entries/(?P<d>[^/]+)", "Changed {d}"),
    ("DELETE", r"/api/entries/(?P<d>[^/]+)", "Deleted {d}"),
    ("POST", r"/api/clock/in", "Clocked in"),
    ("POST", r"/api/clock/out", "Clocked out"),
    ("PUT", r"/api/config", "Changed the settings"),
    ("PUT", r"/api/config/daily-target-schedule", "Changed the target timeline"),
    ("POST", r"/api/plans", "Drafted time off"),
    ("POST", r"/api/plans/commit", "Committed drafts"),
    ("PUT", r"/api/plans/(?P<d>[^/]+)", "Changed the draft of {d}"),
    ("DELETE", r"/api/plans/(?P<d>[^/]+)", "Removed the draft of {d}"),
    ("POST", r"/api/templates", "Saved a template"),
    ("PUT", r"/api/templates/order", "Reordered the templates"),
    ("DELETE", r"/api/templates/(?P<i>\d+)", "Deleted a template"),
    ("POST", r"/api/holidays/import", "Imported holidays"),
    ("POST", r"/api/import/csv", "Imported a CSV"),
    ("POST", r"/api/restore", "Restored a backup"),
    ("DELETE", r"/api/data", "Wiped all data"),
    ("POST", r"/api/data/seed", "Loaded the sample data"),
    ("POST", r"/api/freelance/sources", "Added an income source"),
    ("PUT", r"/api/freelance/sources/order", "Reordered the income sources"),
    ("PUT", r"/api/freelance/sources/(?P<i>\d+)", "Changed an income source"),
    ("DELETE", r"/api/freelance/sources/(?P<i>\d+)", "Removed an income source"),
    ("POST", r"/api/freelance/accounts", "Added an account"),
    ("PUT", r"/api/freelance/accounts/order", "Reordered the accounts"),
    ("PUT", r"/api/freelance/accounts/(?P<i>\d+)", "Changed an account"),
    ("DELETE", r"/api/freelance/accounts/(?P<i>\d+)", "Removed an account"),
    ("POST", r"/api/freelance/blocks", "Added a freelance block"),
    ("PUT", r"/api/freelance/blocks/(?P<i>\d+)", "Changed a freelance block"),
    ("DELETE", r"/api/freelance/blocks/(?P<i>\d+)", "Removed a freelance block"),
    ("POST", r"/api/freelance/payouts", "Confirmed a payout"),
    ("PUT", r"/api/freelance/payouts/(?P<i>\d+)", "Changed a payout"),
    ("DELETE", r"/api/freelance/payouts/(?P<i>\d+)", "Deleted a payout"),
    ("PUT", r"/api/freelance/tax-years/(?P<y>\d+)", "Changed the tax inputs of {y}"),
    ("DELETE", r"/api/freelance/tax-years/(?P<y>\d+)", "Removed the tax inputs of {y}"),
    ("POST", r"/api/freelance/expenses", "Added an expense"),
    ("PUT", r"/api/freelance/expenses/(?P<i>\d+)", "Changed an expense"),
    ("DELETE", r"/api/freelance/expenses/(?P<i>\d+)", "Removed an expense"),
    ("PUT", r"/api/freelance/tax-payments/(?P<y>\d+)/(?P<p>\w+)", "Marked a tax as paid"),
    ("DELETE", r"/api/freelance/tax-payments/(?P<y>\d+)/(?P<p>\w+)", "Marked a tax as not paid"),
    ("POST", r"/api/freelance/blocks/(?P<i>\d+)/tasks/(?P<t>\d+)", "Shared a block with a task"),
    ("DELETE", r"/api/freelance/blocks/(?P<i>\d+)/tasks/(?P<t>\d+)", "Took a task off a block"),
    ("POST", r"/api/freelance/blocks/(?P<i>\d+)/split", "Split a block"),
    ("POST", r"/api/freelance/blocks/(?P<i>\d+)/to-machine", "Gave a block to the machine"),
    ("POST", r"/api/freelance/projects", "Added a project"),
    ("PUT", r"/api/freelance/projects/(?P<i>\d+)", "Changed a project"),
    ("DELETE", r"/api/freelance/projects/(?P<i>\d+)", "Removed a project"),
    ("POST", r"/api/freelance/projects/(?P<i>\d+)/rules", "Changed the rules of a project"),
    ("DELETE", r"/api/freelance/projects/(?P<i>\d+)/rules/(?P<r>\d+)", "Removed a project rule"),
    ("POST", r"/api/freelance/tasks", "Added a task"),
    ("PUT", r"/api/freelance/tasks/(?P<i>\d+)", "Changed a task"),
    ("DELETE", r"/api/freelance/tasks/(?P<i>\d+)", "Deleted a task"),
    ("POST", r"/api/freelance/tasks/(?P<i>\d+)/my-time", "Logged my time on a task"),
    ("POST", r"/api/freelance/tasks/(?P<i>\d+)/machine-spans", "Added a machine span"),
    ("PUT", r"/api/freelance/machine-spans/(?P<i>\d+)", "Changed a machine span"),
    ("DELETE", r"/api/freelance/machine-spans/(?P<i>\d+)", "Removed a machine span"),
    ("POST", r"/api/freelance/machine-spans/(?P<i>\d+)/split", "Split a machine span"),
    ("POST", r"/api/freelance/machine-spans/(?P<i>\d+)/to-mine", "Took a machine span as mine"),
    ("POST", r"/api/freelance/tasks/(?P<i>\d+)/submit", "Submitted a task"),
    ("POST", r"/api/freelance/tasks/(?P<i>\d+)/verdict", "Gave a task its verdict"),
    ("POST", r"/api/freelance/tasks/(?P<i>\d+)/reopen", "Reopened a task"),
    ("PUT", r"/api/freelance/client-timer", "Changed the client's timer"),
]


def label_for(method: str, path: str) -> str:
    for m, pattern, label in _LABELS:
        hit = re.fullmatch(pattern, path)
        if m == method and hit:
            return label.format(**hit.groupdict())
    return f"{method} {path}"


# ── values ───────────────────────────────────────────────────────────────────────────────────


def _dump(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def _load(column, value: Any) -> Any:
    if value is None:
        return None
    if isinstance(column.type, DateTime):
        return datetime.fromisoformat(value)
    if isinstance(column.type, Date):
        return date.fromisoformat(value)
    if isinstance(column.type, Boolean):
        return bool(value)
    return value


def dump_row(table: Table, row) -> dict:
    return {c.name: _dump(row[c.name]) for c in table.columns}


def pk_of(table: Table, row: dict) -> dict:
    return {c.name: row[c.name] for c in table.primary_key.columns}


def _key(table: Table, pk: dict) -> tuple[str, str]:
    return table.name, json.dumps(pk, sort_keys=True)


def _where(table: Table, pk: dict):
    return and_(*(c == _load(c, pk[c.name]) for c in table.primary_key.columns))


def _read(conn, table: Table, pk: dict) -> dict | None:
    row = conn.execute(select(table).where(_where(table, pk))).mappings().first()
    return None if row is None else dump_row(table, row)


def _loaded(table: Table, row: dict) -> dict:
    return {c.name: _load(c, row.get(c.name)) for c in table.columns if c.name in row}


# ── capture ──────────────────────────────────────────────────────────────────────────────────


def _changes(session: Session) -> dict:
    return session.info.setdefault("history", {})


def _note(session: Session, table: Table, pk: dict, *, before=..., after=...) -> None:
    """First sight of a row keeps its ``before``; every later sight moves its ``after``."""
    changes = _changes(session)
    key = _key(table, pk)
    if key not in changes:
        changes[key] = [None if before is ... else before, None if after is ... else after]
    elif after is not ...:
        changes[key][1] = after


def _target_pk(mapper: Mapper, target) -> dict:
    values = mapper.primary_key_from_instance(target)
    return {c.name: _dump(v) for c, v in zip(mapper.primary_key, values, strict=True)}


def _cascaded(conn, table: Table, rows: list[dict]) -> list[tuple[Table, dict]]:
    """The rows the database would delete with ``rows`` (ON DELETE CASCADE), recursively."""
    found: list[tuple[Table, dict]] = []
    for child in TRACKED.values():
        for fk in child.foreign_keys:
            if fk.column.table is not table or (fk.ondelete or "").upper() != "CASCADE":
                continue
            values = [_load(fk.column, r[fk.column.name]) for r in rows]
            if not values:
                continue
            hits = [
                dump_row(child, r)
                for r in conn.execute(select(child).where(fk.parent.in_(values))).mappings()
            ]
            found += [(child, h) for h in hits] + _cascaded(conn, child, hits)
    return found


def _session_of(target) -> Session | None:
    return Session.object_session(target)


def _before_update(mapper, connection, target) -> None:
    session = _session_of(target)
    if session is not None:
        pk = _target_pk(mapper, target)
        _note(session, mapper.local_table, pk, before=_read(connection, mapper.local_table, pk))


def _after_write(mapper, connection, target) -> None:
    session = _session_of(target)
    if session is not None:
        pk = _target_pk(mapper, target)
        _note(session, mapper.local_table, pk, after=_read(connection, mapper.local_table, pk))


def _before_delete(mapper, connection, target) -> None:
    session = _session_of(target)
    if session is None:
        return
    table = mapper.local_table
    pk = _target_pk(mapper, target)
    row = _read(connection, table, pk)
    _note(session, table, pk, before=row, after=None)
    if row is not None:  # what the database itself may take along: checked after the flush
        session.info.setdefault("history_cascade", []).extend(_cascaded(connection, table, [row]))


for _model in TRACKED_MODELS:
    event.listen(_model, "before_update", _before_update)
    event.listen(_model, "after_update", _after_write)
    event.listen(_model, "after_insert", _after_write)
    event.listen(_model, "before_delete", _before_delete)


@event.listens_for(Session, "after_flush")
def _check_cascades(session: Session, _ctx) -> None:
    pending = session.info.pop("history_cascade", None)
    if not pending:
        return
    conn = session.connection()
    for table, row in pending:
        pk = pk_of(table, row)
        if _read(conn, table, pk) is None:
            _note(session, table, pk, before=row, after=None)


@event.listens_for(Session, "do_orm_execute")
def _bulk(state) -> Any:
    """``session.execute(delete(Model)...)`` and ``update(Model)...``: read, run, read again."""
    if not (state.is_delete or state.is_update) or state.bind_mapper is None:
        return None
    table = state.bind_mapper.local_table
    if table.name not in TRACKED:
        return None
    session = state.session
    conn = session.connection()
    where = state.statement.whereclause
    query = select(table) if where is None else select(table).where(where)
    before = [dump_row(table, r) for r in conn.execute(query).mappings()]
    cascade = _cascaded(conn, table, before) if state.is_delete else []
    result = state.invoke_statement()
    for row in before:
        pk = pk_of(table, row)
        # a bulk delete took every row it matched: no need to read thousands of them again
        after = None if state.is_delete else _read(conn, table, pk)
        _note(session, table, pk, before=row, after=after)
    for child, row in cascade:
        pk = pk_of(child, row)
        if _read(conn, child, pk) is None:
            _note(session, child, pk, before=row, after=None)
    return result


@event.listens_for(Session, "after_rollback")
def _forget(session: Session) -> None:
    session.info.pop("history", None)
    session.info.pop("history_cascade", None)


@event.listens_for(Session, "after_soft_rollback")
def _forget_soft(session: Session, _previous) -> None:
    _forget(session)


@event.listens_for(Session, "before_commit")
def _save(session: Session) -> None:
    """Write what this transaction changed into the request's change set, in this transaction."""
    session.flush()  # the last writes reach the events before they are read
    changes = session.info.pop("history", None)
    if not changes:
        return
    rows = [(t, pk, b, a) for (t, pk), (b, a) in changes.items() if b != a]
    if rows:
        record(session.connection(), rows, current.get())


def utcnow() -> datetime:
    """Naive UTC, like every other timestamp in the database. Tests move it with monkeypatch."""
    return datetime.now(UTC).replace(tzinfo=None)


def record(conn, rows: list[tuple[str, str, dict | None, dict | None]], ctx) -> int:
    """Add ``rows`` (table, pk json, before, after) to the context's change set (made at its
    first rows), and return the set's id."""
    ctx = ctx or RequestContext(label="A change outside a request", via="server")
    if ctx.set_id is None:
        ctx.set_id = conn.execute(
            insert(ChangeSet.__table__)
            .values(
                at=utcnow(),
                label=ctx.label[:200],
                method=ctx.method,
                path=(ctx.path or "")[:200] or None,
                who=ctx.who,
                via=(ctx.via or "")[:120] or None,
                rows=0,
                undoes_id=ctx.extra.get("undoes_id"),
            )
            .returning(ChangeSet.__table__.c.id)
        ).scalar_one()
        _prune(conn, utcnow(), keep=ctx.extra.get("undoes_id"))
    sets = ChangeSet.__table__
    total = conn.execute(select(sets.c.rows).where(sets.c.id == ctx.set_id)).scalar_one()
    if total + len(rows) > MAX_ROWS:
        conn.execute(delete(ChangeRow.__table__).where(ChangeRow.__table__.c.set_id == ctx.set_id))
        conn.execute(
            update(sets)
            .where(sets.c.id == ctx.set_id)
            .values(rows=total + len(rows), undoable=False, note="too large to keep")
        )
        return ctx.set_id
    conn.execute(
        insert(ChangeRow.__table__),
        [
            {
                "set_id": ctx.set_id,
                "table_name": t,
                "pk": pk,
                "before": None if b is None else json.dumps(b, sort_keys=True),
                "after": None if a is None else json.dumps(a, sort_keys=True),
            }
            for t, pk, b, a in rows
        ],
    )
    conn.execute(update(sets).where(sets.c.id == ctx.set_id).values(rows=total + len(rows)))
    return ctx.set_id


_last_prune: datetime | None = None


def keep_days() -> int:
    try:
        days = int(os.getenv("KRONOS_HISTORY_DAYS", "") or 365)
    except ValueError:
        return 365
    return days if days > 0 else 365


def _prune(conn, now: datetime, keep: int | None = None) -> None:
    """At most once an hour: sets older than KRONOS_HISTORY_DAYS, and beyond the newest 5,000.
    ``keep`` is the set an undo is undoing right now: it stays, to be marked undone."""
    global _last_prune
    if _last_prune is not None and timedelta(0) <= now - _last_prune < timedelta(hours=1):
        return
    _last_prune = now
    sets, rows = ChangeSet.__table__, ChangeRow.__table__
    old = select(sets.c.id).where(sets.c.at < now - timedelta(days=keep_days()))
    cutoff = conn.execute(
        select(sets.c.id).order_by(sets.c.id.desc()).offset(_SETS_KEPT).limit(1)
    ).scalar()
    stale = (
        old
        if cutoff is None
        else select(sets.c.id).where(
            (sets.c.at < now - timedelta(days=keep_days())) | (sets.c.id <= cutoff)
        )
    )
    ids = [i for (i,) in conn.execute(stale) if i != keep]
    if ids:
        conn.execute(delete(rows).where(rows.c.set_id.in_(ids)))
        conn.execute(delete(sets).where(sets.c.id.in_(ids)))


def reset_prune_clock() -> None:
    global _last_prune
    _last_prune = None


# ── reading ──────────────────────────────────────────────────────────────────────────────────

_WHAT: dict[str, tuple[str, Any]] = {
    "work_entries": ("day", lambda r: r["date"]),
    "breaks": ("break", lambda r: f"of {r['entry_date']}"),
    "settings": ("setting", lambda r: r["key"]),
    "plans": ("draft", lambda r: r["date"]),
    "templates": ("template", lambda r: r.get("name")),
    "accounts": ("account", lambda r: r.get("name")),
    "income_sources": ("income source", lambda r: r.get("name")),
    "income_source_accounts": ("chain link", lambda r: f"#{r.get('position', '?')}"),
    "freelance_blocks": ("freelance block", lambda r: r.get("date")),
    "freelance_payouts": ("payout", lambda r: f"week of {r.get('week_start')}"),
    "freelance_payout_legs": ("payout leg", lambda r: f"#{r.get('position', '?')}"),
    "freelance_tax_years": ("tax year", lambda r: r.get("year")),
    "freelance_expenses": ("expense", lambda r: r.get("what")),
    "freelance_tax_payments": ("tax payment", lambda r: f"{r.get('period')} {r.get('year')}"),
    "freelance_projects": ("project", lambda r: r.get("name")),
    "freelance_project_rules": ("project rule", lambda r: f"from {r.get('valid_from')}"),
    "freelance_tasks": ("task", lambda r: r.get("name")),
    "freelance_block_tasks": ("task on a block", lambda r: f"#{r.get('block_id')}"),
    "freelance_machine_spans": ("machine span", lambda r: r.get("started_at")),
    "freelance_client_timer_days": ("client timer", lambda r: r.get("date")),
}


def describe(table: str, before: dict | None, after: dict | None) -> dict:
    what, name = _WHAT.get(table, (table, lambda r: ""))
    row = after or before or {}
    try:
        label = f"{what} {name(row)}".strip()
    except (KeyError, TypeError):
        label = what
    op = "added" if before is None else "removed" if after is None else "changed"
    fields = []
    if before is not None and after is not None:
        fields = [
            {"field": k, "before": before.get(k), "after": after.get(k)}
            for k in after
            if before.get(k) != after.get(k)
        ]
    return {"table": table, "what": label, "op": op, "fields": fields}


def origin(db: Session, cs: ChangeSet) -> tuple[ChangeSet, int]:
    """The change an undo (or a redo, or …) goes back to, and how many steps away it is: an odd
    number of undos is an undo of it, an even one (not zero) a redo."""
    steps, seen, node = 0, set(), cs
    while node.undoes_id is not None and node.id not in seen:
        seen.add(node.id)
        parent = db.get(ChangeSet, node.undoes_id)
        if parent is None:
            break
        node, steps = parent, steps + 1
    return node, steps


def to_dict(cs: ChangeSet, rows: Iterable[ChangeRow] = (), limit: int = 6, steps: int = 0) -> dict:
    """``steps``: how many undos away from its origin (``origin``): what its button says."""
    described = []
    count = 0
    for r in rows:
        count += 1
        if len(described) < limit:
            described.append(
                describe(
                    r.table_name,
                    None if r.before is None else json.loads(r.before),
                    None if r.after is None else json.loads(r.after),
                )
            )
    return {
        "id": cs.id,
        "at": cs.at.replace(microsecond=0).isoformat() + "Z",
        "label": cs.label,
        "who": cs.who,
        "via": cs.via,
        "rows": cs.rows,
        "undoes_id": cs.undoes_id,
        "undone_by_id": cs.undone_by_id,
        "undoable": cs.undoable,
        "note": cs.note,
        "can_undo": cs.undoable and cs.undone_by_id is None,
        # what undoing it does to its origin: an undo of an undo (a redo) is undone as "Undo"
        "action": "Redo" if steps % 2 else "Undo",
        "changes": described,
        "more": max(count - len(described), 0),
    }


# ── undo ─────────────────────────────────────────────────────────────────────────────────────


class UndoRefused(Exception):
    """An undo that cannot go on: ``conflicts`` says each reason."""

    def __init__(self, message: str, conflicts: list[dict] | None = None, status: int = 409):
        super().__init__(message)
        self.conflicts = conflicts or []
        self.status = status


def _net(rows: Iterable[ChangeRow]) -> dict[tuple[str, str], list]:
    net: dict[tuple[str, str], list] = {}
    for r in rows:
        before = None if r.before is None else json.loads(r.before)
        after = None if r.after is None else json.loads(r.after)
        key = (r.table_name, r.pk)
        if key in net:
            net[key][1] = after
        else:
            net[key] = [before, after]
    return {k: v for k, v in net.items() if v[0] != v[1] and k[0] in TRACKED}


def _later(db: Session, set_id: int, table: str, pk: str) -> list[dict]:
    sets = db.execute(
        select(ChangeSet.id, ChangeSet.label)
        .join(ChangeRow, ChangeRow.set_id == ChangeSet.id)
        .where(ChangeRow.table_name == table, ChangeRow.pk == pk, ChangeSet.id > set_id)
        .distinct()
        .order_by(ChangeSet.id)
    ).all()
    return [{"id": i, "label": label} for i, label in sets]


def _conflicts(db: Session, cs: ChangeSet, net: dict) -> list[dict]:
    conn = db.connection()
    out: list[dict] = []
    removing = {k for k, (b, _a) in net.items() if b is None}  # the undo deletes these
    putting_back = {k for k, (_b, a) in net.items() if a is None}  # and re-inserts these

    def conflict(key, before, after, why, later=True):
        out.append(
            {
                **describe(key[0], before, after),
                "reason": why,
                "later": _later(db, cs.id, *key) if later else [],
            }
        )

    for key, (before, after) in net.items():
        table = TRACKED[key[0]]
        pk = json.loads(key[1])
        now = _read(conn, table, pk)
        if after is None and key[0] in FREE_IDS:
            continue  # put back under a new id if its old one is taken: nothing points at it
        if now is not None and after is not None:
            # only the columns the change knew: a column added by a later migration is no change
            now = {k: now.get(k) for k in after}
        if now != after:
            why = (
                "it was put back since"
                if after is None
                else "it was removed since"
                if now is None
                else "it was changed since"
            )
            conflict(key, before, after, why)

    for key in removing:  # nothing may still point at a row the undo removes
        table = TRACKED[key[0]]
        row = net[key][1]
        for child in TRACKED.values():
            for fk in child.foreign_keys:
                if fk.column.table is not table:
                    continue
                users = conn.execute(
                    select(child).where(fk.parent == _load(fk.column, row[fk.column.name]))
                ).mappings()
                for u in users:
                    user_key = _key(child, pk_of(child, dump_row(child, u)))
                    if user_key in net:
                        # the undo sets this row back too: what counts is how it leaves it
                        # (gone, or pointing elsewhere — a reused id of another parent's row)
                        back = net[user_key][0]
                        if back is None or back.get(fk.parent.name) != row[fk.column.name]:
                            continue
                    what = describe(child.name, None, dump_row(child, u))["what"]
                    # the later changes that made or moved the user: undo them first
                    out.append(
                        {
                            **describe(key[0], net[key][0], row),
                            "reason": f"{what} still uses it",
                            "later": _later(db, cs.id, *user_key),
                        }
                    )

    for key, (before, _after) in net.items():  # what a row put back or changed points at
        if before is None:
            continue
        table = TRACKED[key[0]]
        for fk in table.foreign_keys:
            if fk.column.table.name not in TRACKED or before.get(fk.parent.name) is None:
                continue
            parent = fk.column.table
            value = _load(fk.column, before[fk.parent.name])
            exists = conn.execute(select(parent).where(fk.column == value)).first() is not None
            parent_keys = {
                k
                for k, (b, _a) in net.items()
                if k[0] == parent.name
                and b is not None
                and b.get(fk.column.name) == before[fk.parent.name]
            }
            parent_removed = any(
                k[0] == parent.name
                and net[k][1] is not None
                and net[k][1].get(fk.column.name) == before[fk.parent.name]
                for k in removing
            )
            if (exists and not parent_removed) or parent_keys & putting_back:
                continue
            what = describe(parent.name, None, {fk.column.name: before[fk.parent.name]})["what"]
            conflict(key, before, _after, f"the {what} it belongs to is gone", later=False)
    return out


def plan(db: Session, set_id: int) -> tuple[ChangeSet, dict, list[dict]]:
    cs = db.get(ChangeSet, set_id)
    if cs is None:
        raise UndoRefused("No such change.", status=404)
    if cs.undone_by_id is not None:
        raise UndoRefused(f"Already undone (by change #{cs.undone_by_id}).")
    if not cs.undoable:
        raise UndoRefused(f"This change cannot be undone: {cs.note or 'it was not kept'}.")
    rows = db.scalars(select(ChangeRow).where(ChangeRow.set_id == set_id).order_by(ChangeRow.id))
    net = _net(rows)
    return cs, net, _conflicts(db, cs, net)


def undo(db: Session, set_id: int, ctx: RequestContext | None, dry_run: bool = False) -> dict:
    cs, net, conflicts = plan(db, set_id)
    if conflicts:
        raise UndoRefused(
            "This change cannot be undone as things stand: "
            + "; ".join(f"{c['what']}: {c['reason']}" for c in conflicts[:5])
            + ("…" if len(conflicts) > 5 else ""),
            conflicts,
        )
    counts = {
        "removed": sum(1 for b, _a in net.values() if b is None),
        "put_back": sum(1 for _b, a in net.values() if a is None),
        "changed_back": sum(1 for b, a in net.values() if b is not None and a is not None),
    }
    if dry_run:
        return {"dry_run": True, "undoes": cs.id, "label": cs.label, **counts}

    conn = db.connection()
    # Foreign keys are checked at the commit, not row by row: a row changed back may point at a
    # parent that the last phase puts back. (A no-op when the connection does not enforce them.)
    conn.exec_driver_sql("PRAGMA defer_foreign_keys = ON")
    rank = {name: i for i, name in enumerate(ORDER)}
    removals = [k for k, (b, _a) in net.items() if b is None]
    put_backs = [k for k, (_b, a) in net.items() if a is None]
    changes = [k for k, (b, a) in net.items() if b is not None and a is not None]
    # A changed row of a table nothing points at goes out and comes back whole: its id may be a
    # reused one (another parent's row under the same number), and unique pairs such as a leg's
    # (payout, position) never clash half-way.
    free_changes = [k for k in changes if k[0] in FREE_IDS]
    changes = [k for k in changes if k[0] not in FREE_IDS]
    done: list[tuple[str, str, dict | None, dict | None]] = []

    def remove(keys):
        for key in sorted(keys, key=lambda k: -rank[k[0]]):  # children first
            table = TRACKED[key[0]]
            conn.execute(delete(table).where(_where(table, json.loads(key[1]))))

    try:
        remove([k for k in removals if k[0] in FREE_IDS] + free_changes)
        for key in changes:
            table = TRACKED[key[0]]
            before, after = net[key]
            conn.execute(
                update(table)
                .where(_where(table, json.loads(key[1])))
                .values(_loaded(table, before))
            )
            done.append((key[0], key[1], after, before))
        remove([k for k in removals if k[0] not in FREE_IDS])
        done += [(k[0], k[1], net[k][1], None) for k in removals]
        for key in sorted(put_backs + free_changes, key=lambda k: rank[k[0]]):  # parents first
            table = TRACKED[key[0]]
            before = dict(net[key][0])
            pk = json.loads(key[1])
            if key[0] in FREE_IDS and _read(conn, table, pk) is not None:
                (id_col,) = table.primary_key.columns
                before.pop(id_col.name)
                new_id = conn.execute(
                    insert(table).values(_loaded(table, before)).returning(id_col)
                ).scalar_one()
                before[id_col.name] = new_id
                pk = {id_col.name: new_id}
            else:
                conn.execute(insert(table).values(_loaded(table, before)))
            done.append((key[0], json.dumps(pk, sort_keys=True), net[key][1], before))
        db.flush()
    except IntegrityError as exc:  # a unique pair, or (at the flush) a foreign key
        db.rollback()
        raise UndoRefused(
            f"The database refused to put it back as it was ({exc.orig}). Undo the later "
            "changes first."
        ) from exc

    root, steps = origin(db, cs)
    label = f"{'Redo' if steps % 2 else 'Undo'}: {root.label}"
    ctx = ctx or RequestContext(label=label, via="server")
    ctx.label = label
    ctx.extra["undoes_id"] = cs.id
    new_id = record(conn, done, ctx)
    db.info.pop("history", None)  # nothing else of this request is this undo's
    # A chain of undos has one live end: each step is marked undone by the next, and only the
    # newest offers to go on (an undo of a redo is "Undo", of an undo "Redo").
    cs.undone_by_id = new_id
    db.commit()
    return {"undoes": cs.id, "change": new_id, "label": label, **counts}
