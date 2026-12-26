# Development

## Stack

| Layer | Tech |
|---|---|
| Backend | FastAPI · SQLAlchemy 2 · Alembic · Pydantic |
| Frontend | Jinja2 · Alpine.js · Pico CSS — the charts are hand-drawn SVG |
| Storage | One SQLite file (WAL mode) on a Docker volume |
| Vendored | Every JS/CSS dependency lives in `backend/static/vendor/` — **no build step, no CDN calls, no npm** |

## Local development

Requires Python 3.12+.

```sh
make install          # pip install -r requirements-dev.txt
make migrate          # alembic upgrade head
make seed             # ~3 months of realistic sample data
make run              # uvicorn on :8765 with --reload
```

## Tests

```sh
make test             # pytest — in-memory SQLite, no container needed
make lint             # ruff check + format --check
make e2e              # Playwright end-to-end suite (see below)
make check            # lint, then test, then e2e — what to run before a deploy
make snapshots        # the key screens against their baselines, in the CI image (needs Docker)
make cli-check        # the CLI's GET-only report against SMOKE_URL
```

**2,015 tests** on 2026-12-20 (`pytest --collect-only`), in `tests/unit`, `tests/api` and
`tests/integration`, grouped here by what they cover:

| Suite | |
|---|---|
| **Unit** | Net-hours math, break conversions, ISO week/month boundaries, `DayType`, `WorkEntry` properties, the daily-target schedule value object, settings service, partial-day target/net/summary math, the time-off projection, the timesheet rows / totals / hour formatting, the tax engine (two reference cases worked by hand to the cent, the RETA tramos, the IRPF scales, the quarterly 130, the one rounding rule), the freelance sums and the weeks left in a year, the CLI's pure parts (target resolution — env beats file, `int`/`prod` must be set — the `kronos.env` parser, date / time / break arguments, the request `log` builds, backup retention and the fail-closed safety backup) |
| **API** | Every router — happy paths plus validation failures: duplicate date, end ≤ start, break longer than the span, day-type transitions, invalid config, what a partial leave day may carry, fraction round-trips through backup and CSV, `leave_hours` resolving per date against the schedule, the preview that writes nothing, clock in / out with a pinned server clock, gzip and the vendor cache headers, the ECB rate (once an hour, stale, unavailable, of a date), the freelance side (sources and archiving, blocks with their rate snapshot and the missing-rate path, tax years and inheritance, a year's summary by hand, the calculator's two anchors to the cent, the CSV, the accounts and their order, the payouts with their chain of legs and the preview that saves nothing) — and that none of it moves the dashboard or the timesheet |
| **Integration** | Full CRUD flows, dashboard recalculation after state changes, cross-month weeks, export/import round-trips |
| **Regression** | Cumulative start boundary, `as_of` inclusivity, float precision, backup field fidelity (backup → wipe → restore → backup is identical, freelance sources / blocks / tax years included), orphaned-break FK, the non-work zero-target invariant, CSV quoting, per-date target resolution |
| **Repo hygiene** | The models and the Alembic migrations describe the same schema (Alembic runs in-process on an in-memory database; autogenerate finds nothing to add after `upgrade head`); no phase numbers in code; no file mixes line endings |

### End-to-end

