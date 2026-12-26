# Kronos ⏱️

**Am I ahead or behind?** Kronos tracks your work hours against your contract and answers that for this week, this month
and every day since you started. If you also freelance, it tells you what those hours are really worth after tax.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688.svg)](https://fastapi.tiangolo.com/)
[![Tests](https://img.shields.io/badge/tests-pytest%20%2B%20Playwright-brightgreen.svg)](docs/DEVELOPMENT.md#tests)

[![A tour of Kronos: the balance, a day logged by dragging its bar, vacation drafted, a week paid out, and what a freelance year leaves](docs/demo.gif)](docs/demo.mp4)

<sub>The same tour in full quality: [`docs/demo.mp4`](docs/demo.mp4)</sub>

## Why

- **One number that matters**: your cumulative balance, with a trajectory to where it lands on 31 December.
- **A day in seconds**: clock in and out, day templates, bulk leave and public holidays imported by country and region.
- **Contracts change, history stays right**: every day is measured against the target in force on that date.
- **Time off, planned**: pencil in vacation and flex days, see the balance they leave, commit them when they happen.
- **A freelance side, kept apart**: its own rate and currency, never touching your employee balance.
- **What is really yours**: Freelance splits what came in into tax, expenses and the rest. Each quarter, each monthly
  "autónomo" fee (Spain) and each expense has its date, and one click marks it as paid. Leave any of them out to see what you would keep without it.
- **Made for agents**: a CLI that talks to the API, with `--json`, `--dry-run` and a backup before every write to PROD.
- **Undo for everything**: each change is recorded row by row and can be undone, from the toast or from the terminal.
- **Printable timesheets**: a month, a year or any range as a clean A4 page.
- **Yours**: one SQLite file, no account, no CDN, no build step. Installs as a PWA.

## Quick start

```bash
git clone https://github.com/Loadge/kronos.git && cd kronos
docker compose up -d                                 # http://localhost:8765
curl -X POST http://localhost:8765/api/data/seed     # optional: sample data (replaces any days and freelance blocks)
```

The build runs the unit and API tests first, and a red test means no image. Without Docker, `make install migrate seed run`
starts it on Python 3.12+.

Kronos has no login, on purpose: keep it on a trusted network (a VPN, a private reverse proxy). Do not put it on the open
internet as it is. More in [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

## Made for agents

Your agent logs and reads days through the same API as the app, with nothing but the standard library:

```bash
python bin/kronos.py today                                    # the day, the balances, the streaks
python bin/kronos.py log today --start 8:30 --end 16:45 --break 45 --note "lab"
python bin/kronos.py log 2026-12-24..2026-12-31 --type vacation --dry-run   # what it would do, written nowhere
python bin/kronos.py --target prod --json balance             # local, int or prod, as JSON
python bin/kronos.py guide                                    # how Kronos works, written for an agent
```

Every write has `--dry-run`, and `restore` always takes a fresh backup first. Details in [`docs/CLI.md`](docs/CLI.md) and
[`docs/AGENT_GUIDE.md`](docs/AGENT_GUIDE.md).

## Or by hand

Open the app and press <kbd>.</kbd> for the command palette. Tabs have a key each: <kbd>P</kbd>lan, <kbd>D</kbd>ays,
<kbd>W</kbd>eeks, <kbd>Y</kbd>ear, <kbd>F</kbd>reelance and <kbd>S</kbd>ettings. <kbd>K</kbd> opens the year as a dial.
Settings save themselves half a second after you stop typing.

## Stack

| Layer | Tech |
|---|---|
| Backend | FastAPI, SQLAlchemy 2, Alembic, Pydantic |
| Frontend | Jinja2, Alpine.js and Pico CSS, all vendored; the charts are hand-drawn SVG |
| Storage | One SQLite file (WAL mode) on a Docker volume |

## Configuration

Three environment variables cover most installs: `APP_PORT` (default `8765`), `TZ` (default `Europe/Madrid`, it decides
what "today" means) and `KRONOS_DATA_DIR` (where `kronos.db` lives). Everything else is edited in Settings. The full
list is in [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md).

## Docs

- [`docs/FEATURES.md`](docs/FEATURES.md): everything the app does, tab by tab
- [`docs/CLI.md`](docs/CLI.md): the command line for people and agents
- [`docs/API.md`](docs/API.md): every endpoint (interactive docs at `/docs` once it runs)
- [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md): environment variables, settings and exchange rates
- [`docs/DATA.md`](docs/DATA.md): history and undo, backups and restore
- [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md): Docker, reverse proxy and security
- [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md): tests, migrations, code layout and how the demo GIF is made
- [`DESIGN.md`](DESIGN.md) and [`UI_GUIDE.md`](UI_GUIDE.md): the look and the rules of the interface
- [`docs/BUILD_PHASES.md`](docs/BUILD_PHASES.md): the roadmap

## License

[MIT](LICENSE)
