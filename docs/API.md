# API

Interactive docs at `/docs` once it's running.

**Entries**

| | |
|---|---|
| `POST /api/entries` | Create a day (with breaks; `fraction` < 1 — or `leave_hours` — for partial leave) |
| `POST /api/entries/preview` | The day this body would produce, validated and computed, written nowhere (`exists` flags a taken date) |
| `POST /api/entries/batch` | Apply one non-work type across many dates (optional `fraction` or `leave_hours`, `notes`) |
| `GET /api/entries` | List, optional `from`/`to` range |
| `GET · PUT · DELETE /api/entries/{date}` | Read, full replace (atomic break-set swap), delete |
| `POST /api/clock/in` · `/api/clock/out` | Start / finish today's work day with the **server's** clock in `TZ` (`at`, `date`, `breaks`, `dry_run`); another day than today needs `at` — there is no "now" on it |

Wherever a request takes a `fraction`, it takes `leave_hours` instead: the server converts
using the target in force on that date ("3h of vacation" rather than 0.375), per date in a
batch.

**Analytics**

| | |
|---|---|
| `GET /api/dashboard` | Week + month + cumulative summary |
| `GET /api/streaks` | Logging streak, on-target streak, all-time days logged |
| `GET /api/analytics/cumulative?as_of=` | Balance as of a date (API only — no UI since 2026-10-01) |
| `GET /api/analytics/cumulative-series?year=` · `?all=true` | The balance after each logged day of a year, plus what was carried into it (the dashboard's trajectory) — or the whole history, restarting each January 1st when the cumulative resets annually (the Year chart) |
| `GET /api/analytics/monthly` · `/yearly` | One row per calendar month / year |
| `GET /api/analytics/records` | Longest day, best month, longest streak, best/worst year |
| `GET /api/analytics/yoy` | This year vs. the same period last year |

**Configuration**

| | |
|---|---|
| `GET · PUT /api/config` | All app-level settings |
| `GET · PUT /api/config/daily-target-schedule` | The date-effective target timeline |
| `GET /api/config/countries` | The countries the picker can show with no network |

**Freelance**

| | |
|---|---|
| `GET · POST /api/freelance/sources` · `PUT · DELETE /api/freelance/sources/{id}` | Income sources, each with its `chain` of account ids (a source with blocks or payouts is a 409 on delete: archive it) |
| `PUT /api/freelance/sources/order` | The order of the sources, as a list of ids |
| `GET · POST /api/freelance/accounts` · `PUT · DELETE /api/freelance/accounts/{id}` | Accounts: a name, a kind and a currency (an account a payout went through is a 409 on delete: archive it; one in use is a 409 on a change of currency) |
| `PUT /api/freelance/accounts/order` | The order of the accounts, as a list of ids |
| `GET /api/freelance/blocks?from&to&year` · `POST /api/freelance/blocks` | Hour blocks; `hours` or `start_time` + `end_time`, optional `rate` and `fx_rate` overrides, optional `task_id` (a task of that source) |
| `GET · PUT · DELETE /api/freelance/blocks/{id}` | A block keeps its stored rate and exchange rate unless told otherwise |
| `GET · POST /api/freelance/projects` · `PUT · DELETE /api/freelance/projects/{id}` | The projects of a source (one whose tasks hold time is a 409 on delete: archive it) |
| `POST /api/freelance/projects/{id}/rules` · `DELETE .../rules/{rule_id}` | The rule from a date on: whether the machine counts, the minimum and the target of hours. The same date rewrites it, another date adds one |
| `GET /api/freelance/tasks?state&project_id` · `POST /api/freelance/tasks` · `GET · PUT · DELETE /api/freelance/tasks/{id}` | Tasks with their figures up to now: my minutes, the machine's, the task's, what is planned ahead of now, and what is left to the minimum and the target |
| `POST /api/freelance/tasks/{id}/my-time` · `POST` / `DELETE /api/freelance/blocks/{id}/tasks/{task_id}` | My time on a task, behind or ahead of now, over what is there (`share`: blocks that overlap are cut and gain the task), in one transaction; one more task on a block, or one task off it |
| `PUT · DELETE /api/freelance/machine-spans/{id}` | Move, resize or delete a machine span; one that comes to overlap another span of its task swallows it (`merged`) |
| `POST /api/freelance/blocks/{id}/to-machine` · `POST /api/freelance/machine-spans/{id}/to-mine` | A block of mine becomes a machine span of one of its tasks, or a span becomes a block of mine (one per day); one transaction, nothing is lost on a refusal |
| `POST /api/freelance/tasks/{id}/submit` · `/verdict` · `/reopen` | What happened to the task; a submit under the minimum goes ahead and says so in `under_minimum` |
| `GET /api/freelance/tasks/{id}/log` | Every span of the task, oldest first |
| `POST /api/freelance/tasks/{id}/machine-spans` | A machine span, closed, behind or ahead of now, in one call; one that overlaps another span of the task becomes one with it (`merged` lists what was swallowed) |
| `GET /api/freelance/task-money` | What the tasks paid per task earned, one row per event that counts (an event in a week its source has a payout for is left out): the lines the page adds to its sums next to the blocks |
| `GET /api/freelance/spans?from&to` | Every span that touches those days, oldest first: my blocks with or without a task and the machine spans of every task, each with its id (`b12`, `m7`) |
| `GET · PUT /api/freelance/client-timer` | What the client's own timer showed for a day of a source, typed (`minutes` null takes it away), with my clock of that day and the gap |
| `GET /api/freelance/bench?from&to` | Everything the bench draws between two days, in one call: the server's now, every open task and every task submitted in the range with its figure, its pay, its blocks (with every task id) and its machine spans, each marked `planned` when it starts at or after now, my blocks of no task, and the projects. Without `from` it starts at the earliest open task, without `to` it ends a week after today |
| `GET /api/freelance/tax-years` · `GET · PUT · DELETE /api/freelance/tax-years/{year}` | The tax inputs in force for a year (own, inherited, or the defaults) |
| `GET /api/freelance/summary?year=` | Totals, this week and month, per month and source, the four 130s (from the real expenses), the projection and its tax figures, and `flow`: the year's money in, split into `tax` (every 130 and the return, with its status and its deadline, and the "RETA" in `fees`, those that are expected and not written down included), `spent` (every other expense) and what is left |
| `GET /api/freelance/expenses?year=` · `POST /api/freelance/expenses` · `GET · PUT · DELETE /api/freelance/expenses/{id}` | What the activity costs, in euros: `date`, `category` (`reta`, `equipment`, `software`, `gestoria`, `internet`, `other`), `what`, `amount`, `paid_on` (null: still to pay), `deductible_share` (0 to 1) and `spread` (written off a part a year; when absent, equipment over 300 is). The same day, category, name and amount twice is a 409 |
| `PUT · DELETE /api/freelance/tax-payments/{year}/{period}` | A tax payment that was made (`Q1` to `Q4` for the 130, `year` for the return): `paid_on` and the `amount` really paid. Deleting it makes the period pending again |
| `POST /api/freelance/calc` | The calculator: hourly ⇄ daily ⇄ net yearly with every assumption in the body; pure |
| `GET /api/freelance/export.csv` | One row per block |
| `GET /api/freelance/payouts?from&to&source_id` · `POST /api/freelance/payouts` | What a source paid for an ISO week, with its `legs` (one per account of the chain); a second payout for the same source and week is a 409 |
| `POST /api/freelance/payouts/preview` | What a save of this body would answer, worked out and never saved |
| `GET · PUT · DELETE /api/freelance/payouts/{id}` | A saved payout |
| `GET /api/freelance/payouts.csv` | One row per payout |
| `GET /api/freelance/rate?from&to&on` | Units of `to` for one unit of `from` on a day, through the same rates as a payout; `{"rate": null}` when there is none |
| `GET /api/fx` · `GET /api/fx?date=` · `?currency=` | The ECB's reference rate per euro (the dollar's, unless `currency` names another), latest or the one in force on a date; always 200, `available` says whether there is one |
| `GET /api/currencies` | The currencies Kronos knows: code, name, kind (fiat or crypto), rate source and decimals |

