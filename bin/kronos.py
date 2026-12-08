#!/usr/bin/env python
"""kronos — read and log days from a terminal, a script or a bot.

Why this exists
---------------
An agent (an agentic coder, a chat bot) that wants to know the balance or log a day
should not have to click the web UI or touch the database. This script talks only to
the HTTP API of a running Kronos — local, INT or PROD — and prints either a short
human report or, with ``--json``, the API's own payloads.

Usage
-----
    python bin/kronos.py [--target local|int|prod] [--json] <command> ...

    today                                   today's day, the balances, the streaks
    balance                                 week / month / cumulative
    days [--month 2026-10 | --from D --to D]
    plan [--year 2026]                      drafts and the year-end projection
    config                                  the settings
    check                                   GET-only health report (exit 1 on any FAIL)
    targets                                 where local / int / prod point

    log DATE... [--start 8:30 --end 16:45 --break 45 ...] [--note ...] [--replace]
    log DATE... --type vacation|sick|holiday|flex [--hours 4] [--note ...]
    clock in  [--at 8:30] [--date D] [--note ...]
    clock out [--at 16:45] [--date D] [--break 45 ...] [--note ...]
    plan add DATE... --type vacation|holiday|flex [--hours 4] [--note ...]
    plan rm DATE...
    plan commit DATE... | --year 2026
    holidays import [--country ES] [--region ES-MD] [--year 2026]
    history [--limit 20]                    the last changes to the data, newest first
    undo ID                                 undo a change (or redo an undo); refused with the
                                            reasons when a later change is in the way
    backup [--out FILE]
    restore FILE --yes                      (signs every browser out, revokes every token)

    task [--all]                            the tasks, with their hours
    task show NAME | task log NAME          one task and its spans; its log as a table
    task new NAME --project P [--from T]    a task in a project, begun at T (default: now)
    task start NAME --at T                  move the start of the task's range
    task span add NAME --from T --to T [--machine [--label L]] [--share] [--note ...]
    task span move|rm|split ID ...          change a block (b12) or a machine span (m7)
    task span kind ID you|machine           a block of mine becomes the machine's, or back
    task day [DATE] | task week [DATE]      every span of a day or a week, with ids and totals
    task submit NAME [--at T | --on DATE]   it was submitted then (default: now)
    task verdict NAME accepted|rejected|given_up | task reopen NAME
    project                                 the projects and their rules
    project new NAME --source S [--machine] [--min-hours H] [--target-hours H] [--from DATE]
    project rule NAME --from DATE [--machine | --no-machine] [--min-hours H] [--target-hours H]

A DATE is ``2026-10-27``, ``today``, ``yesterday`` or a range ``2026-12-24..2026-12-31``.
A moment T is ``20:28`` (today) or ``2026-12-02T20:28``; without it, the server's clock.
Every write takes ``--dry-run``: the request is printed, the server is asked what the
day would look like, and nothing is written. The task and project commands print the request
and send nothing.

Targets
-------
URLs never live in the repo (it is mirrored publicly). They come from the environment —
``KRONOS_LOCAL_URL``, ``KRONOS_INT_URL``, ``KRONOS_PROD_URL`` — or from a git-ignored
``kronos.env`` next to this repo's root (see ``kronos.env.example``); the environment
wins. ``local`` falls back to http://localhost:8765; ``int`` and ``prod`` must be set.

Sign-in
-------
A Kronos running with its sign-in on (``KRONOS_AUTH=on``) answers 401 without a token. Make one
in Settings → General → Security → CLI tokens and give it to the CLI like the URL:
``KRONOS_LOCAL_TOKEN``, ``KRONOS_INT_TOKEN``, ``KRONOS_PROD_TOKEN``, in the environment or in
``kronos.env`` (the environment wins). It is sent as ``Authorization: Bearer …`` and never
printed. ``targets`` says whether each target has one. A redirect is not followed, so the
token never goes anywhere but the address given.

Safety
------
A write to PROD first downloads a backup to ``backups/prod/`` (``KRONOS_BACKUP_DIR`` to
move it) and refuses to go on if that fails; the newest 50 are kept. ``restore`` wipes
the target before loading, so it takes that backup on every target and needs ``--yes``.

Exit codes: 0 ok · 1 the API refused or a check failed · 2 usage · 3 target unreachable
(or the safety backup could not be taken) · 4 not signed in (no token, or the token was refused).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ENV_FILE = REPO / "kronos.env"
DEFAULT_BACKUP_DIR = REPO / "backups"

TARGETS = ("local", "int", "prod")
DEFAULT_LOCAL_URL = "http://localhost:8765"
BACKUP_KEEP = 50
BACKUP_REUSE_SECONDS = 600  # a PROD write reuses a safety backup younger than this
TIMEOUT = 30.0  # seconds per request

LEAVE_TYPES = ("vacation", "sick", "holiday", "flex")
PLANNABLE_TYPES = ("vacation", "holiday", "flex")
DOW = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

EXIT_OK = 0
EXIT_API = 1
EXIT_USAGE = 2
EXIT_UNREACHABLE = 3
EXIT_AUTH = 4


class Fail(Exception):
    """An error whose message tells the caller what to do next, with its exit code."""

    def __init__(self, message: str, code: int = EXIT_API) -> None:
        super().__init__(message)
        self.code = code


# --------------------------------------------------------------------------
# targets
# --------------------------------------------------------------------------


def env_var(target: str) -> str:
    return f"KRONOS_{target.upper()}_URL"


def token_var(target: str) -> str:
    return f"KRONOS_{target.upper()}_TOKEN"


def parse_env_file(path: Path) -> dict[str, str]:
    """``KEY=value`` lines; blank lines and ``#`` comments ignored; quotes stripped."""
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def resolve_targets(
    environ: Mapping[str, str] | None = None, env_file: Path | None = None
) -> dict[str, tuple[str | None, str]]:
    """Every target's URL and where it came from.

    ``{target: (url or None, source)}`` with source one of env / file / default / unset.
    """
    environ = os.environ if environ is None else environ
    file_values = parse_env_file(ENV_FILE if env_file is None else env_file)
    out: dict[str, tuple[str | None, str]] = {}
    for target in TARGETS:
        key = env_var(target)
        if environ.get(key):
            out[target] = (environ[key].rstrip("/"), "env")
        elif file_values.get(key):
            out[target] = (file_values[key].rstrip("/"), "file")
        elif target == "local":
            out[target] = (DEFAULT_LOCAL_URL, "default")
        else:
            out[target] = (None, "unset")
    return out


def resolve_target(
    target: str, environ: Mapping[str, str] | None = None, env_file: Path | None = None
) -> str:
    if target not in TARGETS:
        raise Fail(f"unknown target {target!r}; one of {', '.join(TARGETS)}", EXIT_USAGE)
    url, _source = resolve_targets(environ, env_file)[target]
    if not url:
        file_hint = ENV_FILE if env_file is None else env_file
        raise Fail(
            f"target {target!r} has no URL. Set {env_var(target)} in the environment or in "
            f"{file_hint} (see kronos.env.example).",
            EXIT_USAGE,
        )
    if not url.startswith(("http://", "https://")):
        raise Fail(
            f"{env_var(target)} must start with http:// or https://, got {url!r}", EXIT_USAGE
        )
    return url


def resolve_token(
    target: str, environ: Mapping[str, str] | None = None, env_file: Path | None = None
) -> tuple[str | None, str]:
    """The CLI token of ``target`` and where it came from (env / file / unset). Env wins."""
    environ = os.environ if environ is None else environ
    key = token_var(target)
    if environ.get(key, "").strip():
        return environ[key].strip(), "env"
    value = parse_env_file(ENV_FILE if env_file is None else env_file).get(key, "").strip()
    return (value, "file") if value else (None, "unset")


def _is_local(url: str) -> bool:
    host = urllib.parse.urlsplit(url).hostname or ""
    return host in ("localhost", "127.0.0.1", "::1") or host.endswith(".localhost")


def not_signed_in(target: str) -> Fail:
    return Fail(
        f"{target} asks for a sign-in and "
        + (
            "refused the token. It may have been revoked: make a new one"
            if resolve_token(target)[0]
            else "no token is set. Make one"
        )
        + f" in Settings → General → Security → CLI tokens and set {token_var(target)} "
        "in the environment or in kronos.env.",
        EXIT_AUTH,
    )


def backup_root(environ: Mapping[str, str] | None = None) -> Path:
    environ = os.environ if environ is None else environ
    raw = environ.get("KRONOS_BACKUP_DIR")
    return Path(raw) if raw else DEFAULT_BACKUP_DIR


# --------------------------------------------------------------------------
# http
# --------------------------------------------------------------------------


class ApiError(Exception):
    def __init__(self, status: int, detail: str, method: str, path: str) -> None:
        super().__init__(f"{method} {path} → HTTP {status}: {detail}")
        self.status = status
        self.detail = detail


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is not followed: urllib would send the token on to wherever it points,
    another host included. The answer comes back as it is, and ``Api.raw`` explains it."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ARG002
        return None