1,552 tests (on 2026-12-20) drive a real browser — or the CLI as a subprocess — against a real uvicorn server: cross-tab journeys,
viewport/responsive checks, the dashboard (hero, trajectory, week strip, quick-log, vacation
notches, the freelance card), Settings groups and sections saving on their own (two dropdowns on
the phone), the Weeks table (month separators, row click,
notes), the Year chart (rectangle and wheel zoom, reset, presets, series switch, the range
driving the ledger, weekday times, histogram and records, the heatmap tooltip and click, the
freelance switch and stacked bars), the
Year section order, keyboard rules (Escape, no caret after a tab click), the partial-leave slider, the planner (click, drag, commit,
notes, delete, opening days in Days, ghosts on the Days calendar), the freelance side (nothing on
the page until a source exists, the Days panel adding / editing / removing a block with Undo
without moving the employee's day, the tab's year and 130s, the calculator typing in the
side-job anchor and reading 19,938.23 € back), the timesheet picker and page
(including Chromium's own PDF printer), the smoke script itself, and the CLI: every read and
write with its `--dry-run` (nothing written) and `--json`, the error contract, `check` green
against the server and red against a dead port, and the prod rule simulated by URL —
`KRONOS_PROD_URL` aimed at the test server leaves a valid snapshot taken *before* the write,
aimed at a dead port exits 3 with nothing written and no file, `int` takes no backup, `restore`
backs up everywhere, retention keeps exactly 50. The suite also covers the payouts and the
accounts (the chain of a payout, money in any currency, the drag handle that orders a list) and
the interface audits: the geometry of every tab at desktop and phone width, aria snapshots, an
axe scan and screenshot baselines (the baselines are Linux only: `make snapshots`). Excluded
from `make test` and from the Docker build (no browser in the image), so `deploy.sh` and
`deploy-staging.sh` run them locally and abort if they fail or collect nothing, unless the
caller already ran them (`DEPLOY_SKIP_TESTS=1`, which is how the pipeline in `.gitlab-ci.yml`
calls `deploy.sh` after its own test stage).

```sh
make install                   # pytest-playwright comes with requirements-dev.txt
playwright install chromium

pytest tests/e2e -v            # headless
pytest tests/e2e -v --headed   # watch it work
```

### Smoke test

`bin/smoke.py <url>` runs GET-only checks against a running Kronos — `/healthz`, the page,
`app.js`, the dashboard/analytics/planner/freelance endpoints and the timesheet, each with its
expected shape — plus a
negative control that must return 404, so a proxy answering 200 to everything cannot fake a
pass. Both deploy scripts run it after the container is healthy and fail if it does, then
`python bin/kronos.py check` — the CLI's own GET-only report against the same URL.

```sh
python bin/smoke.py https://kronos.example.com   # or: make smoke SMOKE_URL=...
```

### Reviewing a checkout in one go

`bin/review_sandbox.sh` runs what a review needs — ruff, the pytest suites, an Alembic
upgrade/downgrade round trip, `--e2e` for the Playwright suite — and with `--serve` seeds a
throwaway demo DB and serves the app on `http://localhost:8799` (`--quick` skips straight to
that). Made for the Taiga sandbox: no Docker, no network, never touches `data/`.

```sh
bash review_sandbox.sh kronos_coding_behaviors --e2e     # every check on that folder
bash review_sandbox.sh kronos_coding_behaviors --quick   # just look at it on :8799
```

Without a folder it takes `./kronos_coding_behaviors` if there is one, else its own checkout.

### kctl — a disposable Kronos for verifying changes

`bin/kctl.py` starts Kronos on a fresh temporary SQLite DB (never `data/`), so an agent or a
human can check a change without touching real data:

```sh
python bin/kctl.py up --seed                                   # ~3 months of sample data
python bin/kctl.py api GET /api/analytics/monthly
python bin/kctl.py shot "/#year" --out .artifacts/analytics.png [--viewport phone]
python bin/kctl.py down                                        # kill it, delete the temp DB
```

## Migrations

```sh
make migrate                           # apply pending
make revision MSG="add new column"     # autogenerate a new one
```

Alembic runs with `render_as_batch=True`, so SQLite-unfriendly `ALTER TABLE` operations (drop
column, alter type) rebuild the table correctly. A setting that is pure key-value, such as the
target timeline, is stored as JSON and needs no migration at all. The migrations are numbered
files in `alembic/versions/`, from `0001_initial` on. Four of them (`sign_in`,
`sealed_secret_and_token_scope`, `passkeys_and_access_log`, `session_confirmations`) belong to
a sign-in that was built and then withdrawn: `drop_sign_in` takes its tables away again.
`history` adds the history of changes.

## Layout

```
kronos/
├── backend/
│   ├── app/
│   │   ├── data/         # fiscal_es.json — the Spanish tax figures, one block per year
│   │   ├── history_middleware.py # one change set per writing request (the history's context)
│   │   ├── routers/      # history · entries · analytics · export · config · backup · admin · holidays · templates · plans · timesheet · clock · fx · currencies · freelance
│   │   ├── services/     # history · computations · settings · views · timesheet · leave · clock · numbers · countries · boe_holidays · fx · crypto · currencies · chains · freelance · tax · tax_simple · taxes
│   │   └── templates/    # Jinja2 shell + one partial per tab, the two timesheets, the year dial, the 404 page
│   ├── static/           # app.js · dial.js · styles.css · timesheet.css · timesheet.js · sw.js · manifest.json · icons · vendor/
│   └── seed.py           # sample-data generator
├── alembic/              # migrations + env.py
├── tests/                # unit · api · integration · e2e · fixtures
├── docs/
│   ├── FEATURES.md · CLI.md · API.md · CONFIGURATION.md · DATA.md · DEPLOYMENT.md · DEVELOPMENT.md · AGENT_GUIDE.md
│   ├── mockups/          # HTML mockups of the interface
│   ├── BUILD_PHASES.md   # open phases (the roadmap)
│   ├── BUILD_PHASES_ARCHIVE.md  # completed phases: what was decided and why
│   ├── demo.gif          # the README GIF
│   ├── demo.mp4          # the same recording in full quality
│   └── demo/             # scripted Playwright recorder that produces it
├── bin/                  # kronos.py (the CLI) · smoke.py (post-deploy checks) · kctl.py (disposable instance) · snapshots.py (screenshot baselines) · review_sandbox.sh (all checks, or serve on :8799)
├── UI_GUIDE.md           # the rules of the interface (DESIGN.md has the look)
├── kronos.env.example    # where the CLI's local / int / prod targets go (copy to kronos.env, git-ignored)
├── .gitlab-ci.yml        # the pipeline: the tests on every push, then the deploys
├── deploy.sh             # one-command deploy to a remote Docker host over SSH
├── deploy.env.example    # the host, path and URL deploy.sh reads (copy to deploy.env, git-ignored)
├── deploy-staging.sh     # the same build as a second local container (docker-compose.staging.yml)
├── Dockerfile            # base → test (pytest, no e2e) → runtime; red tests = no image
├── docker-compose.yml
├── entrypoint.sh         # alembic upgrade head, then uvicorn
├── Makefile
└── pyproject.toml        # ruff + pytest config
```

The demo GIF is reproducible — see [`demo/README.md`](demo/README.md). It records a
scripted tour of a throwaway seeded database, never your real data.

## Roadmap

Open phases are in [`BUILD_PHASES.md`](BUILD_PHASES.md); completed ones, with the reasons behind them, in [`BUILD_PHASES_ARCHIVE.md`](BUILD_PHASES_ARCHIVE.md).