**Data in and out**

| | |
|---|---|
| `GET /api/export.csv` · `/api/export.json` | Download entries |
| `GET /timesheet?from&to&detail&hours&notes&sign&theme` | The printable timesheet (HTML, not JSON) — every switch is a query parameter, so a URL is a report |
| `GET /timesheet/freelance?from&to&sources&hours&notes&sign&theme` | The freelance timesheet: one row per block for the sources listed (ids, comma-separated; every source when absent) |
| `POST /api/import/csv` | Bulk import from a Kronos-format CSV |
| `GET /api/backup` · `POST /api/restore` | Full JSON snapshot / restore (entries, settings, planner drafts, accounts and the freelance side) |
| `DELETE /api/data` · `POST /api/data/seed` | Wipe / sample data (admin, testing) |

**Time-off planner**

| | |
|---|---|
| `GET /api/plans?year=` · `POST /api/plans` | Drafts; draft one leave type across dates (re-drafts, skips logged dates; `fraction` or `leave_hours`) |
| `PUT · DELETE /api/plans/{date}` | Change a draft's type / share / note, or drop it |
| `POST /api/plans/commit` | Turn drafts into real entries (an existing entry wins) |
| `GET /api/plans/projection?year=` | Balance at Dec 31 on target and at pace, vacation left after the plan |

**Holidays and templates**

| | |
|---|---|
| `GET /api/holidays/countries` · `/subdivisions` | Lookups, proxied from Nager.Date (Spain's regions: the BOE table) |
| `GET /api/holidays/preview` · `POST /api/holidays/import` | Preview, then commit |
| `GET · POST /api/templates` · `DELETE /api/templates/{id}` | Day templates |
| `PUT /api/templates/order` | The order of the templates, as a list of ids |

**History**

| | |
|---|---|
| `GET /api/history?limit&before` · `GET /api/history/{id}` | The change sets, newest first; one with every row it changed |
| `POST /api/history/{id}/undo[?dry_run=true]` | Undo it (an undo's undo is a redo); `409` with `conflicts` when something is in the way |

Every write that changed something answers its change's number in `X-Kronos-Change`.

`GET /healthz` backs the container healthcheck, and `GET /api/version` says which version and
build the server runs (an open page compares the build with the one it loaded).