class Api:
    """The thinnest client: JSON in, JSON out, one exception per kind of failure."""

    def __init__(self, base_url: str, target: str, token: str | None = None) -> None:
        self.base_url = base_url
        self.target = target
        self.opener = urllib.request.build_opener(_NoRedirect)
        self.opener.addheaders = [("User-Agent", "kronos-cli"), ("Accept", "application/json")]
        if token:
            self.opener.addheaders.append(("Authorization", f"Bearer {token}"))
            if base_url.startswith("http://") and not _is_local(base_url):
                print(
                    f"kronos: warning: sending the {target} token over plain http to "
                    f"{base_url}; anyone on the way can read it. Use https.",
                    file=sys.stderr,
                )

    def raw(self, method: str, path: str, body: object | None = None) -> tuple[int, bytes]:
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.base_url + path, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with self.opener.open(req, timeout=TIMEOUT) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            if 300 <= exc.code < 400:
                where = exc.headers.get("Location") or "somewhere else"
                raise Fail(
                    f"{self.target} at {self.base_url} answered with a redirect to {where}; "
                    f"the CLI does not follow it, so the token stays here. "
                    f"Set {env_var(self.target)} to the address Kronos answers on.",
                    EXIT_UNREACHABLE,
                ) from None
            return exc.code, exc.read()
        except (urllib.error.URLError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise Fail(
                f"cannot reach {self.target} at {self.base_url} ({reason}). "
                f"Is Kronos running there, and is {env_var(self.target)} right?",
                EXIT_UNREACHABLE,
            ) from exc

    def call(self, method: str, path: str, body: object | None = None) -> object:
        status, payload = self.raw(method, path, body)
        text = payload.decode("utf-8", errors="replace")
        parsed: object = None
        if text:
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                parsed = text
        if status == 401:
            raise not_signed_in(self.target)
        if status >= 400:
            raise ApiError(status, _detail(parsed), method, path)
        return parsed

    def get(self, path: str) -> object:
        return self.call("GET", path)

    def post(self, path: str, body: object | None = None) -> object:
        return self.call("POST", path, body if body is not None else {})

    def put(self, path: str, body: object) -> object:
        return self.call("PUT", path, body)

    def delete(self, path: str) -> object:
        return self.call("DELETE", path)


def _detail(parsed: object) -> str:
    """FastAPI's error body as one line: a string detail, or the validation list."""
    if isinstance(parsed, dict) and "detail" in parsed:
        detail = parsed["detail"]
        if isinstance(detail, list):
            parts = []
            for item in detail:
                loc = ".".join(str(x) for x in item.get("loc", ()) if x != "body")
                msg = item.get("msg", "invalid value")
                parts.append(f"{loc}: {msg}" if loc else msg)
            return "; ".join(parts)
        return str(detail)
    return str(parsed)[:300] if parsed else "no detail"


# --------------------------------------------------------------------------
# arguments: dates, times, breaks
# --------------------------------------------------------------------------


def parse_hhmm(raw: str) -> str:
    """``8:30`` or ``08:30`` → ``08:30``."""
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", raw)
    if not m or not (0 <= int(m.group(1)) < 24 and 0 <= int(m.group(2)) < 60):
        raise Fail(f"expected a time like 8:30 or 16:45, got {raw!r}", EXIT_USAGE)
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def parse_break(raw: str) -> dict:
    """``45`` → 45 minutes; ``13:00-13:45`` → that range (the API derives the minutes)."""
    text = raw.strip()
    if text.isdigit():
        minutes = int(text)
        if minutes <= 0:
            raise Fail(f"a break needs at least one minute, got {raw!r}", EXIT_USAGE)
        return {"break_minutes": minutes}
    if "-" in text:
        start, _, end = text.partition("-")
        return {"start_time": parse_hhmm(start), "end_time": parse_hhmm(end)}
    raise Fail(
        f"expected a break as minutes (45) or a range (13:00-13:45), got {raw!r}", EXIT_USAGE
    )


def parse_date(raw: str, today: date | None = None) -> date:
    today = today or date.today()
    text = raw.strip().lower()
    if text == "today":
        return today
    if text == "yesterday":
        return today - timedelta(days=1)
    if text == "tomorrow":
        return today + timedelta(days=1)
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise Fail(
            f"expected a date like 2026-10-27 (or today / yesterday), got {raw!r}", EXIT_USAGE
        ) from None


def parse_dates(raws: Iterable[str], today: date | None = None) -> list[date]:
    """Each argument is a date or an inclusive range ``A..B``; duplicates dropped, order kept."""
    out: list[date] = []
    for raw in raws:
        if ".." in raw:
            a, _, b = raw.partition("..")
            start, end = parse_date(a, today), parse_date(b, today)
            if end < start:
                raise Fail(f"range {raw!r} ends before it starts", EXIT_USAGE)
            if (end - start).days > 366:
                raise Fail(
                    f"range {raw!r} is longer than a year — that is a mistake, not a plan",
                    EXIT_USAGE,
                )
            d = start
            while d <= end:
                out.append(d)
                d += timedelta(days=1)
        else:
            out.append(parse_date(raw, today))
    seen: set[date] = set()
    unique = []
    for d in out:
        if d not in seen:
            seen.add(d)
            unique.append(d)
    return unique


def parse_month(raw: str) -> tuple[date, date]:
    m = re.fullmatch(r"\s*(\d{4})-(\d{1,2})\s*", raw)
    if not m or not 1 <= int(m.group(2)) <= 12:
        raise Fail(f"expected a month like 2026-10, got {raw!r}", EXIT_USAGE)
    y, mo = int(m.group(1)), int(m.group(2))
    first = date(y, mo, 1)
    last = (date(y + 1, 1, 1) if mo == 12 else date(y, mo + 1, 1)) - timedelta(days=1)
    return first, last


# --------------------------------------------------------------------------
# backups
# --------------------------------------------------------------------------


def backup_filename(now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    return f"kronos_backup_{now.strftime('%Y-%m-%dT%H-%M-%SZ')}.json"


def unique_path(path: Path) -> Path:
    """``path``, or ``name-2.json``, ``name-3.json``… if a write in the same second exists:
    a safety backup never overwrites an earlier one."""
    candidate = path
    n = 1
    while candidate.exists():
        n += 1
        candidate = path.with_name(f"{path.stem}-{n}{path.suffix}")
    return candidate


def prune_backups(folder: Path, keep: int = BACKUP_KEEP) -> list[Path]:
    """Delete the oldest automatic backups beyond ``keep``; returns what was removed.

    Only files of the exact automatic shape are candidates — anything else a human
    dropped in the folder is left alone.
    """
    pattern = re.compile(r"^kronos_backup_(\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}Z)(?:-(\d+))?\.json$")
    stamped = []
    for p in folder.iterdir():
        m = pattern.match(p.name)
        if m and p.is_file():
            # Oldest first: by the stamp, then by the same-second counter.
            stamped.append(((m.group(1), int(m.group(2) or 1)), p))
    files = [p for _key, p in sorted(stamped)]
    removed = []
    for old in files[: max(len(files) - keep, 0)]:
        old.unlink()
        removed.append(old)
    return removed


def recent_backup(folder: Path, now: datetime | None = None) -> Path | None:
    """The newest automatic backup of ``folder`` when it is younger than BACKUP_REUSE_SECONDS."""
    if not folder.is_dir():
        return None
    now = now or datetime.now(UTC)
    best: tuple[datetime, Path] | None = None
    for p in folder.iterdir():
        m = re.match(
            r"^kronos_backup_(\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2})Z(?:-\d+)?\.json$", p.name
        )
        if not (m and p.is_file()):
            continue
        stamp = datetime.strptime(m.group(1), "%Y-%m-%dT%H-%M-%S").replace(tzinfo=UTC)
        if best is None or stamp > best[0]:
            best = (stamp, p)
    if best is None or not (0 <= (now - best[0]).total_seconds() < BACKUP_REUSE_SECONDS):
        return None
    return best[1]


def take_backup(api: Api, folder: Path) -> Path:
    """Download the snapshot into ``folder`` (created on demand). Fails closed."""
    try:
        status, payload = api.raw("GET", "/api/backup")
    except Fail as exc:
        raise Fail(f"safety backup failed: {exc}", EXIT_UNREACHABLE) from exc
    if status == 401:
        exc = not_signed_in(api.target)
        raise Fail(f"safety backup failed, nothing was written: {exc}", EXIT_AUTH)
    if status != 200:
        raise Fail(
            f"safety backup failed: GET /api/backup answered HTTP {status} — nothing was written",
            EXIT_UNREACHABLE,
        )
    try:
        snapshot = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise Fail(
            "safety backup failed: /api/backup did not return JSON", EXIT_UNREACHABLE
        ) from exc
    if not isinstance(snapshot, dict) or "version" not in snapshot or "entries" not in snapshot:
        raise Fail(
            "safety backup failed: /api/backup returned something that is not a snapshot",
            EXIT_UNREACHABLE,
        )
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = unique_path(folder / backup_filename())
        tmp = path.with_suffix(".json.part")
        tmp.write_bytes(payload)
        tmp.replace(path)
        prune_backups(folder)
    except OSError as exc:
        raise Fail(
            f"safety backup failed: cannot write under {folder} ({exc})", EXIT_UNREACHABLE
        ) from exc
    return path


# --------------------------------------------------------------------------
# context and output
# --------------------------------------------------------------------------


class Ctx:
    """What every command needs: the target, its client, the output mode, the dry-run flag."""

    def __init__(self, target: str, api: Api, as_json: bool, dry_run: bool = False) -> None:
        self.target = target
        self.api = api
        self.json = as_json
        self.dry_run = dry_run
        self.backup_path: Path | None = None
        self.lines: list[str] = []

    def say(self, line: str = "") -> None:
        """Human output, buffered so a JSON run prints exactly one document."""
        if not self.json:
            print(line)

    def guard_write(self, *, always: bool = False, reuse: bool = False) -> Path | None:
        """The safety backup before a write: on PROD always, elsewhere when asked.

        ``reuse`` lets a write that only adds lean on a backup taken minutes ago. A write that
        changes or deletes always takes its own: what it destroys must be in a snapshot.

        Once per run — a command that makes several writes (a range, a replace that
        falls back to a create) still snapshots the state before the first.
        """
        if self.dry_run or self.backup_path is not None:
            return self.backup_path
        if self.target != "prod" and not always:
            return None
        folder = backup_root() / self.target
        recent = recent_backup(folder) if reuse and not always else None
        if recent is not None:
            # A run of many small additions (an agent rebuilding a week) would otherwise fill
            # the folder with its own snapshots and push the older ones out.
            self.backup_path = recent
            self.say(f"backup  {recent} (taken less than {BACKUP_REUSE_SECONDS // 60} min ago)")
            return recent
        self.backup_path = take_backup(self.api, folder)
        self.say(f"backup  {self.backup_path}")
        return self.backup_path

    def emit(self, payload: object) -> None:
        """The JSON document of a run (with the backup path when one was taken)."""
        if self.json:
            if isinstance(payload, dict) and self.backup_path is not None:
                payload = {**payload, "backup": str(self.backup_path)}
            print(json.dumps(payload, indent=2, ensure_ascii=False))


def fmt_h(hours: float) -> str:
    return f"{hours:.2f}h"


def fmt_delta(hours: float) -> str:
    sign = "+" if hours > 0.005 else ("-" if hours < -0.005 else "±")
    return f"{sign}{abs(hours):.2f}h"


def fmt_days(days: float) -> str:
    return f"{days:g}"


def table(rows: list[list[str]], headers: list[str] | None = None) -> str:
    """Left-aligned columns, the simplest thing that reads well in a terminal."""
    if headers:
        rows = [headers, *rows]
    if not rows:
        return ""
    widths = [max(len(str(r[i])) for r in rows if i < len(r)) for i in range(len(rows[0]))]
    lines = []
    for r in rows:
        lines.append("  ".join(str(c).ljust(widths[i]) for i, c in enumerate(r)).rstrip())
    return "\n".join(lines)


def describe_entry(e: dict | None) -> str:
    """One line for a day: type, times, breaks, net of target, Δ."""
    if e is None:
        return "not logged"
    kind = e["day_type"]
    parts = []
    if kind == "work":
        if e["end_time"]:
            parts.append(f"{e['start_time']} → {e['end_time']}")
        else:
            parts.append(f"in progress since {e['start_time']}")
    else:
        label = kind
        if e.get("fraction", 1.0) < 1.0:
            label += f" · {e['leave_hours']:g}h"
        parts.append(label)
        if e.get("start_time"):
            parts.append(f"worked {e['start_time']} → {e['end_time'] or '…'}")
    if e.get("total_break_minutes"):
        parts.append(f"break {e['total_break_minutes']}min")
    if kind == "work" or e.get("start_time"):
        parts.append(f"{fmt_h(e['net_hours'])} of {e['target_hours']:g}h")
    parts.append(fmt_delta(e["surplus_hours"]))
    line = " · ".join(parts)
    if e.get("notes"):
        line += f" — {e['notes']}"
    return line


def day_row(e: dict) -> list[str]:
    d = date.fromisoformat(e["date"])
    kind = e["day_type"]
    if kind != "work" and e.get("fraction", 1.0) < 1.0:
        kind = f"{kind} · {e['leave_hours']:g}h"
    times = ""
    if e.get("start_time"):
        times = f"{e['start_time']}–{e['end_time'] or '…'}"
    return [
        e["date"],
        DOW[d.weekday()],
        kind,
        times,
        str(e["total_break_minutes"]) if e.get("total_break_minutes") else "",
        f"{e['net_hours']:.2f}",
        f"{e['target_hours']:.2f}",
        fmt_delta(e["surplus_hours"]),
        (e.get("notes") or "").replace("\n", " "),
    ]


def period_line(label: str, p: dict) -> str:
    return (
        f"{label:<8} {fmt_delta(p['surplus_hours']):>9}   net {p['net_hours']:.2f} / "
        f"target {p['target_hours']:.2f}   ({fmt_days(p['work_days'])} work · "
        f"{fmt_days(p['non_work_days'])} off)"
    )


def show_request(ctx: Ctx, method: str, path: str, body: object | None) -> None:
    ctx.say(f"dry-run  {method} {path}")
    if body is not None:
        for line in json.dumps(body, indent=2, ensure_ascii=False).splitlines():
            ctx.say(f"         {line}")


# --------------------------------------------------------------------------
# reads
# --------------------------------------------------------------------------


def cmd_today(ctx: Ctx, args) -> int:
    dashboard = ctx.api.get("/api/dashboard")
    today = dashboard["today"]
    try:
        entry = ctx.api.get(f"/api/entries/{today}")
    except ApiError as exc:
        if exc.status != 404:
            raise
        entry = None
    streaks = ctx.api.get("/api/streaks")
    ctx.emit({"today": today, "entry": entry, "dashboard": dashboard, "streaks": streaks})
    d = date.fromisoformat(today)
    ctx.say(f"{DOW[d.weekday()]} {today} · {describe_entry(entry)}")
    ctx.say()
    ctx.say(period_line("week", dashboard["week"]))
    ctx.say(period_line("month", dashboard["month"]))
    ctx.say(period_line("overall", dashboard["cumulative"]))
    ctx.say()
    ctx.say(
        f"streaks  logging {streaks['logging_streak']}d · on target {streaks['on_target_streak']}d"
        f" · {streaks['total_logged_days']} days logged"
    )
    return EXIT_OK


def cmd_balance(ctx: Ctx, args) -> int:
    dashboard = ctx.api.get("/api/dashboard")
    ctx.emit(
        {
            "today": dashboard["today"],
            "week": dashboard["week"],
            "month": dashboard["month"],
            "cumulative": dashboard["cumulative"],
            "cumulative_start_date": dashboard["cumulative_start_date"],
        }
    )
    ctx.say(period_line("week", dashboard["week"]))
    ctx.say(period_line("month", dashboard["month"]))
    ctx.say(
        period_line("overall", dashboard["cumulative"])
        + f"   since {dashboard['cumulative_start_date']}"
    )
    return EXIT_OK


def cmd_days(ctx: Ctx, args) -> int:
    if args.month:
        if args.from_ or args.to:
            raise Fail("use --month or --from/--to, not both", EXIT_USAGE)
        start, end = parse_month(args.month)
    elif args.from_ or args.to:
        start = parse_date(args.from_) if args.from_ else None
        end = parse_date(args.to) if args.to else None
        if start and end and end < start:
            raise Fail("--to is before --from", EXIT_USAGE)
    else:
        start, end = parse_month(date.today().strftime("%Y-%m"))
    query = "&".join(
        f"{k}={v.isoformat()}" for k, v in (("from", start), ("to", end)) if v is not None
    )
    entries = ctx.api.get("/api/entries" + (f"?{query}" if query else ""))
    ctx.emit(entries)
    if not entries:
        ctx.say("no days logged in that range")
        return EXIT_OK
    ctx.say(
        table(
            [day_row(e) for e in entries],
            ["date", "day", "type", "hours", "break", "net", "target", "Δ", "note"],
        )
    )
    net = sum(e["net_hours"] for e in entries)
    target = sum(e["target_hours"] for e in entries)
    ctx.say()
    ctx.say(
        f"{len(entries)} days · net {net:.2f} / target {target:.2f} → {fmt_delta(net - target)}"
    )
    return EXIT_OK


def cmd_plan_show(ctx: Ctx, args) -> int:
    year = args.year or date.today().year
    plans = ctx.api.get(f"/api/plans?year={year}")
    projection = ctx.api.get(f"/api/plans/projection?year={year}")
    ctx.emit({"year": year, "plans": plans, "projection": projection})
    if plans:
        rows = []
        for p in plans:
            d = date.fromisoformat(p["date"])
            kind = p["day_type"] + (f" · {p['leave_hours']:g}h" if p["fraction"] < 1.0 else "")
            rows.append(
                [
                    p["date"],
                    DOW[d.weekday()],
                    kind,
                    "logged" if p["exists"] else "draft",
                    p.get("notes") or "",
                ]
            )
        ctx.say(table(rows, ["date", "day", "type", "state", "note"]))
    else:
        ctx.say(f"no drafts for {year}")
    ctx.say()
    ctx.say(
        f"{year} at Dec 31: on target {fmt_delta(projection['on_target'])} · at your pace "
        f"{fmt_delta(projection['at_pace'])} "
        f"(balance today {fmt_delta(projection['balance_today'])})"
    )
    ctx.say(
        f"vacation: {fmt_days(projection['vacation_used_days'])} used · "
        f"{fmt_days(projection['vacation_drafted_days'])} planned · "
        f"{fmt_days(projection['vacation_remaining_after_plan'])} left of "
        f"{fmt_days(projection['vacation_budget_days'])}"
    )
    return EXIT_OK


def cmd_config(ctx: Ctx, args) -> int:
    config = ctx.api.get("/api/config")
    ctx.emit(config)
    rows = []
    for key, value in config.items():
        if key == "daily_target_schedule":
            value = ", ".join(f"{r['hours']:g}h from {r['effective_from']}" for r in value)
        elif key == "work_week_days":
            value = " ".join(DOW[i] for i in value)
        rows.append([key, str(value)])
    ctx.say(table(rows))
    return EXIT_OK


def cmd_targets(ctx: Ctx, args) -> int:
    resolved = resolve_targets()
    tokens = {t: resolve_token(t)[1] for t in resolved}  # where from, never the token itself
    ctx.emit(
        {
            t: {"url": url, "source": source, "token": tokens[t]}
            for t, (url, source) in resolved.items()
        }
    )
    rows = [[t, url or "(unset)", source, tokens[t]] for t, (url, source) in resolved.items()]
    ctx.say(table(rows, ["target", "url", "from", "token"]))
    ctx.say()
    ctx.say(f"backups  {backup_root()}")
    return EXIT_OK


# ---------- check -----------------------------------------------------------

Check = tuple[str, str, Callable[[object], str | None]]


def _is_dict_with(*keys: str) -> Callable[[object], str | None]:
    def check(data: object) -> str | None:
        if not isinstance(data, dict):
            return f"expected a JSON object, got {type(data).__name__}"
        missing = [k for k in keys if k not in data]
        return f"missing {', '.join(missing)}" if missing else None

    return check


def _is_list(data: object) -> str | None:
    return None if isinstance(data, list) else f"expected a JSON list, got {type(data).__name__}"


CHECKS: list[Check] = [
    ("healthz", "/healthz", _is_dict_with("status")),
    ("config", "/api/config", _is_dict_with("daily_target_hours", "cumulative_start_date")),
    ("today", "/api/dashboard", _is_dict_with("today", "week", "month", "cumulative")),
    ("balance", "/api/streaks", _is_dict_with("logging_streak", "total_logged_days")),
    ("days", "/api/entries", _is_list),
    ("plan", "/api/plans", _is_list),
    ("projection", "/api/plans/projection", _is_dict_with("on_target", "at_pace")),
    ("freelance", "/api/freelance/summary", _is_dict_with("total", "quarters", "projection")),
]


def _access(ctx: Ctx) -> str | None:
    """What this CLI may do there: "open" (no sign-in), "read only", "read and write", or
    "not signed in". From the public /api/auth/status; None when the server does not say."""
    try:
        status, payload = ctx.api.raw("GET", "/api/auth/status")
        data = json.loads(payload) if status == 200 else None
    except (Fail, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or "enabled" not in data:
        return None
    if not data["enabled"]:
        return "open (the sign-in is off)"
    if not data.get("signed_in"):
        return "not signed in"
    scope = data.get("token_scope")
    return "read only" if scope == "read" else "read and write" if scope else "signed in"


def cmd_check(ctx: Ctx, args) -> int:
    """GET-only: every read the other commands rely on, with its expected shape."""
    results = []
    unreachable = 0
    refused = 0
    for name, path, validate in CHECKS:
        try:
            status, payload = ctx.api.raw("GET", path)
            if status != 200:
                reason = f"HTTP {status}"
            else:
                try:
                    reason = validate(json.loads(payload))
                except json.JSONDecodeError:
                    reason = "body is not JSON"
        except Fail as exc:
            reason = str(exc)
            unreachable += 1
        if reason == "HTTP 401":
            reason = f"HTTP 401: not signed in (set {token_var(ctx.target)})"
            refused += 1
        results.append({"check": name, "path": path, "ok": reason is None, "reason": reason})
        ctx.say(
            f"{'OK  ' if reason is None else 'FAIL'}  {name:<11} GET {path}"
            + (f"  {reason}" if reason else "")
        )
    passed = sum(1 for r in results if r["ok"])
    access = _access(ctx) if unreachable < len(results) else None
    ctx.emit(
        {
            "target": ctx.target,
            "url": ctx.api.base_url,
            "passed": passed,
            "total": len(results),
            "checks": results,
            "access": access,
        }
    )
    if access:
        ctx.say(f"access: {access}")
    ctx.say(f"check: {passed}/{len(results)} passed against {ctx.target} ({ctx.api.base_url})")
    if unreachable == len(results):
        return EXIT_UNREACHABLE
    if refused:
        return EXIT_AUTH
    return EXIT_OK if passed == len(results) else EXIT_API


# --------------------------------------------------------------------------
# writes
# --------------------------------------------------------------------------


def _leave_body(day_type: str, hours: float | None, note: str | None) -> dict:
    body: dict = {"day_type": day_type}
    if hours is not None:
        body["leave_hours"] = hours
    if note is not None:
        body["notes"] = note
    return body


def build_log_body(args, on: date) -> dict:
    """The single-day request for ``log``; usage errors are raised here, before any call."""
    day_type = args.type or "work"
    breaks = [parse_break(b) for b in (args.breaks or [])]
    start = parse_hhmm(args.start) if args.start else None
    end = parse_hhmm(args.end) if args.end else None
    if day_type == "work":
        if args.hours is not None:
            raise Fail("--hours is for leave (--type vacation|sick|holiday|flex)", EXIT_USAGE)
        if not start:
            raise Fail("a work day needs --start (and --end once it is over)", EXIT_USAGE)
        body: dict = {"date": on.isoformat(), "day_type": "work", "start_time": start}
    else:
        body = {"date": on.isoformat(), **_leave_body(day_type, args.hours, None)}
        if (start or end or breaks) and args.hours is None:
            raise Fail(
                "times on a leave day need --hours (the part of the day that is leave)", EXIT_USAGE
            )
        if start:
            body["start_time"] = start
    if end:
        body["end_time"] = end
    if breaks:
        body["breaks"] = breaks
    if args.note is not None:
        body["notes"] = args.note
    return body


def cmd_log(ctx: Ctx, args) -> int:
    dates = parse_dates(args.dates)
    if len(dates) > 1:
        return _log_many(ctx, args, dates)
    on = dates[0]
    body = build_log_body(args, on)
    path = f"/api/entries/{on.isoformat()}"

    if ctx.dry_run:
        show_request(
            ctx, "PUT" if args.replace else "POST", path if args.replace else "/api/entries", body
        )
        preview = ctx.api.post("/api/entries/preview", body)
        ctx.emit({"dry_run": True, "request": body, "preview": preview})
        ctx.say(f"would be  {DOW[on.weekday()]} {on.isoformat()} · {describe_entry(preview)}")
        if preview["exists"]:
            ctx.say(
                "note      that date is already logged"
                + ("" if args.replace else " — add --replace to overwrite it")
            )
        return EXIT_OK

    ctx.guard_write()
    if args.replace:
        update = {k: v for k, v in body.items() if k != "date"}
        try:
            entry = ctx.api.put(path, update)
            action = "replaced"
        except ApiError as exc:
            if exc.status != 404:
                raise
            entry = ctx.api.post("/api/entries", body)
            action = "logged"
    else:
        try:
            entry = ctx.api.post("/api/entries", body)
            action = "logged"
        except ApiError as exc:
            if exc.status == 409:
                raise Fail(
                    f"{on.isoformat()} is already logged — add --replace to overwrite it"
                ) from exc
            raise
    ctx.emit({"action": action, "entry": entry})
    ctx.say(f"{action}  {DOW[on.weekday()]} {on.isoformat()} · {describe_entry(entry)}")
    return EXIT_OK


def _log_many(ctx: Ctx, args, dates: list[date]) -> int:
    day_type = args.type or "work"
    if day_type == "work" or args.start or args.end or args.breaks:
        raise Fail(
            "several dates at once take one leave type (--type) and no times; "
            "log work days one by one",
            EXIT_USAGE,
        )
    if args.replace:
        raise Fail(
            "--replace works on a single date; a range never overwrites logged days", EXIT_USAGE
        )
    body = {"dates": [d.isoformat() for d in dates], **_leave_body(day_type, args.hours, args.note)}
    if ctx.dry_run:
        show_request(ctx, "POST", "/api/entries/batch", body)
        previews = []
        for d in dates:
            single = {"date": d.isoformat(), **{k: v for k, v in body.items() if k != "dates"}}
            previews.append(ctx.api.post("/api/entries/preview", single))
        ctx.emit({"dry_run": True, "request": body, "previews": previews})
        rows = [
            [
                p["date"],
                DOW[date.fromisoformat(p["date"]).weekday()],
                describe_entry(p),
                "skip (logged)" if p["exists"] else "create",
            ]
            for p in previews
        ]
        ctx.say(table(rows, ["date", "day", "would be", "action"]))
        return EXIT_OK
    ctx.guard_write()
    result = ctx.api.post("/api/entries/batch", body)
    ctx.emit(result)
    ctx.say(
        f"logged   {len(result['created'])} {day_type} day(s)"
        + (f", skipped {len(result['skipped'])} already logged" if result["skipped"] else "")
    )
    return EXIT_OK


def cmd_clock(ctx: Ctx, args) -> int:
    body: dict = {}
    if args.at:
        body["at"] = parse_hhmm(args.at)
    if args.date:
        on = parse_date(args.date)
        if not args.at and on != date.today():
            # The server applies the same rule with *its* today; this just saves the
            # round trip for the obvious case. "Now" on another day is never a time.
            raise Fail(
                f"clock {args.direction} on {on.isoformat()} needs --at HH:MM — "
                "without it the current time would be stamped onto another day",
                EXIT_USAGE,
            )
        body["date"] = on.isoformat()
    if args.note is not None:
        body["notes"] = args.note
    if args.direction == "out" and args.breaks:
        body["breaks"] = [parse_break(b) for b in args.breaks]
    path = f"/api/clock/{args.direction}"
    if ctx.dry_run:
        show_request(ctx, "POST", path, body)
        preview = ctx.api.post(path, {**body, "dry_run": True})
        ctx.emit({"dry_run": True, "request": body, "preview": preview})
        ctx.say(f"would be  {preview['date']} · {describe_entry(preview)}")
        return EXIT_OK
    ctx.guard_write()
    entry = ctx.api.post(path, body)
    ctx.emit({"action": f"clock {args.direction}", "entry": entry})
    ctx.say(f"clock {args.direction:<4} {entry['date']} · {describe_entry(entry)}")
    return EXIT_OK


def cmd_plan_add(ctx: Ctx, args) -> int:
    dates = parse_dates(args.dates)
    body = {
        "dates": [d.isoformat() for d in dates],
        **_leave_body(args.type, args.hours, args.note),
    }
    if ctx.dry_run:
        show_request(ctx, "POST", "/api/plans", body)
        lo, hi = min(dates), max(dates)
        logged = {e["date"] for e in ctx.api.get(f"/api/entries?from={lo}&to={hi}")}
        drafted = set()
        for year in range(lo.year, hi.year + 1):
            drafted |= {p["date"] for p in ctx.api.get(f"/api/plans?year={year}")}
        outcome = {
            d.isoformat(): (
                "skip (logged)"
                if d.isoformat() in logged
                else "replace"
                if d.isoformat() in drafted
                else "draft"
            )
            for d in dates
        }
        ctx.emit({"dry_run": True, "request": body, "outcome": outcome})
        ctx.say(
            table(
                [[d, DOW[date.fromisoformat(d).weekday()], what] for d, what in outcome.items()],
                ["date", "day", "action"],
            )
        )
        return EXIT_OK
    ctx.guard_write()
    result = ctx.api.post("/api/plans", body)
    ctx.emit(result)
    ctx.say(
        f"drafted {len(result['drafted'])} · replaced {len(result['replaced'])} · "
        f"skipped (logged) {len(result['skipped'])}"
    )
    return EXIT_OK


def cmd_plan_rm(ctx: Ctx, args) -> int:
    dates = parse_dates(args.dates)
    if ctx.dry_run:
        for d in dates:
            show_request(ctx, "DELETE", f"/api/plans/{d.isoformat()}", None)
        drafted = set()
        for year in sorted({d.year for d in dates}):
            drafted |= {p["date"] for p in ctx.api.get(f"/api/plans?year={year}")}
        outcome = {
            d.isoformat(): ("remove" if d.isoformat() in drafted else "no draft") for d in dates
        }
        ctx.emit({"dry_run": True, "outcome": outcome})
        ctx.say(table([[d, what] for d, what in outcome.items()], ["date", "action"]))
        return EXIT_OK
    ctx.guard_write()
    removed, missing = [], []
    for d in dates:
        try:
            ctx.api.delete(f"/api/plans/{d.isoformat()}")
            removed.append(d.isoformat())
        except ApiError as exc:
            if exc.status != 404:
                raise
            missing.append(d.isoformat())
    ctx.emit({"removed": removed, "missing": missing})
    ctx.say(
        f"removed {len(removed)} draft(s)"
        + (f", no draft on {', '.join(missing)}" if missing else "")
    )
    return EXIT_OK


def cmd_plan_commit(ctx: Ctx, args) -> int:
    if args.dates:
        dates = [d.isoformat() for d in parse_dates(args.dates)]
    elif args.year:
        dates = [p["date"] for p in ctx.api.get(f"/api/plans?year={args.year}") if not p["exists"]]
        if not dates:
            ctx.emit({"created": [], "skipped": [], "missing": []})
            ctx.say(f"nothing to commit for {args.year}")
            return EXIT_OK
    else:
        raise Fail("plan commit needs dates or --year", EXIT_USAGE)
    body = {"dates": dates}
    if ctx.dry_run:
        show_request(ctx, "POST", "/api/plans/commit", body)
        drafts = {}
        for year in sorted({d[:4] for d in dates}):
            drafts.update({p["date"]: p for p in ctx.api.get(f"/api/plans?year={year}")})
        rows = []
        outcome = {}
        for d in dates:
            p = drafts.get(d)
            what = (
                "no draft"
                if p is None
                else (
                    "skip (logged)"
                    if p["exists"]
                    else f"create {p['day_type']}"
                    + (f" · {p['leave_hours']:g}h" if p["fraction"] < 1 else "")
                )
            )
            outcome[d] = what
            rows.append([d, what])
        ctx.emit({"dry_run": True, "request": body, "outcome": outcome})
        ctx.say(table(rows, ["date", "action"]))
        return EXIT_OK
    ctx.guard_write()
    result = ctx.api.post("/api/plans/commit", body)
    ctx.emit(result)
    ctx.say(
        f"committed {len(result['created'])} · skipped (logged) {len(result['skipped'])} · "
        f"no draft {len(result['missing'])}"
    )
    return EXIT_OK


def cmd_holidays_import(ctx: Ctx, args) -> int:
    config = ctx.api.get("/api/config")
    country = (args.country or config.get("holiday_country") or "").upper()
    region = args.region if args.region is not None else (config.get("holiday_region") or "")
    year = args.year or date.today().year
    if not country:
        raise Fail("no country: pass --country ES (Settings → Holidays remembers one)", EXIT_USAGE)
    query = f"country={country}&year={year}" + (f"&region={region}" if region else "")
    if ctx.dry_run:
        show_request(ctx, "POST", f"/api/holidays/import?{query}", None)
        preview = ctx.api.get(f"/api/holidays/preview?{query}")
        ctx.emit(
            {
                "dry_run": True,
                "country": country,
                "region": region,
                "year": year,
                "preview": preview,
            }
        )
        rows = [
            [
                h["date"],
                DOW[date.fromisoformat(h["date"]).weekday()],
                h["name"],
                "regional" if h["regional"] else "national",
                "skip (logged)" if h["exists"] else "import",
            ]
            for h in preview
        ]
        ctx.say(table(rows, ["date", "day", "holiday", "scope", "action"]))
        return EXIT_OK
    ctx.guard_write()
    result = ctx.api.post(f"/api/holidays/import?{query}")
    ctx.emit({"country": country, "region": region, "year": year, **result})
    ctx.say(
        f"imported {len(result['imported'])} holiday(s) for {country}"
        f"{' ' + region if region else ''} {year}"
        + (f", skipped {len(result['skipped'])} already logged" if result["skipped"] else "")
    )
    return EXIT_OK


def cmd_backup(ctx: Ctx, args) -> int:
    out = (
        Path(args.out)
        if args.out
        else Path(f"kronos_backup_{ctx.target}_{date.today().isoformat()}.json")
    )
    if ctx.dry_run:
        show_request(ctx, "GET", "/api/backup", None)
        ctx.emit({"dry_run": True, "path": str(out)})
        ctx.say(f"would write  {out}")
        return EXIT_OK
    status, payload = ctx.api.raw("GET", "/api/backup")
    if status != 200:
        raise ApiError(status, _detail(_maybe_json(payload)), "GET", "/api/backup")
    snapshot = json.loads(payload)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(payload)
    ctx.emit(
        {
            "path": str(out),
            "version": snapshot.get("version"),
            "entries": len(snapshot.get("entries", [])),
            "plans": len(snapshot.get("plans", [])),
        }
    )
    ctx.say(
        f"wrote {out} · version {snapshot.get('version')} · "
        f"{len(snapshot.get('entries', []))} entries · {len(snapshot.get('plans', []))} drafts"
    )
    return EXIT_OK


def cmd_history(ctx: Ctx, args) -> int:
    sets = ctx.api.get(f"/api/history?limit={args.limit}")
    ctx.emit(sets)
    rows = []
    for s in sets:
        state = f"undone by #{s['undone_by_id']}" if s["undone_by_id"] else ""
        if not s["undoable"]:
            state = s.get("note") or "not kept"
        who = ", ".join(x for x in (s.get("who"), s.get("via")) if x)
        rows.append([f"#{s['id']}", s["at"][:16].replace("T", " "), s["label"], who, state])
    ctx.say(table(rows, ["change", "at (UTC)", "what", "by", ""]) if rows else "no change yet")
    return EXIT_OK


def cmd_undo(ctx: Ctx, args) -> int:
    path = f"/api/history/{args.id}/undo"
    if ctx.dry_run:
        show_request(ctx, "POST", path, None)
        status, payload = ctx.api.raw("POST", path + "?dry_run=true", {})
    else:
        ctx.guard_write()
        status, payload = ctx.api.raw("POST", path, {})
    data = _maybe_json(payload)
    if status == 401:
        raise not_signed_in(ctx.target)
    if status >= 400:
        if isinstance(data, dict) and data.get("conflicts"):
            ctx.emit(data)
            for c in data["conflicts"]:
                later = ", ".join(f"#{x['id']} {x['label']}" for x in c.get("later", []))
                ctx.say(
                    f"  {c['what']}: {c['reason']}" + (f" (undo {later} first)" if later else "")
                )
        raise ApiError(status, _detail(data), "POST", path)
    ctx.emit(data)
    if ctx.dry_run:
        ctx.say(
            f"would undo #{args.id} {data['label']}: remove {data['removed']}, put back "
            f"{data['put_back']}, change back {data['changed_back']} row(s)"
        )
    else:
        ctx.say(f"#{data['change']} {data['label']} (undone: #{data['undoes']})")
    return EXIT_OK


def _maybe_json(payload: bytes) -> object:
    try:
        return json.loads(payload)
    except json.JSONDecodeError:
        return payload.decode("utf-8", errors="replace")


def cmd_restore(ctx: Ctx, args) -> int:
    path = Path(args.file)
    try:
        snapshot = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise Fail(f"cannot read {path}: {exc}", EXIT_USAGE) from exc
    except json.JSONDecodeError as exc:
        raise Fail(f"{path} is not JSON: {exc}", EXIT_USAGE) from exc
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("entries"), list):
        raise Fail(f"{path} is not a Kronos backup (no entries list)", EXIT_USAGE)
    summary = {
        "path": str(path),
        "version": snapshot.get("version"),
        "entries": len(snapshot["entries"]),
        "plans": len(snapshot.get("plans") or []),
        "settings": snapshot.get("settings") is not None,
    }
    if ctx.dry_run:
        show_request(
            ctx,
            "POST",
            "/api/restore",
            {
                "version": summary["version"],
                "entries": f"<{summary['entries']} entries>",
                "plans": f"<{summary['plans']} drafts>",
                "settings": "<settings>" if summary["settings"] else None,
            },
        )
        ctx.emit({"dry_run": True, **summary})
        ctx.say(
            f"would restore {summary['entries']} entries, {summary['plans']} drafts"
            f"{' and the settings' if summary['settings'] else ''} from {path} "
            f"(backup version {summary['version']}) onto {ctx.target} — wiping it first"
        )
        return EXIT_OK
    if not args.yes:
        raise Fail(
            f"restore wipes {ctx.target} before loading {path}; add --yes to confirm "
            "(or --dry-run to look first)",
            EXIT_USAGE,
        )
    ctx.guard_write(always=True)
    result = ctx.api.post("/api/restore", snapshot)
    ctx.emit({**summary, **result})
    ctx.say(
        f"restored {result.get('restored_entries', summary['entries'])} entries "
        f"onto {ctx.target} from {path}"
    )
    # A restore signs every browser out and revokes every CLI token, this one included.
    closed, revoked = result.get("closed_sessions", 0), result.get("revoked_tokens", 0)
    if closed or revoked:
        ctx.say(
            f"signed out {closed} browser session(s) and revoked {revoked} CLI token(s), "
            f"{token_var(ctx.target)} included: make a new token in Settings → Security "
            "before the next command"
        )
    return EXIT_OK


# --------------------------------------------------------------------------
# tasks and their time
# --------------------------------------------------------------------------


def parse_moment(raw: str, today: date | None = None) -> str:
    """``20:28`` (today) or ``2026-12-02T20:28`` / ``2026-12-02 20:28`` → ``2026-12-02T20:28``."""
    text = raw.strip()
    if re.fullmatch(r"\d{1,2}:\d{2}", text):
        return f"{(today or date.today()).isoformat()}T{parse_hhmm(text)}"
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})[T ](\d{1,2}:\d{2})", text)
    if not m:
        raise Fail(f"expected a moment like 20:28 or 2026-12-02T20:28, got {raw!r}", EXIT_USAGE)
    return f"{parse_date(m.group(1)).isoformat()}T{parse_hhmm(m.group(2))}"


