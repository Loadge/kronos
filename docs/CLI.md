# The CLI

`bin/kronos.py` is how an agent — an agentic coder, a chat bot — reads and logs days without
clicking the UI or touching the database. It talks **only to the HTTP API** of a running Kronos
and needs nothing beyond the standard library.

```sh
python bin/kronos.py today                                  # today's day, the balances, the streaks
python bin/kronos.py balance                                # week / month / cumulative
python bin/kronos.py days --month 2026-10                   # a month (or --from/--to)
python bin/kronos.py plan --year 2026                       # drafts + where Dec 31 lands
python bin/kronos.py config

python bin/kronos.py log today --start 8:30 --end 16:45 --break 45 --note "lab"
python bin/kronos.py log 2026-10-28 --type vacation --hours 4 --start 9:00 --end 13:00
python bin/kronos.py log 2026-12-24..2026-12-31 --type vacation --dry-run
python bin/kronos.py clock in                               # the server stamps its own time
python bin/kronos.py clock out --break 13:00-13:45
python bin/kronos.py clock out --date yesterday --at 16:45   # another day always needs --at
python bin/kronos.py plan add 2026-12-24..2026-12-26 --type vacation --note "trip"
python bin/kronos.py plan commit --year 2026
python bin/kronos.py holidays import --country ES --region ES-MD --year 2027
python bin/kronos.py history                                # the last changes, numbered
python bin/kronos.py undo 42 --dry-run                      # what undoing #42 would do
python bin/kronos.py backup --out snap.json
python bin/kronos.py restore snap.json --yes
python bin/kronos.py --target prod --json today

python bin/kronos.py project new Reviews --source Northwind --machine --min-hours 4 --target-hours 6
python bin/kronos.py task new "task A" --project Reviews   # begins now; --from T says when
python bin/kronos.py task start "task A" --at 2026-12-02T19:07  # move the start of its range
python bin/kronos.py task span add "task A" --from 19:07 --to 21:40   # my time; ahead of now it is a plan
python bin/kronos.py task span add "task A" --machine --label 1A --from 20:28 --to 2026-12-03T01:12
python bin/kronos.py task span kind b3 machine              # a block of mine was the machine's
python bin/kronos.py task                                   # the open tasks, with their hours
python bin/kronos.py task log "task A"                      # its log as a Markdown table
python bin/kronos.py task submit "task A" --at 17:30      # now, --at a moment or --on a day
python bin/kronos.py task verdict "task A" accepted

python bin/kronos.py guide                                  # how Kronos works, for an agent
python bin/kronos.py task span add "task A" --from 2026-11-24T19:07 --to 2026-11-24T19:16
python bin/kronos.py task span add "task A" --machine --from 2026-11-24T20:28 --to 2026-11-25T01:12
python bin/kronos.py task week 2026-11-24                   # every span of that week, with ids
python bin/kronos.py task span move b1 --to 19:20           # correct one end of a span
python bin/kronos.py task adopt b5 "task B"                 # a block that exists goes to a task
python bin/kronos.py task client 2026-11-24 1:38            # what the client's timer showed
```

An agent that has to rebuild time from another record (a Markdown log, notes, a spreadsheet)
starts with `kronos.py guide`, which prints [`AGENT_GUIDE.md`](AGENT_GUIDE.md): the
model, what Kronos refuses and the recipe. Kronos does not import files; the agent reads the
record and writes the spans.

- **Targets.** `--target local|int|prod` (default `local`). URLs come from `KRONOS_LOCAL_URL`,
  `KRONOS_INT_URL`, `KRONOS_PROD_URL` — in the environment or in a git-ignored `kronos.env`
  next to the repo root (copy `kronos.env.example`); the environment wins. `local` falls back to
  `http://localhost:8765`; `int` and `prod` must be set. `kronos targets` shows what resolved.
- **`--json`** on every command prints the API's own payloads (errors as `{"error", "exit"}`).
- **`--dry-run`** on every write prints the request and asks the server what the day *would*
  look like (`POST /api/entries/preview`, `dry_run` on the clock endpoints, the holiday
  preview) — nothing is written.
- **A write to `prod` takes a backup first** — `GET /api/backup` into `backups/prod/` (or
  `KRONOS_BACKUP_DIR`), the newest 50 kept — and refuses to go on if that fails. A backup taken
  less than ten minutes ago is reused, so an agent that makes many small writes does not fill
  the folder with its own snapshots. `restore` wipes before loading, so it always takes a fresh
  backup, on every target, and needs `--yes`.
- `log` on a date that is already logged fails unless `--replace`; a range of dates takes one
  leave type and never overwrites. Dates are `2026-10-27`, `today`, `yesterday` or `A..B`.
- **Tasks.** A task is named, any case; `--project` tells two of the same name apart. A
  moment is `20:28` (today) or `2026-12-02T20:28`, and without `--at` the server's clock is
  used for a start or a submission. Every block and span is written whole, with its start and
  its end; `task here`, `task leave` and `task machine` stay as names that exit 2 and say what
  to use instead. A span of the machine that overlaps one the task already has becomes one
  with it. On these commands `--dry-run` prints the request and sends nothing.
- `check` is a GET-only report of every read the CLI relies on — safe on prod; the deploy
  scripts run it after `smoke.py`.
- Exit codes: 0 ok · 1 the API refused · 2 usage · 3 target unreachable (or the backup failed).
