# Features

Everything Kronos does, tab by tab. The short version is in the [README](../README.md).

## The idea

You have a contracted number of hours per day. Some days you work more, some less. Kronos
answers one question — **am I ahead or behind, and by how much?** — for this week, this month,
and every day since you started tracking.

Log a day in a few seconds, then get out of the way.

If you also work as a freelancer (an *autónomo*, by the hour, maybe paid in dollars), Kronos
logs those hours next to the working day — with their own rate, never touching the employee's
balance — and answers the second question: **what is the freelance side really worth** after
Social Security and income tax, quarter by quarter, and what would a rate have to be.

## Features

## Logging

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

## The numbers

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
  totals in a ledger (the freelance side too: billed, hours, €/h gross and yours), the
  weekday pattern (Δ and average start → end), the distribution of daily surplus, and the
  records. The yearly table keeps carry-in between years
- **Freelance tab** (once an income source exists): the year's money on one screen. What came
  **in** pours down and splits in three: what to hold for **tax**, what the work **spent** and
  what is **yours**. A filled medallion is paid and a hollow one is still to pay, and "Mark paid"
  turns one into the other. Tax lists every **modelo 130** (20 % of the net yield since 1
  January, less what earlier quarters paid, with its deadline), the return and the monthly fee
  of Social Security, which Kronos expects by itself from the start date of the activity. Spent
  lists the expenses you write down (equipment, software, accountant, internet). Equipment over
  €300 is written off a part a year. Income opens week by week.
  Behind a button, a **rate calculator**: hourly ⇄ daily ⇄ net yearly, three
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

## The app itself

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
- **Days** tab — opens on today, ready to edit (its entry, or its draft); the same year strip
  picks the month, a calendar picks another day; the **Employee**
  card (type, times, breaks, notes), under it the day as a ribbon you can drag (the day, its
  breaks and its blocks) and, with an income source, the **Freelance** card.
  **Weeks** tab for the full searchable history — a dense table, a row opens its day, a
  separator with the subtotal per month, notes always visible in the last column; with a
  source, an **Employee · Freelance** switch, the freelance side filtered by source (none,
  one, several, all) with the selection's total
- **Settings** behind the gear at the right of the header: three groups — **Employee** (Work,
  Leave, Holidays, Profile, Templates), **Freelance** (income sources with their rates and
  chains, the accounts, taxes per year, the currency) and **General** (Country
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
- **Printable timesheets** (Weeks → the **PDF** button, which on the freelance side prints the blocks of
  a range for the sources you tick, in their currency and in euros) — a month, a year, or any
  range as a clean A4 document:
  every calendar day, hours as 7.50 or 7:30, *Compact* (hours only) or *Full* (target, Δ, running
  Σ), optional notes column and signature lines, light or dark, your name and employer from
  Settings → Profile. Month sections with subtotals when the range spans months; "not logged"
  flags a past work day without an entry. The browser's *Save as PDF* is the PDF — no
  server-side dependency

## Keyboard

| Key | |
|---|---|
| <kbd>P</kbd> <kbd>D</kbd> <kbd>W</kbd> <kbd>Y</kbd> <kbd>F</kbd> <kbd>S</kbd> | Plan · Days · Weeks · Year · Freelance · Settings — the accented first letter of a tab is its key |
| <kbd>K</kbd> | The year dial |
| <kbd>.</kbd> | Command palette |
| <kbd>Ctrl</kbd>+<kbd>Enter</kbd> | Save the current form |
| <kbd>Ctrl</kbd>+<kbd>Z</kbd> | Undo the last change made from this tab (outside a field) |
| <kbd>Esc</kbd> | Close an overlay, leave a field, cancel an edit — otherwise back to the Dashboard from any tab |