def fmt_minutes(minutes: int | None) -> str:
    if minutes is None:
        return "-"
    return f"{minutes // 60}:{minutes % 60:02d}"


def find_task(ctx: Ctx, name: str, project: str | None = None) -> dict:
    """The task called ``name`` (any case), within ``project`` when two projects have one."""
    wanted = name.strip().casefold()
    found = [
        t
        for t in ctx.api.get("/api/freelance/tasks?state=all")
        if t["name"].casefold() == wanted
        and (project is None or t["project_name"].casefold() == project.strip().casefold())
    ]
    if not found:
        raise Fail(f"no task named {name!r}" + (f" in project {project!r}" if project else ""))
    if len(found) > 1:
        where = ", ".join(repr(t["project_name"]) for t in found)
        raise Fail(f"{name!r} is a task of several projects ({where}); add --project", EXIT_USAGE)
    return found[0]


def find_project(ctx: Ctx, name: str, source: str | None = None) -> dict:
    wanted = name.strip().casefold()
    found = [
        p
        for p in ctx.api.get("/api/freelance/projects")
        if p["name"].casefold() == wanted
        and (source is None or p["source_name"].casefold() == source.strip().casefold())
    ]
    if not found:
        raise Fail(f"no project named {name!r}" + (f" under source {source!r}" if source else ""))
    if len(found) > 1:
        where = ", ".join(repr(p["source_name"]) for p in found)
        raise Fail(f"{name!r} is a project of several sources ({where}); add --source", EXIT_USAGE)
    return found[0]


