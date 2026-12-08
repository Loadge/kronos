# Kronos ⏱️

> A self-hosted work-hours tracker for people who don't want to open a spreadsheet every morning —
> and, if you also freelance on the side, what those hours are really worth after tax.

Single-user. One SQLite file. Runs as a Docker container behind your own reverse proxy. No login
by default (a trusted network), and an optional sign-in — password, authenticator app, recovery
codes — for when it has to be reachable from outside (see [Sign-in](#sign-in)).

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688.svg)](https://fastapi.tiangolo.com/)
[![Tests](https://img.shields.io/badge/tests-pytest%20%2B%20Playwright-brightgreen.svg)](#tests)

![A tour of Kronos: Dashboard, Days, Weeks, Year and Freelance](docs/demo.gif)

---

## The idea

You have a contracted number of hours per day. Some days you work more, some less. Kronos
answers one question — **am I ahead or behind, and by how much?** — for this week, this month,
and every day since you started tracking.

Log a day in a few seconds, then get out of the way.

If you also work as a freelancer (an *autónomo*, by the hour, maybe paid in dollars), Kronos
logs those hours next to the working day — with their own rate, never touching the employee's
balance — and answers the second question: **what is the freelance side really worth** after
Social Security and income tax, quarter by quarter, and what would a rate have to be.

---

## Features

### Logging

- **One row per date.** Every day is `work`, `vacation`, `sick`, `holiday`, or `flex`
- **Work days** carry a start time, an end time, and any number of breaks — entered as a
  time range or as raw minutes
- **Partial leave.** A leave day can cover only part of the day — 3h of vacation, a 2h
  sick leave — with the hours worked in the rest of it logged on the same row. The Days tab
  has a slider in hours; the rest of the app shows `vacation · 3h`
- **Clock in / clock out** stamps the current time into the form, for logging as you go
- **Bulk logging** applies one non-work type across a whole date range in a single call
- **Day templates** stored server-side — one click fills a recurring shift
- **Public holiday import** by country and region, with a preview before anything is written
  (Spain from the official BOE list; other countries via [Nager.Date](https://date.nager.at/))
- **Free-text notes** per day, searchable across all entries
- **Freelance blocks** — several per day if need be, each with its hours (or a start and an
  end), a note and an income source; added, edited and removed from a panel under the form of
  the Days tab in two taps, with Undo. A block takes its source's rate and currency when it is
  saved, and a block in another currency than the euro takes the exchange rate of its own day,
  so a later rate never rewrites the past. They count
  for nothing on the employee side: not the target, not the balance, not the streaks, not the
  timesheet
- **Payouts and accounts.** What a source really paid for an ISO week is logged next to its
  hours, from the Days and Weeks tabs. The money goes through a chain of one to four accounts
  (a bank account, a wallet, cash, each with its own currency), set per source in Settings.
  Each account fills in the next one with the rate of the day until you type a number, and the
  figure of the last account is what the payout is worth

### The numbers

- **Week, month, and cumulative surplus/deficit** against your daily target
- **Year-over-year** — this year against the same period last year
- **Date-effective daily target.** If your contract changed mid-year, the target is a timeline,
  not a single number: every day is measured against the target in force *on that date*, so
  cumulative totals spanning the change stay correct
- **Non-work days zero out that day's target**, so period totals adjust on their own. A
  partial leave day zeroes only its leave share (3h off an 8h day leaves a 5h target for the
  hours you worked). `flex` days are the exception — they still charge the whole target,
  draining the surplus you banked
- **Vacation budget** tracking against an annual allowance, in fractional days (a 3h
  vacation on an 8h day uses 0.375 of it; budgets can be 22.5)
- **Time-off planner.** Pencil in vacation, holidays and flex days on a calendar before they
  happen and see where the balance lands at Dec 31 — *on target* (only leave moves it: flex
  drains, vacation is neutral) or *at your pace* — and how much of the vacation budget the plan
  leaves. Drafts don't touch the numbers until you commit them, block by block, with their notes.
  They show as dashed ghost days on every calendar, and the dashboard forecast counts them
  instead of assuming you'll take the whole remaining budget
- **Year tab** — a year-at-a-glance heatmap first (hover a day for its hours, Δ and
  note; click to open it in Days; a switch shows the freelance hours instead; once it scrolls
  away a compact copy stays pinned at the top with the switch and the year), then the
  **balance over time**: a chart you zoom by drawing a rectangle on it (wheel zooms at the
  cursor, shift+drag and the strip below pan, double-click resets; pinch and drag on the phone),
  with presets from *this month* to *all*, and a switch between the cumulative balance, net
  hours per day and per month — freelance hours stacked on the employee's bars — and freelance
  income per month. Whatever range the chart shows drives the rest of the page: the range's
  totals in a ledger (the freelance side too: billed, hours, €/h gross and after tax), the
  weekday pattern (Δ and average start → end), the distribution of daily surplus, and the
  records. The yearly table keeps carry-in between years
- **Freelance tab** (once an income source exists) — *this year, for real*: the gross billed,
  hours, €/h gross and net, each month as a bar, the **modelo 130** quarter by quarter (20 % of
  the net yield since 1 January less what earlier quarters paid, with its deadline and status),
  and the year carried to Dec 31 from the hours you plan to bill a week: gross → expenses → RETA
  (its tramo) → IRPF → net. Then a **rate calculator**: hourly ⇄ daily ⇄ net yearly, three
  linked fields (with a shortcut to the freelance options and back: change an input, see what it
  does), in euros or dollars at the ECB's rate or one you type, every assumption on view
  (billable days — 220 or the calendar's —, hours a day, the salary of the job, expenses, tarifa
  plana, start-up reduction), with the waterfall of where each euro goes and how the IRPF is
  paid. The tax maths lives in one place per country: Spain has `backend/app/services/tax.py`
  with the year's figures in `backend/app/data/fiscal_es.json` (Spain, Andalucía; estimates,
  check with an adviser), and any other country chosen in Settings gets `tax_simple.py`, which
  sets aside a share of every payment (30% by default) and shows no quarterly 130. `taxes.py`
  picks between the two. The
  browser shows what the API computes and keeps no copy of the formulas

### The app itself

- **Dashboard** — one number (the cumulative balance) next to its **trajectory**: the balance
  day by day this year, then a dashed line to where it lands on Dec 31 at this rate. Week,
  month and *vs last year* as three chips; the current week as a strip of seven tiny bar
  charts (a day opens in Days); the vacation budget as notches (used · planned · left);
  quick-log pills only while today has no entry. With an income source, a freelance card: hours
  and gross this week and this month, what to set aside for the tax office, eight weeks of
  hours as a sparkline
- **Logging and on-target streaks**, with milestone toasts at 30 / 100 / 365 days
- **Plan tab** — a year strip of twelve mini months picks the working month; click or drag to
  draft, one ledger for drafts and the time off already logged ahead (commit, remove, delete,
  or open a day in the Days tab from there; logged and past days on its calendar open in Days too)
- **Days** tab — the same year strip picks the month, a calendar picks the day; the **Employee**
  card (type, times, breaks, notes), under it the day as a ribbon you can drag (the day, its
  breaks and its blocks) and, with an income source, the **⚡ Freelance** card.
  **Weeks** tab for the full searchable history — a dense table, a row opens its day, a
  separator with the subtotal per month, notes always visible in the last column; with a
  source, an **Employee · ⚡ Freelance** switch, the freelance side filtered by source (none,
  one, several, all) with the selection's total
- **Settings** behind the gear at the right of the header: three groups — **Employee** (Work,
  Leave, Holidays, Profile, Templates), **Freelance** (income sources with their rates and
  chains, the accounts, taxes per year, the projection, the currency) and **General** (Country
  and number format, Data) — a section index under the open group
  (two dropdowns on the phone), a card per section. No save buttons: a field saves itself half
  a second after you stop typing, a switch at once, and the card says *saved ✓*
- **Command palette** (<kbd>.</kbd>), keyboard shortcuts, a dark brass look (dark only, there
  is no theme switch)
- **Year dial** (<kbd>K</kbd>, the logo or the dashboard's tile): the year as a chronograph
- **PWA-installable**, with a service worker for the app shell. A banner says when the server
  is out of reach, and an *Update ready* pill when the server runs a newer build than the page
- **CSV import/export** and full JSON backup/restore
- **Currency** — sources and accounts take any currency of the catalogue (the euro, the ones
  the European Central Bank publishes and a few coins priced by CoinGecko); everything is added
  up in euros with the rate of the day, asked for only when a view needs it (see *A note on
  exchange rates*)
- **Country and number format**: the country picks the tax module and the holidays' default,
  and the format decides how numbers are written (1,234.56 or 1.234,56)
- **A CLI for agents** — `bin/kronos.py` reads and logs days through the HTTP API from a
  terminal, a script or a bot: `today`, `balance`, `days`, `plan`, `log`, `clock in|out`,
  `holidays import`, `backup` / `restore`, each with `--json` and `--dry-run`, against
  `local`, `int` or `prod` — a write to prod takes a backup first
- **Tasks and time in parallel** — a source has projects and a project has tasks. A task
  collects my time (ordinary freelance blocks that carry the task) and its machine's time (a
  model writing an answer, a build), which can run while I am on another task. The hours of
  a task join both with every overlap counted once, so the tasks can add up to more than my
  clock. Nothing runs: time is written by hand as closed blocks and spans. A task has a range,
  from the moment it started to the moment it was submitted (an open task has no end): time
  written on it must lie inside, while a block with no task may be dated anywhere. Time ahead
  of now is a plan: it counts nothing until its time comes, and a block that straddles now
  counts up to now. My blocks never overlap one another; the machine's spans of one task do
  not either, they merge.
  How the time counts (whether the machine counts, the minimum and the target of
  hours) is a rule of the project with a start date. `bin/kronos.py task` drives it; the
  screen comes in a later phase
- **Printable timesheets** (Weeks → **PDF**, and **⚡ PDF** on the freelance side: the blocks of
  a range for the sources you tick, in their currency and in euros) — a month, a year, or any
  range as a clean A4 document:
  every calendar day, hours as 7.50 or 7:30, *Compact* (hours only) or *Full* (target, Δ, running
  Σ), optional notes column and signature lines, light or dark, your name and employer from
  Settings → Profile. Month sections with subtotals when the range spans months; "not logged"
  flags a past work day without an entry. The browser's *Save as PDF* is the PDF — no
  server-side dependency

### Keyboard

| Key | |
|---|---|
| <kbd>P</kbd> <kbd>D</kbd> <kbd>W</kbd> <kbd>Y</kbd> <kbd>F</kbd> <kbd>S</kbd> | Plan · Days · Weeks · Year · Freelance · Settings — the accented first letter of a tab is its key |
| <kbd>K</kbd> | The year dial |
| <kbd>.</kbd> | Command palette |
| <kbd>Ctrl</kbd>+<kbd>Enter</kbd> | Save the current form |
| <kbd>Ctrl</kbd>+<kbd>Z</kbd> | Undo the last change made from this tab (outside a field) |
| <kbd>Esc</kbd> | Close an overlay, leave a field, cancel an edit — otherwise back to the Dashboard from any tab |

---

## Stack

| Layer | Tech |
|---|---|
| Backend | FastAPI · SQLAlchemy 2 · Alembic · Pydantic |
| Frontend | Jinja2 · Alpine.js · Pico CSS — the charts are hand-drawn SVG |
| Storage | One SQLite file (WAL mode) on a Docker volume |
| Vendored | Every JS/CSS dependency lives in `backend/static/vendor/` — **no build step, no CDN calls, no npm** |

---

## Quick start

### Docker

```sh
git clone https://github.com/Loadge/kronos.git
cd kronos
docker compose up -d
```

Open **http://localhost:8765**. First boot runs `alembic upgrade head` and seeds default settings.

The build runs the test suite (everything except the Playwright e2e tests) in an intermediate
`test` stage, and the `runtime` image copies a marker file out of it — so the tests always run,
and if any fail, or none are collected, you don't get an image and the running container is left
alone.

### Reverse proxy

Point your proxy at `http://<host>:8765`. Uvicorn runs with `--proxy-headers`, so the real
client IP reaches the logs.

```nginx
location / {
    proxy_pass         http://127.0.0.1:8765;
    proxy_set_header   Host $host;
    proxy_set_header   X-Real-IP $remote_addr;
    proxy_set_header   X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header   X-Forwarded-Proto $scheme;
}
```

Works with NGINX Proxy Manager, Caddy, Traefik, and friends.

### Local development

Requires Python 3.12+.

```sh
make install          # pip install -r requirements-dev.txt
make migrate          # alembic upgrade head
make seed             # ~3 months of realistic sample data
make run              # uvicorn on :8765 with --reload
```

---

## Configuration

Environment variables:

| Var | Default | |
|---|---|---|
| `APP_PORT` | `8765` | Internal and published port |
| `TZ` | `Europe/Madrid` | Decides what "today" means everywhere in the app |
| `KRONOS_DATA_DIR` | `/app/data` (container) · `./data` (local) | Where `kronos.db` lives |
| `DATABASE_URL` | derived from `KRONOS_DATA_DIR` | Full override for the SQLAlchemy URL |
| `KRONOS_FX_URL` | the ECB's daily XML | Where the exchange rates come from (the dollar and every other currency the ECB publishes); `""` switches every fetch off (tests, an air-gapped Kronos). `KRONOS_FX_HIST90_URL` / `KRONOS_FX_HIST_URL` override the two dated documents |
| `KRONOS_CRYPTO_URL` | CoinGecko's API | Where the price of a coin comes from; `""` switches every fetch off |
| `KRONOS_AUTH` | `off` | `on` turns the [sign-in](#sign-in) on; anything else (or unset) keeps Kronos open, as it always was |
| `KRONOS_SETUP_CODE` | *(random, printed in the log)* | Fixes the one-time code the first enrollment asks for (12 characters or more; a shorter one is ignored) |
| `KRONOS_SESSION_DAYS` · `KRONOS_SESSION_IDLE_DAYS` | `30` · `7` | A browser stays signed in at most this long, and less if unused this long |
| `KRONOS_COOKIE_SECURE` | `auto` | `auto`: the session cookie is `Secure` when the request came over HTTPS (the proxy's `X-Forwarded-Proto` counts); `true` / `false` force it |
| `KRONOS_FORWARDED_ALLOW_IPS` | `*` | Whose `X-Forwarded-For` / `-Proto` uvicorn believes. `*` believes anyone who reaches the port; with the sign-in on, set it to your proxy's address, or a client can claim any address for the access log and the sign-in pause |
| `KRONOS_SECRET_KEY` | *(none)* | The key that encrypts the authenticator secret, given directly (a Docker secret, the host's environment); `python -m app.auth_admin new-key` makes one. When set, no key file is used |
| `KRONOS_SECRET_KEY_FILE` | `<repo>/keys/kronos.key` · `/app/keys/kronos.key` (container, own volume) | Where that key lives otherwise; made on the first enrollment, mode 0600 |
| `KRONOS_PASSKEY_RP_ID` | *(the host name the browser used)* | The site id passkeys are bound to. Set it when Kronos answers under several names (a passkey made under one name does not work under another) |
| `KRONOS_CONFIRM_MINUTES` | `5` | How long a browser stays confirmed for the delicate changes |
| `KRONOS_HISTORY_DAYS` | `365` | How long the history of changes keeps its change sets (at most the newest 5,000 in any case) |
| `KRONOS_ACCESS_LOG_DAYS` | `180` | How long the access log keeps its lines (at most the newest 20,000 in any case) |
| `KRONOS_TRUSTED_ORIGINS` | *(none)* | Extra `https://host` origins allowed to send writes, for a proxy that does not pass the original `Host` on |

Everything else is runtime-editable from the Settings tab or `GET`/`PUT /api/config`, and lives
in the `settings` key-value table:

| Setting | Default | |
|---|---|---|
| `daily_target_hours` | `8.0` | Today's contracted hours per work day |
| `daily_target_timeline` | *(derived)* | JSON `[{effective_from, hours}, …]` — the date-effective target history. Editing the single field above appends to this without destroying past rows |
| `cumulative_start_date` | `2025-01-01` | Where the all-time running total begins |
| `reset_annually` | `false` | Auto-advance the cumulative start to Jan 1 each year |
| `work_week_days` | Mon–Fri | Which weekdays count toward the schedule |
| `vacation_budget_days` | `0` | Annual vacation allowance shown on the dashboard; halves allowed (`22.5`) |
| `default_start_time` · `default_end_time` | `09:00` · `17:00` | Pre-filled on the Days tab |
| `holiday_country` · `holiday_region` | *(none)* | Selection remembered for holiday import |
| `country` · `number_format` | `ES` · `en-US` | The country picks the tax module and the holidays' default; the format is how numbers are written (`en-US` 1,234.56, `es-ES` 1.234,56) |
| `profile_name` · `profile_employer` · `profile_extra` | *(empty)* | Printed in the timesheet header; blank lines are left out |
| `freelance_hours_per_week` · `freelance_days_off` | `0` · `0` | The Freelance tab's projection to Dec 31: the hours you plan to bill a week, and the days off a year (spread over it) |

The freelance side keeps its own tables, edited from Settings → Freelance or the API: **income
sources** (name, hourly rate, a currency, one default and the chain of accounts it is usually
paid through; a source with blocks or payouts is archived, not deleted), the **accounts** (name,
kind and a currency; an account a payout went through is archived, not deleted, and keeps its
currency) and the **tax inputs per year** (the gross salary of the job held at the same time,
tarifa plana, the 20 % start-up reduction, the share of each payment set aside — 40 % by default
—, gestoría and other deductible expenses). A year without values of its own uses the latest
earlier year's. The fiscal figures themselves (RETA tramos, IRPF scales, the 130's deadlines)
live in `backend/app/data/fiscal_es.json`, one block per year; a year without a block uses the
latest earlier one, and the page says so. With a country other than Spain, only the share set
aside applies (30% when none was written).

### A note on exchange rates

Kronos never calls the European Central Bank on a timer. It asks when a view needs a rate —
Settings → Currency, the calculator in dollars — and when a block or a payout in another
currency than the euro is saved, for the rate of its own date (a weekend takes Friday's); each
document at most once an hour. The price of a coin comes from CoinGecko in the same way. The
block keeps that rate for good, editable by hand, so an old amount never moves. A block saved
while the ECB is unreachable counts its hours but not its money until you set a rate. Set
`KRONOS_FX_URL=""` to switch fetching off entirely (and `KRONOS_CRYPTO_URL=""` for the coins).

### A note on the target timeline

If you've always worked the same hours, ignore this — the single "Daily target hours" field is
all you need.

If your contract changed (say 8h → 6h in June), set it under *Advanced: my contracted hours
changed over time*. Without it, a single global target silently misprices every day on the other
side of the change, and your cumulative balance is wrong by hundreds of hours. With it, each day
resolves against the row in force on that date.

---

## Sign-in

Off by default: with `KRONOS_AUTH` unset, Kronos has no login and sets no cookie, exactly as before,
and is meant for a trusted network (a VPN, a private proxy). To reach it from outside, turn it on.

**Turning it on**

1. Set `KRONOS_AUTH=on` (in `docker-compose.yml`'s environment, or Portainer's stack variables)
   and restart. Serve it over **HTTPS** (your reverse proxy): the password and the session cookie
   must never cross the internet in clear. Set `KRONOS_COOKIE_SECURE=true` as well, and
   `KRONOS_FORWARDED_ALLOW_IPS` to the proxy's address, so only the proxy can say where a request
   came from.
2. The first boot prints a **one-time setup code** in the log:

   ```sh
   docker logs kronos 2>&1 | grep -A3 "setup code"
   ```

   It proves that the person enrolling runs the server: without it, whoever opened the address
   first could claim your Kronos. A restart prints a new one until somebody enrolls.
3. Open Kronos: it sends you to **/setup**. Type the code, a user name and a password (10
   characters or more), scan the QR code with an authenticator app (Google Authenticator, Aegis,
   1Password, Bitwarden…), type the 6-digit code it shows, and **save the ten recovery codes**.
   They are shown once. Each one signs you in once without the phone.

**Every day** — user name, password and the app's code at `/login`, or **🔑 Sign in with a passkey**. The browser stays signed in
for 30 days (7 if unused). Settings → General → **Security** has: the signed-in devices (sign one
out), **Close all sessions** (every browser, this one too; optionally the CLI tokens as well), the
**CLI tokens**, the passkeys, new recovery codes and a new password (a new password signs the
other devices out).

**Confirming it's you.** The delicate changes — new recovery codes, a new password, adding or
removing a passkey, making a CLI token — first ask you to confirm it's you, with the **strongest
way you have**: with a passkey, the passkey (a phished password and authenticator code then
cannot renew your codes or add a key and lock you out); without one, the password and the
authenticator's code. The password and a **recovery code** always work too (it is spent): the
way back when the key is lost. A confirmation lasts 5 minutes in that browser
(`KRONOS_CONFIRM_MINUTES`), is never given by signing in, and is in the access log with how it
was given. The page asks by itself when a change needs it (`403` with `X-Kronos-Confirm:
required` from the API) and sends the change again once you have confirmed.

**Passkeys** (a YubiKey, a phone, a password manager) are added in Settings → Security (it asks
you to confirm it's you first, so a stolen open session cannot add its own key). Then the sign-in
page offers **Sign in with a passkey**: touch the key and type its PIN (or use your fingerprint),
and you are in — no password, no code. The PIN is required, which makes the passkey two factors on
its own, and a passkey only ever answers the site it was made for, so it cannot be phished. The
checking is Yubico's `fido2` library; Kronos keeps only public keys, spends each challenge once
within five minutes, and refuses a key whose signature counter goes back (a copied key). A passkey
still signs you in while the password sign-in is paused after someone's wrong guesses. Passkeys
need HTTPS (or `localhost`) and Kronos opened by its **name**, not an IP address; a passkey made
on one name does not work on another (`KRONOS_PASSKEY_RP_ID` to pin it).

**The access log** (Settings → General → Access log) lists every way in and every refusal, newest
first: when, what (signed in — and how: password and code, recovery code, which passkey —, failed,
signed out, a device signed out, all sessions closed, a restore, a token made, revoked or used, a
passkey added or removed, the password or the recovery codes changed), who, from which address
and browser, and why a refusal was one: *unknown user name*, *wrong password*, or *right password,
wrong code* — and when that last one happens, the log says in red that your **password is known**
until you change it. Right after a sign-in, the page says how many failed attempts came since
your last visit. Repeated noise from one place (tries while paused, wrong setup codes, failed
passkeys) is one line with a count; lines older than `KRONOS_ACCESS_LOG_DAYS` go. The log is never
in a backup, and survives a `reset` (with a line saying so). From the server:
`docker exec kronos python -m app.auth_admin log [--failures]`.

**The CLI and agents** cannot type a code: make a **CLI token** in Settings → Security and give it
to `bin/kronos.py` as `KRONOS_PROD_TOKEN` (or `_LOCAL_`, `_INT_`) in `kronos.env`. It is shown
once and kept only as a fingerprint. When you make it you choose, for good, what it may do:

- **Read only** (the default choice) — every read, the backup download, and the three POSTs that
  only compute (`/api/entries/preview`, `/api/freelance/payouts/preview`, `/api/freelance/calc`).
  Any other POST, PUT, PATCH or DELETE answers **403** and changes nothing. The clock's `dry_run`
  counts as a write (it shares its address with the real clock-in). Enough for `smoke.py`,
  `kronos check`, `today`, `days`, reports and dashboards.
- **Read and write** — everything the browser can do with your data (the CLI's `log`, `clock`,
  `plan`, `restore`…).

No token, of either kind, can manage the sign-in: no new tokens, no password, no sessions. A scope
cannot be changed later: make a new token and revoke the old one. `kronos check` says what its
token may do (`access: read only`). For the deploy checks, a read-only `DEPLOY_TOKEN` in
`deploy.env` is all they need (see below).

**The authenticator secret is encrypted.** Passwords, recovery codes, sessions and tokens are
stored only as hashes; the authenticator secret cannot be (the server computes the codes from it),
so it is sealed with AES-256-GCM under a key that is **not in the database**: `KRONOS_SECRET_KEY` if
you give one, else a key file made at the first enrollment — in Docker on its own volume,
`kronos-keys`, apart from `kronos-data`. A copy of `kronos.db` alone opens nothing. **Back the key
up separately from the database.** Without it, the authenticator codes stop working (Kronos says so
with a 503 and a line in the log; it never makes a new key over a sealed secret), while the
recovery codes still sign you in; put the key back, or `reset`. A Kronos enrolled before the
encryption seals its secret at the next start.

```sh
docker exec kronos python -m app.auth_admin status       # the key's id and place, and whether it opens the secret
docker exec kronos python -m app.auth_admin rotate-key   # a new key; the old file is kept as kronos.key.old-<time>
docker exec kronos python -m app.auth_admin new-key      # print a key, for KRONOS_SECRET_KEY
```

**Locked out?** From the server's shell (whoever has it already holds the database):

```sh
docker exec kronos python -m app.auth_admin status
docker exec kronos python -m app.auth_admin close-sessions [--tokens]   # sign every browser out
docker exec kronos python -m app.auth_admin reset --yes                 # lost phone AND codes
```

`reset` forgets the enrollment (password, authenticator, codes, sessions, tokens) and keeps every
hour; the next visit goes back to /setup with a new setup code in the log.

**What protects what**

| | |
|---|---|
| Password | scrypt (N=2¹⁵, r=8, p=1), salted; a wrong user name takes as long to refuse as a wrong password |
| Second factor | TOTP (RFC 6238, 30 s, 6 digits), one step of clock drift allowed, and each code works **once**; its secret sealed with AES-256-GCM under a key kept outside the database (a wrong or missing key is detected and said, never misread) |
| Guessing | five wrong sign-ins in a row are free, then 30 s, 60 s, … up to 15 min; kept in the database, so a restart does not reset it |
| Sessions | a random token in an `HttpOnly`, `SameSite=Lax` cookie (`Secure` over HTTPS), stored as its SHA-256; a new one on every sign-in; ended on the server by sign-out, "close all", a password change, 30 days or 7 idle |
| CSRF | every write from a browser carries the session's own token in `X-CSRF-Token`; a write whose `Origin` or `Sec-Fetch-Site` says another site is refused, the sign-in itself included |
| Redirects | `?next=` after the sign-in only ever goes to a path of this site |
| Delicate changes | confirmed with the strongest way you have (a passkey if you have one), for 5 minutes, in that browser only |
| Passkeys | WebAuthn checked by Yubico's `fido2`: user verification (PIN / biometrics) required, challenges single-use for 5 minutes (at most 50 waiting), the origin and the site id checked, a counter that goes back refused; only public keys stored |
| Access log | every way in and every refusal with its reason, address and browser; noise merged; bounded in age and size |
| CLI tokens | stored as SHA-256; read-only or read-and-write, fixed when made; a read-only token's writes are a 403 at the gate, before any route runs |
| Data | who may sign in is not data: no backup carries it, a restore refuses a file that does, and neither restore nor "wipe all data" touches the enrollment |
| Restore | signs every browser out and revokes every CLI token, in the same transaction as the data, so no session outlives the state it was opened on |

If you turn the sign-in off again, Kronos is open again (the enrollment is kept for the next time).

---

## History and undo

Every change to your data is kept, with what it changed: Settings → General → **History** lists
them newest first — *Logged a day*, *Changed 2026-04-14*, *Confirmed a payout*, *Changed the
settings*, *Restored a backup*, *Wiped all data* … — with who made it (you in a browser, a CLI
token by name, the CLI) and each row before and after (*day 2026-04-14 changed: end_time 17:00 →
18:30 · break of 2026-04-14 added*). A save's toast offers **Undo** for a few seconds, and
<kbd>Ctrl</kbd>+<kbd>Z</kbd> undoes the last change made from that tab. `kronos history` and
`kronos undo N` do the same from a terminal.

**How it works.** Each request that writes is one *change set*; every row of the data tables it
inserts, updates or deletes is read from the database before and after — cascades, the bulk
statements of a wipe or a restore and the rows the database deletes along (`ON DELETE CASCADE`)
included — and stored in the same transaction as the change (a request that fails leaves no
trace). Who may sign in, sessions, tokens and the log are never in it. Not in a backup either.

**What undo does.** It puts every row of the set back as it was, in one transaction, and the undo
is itself a change (undoing it is a **redo**; a chain of undos has one live end, the others are
marked "undone by #n"). It refuses, with the reasons and a button for each, when:

- a row is no longer as the change left it — a later change touched it: *"day 2026-04-14: it
  was changed since — Undo #12 first"* (a row changed and changed back is fine: it is the state
  that counts);
- the undo would remove a row something still uses — *an income source with a block*;
- a row it would put back points at something gone — *a block whose source was deleted since*;
- a row it would put back lost its id to a newer one, in a table whose ids others point at (a
  source, an account, a payout). Where nothing points at the ids (breaks, blocks, legs, chain
  links, templates), the row simply comes back under a new id.

The dry run (`?dry_run=true`, `kronos undo N --dry-run`) says what would be removed, put back and
changed back. A change set larger than 100,000 rows is noted but not kept. Change sets older than
`KRONOS_HISTORY_DAYS` (365) go, and at most the newest 5,000 are kept.

---

## Data and backups

The database is `kronos.db` at **`/app/data/`** inside the container, on the **`kronos-data`**
named volume.

- **From the UI** — Settings → General → *Download backup* writes a portable JSON snapshot
  (entries, planner drafts, accounts, freelance sources / blocks / payouts / tax years, settings)
  that *Restore from file* reads back. CSV import sits next to it, and the CSV exports are
  buttons at the top of the Year tab.
- **From the API** — `GET /api/backup` and `POST /api/restore`.
- **From the host:**

  ```sh
  docker run --rm -v kronos-data:/data -v "$PWD":/out alpine \
    sh -c 'cp /data/kronos.db /out/kronos-$(date +%F).db'
  ```

**Backups and the sign-in.** Who may sign in is never part of a backup: no user, password,
authenticator secret (sealed or not), key, session, CLI token or recovery code is written into
one, and `POST /api/restore` **refuses a file that carries any** (a 422 naming the keys) instead of
quietly dropping them. Restoring onto another machine, you enroll there yourself first (with the
sign-in on, a restore needs someone signed in). And a restore replaces what every open session
was looking at, so it **signs every browser out and revokes every CLI token** — the one that
restored included — in the same transaction as the data: both happen or neither does. The
enrollment of this machine (password, authenticator, recovery codes) stays; you sign in again.
"Wipe all data" brings nothing in, and leaves the sessions alone.

With the sign-in on, keep a copy of the **key** too (`docker run --rm -v kronos-keys:/k -v "$PWD":/out
alpine cp /k/kronos.key /out/`), somewhere else than the database copies: together they open the
authenticator secret, apart they do not.

> Restore **wipes existing data first**. SQLite checkpoints the WAL on connection close; for a
> tighter guarantee, stop the container before copying the file directly.

Backups are **version 12**. Version 12 stops anything from running: there is no `freelance_timers`
and every machine span has its `ended_at`. A file of version 11 or older that still holds running
time, or a machine span that never ended, restores by the rule of migration 0020: the span ends
at the moment of the restore, and my running time becomes blocks from its start to then (on the
tasks it was on, one per day, cut around the blocks the file already has). Version 11 gave a task
its range: it carries `started_at` and
`submitted_at` (`submitted_on` stays and is always its date). A file of version 10 or older restores
with the rule of the migration: the start is the earliest of the task's timed blocks, machine spans
and running time (00:00 of the day of a block entered as hours), else the day of the restore, and a
`submitted_on` without a time is 23:59. Version 10 brought shared time: a block carries `also_task_ids`, the
other tasks it is shared with besides its `task_id`, and my running time is a list,
`freelance_timers`, one row per task I am on (a file of version 9 or older, with its one
`freelance_timer`, still restores). Version 9 brought what a task pays: every project rule carries
`pay_per_task` and, when it is on, `on_submit`, `on_accept`, `hourly_rate`, `hourly_from` and
`hourly_cap`; a file of an older version has none, and its rules are by the hour. Version 8 brought the client timer's totals of a day, typed by
hand (`freelance_client_timer`); they are data, so a restore wipes them. Version 7 brought the tasks: the projects of the sources with their
dated rules, the tasks, the task of a block, the machine spans and my running time. Tasks,
spans and the running time are data, so a restore wipes them; projects go with the sources.
Version 6 dropped what the chains replaced: an account's `role`, a
source's two default accounts and a payout's sent side. Version 5 brought the chain of accounts
and the hand-made order: every account and every source carries its `position`, a source its
`chain` (the accounts it is usually paid through) and a payout its `legs`, from the first
account to the last. Version 4 brought the freelance payouts (what each source paid for each
ISO week, with its exchange rate) and the accounts; version 3 brought the freelance side: the
income sources (with their
ids, which the blocks and payouts reference), the hour blocks with the rate, currency and
exchange rate they were saved with, and the tax inputs per year; version 2 added every entry's
`fraction`. Older
files still restore (whole days, no freelance, and a payout or a source without its chain is
given one by the rule the migration used); an older Kronos refuses a newer file rather than
silently dropping what it does not know. The entries CSV has a `fraction` column for the same
reason — a CSV without it imports as whole days — and the freelance blocks and the payouts have
a CSV each (`GET /api/freelance/export.csv` and `GET /api/freelance/payouts.csv`, export only).

---

## The CLI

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
starts with `kronos.py guide`, which prints [`docs/AGENT_GUIDE.md`](docs/AGENT_GUIDE.md): the
model, what Kronos refuses and the recipe. Kronos does not import files; the agent reads the
record and writes the spans.

- **Targets.** `--target local|int|prod` (default `local`). URLs come from `KRONOS_LOCAL_URL`,
  `KRONOS_INT_URL`, `KRONOS_PROD_URL` — in the environment or in a git-ignored `kronos.env`
  next to the repo root (copy `kronos.env.example`); the environment wins. `local` falls back to
  `http://localhost:8765`; `int` and `prod` must be set. `kronos targets` shows what resolved.
- **Sign-in.** A target with its sign-in on needs a CLI token: `KRONOS_LOCAL_TOKEN`,
  `KRONOS_INT_TOKEN`, `KRONOS_PROD_TOKEN`, from the environment or `kronos.env` like the URLs. It is
  sent as `Authorization: Bearer …`, never printed (`kronos targets` only says where it came from),
  and a warning is printed if it would cross plain `http://` to another machine. A redirect is not
  followed (the token would go with it): the CLI stops and names the address to set instead.
- **`--json`** on every command prints the API's own payloads (errors as `{"error", "exit"}`).
- **`--dry-run`** on every write prints the request and asks the server what the day *would*
  look like (`POST /api/entries/preview`, `dry_run` on the clock endpoints, the holiday
  preview) — nothing is written.
- **A write to `prod` takes a backup first** — `GET /api/backup` into `backups/prod/` (or
  `KRONOS_BACKUP_DIR`), the newest 50 kept — and refuses to go on if that fails. A backup taken
  less than ten minutes ago is reused, so an agent that makes many small writes does not fill
  the folder with its own snapshots. `restore` wipes before loading, so it always takes a fresh
  backup, on every target, and needs `--yes`.
  It also revokes every CLI token, its own included: make a new one before the next command.
- `log` on a date that is already logged fails unless `--replace`; a range of dates takes one
  leave type and never overwrites. Dates are `2026-10-27`, `today`, `yesterday` or `A..B`.
- **Tasks.** A task is named, any case; `--project` tells two of the same name apart. A
  moment is `20:28` (today) or `2026-12-02T20:28`, and without `--at` the server's clock is
  used for a start or a submission. Every block and span is written whole, with its start and
  its end; `task here`, `task leave` and `task machine` stay as names that exit 2 and say what
  to use instead. A span of the machine that overlaps one the task already has becomes one
  with it. On these commands `--dry-run` prints the request and sends nothing.
- `check` is a GET-only report of every read the CLI relies on — safe on prod; the deploy
  scripts run it after `smoke.py`. It ends with what the CLI may do there: `access: open (the
  sign-in is off)`, `read only`, `read and write` or `not signed in`.
- Exit codes: 0 ok · 1 the API refused · 2 usage · 3 target unreachable (or the backup failed) ·
  4 not signed in (no token, or the token was refused — the message names the variable to set).

---

## API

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
| `GET /api/freelance/summary?year=` | Totals, this week and month, per month and source, the four 130s, the projection and its tax figures |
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
| `GET /api/backup` · `POST /api/restore` | Full JSON snapshot / restore (entries, settings, planner drafts, accounts and the freelance side). Never any sign-in data (a file with some is refused); a restore signs every browser out and revokes every CLI token, and says how many in `closed_sessions` · `revoked_tokens` |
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

**Sign-in** (only with `KRONOS_AUTH=on`; otherwise 404, except `status`)

| | |
|---|---|
| `GET /api/auth/status` | Is the sign-in on, is somebody enrolled, who is asking (public) |
| `POST /api/auth/setup/begin` · `/setup/complete` | The enrollment: the setup code, name and password, then the authenticator's code; answers the ten recovery codes once |
| `POST /api/auth/login` · `/logout` | Sign in (password and `code`, or a `recovery_code`) / out |
| `GET /api/auth/sessions` · `DELETE /api/auth/sessions/{id}` | The signed-in browsers; sign one out |
| `POST /api/auth/sessions/close-all` | Every browser, this one too (`include_tokens` revokes the CLI tokens as well) |
| `GET · POST /api/auth/confirm` | Whether this browser is confirmed, and the ways it may be; confirm with `{password, code}` or `{password, recovery_code}` |
| `POST /api/auth/confirm/passkey/begin` · `/complete` | Confirm with a passkey |
| `POST /api/auth/recovery-codes` · `/password` | Ten new codes / a new password `{new_password}` (both need a confirmation) |
| `POST /api/auth/passkey/login/begin` · `/complete` | Sign in with a passkey (public, like `/login`) |
| `GET /api/auth/passkeys` · `DELETE /api/auth/passkeys/{id}` | The passkeys |
| `POST /api/auth/passkeys/register/begin` · `/complete` | Add one: `{name, password, code}`, then the browser's answer |
| `GET /api/auth/events?limit&before&failures` | The access log, newest first (`before` pages back by id) |
| `GET · POST /api/auth/tokens` · `DELETE /api/auth/tokens/{id}` | The CLI tokens: `{name, scope}` with `scope` `read` or `read_write` (required, fixed for good); a new one is answered once |

With the sign-in on, everything but the static files, `/healthz`, the manifest, the service worker,
`robots.txt`, the two sign-in pages and the public `/api/auth` calls answers 401 to nobody (a page
is redirected to `/login`), and a browser's writes need `X-CSRF-Token`. `/docs` is behind it too.

**History**

| | |
|---|---|
| `GET /api/history?limit&before` · `GET /api/history/{id}` | The change sets, newest first; one with every row it changed |
| `POST /api/history/{id}/undo[?dry_run=true]` | Undo it (an undo's undo is a redo); `409` with `conflicts` when something is in the way |

Every write that changed something answers its change's number in `X-Kronos-Change`.

`GET /healthz` backs the container healthcheck, and `GET /api/version` says which version and
build the server runs (an open page compares the build with the one it loaded).

---

## Tests

```sh
make test             # pytest — in-memory SQLite, no container needed
make lint             # ruff check + format --check
make e2e              # Playwright end-to-end suite (see below)
make check            # lint, then test, then e2e — what to run before a deploy
make snapshots        # the key screens against their baselines, in the CI image (needs Docker)
make cli-check        # the CLI's GET-only report against SMOKE_URL
```

**About 1,500 tests** (`pytest --collect-only`), in `tests/unit`, `tests/api` and
`tests/integration`, grouped here by what they cover:

| Suite | |
|---|---|
| **Unit** | Net-hours math, break conversions, ISO week/month boundaries, `DayType`, `WorkEntry` properties, the daily-target schedule value object, settings service, partial-day target/net/summary math, the time-off projection, the timesheet rows / totals / hour formatting, the tax engine (two reference cases worked by hand to the cent, the RETA tramos, the IRPF scales, the quarterly 130, the one rounding rule), the freelance sums and the weeks left in a year, the CLI's pure parts (target resolution — env beats file, `int`/`prod` must be set — the `kronos.env` parser, date / time / break arguments, the request `log` builds, backup retention and the fail-closed safety backup) |
| **API** | Every router — happy paths plus validation failures: duplicate date, end ≤ start, break longer than the span, day-type transitions, invalid config, what a partial leave day may carry, fraction round-trips through backup and CSV, `leave_hours` resolving per date against the schedule, the preview that writes nothing, clock in / out with a pinned server clock, gzip and the vendor cache headers, the ECB rate (once an hour, stale, unavailable, of a date), the freelance side (sources and archiving, blocks with their rate snapshot and the missing-rate path, tax years and inheritance, a year's summary by hand, the calculator's two anchors to the cent, the CSV, the accounts and their order, the payouts with their chain of legs and the preview that saves nothing) — and that none of it moves the dashboard or the timesheet |
| **Integration** | Full CRUD flows, dashboard recalculation after state changes, cross-month weeks, export/import round-trips |
| **Regression** | Cumulative start boundary, `as_of` inclusivity, float precision, backup field fidelity (backup → wipe → restore → backup is identical, freelance sources / blocks / tax years included), orphaned-break FK, the non-work zero-target invariant, CSV quoting, per-date target resolution |
| **Sign-in** | Off by default changes nothing (no cookie, every endpoint open); on: the gate on every route, the enrollment and its setup code, TOTP against the RFC 6238 vectors with one-time codes, recovery codes, the lockout, CSRF and cross-site refusal, `?next=` never leaving the site, sessions (one, all, idle, 30 days), `Secure` cookies over HTTPS, CLI tokens that cannot manage the sign-in, password and code changes, nothing of it in a backup, restore or wipe; the break-glass command; passkeys against a software authenticator that signs like a YubiKey (and forges, replays, skips its PIN, rolls its counter back on demand); the access log (every event, the reasons, the merged noise, the pruning); the CLI's token and exit 4; the migration up and down; and one real uvicorn server enrolled over HTTP from the setup code in its log, with `smoke.py` and `kronos check` run against it |
| **Repo hygiene** | The models and the Alembic migrations describe the same schema (Alembic runs in-process on an in-memory database; autogenerate finds nothing to add after `upgrade head`); no phase numbers in code; no file mixes line endings; every third-party import is declared (the server's in `requirements.txt`, which is all the runtime image installs) |

### End-to-end

1,177 tests (as of v58) drive a real browser — or the CLI as a subprocess — against a real uvicorn server: cross-tab journeys,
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
KRONOS_SMOKE_TOKEN=kronos_pat_... python bin/smoke.py --expect-auth https://kronos.example.com
```

With the sign-in on, the checks need a CLI token in `KRONOS_SMOKE_TOKEN` (the environment only:
an argument would show in the process list), and `--expect-auth` adds the lock itself —
`/api/entries` without the token must be a 401. `deploy.sh` does both when `DEPLOY_TOKEN` is set.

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

---

## Security posture

By default Kronos assumes a **trusted network** — a VPN, or a private reverse proxy — and has no
login. With `KRONOS_AUTH=on` it has its own [sign-in](#sign-in) and can face the internet, behind
HTTPS.

- **Off:** no auth layer, no cookies (so no CSRF surface); the network is the access control
- **On:** password + authenticator code (its secret encrypted, the key outside the database),
  recovery codes, server-side sessions in `HttpOnly` `SameSite=Lax` cookies, a CSRF token on every
  browser write, cross-site writes refused, a lockout on guessing, read-only or read-and-write CLI
  tokens that cannot manage the sign-in, and a break-glass command on the server
- **JSON-only mutation API**, Pydantic-validated on every field
- **Security headers** on every response (a tight CSP, `frame-ancestors 'none'`, `nosniff`…)
- Container runs as **non-root** (`kronos`, uid 1000)

> ⚠️ With the sign-in off, do not put Kronos on the open internet. With it on, serve it over
> HTTPS only, and keep the recovery codes away from the phone.

---

## Migrations

```sh
make migrate                           # apply pending
make revision MSG="add new column"     # autogenerate a new one
```

Alembic runs with `render_as_batch=True`, so SQLite-unfriendly `ALTER TABLE` operations (drop
column, alter type) rebuild the table correctly. A setting that is pure key-value, such as the
target timeline, is stored as JSON and needs no migration at all. The migrations are numbered
files in `alembic/versions/`, from `0001_initial` on. Five of them are the sign-in's and the
history's: `sign_in` adds the sign-in's four tables, empty until the first enrollment;
`sealed_secret_and_token_scope` makes room for the sealed secret and gives each CLI token its
scope, the existing ones `read_write`; `passkeys_and_access_log` adds the passkeys, their
challenges and the access log; `session_confirmations` the confirmation of a session; and
`history` the history of changes.

---

## Layout

```
kronos/
├── backend/
│   ├── app/
│   │   ├── data/         # fiscal_es.json — the Spanish tax figures, one block per year
│   │   ├── auth_gate.py  # the sign-in's gate in front of every request (a no-op when off)
│   │   ├── auth_admin.py # python -m app.auth_admin: status · close-sessions · reset
│   │   ├── history_middleware.py # one change set per writing request (the history's context)
│   │   ├── routers/      # auth · history · entries · analytics · export · config · backup · admin · holidays · templates · plans · timesheet · clock · fx · currencies · freelance
│   │   ├── services/     # auth · secretbox (the sealed authenticator secret) · passkeys · access_log · history · computations · settings · views · timesheet · leave · clock · numbers · countries · boe_holidays · fx · crypto · currencies · chains · freelance · tax · tax_simple · taxes
│   │   └── templates/    # Jinja2 shell + one partial per tab, the two timesheets, the year dial, the 404 page, login · setup
│   ├── static/           # app.js · auth.js (the sign-in pages) · passkeys.js (WebAuthn in the browser) · dial.js · styles.css · timesheet.css · timesheet.js · sw.js · manifest.json · icons · vendor/
│   └── seed.py           # sample-data generator
├── alembic/              # migrations + env.py
├── tests/                # unit · api · integration · e2e · fixtures
├── docs/
│   ├── mockups/          # HTML mockups of the interface
│   ├── BUILD_PHASES.md   # open phases (the roadmap)
│   ├── BUILD_PHASES_ARCHIVE.md  # completed phases: what was decided and why
│   ├── demo.gif          # the README GIF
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

The demo GIF is reproducible — see [`docs/demo/README.md`](docs/demo/README.md). It records a
scripted tour of a throwaway seeded database, never your real data.

---

## Roadmap

Open phases in [`docs/BUILD_PHASES.md`](docs/BUILD_PHASES.md); completed ones, with the reasons
behind them, in [`docs/BUILD_PHASES_ARCHIVE.md`](docs/BUILD_PHASES_ARCHIVE.md). The plan has
the detail and the order; this is only what is open:

- **Tactile Kronos** (Phase 36): the numbers you explore become things you drag, one slice at a
  time. The day ribbon of the Days tab already shipped, and the other slices are in the plan
- **Log without typing** (Phase 28): Kronos proposes the day from signals that already exist
  and you only confirm it
- **BOE resolution discovery** (Phase 29): find next year's Spanish holiday resolution instead
  of adding its id by hand each October
- **Offline PWA** (Phase 30): queue the writes made offline on the phone and sync them on
  reconnect
- **Kronos away from home** (Phase 59): the sign-in is **built, awaiting confirmation** — off by
  default; enrollment with a setup code, password and authenticator, recovery codes, sessions
  with CSRF, "close all sessions", CLI tokens (see [Sign-in](#sign-in))
- **History and undo** (Phase 60): **built, awaiting confirmation** — every change recorded row by
  row, undo and redo with their conflicts (see [History and undo](#history-and-undo))
- **Your year in Kronos** (Phase 61) and **The living background** (Phase 62), which are ideas
  for now

---

## License

[MIT](LICENSE)