def block_tasks(item: dict) -> str:
    """The tasks of a block, as ``task A + task B``: its first task, then the ones it is shared
    with (``also``). Empty when it has no task."""
    names = ([item["task_name"]] if item.get("task_name") else []) + [
        a["task_name"] for a in item.get("also") or []
    ]
    return " + ".join(names)


def range_text(t: dict) -> str:
    """The range of a task as its lines say it: ``from 2026-12-02 19:07``, and once it was
    submitted ``from 2026-12-02 19:07 to 2026-12-04 17:30``."""
    text = f"from {t['started_at'][:10]} {t['started_at'][11:16]}"
    if t.get("submitted_at"):
        text += f" to {t['submitted_at'][:10]} {t['submitted_at'][11:16]}"
    return text


def task_line(t: dict) -> str:
    left = ""
    if t["left_to_min"]:
        left = f" · {fmt_minutes(t['left_to_min'])} to the minimum"
    elif t["left_to_target"]:
        left = f" · {fmt_minutes(t['left_to_target'])} to the target"
    elif t["left_to_target"] == 0:
        left = " · target reached"
    elif t["left_to_min"] == 0:
        left = " · minimum reached"
    return (
        f"{t['name']}  [{t['state'].replace('_', ' ')}]  task {fmt_minutes(t['task_minutes'])}"
        f" (mine {fmt_minutes(t['my_minutes'])}, machine {fmt_minutes(t['machine_minutes'])})"
        f" · {range_text(t)}"
        f"{left}" + planned_text(t) + pay_text(t.get("pay"))
    )


def planned_text(t: dict) -> str:
    """What is still ahead of now on a task, apart from what counts: ``· planned mine 2:00,
    machine 1:30`` (nothing when no time is ahead)."""
    parts = []
    if t.get("planned_my_minutes"):
        parts.append(f"mine {fmt_minutes(t['planned_my_minutes'])}")
    if t.get("planned_machine_minutes"):
        parts.append(f"machine {fmt_minutes(t['planned_machine_minutes'])}")
    return f" · planned {', '.join(parts)}" if parts else ""


def fmt_amount(x: float) -> str:
    """An amount of the source's currency: two decimals, more only for what a coin keeps."""
    text = f"{x:.8f}".rstrip("0")
    whole, _, frac = text.partition(".")
    return f"{whole}.{frac.ljust(2, '0')}"


def pay_text(pay: dict | None) -> str:
    """What a task has earned, as its line ends: only when its rule pays per task, and nothing
    for a task that has earned nothing and awaits nothing."""
    if not pay or not pay["per_task"]:
        return ""
    if pay["unpaid_reason"]:
        return f" · unpaid: {pay['unpaid_reason']}"
    parts = []
    if pay["earned"] or pay["pending"]:
        parts.append(f"earned {fmt_amount(pay['earned'])} {pay['currency']}")
    if pay["pending"]:
        parts.append(f"{fmt_amount(pay['pending'])} on acceptance")
    return f" · {', '.join(parts)}" if parts else ""


def log_table(rows: list[dict]) -> str:
    """A task's log as a Markdown table: one line per span, oldest first. A span ahead of now
    says ``planned`` after who it is, and one that straddles now says how much of it counts."""
    lines = [
        "| Day | Start | End | Who | Minutes | Note |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        start = r["start"][11:16] if r["start"] else ""
        end = r["end"][11:16] if r["end"] else ""
        if r["end"] and r["start"] and r["end"][:10] != r["start"][:10]:
            end = f"{r['end'][:10]} {end}"
        note = r["label"] or ""
        if r.get("also"):  # a block shared with other tasks names them all
            note = block_tasks(r) + (f" · {note}" if note else "")
        who = f"{r['kind']} planned" if r.get("planned") else r["kind"]
        minutes = str(r["minutes"])
        if not r.get("planned") and r.get("counted_minutes", r["minutes"]) < r["minutes"]:
            minutes += f" ({r['counted_minutes']} so far)"
        lines.append(f"| {r['date']} | {start} | {end} | {who} | {minutes} | {note} |")
    return "\n".join(lines)


def cmd_task_list(ctx: Ctx, args) -> int:
    state = "all" if getattr(args, "all", False) else "active"
    tasks = ctx.api.get(f"/api/freelance/tasks?state={state}")
    ctx.emit({"tasks": tasks})
    if not tasks:
        ctx.say("no tasks")
    project = None
    for t in tasks:
        if t["project_name"] != project:
            project = t["project_name"]
            ctx.say(f"{t['source_name']} / {project}")
        ctx.say(f"  {task_line(t)}")
    return EXIT_OK


def cmd_task_show(ctx: Ctx, args) -> int:
    t = find_task(ctx, args.name, args.project)
    rows = ctx.api.get(f"/api/freelance/tasks/{t['id']}/log")
    ctx.emit({"task": t, "log": rows})
    ctx.say(task_line(t))
    ctx.say(log_table(rows))
    return EXIT_OK


def cmd_task_log(ctx: Ctx, args) -> int:
    t = find_task(ctx, args.name, args.project)
    rows = ctx.api.get(f"/api/freelance/tasks/{t['id']}/log")
    ctx.emit({"task": t["name"], "log": rows})
    ctx.say(log_table(rows))
    return EXIT_OK


def _write(
    ctx: Ctx, method: str, path: str, body: dict | None, action: str, *, adds: bool = False
) -> object | None:
    """One write of the task commands: printed and not sent under --dry-run. ``adds`` says the
    write only creates something new, so on PROD it may lean on a backup taken minutes ago; a
    write that changes, closes or deletes what is stored takes its own."""
    if ctx.dry_run:
        show_request(ctx, method, path, body)
        ctx.emit(
            {
                "dry_run": True,
                "action": action,
                "request": {"method": method, "path": path, "body": body},
            }
        )
        return None
    ctx.guard_write(reuse=adds)
    return ctx.api.call(method, path, body if body is not None else {})


def cmd_task_new(ctx: Ctx, args) -> int:
    project = find_project(ctx, args.project, args.source)
    body = {"project_id": project["id"], "name": args.name}
    if args.start:
        body["started_at"] = parse_moment(args.start)
    t = _write(ctx, "POST", "/api/freelance/tasks", body, "task new", adds=True)
    if t is not None:
        ctx.emit({"action": "task new", "task": t})
        ctx.say(f"new task  {project['name']} / {t['name']} · {range_text(t)}")
    return EXIT_OK


def cmd_task_start(ctx: Ctx, args) -> int:
    body = {"started_at": parse_moment(args.at)}
    t = find_task(ctx, args.name, args.project)
    out = _write(ctx, "PUT", f"/api/freelance/tasks/{t['id']}", body, "task start")
    if out is not None:
        ctx.emit({"action": "task start", "task": out})
        ctx.say(f"start     {task_line(out)}")
    return EXIT_OK


GONE = {
    "here": "write the block with `task span add NAME --from T --to T`",
    "leave": "write the block with `task span add NAME --from T --to T`",
    "machine": "write the span with `task span add NAME --machine --from T --to T`",
}


def cmd_task_gone(ctx: Ctx, args) -> int:
    """What the live commands of before answer: nothing runs now, time is written as a block or a
    span that has its start and its end. One line, exit 2, and nothing is sent."""
    raise Fail(f"`task {args.task_command}` is gone: {GONE[args.task_command]}", EXIT_USAGE)


def cmd_task_submit(ctx: Ctx, args) -> int:
    if args.at and args.on:
        raise Fail("give --at or --on, not both", EXIT_USAGE)
    body = {}
    if args.at:
        body["at"] = parse_moment(args.at)
    elif args.on:
        body["on"] = parse_date(args.on).isoformat()
    t = find_task(ctx, args.name, args.project)
    out = _write(ctx, "POST", f"/api/freelance/tasks/{t['id']}/submit", body, "task submit")
    if out is not None:
        ctx.emit({"action": "task submit", "task": out})
        ctx.say(f"submitted {task_line(out)}")
        if out["under_minimum"]:
            ctx.say(f"warning   under the minimum of {out['min_hours']:g} h")
    return EXIT_OK


def cmd_task_verdict(ctx: Ctx, args) -> int:
    t = find_task(ctx, args.name, args.project)
    body = {"verdict": args.verdict}
    if args.on:
        body["on"] = parse_date(args.on).isoformat()
    out = _write(ctx, "POST", f"/api/freelance/tasks/{t['id']}/verdict", body, "task verdict")
    if out is not None:
        ctx.emit({"action": "task verdict", "task": out})
        ctx.say(f"verdict   {task_line(out)}")
    return EXIT_OK


def cmd_task_reopen(ctx: Ctx, args) -> int:
    t = find_task(ctx, args.name, args.project)
    out = _write(ctx, "POST", f"/api/freelance/tasks/{t['id']}/reopen", None, "task reopen")
    if out is not None:
        ctx.emit({"action": "task reopen", "task": out})
        ctx.say(f"reopened  {task_line(out)}")
    return EXIT_OK


# ---------- spans of the past: write, correct, read back ----------------------------------


def split_days(start: str, end: str) -> list[tuple[str, str, str]]:
    """``2026-12-02T23:10`` to ``2026-12-03T00:40`` as the blocks a day can hold:
    ``[("2026-12-02", "23:10", "23:59"), ("2026-12-03", "00:00", "00:40")]``. A block ends at
    23:59 at the latest, so the minute of midnight is lost."""
    a, b = datetime.fromisoformat(start), datetime.fromisoformat(end)
    if b <= a:
        raise Fail(f"--to ({end}) must be after --from ({start})", EXIT_USAGE)
    out = []
    day = a.date()
    while day <= b.date():
        lo = a.strftime("%H:%M") if day == a.date() else "00:00"
        hi = b.strftime("%H:%M") if day == b.date() else "23:59"
        if lo < hi:
            out.append((day.isoformat(), lo, hi))
        day += timedelta(days=1)
    if not out:
        raise Fail(f"{start} to {end} leaves no minute to keep (a block ends at 23:59)", EXIT_USAGE)
    return out


def span_ref(raw: str) -> tuple[str, int]:
    """``b12`` (a block of mine) or ``m7`` (a machine span), as ``task day`` prints them."""
    m = re.fullmatch(r"([bm])(\d+)", raw.strip().lower())
    if not m:
        raise Fail(f"expected a span id like b12 or m7, got {raw!r}", EXIT_USAGE)
    return m.group(1), int(m.group(2))


def _block_body(b: dict) -> dict:
    """The body that writes a block back as it is (PUT wants the whole block)."""
    body = {"date": b["date"], "source_id": b["source_id"], "notes": b["notes"]}
    if b["start_time"] and b["end_time"]:
        body.update(start_time=b["start_time"], end_time=b["end_time"])
    else:
        body["hours"] = b["minutes"] / 60
    return body


def _machine_span(ctx: Ctx, span_id: int) -> tuple[dict, dict]:
    for t in ctx.api.get("/api/freelance/tasks?state=all"):
        for m in t["machine_spans"]:
            if m["id"] == span_id:
                return t, m
    raise Fail(f"no machine span m{span_id}")


def _span_body(m: dict) -> dict:
    """The body that writes a machine span back as it is (PUT wants the whole span)."""
    return {"started_at": m["started_at"][:16], "ended_at": m["ended_at"][:16], "label": m["label"]}


def _when(moment: str) -> str:
    return moment[:16].replace("T", " ")


def span_line(sp: dict) -> str:
    """One span as ``task day`` lists it."""
    start = sp["start"][11:16] if sp["start"] else "     "
    end = sp["end"][11:16] if sp["end"] else "     "
    if sp["end"] and sp["start"] and sp["end"][:10] != sp["start"][:10]:
        end = f"{sp['end'][:10]} {end}"
    if sp["start"] and sp["start"][:10] != sp["date"]:
        start = f"{sp['start'][:10]} {start}"
    who = "machine" if sp["kind"] == "machine" else "me"
    task = block_tasks(sp) or sp["task_name"] or "(no task)"
    note = sp["label"] or sp["notes"] or ""
    ahead = ""
    if sp["planned"]:
        ahead = "  planned"
    elif sp["counted_minutes"] < sp["minutes"]:  # it straddles now: only the part behind counts
        ahead = f"  {fmt_minutes(sp['counted_minutes'])} so far"
    return (
        f"{sp['id']:>5}  {start}-{end}  {who:<7}  {fmt_minutes(sp['minutes']):>5}{ahead}  "
        f"{sp['source_name']} / {task}" + (f"  · {note}" if note else "")
    )


def span_totals(
    spans: list[dict],
    earned: dict[str, dict] | None = None,
    projects: dict[int, str] | None = None,
) -> dict:
    """What a list of spans adds up to: my clock per source, and per task my minutes and its
    machine's. Only the part of each span up to now counts (``counted_minutes``); what is ahead
    of now is added apart, as ``planned`` (per source for my clock, per task for ``planned_mine``
    and ``planned_machine``). A block shared by several tasks counts once in my clock and whole
    for each of its tasks (``projects`` says the project of each task id; without it the others
    are taken to be in the first task's project). A machine span counts whole, even the part
    outside the days asked for. ``earned`` (``events_earned``) adds the money of a task paid per
    task, as ``earned`` and ``currency``; a task with money and no span in the range still has
    its entry."""
    clock: dict[str, int] = {}
    planned: dict[str, int] = {}
    tasks: dict[str, dict] = {}
    for sp in spans:
        ahead = sp["minutes"] - sp["counted_minutes"]
        if sp["kind"] == "me":
            clock[sp["source_name"]] = clock.get(sp["source_name"], 0) + sp["counted_minutes"]
            if ahead:
                planned[sp["source_name"]] = planned.get(sp["source_name"], 0) + ahead
        if sp["task_name"] is None:
            continue
        on = [(sp["project_name"], sp["task_name"])] + [
            ((projects or {}).get(a["task_id"], sp["project_name"]), a["task_name"])
            for a in sp.get("also") or []
        ]
        who = "mine" if sp["kind"] == "me" else "machine"
        for project, name in on:
            t = tasks.setdefault(
                f"{project} / {name}",
                {"mine": 0, "machine": 0, "planned_mine": 0, "planned_machine": 0},
            )
            t[who] += sp["counted_minutes"]
            t[f"planned_{who}"] += ahead
    for key, money in (earned or {}).items():
        t = tasks.setdefault(
            key, {"mine": 0, "machine": 0, "planned_mine": 0, "planned_machine": 0}
        )
        t["earned"] = money["earned"]
        t["currency"] = money["currency"]
    return {"clock": clock, "planned": planned, "tasks": tasks}


def events_earned(tasks: list[dict], first: date, last: date) -> dict[str, dict]:
    """The money of the events dated in [first, last], per ``project / task``, for the tasks
    whose rule pays per task."""
    out: dict[str, dict] = {}
    lo, hi = first.isoformat(), last.isoformat()
    for t in tasks:
        pay = t["pay"]
        if not pay["per_task"]:
            continue
        got = sum(e["amount"] for e in pay["events"] if lo <= e["date"] <= hi)
        if got or any(lo <= e["date"] <= hi for e in pay["events"]):
            out[f"{t['project_name']} / {t['name']}"] = {
                "earned": round(got, 8),
                "currency": pay["currency"],
            }
    return out


def planned_clock(totals: dict, source: str) -> str:
    """``, planned 2:00`` after a source's clock when time of mine is ahead of now on it."""
    ahead = totals["planned"].get(source)
    return f", planned {fmt_minutes(ahead)}" if ahead else ""


def _show_spans(ctx: Ctx, first: date, last: date) -> int:
    q = urllib.parse.urlencode({"from": first.isoformat(), "to": last.isoformat()})
    spans = ctx.api.get(f"/api/freelance/spans?{q}")
    typed = ctx.api.get(f"/api/freelance/client-timer?{q}")
    all_tasks = ctx.api.get("/api/freelance/tasks?state=all")
    money = events_earned(all_tasks, first, last)
    projects = {t["id"]: t["project_name"] for t in all_tasks}
    totals = span_totals(spans, money, projects)
    ctx.emit(
        {
            "from": first.isoformat(),
            "to": last.isoformat(),
            "spans": spans,
            "totals": totals,
            "client_timer": typed,
        }
    )
    if not spans:
        ctx.say(f"no spans from {first.isoformat()} to {last.isoformat()}")
    day = None
    for sp in spans:
        if sp["date"] != day:
            day = sp["date"]
            of_day = span_totals([x for x in spans if x["date"] == day], None, projects)
            mine = sum(of_day["clock"].values())
            ahead = sum(of_day["planned"].values())
            split = "".join(
                f" · {name.split(' / ', 1)[1]} mine {fmt_minutes(t['mine'])}"
                f" machine {fmt_minutes(t['machine'])}"
                for name, t in of_day["tasks"].items()
            )
            planned = f" · planned {fmt_minutes(ahead)}" if ahead else ""
            ctx.say(f"{day}  my clock {fmt_minutes(mine)}{planned}{split}")
        ctx.say(f"  {span_line(sp)}")
    for source, minutes in totals["clock"].items():
        ctx.say(f"my clock   {source}  {fmt_minutes(minutes)}" + planned_clock(totals, source))
    for name, t in totals["tasks"].items():
        got = f", earned {fmt_amount(t['earned'])} {t['currency']}" if "earned" in t else ""
        ahead = [
            f"{who} {fmt_minutes(t['planned_' + who])}"
            for who in ("mine", "machine")
            if t["planned_" + who]
        ]
        later = f", planned {', '.join(ahead)}" if ahead else ""
        ctx.say(
            f"task       {name}  mine {fmt_minutes(t['mine'])}, "
            f"machine {fmt_minutes(t['machine'])}{later}{got}"
        )
    for c in typed:
        ctx.say(
            f"client timer  {c['date']}  {c['source_name']}  typed {fmt_minutes(c['minutes'])}, "
            f"mine {fmt_minutes(c['my_minutes'])}, gap {c['gap']:+d} min"
        )
    return EXIT_OK


def cmd_task_day(ctx: Ctx, args) -> int:
    day = parse_date(args.date) if args.date else date.today()
    return _show_spans(ctx, day, day)


def cmd_task_week(ctx: Ctx, args) -> int:
    day = parse_date(args.date) if args.date else date.today()
    monday = day - timedelta(days=day.weekday())
    return _show_spans(ctx, monday, monday + timedelta(days=6))


def cmd_task_span(ctx: Ctx, args) -> int:
    return {
        "add": _span_add,
        "move": _span_move,
        "rm": _span_rm,
        "split": _span_split,
        "kind": _span_kind,
    }[args.what](ctx, args)


def _ahead(item: dict) -> str:
    """`` · planned`` for a block or a span that starts at or after now, and what part of one that
    straddles now has counted: said after the line of what was written."""
    if item.get("planned"):
        return " · planned"
    if item["counted_minutes"] < item["minutes"]:
        return f" · {fmt_minutes(item['counted_minutes'])} of it so far"
    return ""


def _merged_line(ctx: Ctx, out: dict) -> None:
    """Say which machine spans of the same task a write swallowed because they overlapped it."""
    if out.get("merged"):
        names = ", ".join(f"m{i}" for i in out["merged"])
        ctx.say(f"merged    {names} into m{out['id']}")


def _span_add(ctx: Ctx, args) -> int:
    t = find_task(ctx, args.ref, args.project)
    if args.machine:
        if not (args.start and args.end):
            raise Fail("a machine span needs --from and --to", EXIT_USAGE)
        if args.hours is not None or args.note or args.share:
            raise Fail("--hours, --note and --share are for a span of mine", EXIT_USAGE)
        body = {
            "started_at": parse_moment(args.start),
            "ended_at": parse_moment(args.end),
            "label": args.label,
        }
        out = _write(
            ctx,
            "POST",
            f"/api/freelance/tasks/{t['id']}/machine-spans",
            body,
            "task span add",
            adds=not _overlaps_a_span(t, body),
        )
        if out is not None:
            ctx.emit({"action": "task span add", "span": out})
            ctx.say(
                f"added     m{out['id']} · {t['name']} · machine"
                f" from {_when(out['started_at'])} to {_when(out['ended_at'])}{_ahead(out)}"
            )
            _merged_line(ctx, out)
        return EXIT_OK
    if args.label:
        raise Fail("--label is for a machine span (--machine)", EXIT_USAGE)
    if args.share and args.hours is not None:
        raise Fail("--share goes with --from and --to, not --hours", EXIT_USAGE)
    if args.hours is not None:
        if args.start or args.end or not args.on:
            raise Fail("--hours goes with --on DATE and without --from / --to", EXIT_USAGE)
        body = {
            "date": parse_date(args.on).isoformat(),
            "hours": args.hours,
            "source_id": t["source_id"],
            "task_id": t["id"],
            "notes": args.note,
        }
        out = _write(ctx, "POST", "/api/freelance/blocks", body, "task span add", adds=True)
        if out is not None:
            ctx.emit({"action": "task span add", "blocks": [out]})
            ctx.say(
                f"added     b{out['id']} · {t['name']} · {out['date']} no times"
                f" · {fmt_minutes(out['minutes'])}{_ahead(out)}"
            )
        return EXIT_OK
    if not (args.start and args.end):
        raise Fail("give --from and --to, or --hours with --on", EXIT_USAGE)
    start, end = parse_moment(args.start), parse_moment(args.end)
    split_days(start, end)  # a span that leaves no minute to keep is a usage error
    body = {"start": start, "end": end, "share": bool(args.share), "notes": args.note}
    path = f"/api/freelance/tasks/{t['id']}/my-time"
    if ctx.dry_run:
        _write(ctx, "POST", path, body, "task span add")
        return EXIT_OK
    ctx.guard_write(reuse=not args.share)  # sharing changes blocks that are there; adding does not
    try:
        out = ctx.api.call("POST", path, body)
    except ApiError as exc:
        raise Fail(f"nothing was written: {exc.detail}") from exc
    for b in out:
        times = f"{b['start_time']}-{b['end_time']}"
        what = f"{b['date']} {times}"
        if b["action"] == "kept":
            ctx.say(f"kept      b{b['id']} · {t['name']} · {what} · already there")
            continue
        if b["action"] == "added":
            ctx.say(
                f"added     b{b['id']} · {t['name']} · {what} · {fmt_minutes(b['minutes'])}"
                f"{_ahead(b)}"
            )
            continue
        others = [n for n in block_tasks(b).split(" + ") if n and n != t["name"]]
        if others:
            ctx.say(
                f"shared    b{b['id']} · {t['name']} · {what} · {fmt_minutes(b['minutes'])}"
                f" · with {' + '.join(others)}{_ahead(b)}"
            )
        else:
            ctx.say(
                f"adopted   b{b['id']} · {t['name']} · {what} · {fmt_minutes(b['minutes'])}"
                f"{_ahead(b)}"
            )
        for c in b["cut"]:
            ctx.say(f"cut       b{b['id']} · {c['start_time']}-{c['end_time']} stays as b{c['id']}")
    ctx.emit({"action": "task span add", "blocks": out})
    return EXIT_OK


def _overlaps_a_span(t: dict, body: dict) -> bool:
    """Whether a machine span about to be written overlaps one the task already has: then the
    write changes what is stored (it swallows it), so on PROD it takes its own backup."""
    start, end = body["started_at"], body["ended_at"]
    return any(
        m["started_at"][:16] < end and start < m["ended_at"][:16] for m in t["machine_spans"]
    )


def _span_move(ctx: Ctx, args) -> int:
    kind, ident = span_ref(args.ref)
    if not (args.start or args.end):
        raise Fail("give --from, --to or both", EXIT_USAGE)
    if kind == "b":
        b = ctx.api.get(f"/api/freelance/blocks/{ident}")
        if not (b["start_time"] and b["end_time"]):
            raise Fail(f"b{ident} was entered as hours and has no times to move")
        start = parse_moment(args.start, date.fromisoformat(b["date"])) if args.start else None
        end = parse_moment(args.end, date.fromisoformat(b["date"])) if args.end else None
        day = (start or end)[:10]
        if start and end and start[:10] != end[:10]:
            raise Fail("a block stays within one day; add a second span for the next", EXIT_USAGE)
        body = _block_body(b)
        body.update(
            date=day,
            start_time=start[11:] if start else b["start_time"],
            end_time=end[11:] if end else b["end_time"],
        )
        out = _write(ctx, "PUT", f"/api/freelance/blocks/{ident}", body, "task span move")
        if out is not None:
            ctx.emit({"action": "task span move", "block": out})
            ctx.say(
                f"moved     b{ident} · {out['date']} {out['start_time']}-{out['end_time']}"
                f" · {fmt_minutes(out['minutes'])}{_ahead(out)}"
            )
        return EXIT_OK
    _task, m = _machine_span(ctx, ident)
    body = _span_body(m)
    if args.start:
        body["started_at"] = parse_moment(args.start, date.fromisoformat(m["started_at"][:10]))
    if args.end:
        body["ended_at"] = parse_moment(args.end, date.fromisoformat(m["ended_at"][:10]))
    out = _write(ctx, "PUT", f"/api/freelance/machine-spans/{ident}", body, "task span move")
    if out is not None:
        ctx.emit({"action": "task span move", "span": out})
        ctx.say(
            f"moved     m{ident} · from {_when(out['started_at'])} to {_when(out['ended_at'])}"
            f"{_ahead(out)}"
        )
        _merged_line(ctx, out)
    return EXIT_OK


def _span_rm(ctx: Ctx, args) -> int:
    kind, ident = span_ref(args.ref)
    path = f"/api/freelance/{'blocks' if kind == 'b' else 'machine-spans'}/{ident}"
    if kind == "b":
        ctx.api.get(path)  # a 404 before the backup, not after
    else:
        _machine_span(ctx, ident)
    if ctx.dry_run:
        _write(ctx, "DELETE", path, None, "task span rm")
        return EXIT_OK
    ctx.guard_write()
    ctx.api.call("DELETE", path)
    ctx.emit({"action": "task span rm", "id": f"{kind}{ident}"})
    ctx.say(f"removed   {kind}{ident}")
    return EXIT_OK


def _span_split(ctx: Ctx, args) -> int:
    """Cut a span in two at --at (its middle, to 5 minutes, when left out)."""
    raw = args.ref.strip()
    if args.machine and raw.isdigit():
        raw = f"m{raw}"
    kind, ident = span_ref(raw)
    if args.machine and kind != "m":
        raise Fail("--machine goes with a machine span (m7), not a block", EXIT_USAGE)
    if args.start or args.end:
        raise Fail("split takes --at, not --from or --to", EXIT_USAGE)
    if kind == "b":
        b = ctx.api.get(f"/api/freelance/blocks/{ident}")  # a 404 before the backup, not after
        anchor = date.fromisoformat(b["date"])
        path = f"/api/freelance/blocks/{ident}/split"
    else:
        _task, m = _machine_span(ctx, ident)
        anchor = date.fromisoformat(m["started_at"][:10])
        path = f"/api/freelance/machine-spans/{ident}/split"
    body = {"at": parse_moment(args.at, anchor)} if args.at else {}
    halves = _write(ctx, "POST", path, body, "task span split")
    if halves is None:
        return EXIT_OK
    ctx.emit({"action": "task span split", "spans": halves})
    for half in halves:
        if kind == "b":
            ctx.say(
                f"split     b{half['id']} · {half['date']} {half['start_time']}-{half['end_time']}"
                f" · {fmt_minutes(half['minutes'])}{_ahead(half)}"
            )
        else:
            ctx.say(
                f"split     m{half['id']} · from {_when(half['started_at'])} "
                f"to {_when(half['ended_at'])} · {fmt_minutes(half['minutes'])}{_ahead(half)}"
            )
    return EXIT_OK


def _span_kind(ctx: Ctx, args) -> int:
    """Make a span of mine a machine's (``b12 machine``) or a machine's one mine (``m7 you``): the
    same times, the same task, one transaction. A shared block goes to one task (--task, the first
    one without it) and stays on the others."""
    kind, ident = span_ref(args.ref)
    if args.becomes not in ("you", "machine"):
        raise Fail("give who it becomes: `you` or `machine`", EXIT_USAGE)
    if (kind, args.becomes) in (("b", "you"), ("m", "machine")):
        owner = "mine" if kind == "b" else "the machine's"
        ctx.say(f"{kind}{ident} is {owner} already")
        ctx.emit({"action": "task span kind", "id": f"{kind}{ident}", "changed": False})
        return EXIT_OK
    if kind == "b":
        ctx.api.get(f"/api/freelance/blocks/{ident}")  # a 404 before the backup
        body: dict = {}
        if args.task:
            body["task_id"] = find_task(ctx, args.task, args.project)["id"]
        out = _write(
            ctx, "POST", f"/api/freelance/blocks/{ident}/to-machine", body, "task span kind"
        )
        if out is None:
            return EXIT_OK
        ctx.emit({"action": "task span kind", **out})
        span = out["span"]
        ctx.say(
            f"kind      b{ident} → m{span['id']} · machine from {_when(span['started_at'])}"
            f" to {_when(span['ended_at'])}{_ahead(span)}"
        )
        _merged_line(ctx, span)
        if out["block"] is not None:
            ctx.say(f"stays     b{ident} · {block_tasks(out['block'])}")
        return EXIT_OK
    _machine_span(ctx, ident)  # a 404 before the backup
    blocks = _write(
        ctx, "POST", f"/api/freelance/machine-spans/{ident}/to-mine", {}, "task span kind"
    )
    if blocks is None:
        return EXIT_OK
    ctx.emit({"action": "task span kind", "blocks": blocks})
    for b in blocks:
        ctx.say(
            f"kind      m{ident} → b{b['id']} · {b['date']} {b['start_time']}-{b['end_time']}"
            f" · {fmt_minutes(b['minutes'])}{_ahead(b)}"
        )
    return EXIT_OK


def _what_goes_with(t: dict) -> dict:
    """What deleting task ``t`` takes with it, from its own read: the blocks that are only its
    own, the machine spans, and the blocks shared with other tasks, which stay on them."""
    own, shared = [], []
    for b in t["blocks"]:
        if b.get("also") or b["task_name"] != t["name"]:
            shared.append(b)
        else:
            own.append(b)
    return {
        "blocks": len(own),
        "block_minutes": sum(b["minutes"] for b in own),
        "machine_spans": len(t["machine_spans"]),
        "shared_blocks_kept": len(shared),
    }


def _plural(n: int, one: str) -> str:
    return f"{n} {one}" + ("" if n == 1 else "s")


def _goes_text(what: dict) -> str:
    parts = [
        f"{_plural(what['blocks'], 'block')} ({fmt_minutes(what['block_minutes'])})",
        _plural(what["machine_spans"], "machine span"),
    ]
    text = ", ".join(parts)
    if what["shared_blocks_kept"]:
        kept = what["shared_blocks_kept"]
        verb = "stays" if kept == 1 else "stay"
        text += f"; {_plural(kept, 'shared block')} {verb} on the other tasks"
    return text


def cmd_task_rm(ctx: Ctx, args) -> int:
    """Delete a task with the time on it. My blocks that are only its own and its machine spans
    go; a block shared with other tasks stays on them."""
    t = find_task(ctx, args.name, args.project)
    what = _what_goes_with(t)
    path = f"/api/freelance/tasks/{t['id']}?with_time=true"
    if ctx.dry_run:
        show_request(ctx, "DELETE", path, None)
        ctx.say(f"would remove  {t['name']} with {_goes_text(what)}")
        ctx.emit(
            {
                "dry_run": True,
                "action": "task rm",
                "request": {"method": "DELETE", "path": path, "body": None},
                "task": t["name"],
                "removes": what,
            }
        )
        return EXIT_OK
    ctx.guard_write()  # it deletes: always its own backup on prod
    ctx.api.call("DELETE", path)
    ctx.emit({"action": "task rm", "task": t["name"], "removed": what})
    ctx.say(f"removed   task {t['name']} with {_goes_text(what)}")
    return EXIT_OK


def cmd_task_adopt(ctx: Ctx, args) -> int:
    kind, ident = span_ref(args.id)
    if kind != "b":
        raise Fail(
            "only a block of mine is adopted; a machine span always has its task", EXIT_USAGE
        )
    if args.also and (args.off or not args.name):
        raise Fail("--also goes with the task that joins the block, and not with --off", EXIT_USAGE)
    if not args.off and not args.name:
        raise Fail(
            "give the task that takes the block, or --off to take it off its task", EXIT_USAGE
        )
    if args.off and args.name:
        # --off NAME: only that task leaves the block
        task = find_task(ctx, args.name, args.project)
        ctx.api.get(f"/api/freelance/blocks/{ident}")  # a 404 before the backup, not after
        out = _write(
            ctx, "DELETE", f"/api/freelance/blocks/{ident}/tasks/{task['id']}", None, "task adopt"
        )
    elif args.also:
        task = find_task(ctx, args.name, args.project)
        ctx.api.get(f"/api/freelance/blocks/{ident}")
        out = _write(
            ctx, "POST", f"/api/freelance/blocks/{ident}/tasks/{task['id']}", None, "task adopt"
        )
    else:
        b = ctx.api.get(f"/api/freelance/blocks/{ident}")
        body = _block_body(b)
        body["task_id"] = None if args.off else find_task(ctx, args.name, args.project)["id"]
        out = _write(ctx, "PUT", f"/api/freelance/blocks/{ident}", body, "task adopt")
    if out is not None:
        ctx.emit({"action": "task adopt", "block": out})
        ctx.say(f"adopted   b{ident} · {out['date']} · {block_tasks(out) or 'no task'}")
    return EXIT_OK


def cmd_task_client(ctx: Ctx, args) -> int:
    raw = args.total.strip().lower()
    if raw in ("none", "-"):
        minutes = None
    else:
        m = re.fullmatch(r"(\d{1,2}):([0-5]\d)", raw)
        if not m:
            raise Fail(
                f"expected the client timer's total as h:mm or none, got {args.total!r}", EXIT_USAGE
            )
        minutes = int(m.group(1)) * 60 + int(m.group(2))
    sources = ctx.api.get("/api/freelance/sources")
    if args.source:
        sources = [x for x in sources if x["name"].casefold() == args.source.strip().casefold()]
        if not sources:
            raise Fail(f"no income source named {args.source!r}")
    else:
        with_projects = {p["source_id"] for p in ctx.api.get("/api/freelance/projects")}
        sources = [x for x in sources if x["id"] in with_projects]
        if len(sources) != 1:
            raise Fail(
                "several income sources have projects (or none has); add --source", EXIT_USAGE
            )
    body = {
        "source_id": sources[0]["id"],
        "date": parse_date(args.date).isoformat(),
        "minutes": minutes,
    }
    out = _write(ctx, "PUT", "/api/freelance/client-timer", body, "task client")
    if out is not None:
        ctx.emit({"action": "task client", "client_timer": out})
        gap = "" if out["gap"] is None else f", gap {out['gap']:+d} min"
        ctx.say(
            f"client    {out['date']} {out['source_name']} · typed {fmt_minutes(out['minutes'])}"
            f", mine {fmt_minutes(out['my_minutes'])}{gap}"
        )
    return EXIT_OK


def cmd_guide(ctx: Ctx, args) -> int:
    """Print the guide for agents (docs/AGENT_GUIDE.md): the model, the rules, the recipes."""
    path = Path(__file__).resolve().parent.parent / "docs" / "AGENT_GUIDE.md"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise Fail(f"the guide is not where it should be ({path}): {exc}") from exc
    print(text)
    return EXIT_OK


PAY_FLAGS = (
    ("on_submit", "--on-submit"),
    ("on_accept", "--on-accept"),
    ("hourly_rate", "--hourly-rate"),
    ("hourly_from", "--hourly-from"),
    ("hourly_cap", "--hourly-cap"),
)


def check_pay_flags(args) -> None:
    """The money flags of a rule only make sense together: usage errors, before any request."""
    given = [flag for name, flag in PAY_FLAGS if getattr(args, name, None) is not None]
    if given and not args.per_task:
        raise Fail(f"{', '.join(given)} only with --per-task", EXIT_USAGE)
    if args.hourly_rate is None and (args.hourly_from is not None or args.hourly_cap is not None):
        raise Fail("--hourly-from and --hourly-cap need --hourly-rate", EXIT_USAGE)


def _rule_body(args, valid_from: date) -> dict:
    check_pay_flags(args)
    body: dict = {"valid_from": valid_from.isoformat(), "counts_machine": bool(args.machine)}
    if args.min_hours is not None:
        body["min_hours"] = args.min_hours
    if args.target_hours is not None:
        body["target_hours"] = args.target_hours
    if args.per_task:
        body["pay_per_task"] = True
        for name, _ in PAY_FLAGS:
            if getattr(args, name) is not None:
                body[name] = getattr(args, name)
    return body


def pay_rule_text(r: dict) -> str:
    """What a per-task rule pays, in the words of the page: ``pays 100 on submit, 400 on
    acceptance, 50/h from 6 h to 8 h``. Plain numbers; the currency is the source's."""
    if not r.get("pay_per_task"):
        return ""
    parts = []
    if r.get("on_submit") is not None:
        parts.append(f"{r['on_submit']:g} on submit")
    if r.get("on_accept") is not None:
        parts.append(f"{r['on_accept']:g} on acceptance")
    if r.get("hourly_rate") is not None:
        hourly = f"{r['hourly_rate']:g}/h"
        if r.get("hourly_from") is not None:
            hourly += f" from {r['hourly_from']:g} h"
        if r.get("hourly_cap") is not None:
            hourly += (
                f" {'to' if r.get('hourly_from') is not None else 'up to'} {r['hourly_cap']:g} h"
            )
        parts.append(hourly)
    return " · pays " + (", ".join(parts) if parts else "per task")


def rule_line(r: dict) -> str:
    hours = []
    if r["min_hours"] is not None:
        hours.append(f"minimum {r['min_hours']:g} h")
    if r["target_hours"] is not None:
        hours.append(f"target {r['target_hours']:g} h")
    machine = "machine counts" if r["counts_machine"] else "my time only"
    return (
        f"from {r['valid_from']}: {machine}"
        + (f", {', '.join(hours)}" if hours else "")
        + pay_rule_text(r)
    )


def cmd_project_list(ctx: Ctx, args) -> int:
    projects = ctx.api.get("/api/freelance/projects")
    ctx.emit({"projects": projects})
    if not projects:
        ctx.say("no projects")
    for p in projects:
        flag = "  [archived]" if p["archived"] else ""
        ctx.say(f"{p['source_name']} / {p['name']}{flag} · {p['tasks']} tasks")
        for r in p["rules"]:
            ctx.say(f"  {rule_line(r)}")
    return EXIT_OK


def cmd_project_new(ctx: Ctx, args) -> int:
    check_pay_flags(args)
    wanted = args.source.strip().casefold()
    sources = [s for s in ctx.api.get("/api/freelance/sources") if s["name"].casefold() == wanted]
    if not sources:
        raise Fail(f"no income source named {args.source!r}")
    start = parse_date(args.valid_from) if args.valid_from else date.today()
    body = {"source_id": sources[0]["id"], "name": args.name, "rule": _rule_body(args, start)}
    p = _write(ctx, "POST", "/api/freelance/projects", body, "project new", adds=True)
    if p is not None:
        ctx.emit({"action": "project new", "project": p})
        ctx.say(f"new project  {p['source_name']} / {p['name']} · {rule_line(p['rules'][0])}")
    return EXIT_OK


def cmd_project_rule(ctx: Ctx, args) -> int:
    check_pay_flags(args)
    project = find_project(ctx, args.name, args.source)
    body = _rule_body(args, parse_date(args.valid_from))
    p = _write(ctx, "POST", f"/api/freelance/projects/{project['id']}/rules", body, "project rule")
    if p is not None:
        ctx.emit({"action": "project rule", "project": p})
        ctx.say(f"{p['source_name']} / {p['name']}")
        for r in p["rules"]:
            ctx.say(f"  {rule_line(r)}")
    return EXIT_OK


# --------------------------------------------------------------------------
# cli
# --------------------------------------------------------------------------


def _common(parser: argparse.ArgumentParser, *, write: bool, top: bool = False) -> None:
    """``--target`` / ``--json`` (and ``--dry-run`` on writes) accepted before or after
    the command: the sub-level copies default to SUPPRESS so they never shadow the
    top-level values."""
    default = (lambda v: v) if top else (lambda v: argparse.SUPPRESS)
    parser.add_argument(
        "--target", choices=TARGETS, default=default("local"), help="which Kronos (default: local)"
    )
    parser.add_argument(
        "--json", action="store_true", default=default(False), help="print the API payloads as JSON"
    )
    if write or top:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            default=default(False),
            help="print the request a write would send (for a day, also the result); write nothing",
        )


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="kronos",
        description="Read and log days in a running Kronos through its HTTP API.",
        epilog=(
            "examples:\n"
            "  python bin/kronos.py today\n"
            "  python bin/kronos.py log today --start 8:30 --end 16:45 --break 45\n"
            "  python bin/kronos.py log 2026-12-24..2026-12-31 --type vacation --dry-run\n"
            "  python bin/kronos.py --target prod clock in\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _common(p, write=True, top=True)
    sub = p.add_subparsers(dest="command", required=True, metavar="command")

    def add(name: str, func, help: str, *, write: bool = False) -> argparse.ArgumentParser:
        sp = sub.add_parser(name, help=help, description=help)
        _common(sp, write=write)
        sp.set_defaults(func=func)
        return sp

    add("today", cmd_today, "today's day, the week / month / overall balance and the streaks")
    add("balance", cmd_balance, "week, month and cumulative balance")
    days = add("days", cmd_days, "the days of a month (default: this month) or a range")
    days.add_argument("--month", help="YYYY-MM")
    days.add_argument("--from", dest="from_", help="first date")
    days.add_argument("--to", help="last date")
    add("config", cmd_config, "the settings")
    add("check", cmd_check, "GET-only health report against the target (exit 1 on any FAIL)")
    add("targets", cmd_targets, "where local / int / prod point, and where backups go")

    log = add("log", cmd_log, "log a day (or one leave type over several dates)", write=True)
    log.add_argument(
        "dates", nargs="+", metavar="DATE", help="2026-10-27, today, yesterday, or a range A..B"
    )
    log.add_argument("--type", choices=LEAVE_TYPES, help="a leave day (default: a work day)")
    log.add_argument("--start", help="work start, e.g. 8:30")
    log.add_argument("--end", help="work end, e.g. 16:45")
    log.add_argument(
        "--break",
        dest="breaks",
        action="append",
        metavar="BREAK",
        help="45 (minutes) or 13:00-13:45; repeatable",
    )
    log.add_argument(
        "--hours",
        type=float,
        help="hours of leave on a partial day (the rest may carry --start/--end)",
    )
    log.add_argument("--note", help="free text")
    log.add_argument(
        "--replace", action="store_true", help="overwrite the day if it is already logged"
    )

    clock = add("clock", cmd_clock, "clock in / out — the server stamps its own time", write=True)
    clock.add_argument("direction", choices=("in", "out"))
    clock.add_argument("--at", help="a time instead of now, e.g. 8:30 (required with --date)")
    clock.add_argument("--date", help="a day instead of today; needs --at")
    clock.add_argument(
        "--break",
        dest="breaks",
        action="append",
        metavar="BREAK",
        help="(clock out) 45 or 13:00-13:45; repeatable",
    )
    clock.add_argument("--note", help="free text")

    plan = sub.add_parser(
        "plan", help="drafts: show, add, rm, commit", description="The time-off planner."
    )
    _common(plan, write=True)
    plan.set_defaults(func=cmd_plan_show, year=None)
    plan.add_argument("--year", type=int, help="calendar year (default: this one)")
    psub = plan.add_subparsers(dest="plan_command", metavar="action")

    def padd(name: str, func, help: str) -> argparse.ArgumentParser:
        sp = psub.add_parser(name, help=help, description=help)
        _common(sp, write=True)
        sp.set_defaults(func=func)
        return sp

    pa = padd(
        "add", cmd_plan_add, "draft leave on dates (re-drafts existing drafts, skips logged dates)"
    )
    pa.add_argument("dates", nargs="+", metavar="DATE")
    pa.add_argument("--type", choices=PLANNABLE_TYPES, required=True)
    pa.add_argument("--hours", type=float, help="hours of leave for a partial day")
    pa.add_argument("--note", help="free text")
    pr = padd("rm", cmd_plan_rm, "drop drafts")
    pr.add_argument("dates", nargs="+", metavar="DATE")
    pc = padd("commit", cmd_plan_commit, "turn drafts into real entries (a logged date wins)")
    pc.add_argument("dates", nargs="*", metavar="DATE")
    pc.add_argument("--year", type=int, help="every standing draft of the year")

    hol = sub.add_parser("holidays", help="holidays: import", description="Public holidays.")
    _common(hol, write=True)
    hsub = hol.add_subparsers(dest="holidays_command", metavar="action", required=True)
    hi = hsub.add_parser(
        "import",
        help="import a year's public holidays as holiday days",
        description="Import public holidays.",
    )
    _common(hi, write=True)
    hi.set_defaults(func=cmd_holidays_import)
    hi.add_argument("--country", help="ISO code, default: the one in Settings")
    hi.add_argument(
        "--region",
        help="ISO-3166-2 code, e.g. ES-MD; default: the one in Settings ('' for national only)",
    )
    hi.add_argument("--year", type=int, help="default: this year")

    task = sub.add_parser(
        "task",
        help="tasks: list, show, new, start, submit, verdict, rm, span, adopt, day, week",
        description="Tasks.",
    )
    _common(task, write=True)
    task.set_defaults(func=cmd_task_list)
    task.add_argument("--all", action="store_true", help="closed tasks too")
    tsub = task.add_subparsers(dest="task_command", metavar="action")

    def tadd(name: str, func, help: str, *, named: bool = True) -> argparse.ArgumentParser:
        sp = tsub.add_parser(name, help=help, description=help)
        _common(sp, write=True)
        sp.set_defaults(func=func)
        if named:
            sp.add_argument("name", metavar="NAME")
            sp.add_argument("--project", help="when two projects have a task of that name")
        return sp

    tadd("show", cmd_task_show, "one task: its hours and its spans")
    tadd("log", cmd_task_log, "the task's log as a Markdown table")
    tn = tadd("new", cmd_task_new, "a new task in a project", named=False)
    tn.add_argument("name", metavar="NAME")
    tn.add_argument("--project", required=True)
    tn.add_argument("--source", help="when two sources have a project of that name")
    tn.add_argument(
        "--from",
        dest="start",
        metavar="T",
        help="when it began: 20:28 or 2026-12-02T20:28 (default: now)",
    )
    tst = tadd("start", cmd_task_start, "move the start of the task's range")
    tst.add_argument("--at", metavar="T", required=True, help="20:28 or 2026-12-02T20:28")
    for gone in GONE:  # what ran before: the name stays and says what to use
        tg = tadd(gone, cmd_task_gone, f"gone: nothing runs now; {GONE[gone]}", named=False)
        tg.set_defaults(gone=True)
        tg.add_argument("rest", nargs="*", help=argparse.SUPPRESS)
    ts = tadd("submit", cmd_task_submit, "the task was submitted")
    ts.add_argument("--at", metavar="T", help="20:28 or 2026-12-02T20:28 (default: now)")
    ts.add_argument("--on", metavar="DATE", help="that day at 23:59 (today: now)")
    tv = tadd("verdict", cmd_task_verdict, "accepted, rejected or given up", named=False)
    tv.add_argument("name", metavar="NAME")
    tv.add_argument("verdict", choices=("accepted", "rejected", "given_up"))
    tv.add_argument("--project", help="when two projects have a task of that name")
    tv.add_argument("--on", metavar="DATE", help="default: today")
    tadd("reopen", cmd_task_reopen, "one step back: off the verdict, or off the submission")
    tadd(
        "rm", cmd_task_rm, "delete the task with its machine spans and the blocks that are its own"
    )
    tsp = tadd(
        "span",
        cmd_task_span,
        "time, behind or ahead of now: add, move, rm, split, kind of a span of mine or a machine's",
        named=False,
    )
    tsp.add_argument("what", choices=("add", "move", "rm", "split", "kind"))
    tsp.add_argument(
        "ref", metavar="NAME|ID", help="add: the task; move, rm, split, kind: b12 or m7"
    )
    tsp.add_argument(
        "becomes",
        metavar="you|machine",
        nargs="?",
        help="(kind) who the span becomes: b12 machine, m7 you",
    )
    tsp.add_argument(
        "--project", help="(add, kind --task) when two projects have a task of that name"
    )
    tsp.add_argument("--task", help="(kind b12 machine) the task it becomes a span of")
    tsp.add_argument("--from", dest="start", metavar="T", help="20:28 or 2026-12-02T20:28")
    tsp.add_argument("--to", dest="end", metavar="T", help="20:28 or 2026-12-02T20:28")
    tsp.add_argument(
        "--machine", action="store_true", help="(add) a machine span, not mine; (split) 7 means m7"
    )
    tsp.add_argument(
        "--at",
        metavar="T",
        help="(split) where to cut: 20:28 or 2026-12-02T20:28 (default: middle)",
    )
    tsp.add_argument("--label", help="(add --machine) which machine: 1A, 1B")
    tsp.add_argument(
        "--share",
        action="store_true",
        help="(add) over blocks that are there: they gain this task instead of refusing it",
    )
    tsp.add_argument("--hours", type=float, metavar="H", help="(add) time of mine with no times")
    tsp.add_argument("--on", metavar="DATE", help="(add --hours) its day")
    tsp.add_argument("--note", help="(add) a note on the block")
    tad = tadd(
        "adopt",
        cmd_task_adopt,
        "give a block that exists to a task (--also: one more; --off: take it off)",
        named=False,
    )
    tad.add_argument("id", metavar="ID", help="the block, as `task day` prints it: b12")
    tad.add_argument("name", metavar="NAME", nargs="?")
    tad.add_argument("--project", help="when two projects have a task of that name")
    tad.add_argument(
        "--off", action="store_true", help="take the block off its task (or only off NAME)"
    )
    tad.add_argument("--also", action="store_true", help="one more task instead of replacing it")
    tdy = tadd(
        "day", cmd_task_day, "every span of a day, with ids, and what it adds up to", named=False
    )
    tdy.add_argument("date", metavar="DATE", nargs="?", help="default: today")
    twk = tadd(
        "week", cmd_task_week, "the same for the week (Monday to Sunday) of a day", named=False
    )
    twk.add_argument("date", metavar="DATE", nargs="?", help="default: today")
    tcl = tadd("client", cmd_task_client, "the client timer's total of a day, typed", named=False)
    tcl.add_argument("date", metavar="DATE")
    tcl.add_argument("total", metavar="H:MM|none")
    tcl.add_argument("--source", help="when several income sources have projects")

    project = sub.add_parser(
        "project", help="projects: list, new, rule", description="Projects and their rules."
    )
    _common(project, write=True)
    project.set_defaults(func=cmd_project_list)
    prsub = project.add_subparsers(dest="project_command", metavar="action")

    def rule_args(sp: argparse.ArgumentParser, *, required_from: bool) -> None:
        sp.add_argument("--from", dest="valid_from", metavar="DATE", required=required_from)
        sp.add_argument(
            "--machine",
            action=argparse.BooleanOptionalAction,
            default=False,
            help="machine time counts for the task",
        )
        sp.add_argument(
            "--min-hours", type=float, metavar="H", help="hours under which a task is unpaid"
        )
        sp.add_argument("--target-hours", type=float, metavar="H", help="hours a task aims for")
        sp.add_argument(
            "--per-task",
            action="store_true",
            help="the task pays, not its hours: needed by the next five",
        )
        sp.add_argument("--on-submit", type=float, metavar="A", help="paid when it is submitted")
        sp.add_argument("--on-accept", type=float, metavar="A", help="paid when it is accepted")
        sp.add_argument(
            "--hourly-rate", type=float, metavar="R", help="an hourly part: pay per hour"
        )
        sp.add_argument(
            "--hourly-from", type=float, metavar="H", help="the hourly part pays hours above this"
        )
        sp.add_argument(
            "--hourly-cap", type=float, metavar="H", help="and up to this many hours of the task"
        )

    pn = prsub.add_parser("new", help="a new project under a source", description="A new project.")
    _common(pn, write=True)
    pn.set_defaults(func=cmd_project_new)
    pn.add_argument("name", metavar="NAME")
    pn.add_argument("--source", required=True)
    rule_args(pn, required_from=False)
    prule = prsub.add_parser(
        "rule",
        help="the rule from a date on (a new date adds one, the same date rewrites it)",
        description="A project's rule.",
    )
    _common(prule, write=True)
    prule.set_defaults(func=cmd_project_rule)
    prule.add_argument("name", metavar="NAME")
    prule.add_argument("--source", help="when two sources have a project of that name")
    rule_args(prule, required_from=True)

    add("guide", cmd_guide, "how Kronos works, for an agent: the model, the rules, the recipes")
    hi_ = add("history", cmd_history, "the last changes to the data, newest first")
    hi_.add_argument("--limit", type=int, default=20)
    un = add(
        "undo", cmd_undo, "undo a change of the history (an undo's undo is a redo)", write=True
    )
    un.add_argument("id", type=int, help="the change's number, from `history`")

    bk = add("backup", cmd_backup, "download a JSON snapshot", write=True)
    bk.add_argument("--out", help="file to write (default: ./kronos_backup_<target>_<date>.json)")
    rs = add(
        "restore", cmd_restore, "wipe the target and load a snapshot (needs --yes)", write=True
    )
    rs.add_argument("file")
    rs.add_argument("--yes", action="store_true", help="confirm: the target is wiped first")

    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(LookupError, ValueError, OSError):
            stream.reconfigure(encoding="utf-8")
    parser = build_parser()
    args, extra = parser.parse_known_args(argv)
    if extra and not getattr(args, "gone", False):
        # What the removed live commands were given (--at, --also) is no usage error of its own:
        # they answer with the one line that says what to use. Anything else is.
        parser.error(f"unrecognized arguments: {' '.join(extra)}")
    as_json = bool(getattr(args, "json", False))
    try:
        url = resolve_target(args.target)
        token, _source = resolve_token(args.target)
        ctx = Ctx(
            args.target,
            Api(url, args.target, token),
            as_json,
            bool(getattr(args, "dry_run", False)),
        )
        return args.func(ctx, args)
    except ApiError as exc:
        return _fail(as_json, f"{exc.detail}", EXIT_API, status=exc.status)
    except Fail as exc:
        return _fail(as_json, str(exc), exc.code)
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        # `kronos days | head`: the reader went away, which is not an error of ours.
        with contextlib.suppress(OSError):
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return EXIT_OK


def _fail(as_json: bool, message: str, code: int, status: int | None = None) -> int:
    if as_json:
        doc: dict = {"error": message, "exit": code}
        if status is not None:
            doc["status"] = status
        print(json.dumps(doc, ensure_ascii=False))
    else:
        print(f"kronos: {message}", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
