# Kronos — Build Phases

Personal work-hours tracker. Single-user, no auth — trusted network only.
Stack: FastAPI + SQLite + Alpine.js + Pico CSS. Mirrors Lorca's structural patterns.

**Completed phases live in `BUILD_PHASES_ARCHIVE.md`** (decisions, what shipped, known limits; read
it for the history of a decision, not by default). This file keeps only open and unconfirmed work.

---

## Done (archived in `BUILD_PHASES_ARCHIVE.md`)

| Phase | What | Landed |
|---|---|---|
| 1–10 | Base app: scaffolding, entry CRUD, Log / Dashboard / Days / Analytics / Settings tabs, backup and CSV export, UX polish, calendar picker | before git history |
| 11 | Bulk date logging | `ac562e1` |
| 12 | Server-side templates | `5409030` |
| 13 | Clock in / clock out | `e514613` |
| 14 | Public holidays from Nager.Date (+ preview) | `0679290`, `cee88f8` |
| 16 | Notes search | `d688dea` |
| 17 | Week view | no commit of its own |
| 18 | Streaks & milestones | `8248dd5` |
| 19 | CSV import | `01f4de5` |
| 22 | Log tab UI overhaul | `0e9d347` |
| 23 | Date-effective daily target | `31bd9ba` |
| 24 | Partial-day leave (any hours, not just half days) | `17c2cdb` |
| 25 | Time-off planner (Plan tab, projection, ghost days) | `17c2cdb` |
| 26 | Printable timesheet (Days → PDF, profile settings) | `17c2cdb` |
| 27 | Spanish holidays from the BOE (+ list under the preview) | `bfdffe1`, `a1c8bff` |
| 31 | Visual redesign: 5 tabs + gear, dashboard hero with trajectory and week strip, Settings cards, dense Days | `35ad663` |
| 32 | `kronos` CLI for agents: one script over the HTTP API, with targets, `--dry-run` and a backup before every write to PROD | `a73c3c2` |
| 33 | Interactive Analytics: zoomable SVG chart whose range drives the page, heatmap tooltip + click | `35ad663` |
| 34–35 | Freelance hours: income sources, blocks with a rate snapshot, ECB rate, Freelance tab, 130, calculator, Days / Analytics / PDF | `3baed75`, `9314942` |
| 37 | Freelance payouts: what a source really paid for a week replaces the estimate everywhere | `e494a3c`, `b3bb814` |
| 38 | Quieter Log and live updates: Wk column, + Add note, the result rail, version label and Update ready pill | `7eddb1c`, `3fce538` |
| 39 | One look across pages: one switch, one place for exports, one number format, `UI_GUIDE.md` | `f7f8cd5`, `4420f93`, `2addb57` |
| 40 | Eyes on the UI: screenshot baselines, aria snapshots, axe scan, `/ui-review` | `cbd9c68` |
| 41 | Kronos on a phone: two-line rows in Days, tap sizes of 24px, Analytics in phone order | `3808b78`, `8be17e5` |
| 42 | One line per week in Days > Freelance: the numbers always on screen, the arrow only hides the days | `f5faa45`, `2e5e539` |
| 43 | One line per week in Days > Employee, with Σ on the week line | `50ec193`, `c26a1b5` |
| 44 | The bezel: one tick per week over the Days table, in place of Expand all and Collapse all | `319455e`, `97aa5eb`, `f5fc1ac`, `b059006` |
| 45 | Leaving a day in Log by clicking the calendar; the ← button and the subtitle are gone | `9ea495f` |
| 46 | The day ribbon in Log: drag the day, its breaks and its blocks; the fields stay the precise editor | `86101eb`, `ff74b17` |
| 47 | The year dial: the year as a chronograph, opened from the logo, Y or the palette | `402d0d6`, `673854d` |
| 48 | Kronos in the hand: tab bar at the bottom, Log's dock, letters for months, a sliding brass line | `31922d2`, `ff74b17` |
| 49 | Every page at its best: Pico's blue gone, Plan cards with drawings, calculator fields, Settings | `e29ca8c` |
| 50 | Small brass surprises: rolling numbers, the stamp, the week's seal, coins, the hour bead | `54e88e2` |
| 51 | Notes on v50: the tab title, the crown's label, the dial's callout, coins by amount, the lit hairline | `9044af0`, `f7c8ef8` |
| 52 | Money in any currency: accounts, ECB and coin rates, the FX chip | `0bbaace` |
| 53 | Country and number format; Spain's tax module or a simple share set aside | `52485f1` |
| 54 | The Plan page fills the screen: the year line and compact cards | `a360928` |
| 55 | The edges of a web app: link previews, icons, manifest, 404 page, offline banner, security headers | `c06e1d7`, `0b91450` |
| 56 | Notes on v55: short tooltips, tabs renamed Days, Weeks and Year, payouts from Days, compact calculator, the logo as a mini dial | `bce7201`, `4d1c828` |
| 57 | Sent and arrived: two lines on a payout, FX renamed DIFF. Superseded by Phase 58 | `1303288`, `f356a6d` |
| 58 | The chain of accounts: a payout goes through 1 to 4 accounts, set per source by dragging them into boxes; Confirm saves it and ends in the seal | `d50f1d6`, `25c3bea`, `84f6ba2` |
| 63 | Weeks between 901 and 1279 px: block rows drop Start and End, and Rate and Amount below 1024 px, so the page never scrolls sideways | `7b7a402` |
| 65–71 | Tasks and parallel time: projects with dated rules, tasks, machine time, what a task pays, shared blocks, the Tasks tab, Split and one pill. Its live clocks and its bench were replaced by Phase 72 | `8be414f`, `718f2d7`, `17bde41`, `7825159`, `0e28ca9`, `8ea891b`, `a09a5c5` |
| 72 | Tasks by hand: no live clocks; the Tasks page is a tape of time with one lane per task, and under it the picked task's blocks as a ledger | `c3ec855`, `c447a2e`, `df6b63e`, `0a2dfbe`, `990279e` |
| 74 | The ledger: the look of the Tasks list on Weeks and on the freelance blocks of Days; the style is in `DESIGN.md` | `5eade17` |

---

## Open phases

Suggested order (2026-12-08): 32, 37 to 58, 63, 65 to 72 and 74 are archived (57 superseded by 58, and the
live clocks of 65 to 71 by 72). 59 and 60 were built outside this repo and are being brought back onto
`master`, with 61 and 62 as ideas behind them; 28 after 59 (Anselmo logs through the CLI of Phase 32); 29
any time, and before next October; 36 (the tactile pass) in slices, each one a weekend; 30 only if logging
from the phone outside the LAN turns out to be common, and after 59.

### Phase 59 — Kronos away from home (planned 2026-11-11)

**Status (2026-12-08).** Built outside this repo between 2026-12-02 and 12-04, and brought back on 2026-12-08 on top of Phase 74. It is on INT, waiting for confirmation. Off by default: PROD only changes when `KRONOS_AUTH=on` is set there.

What entered, and the decisions the phase left open:
- Signing in is a user name, a password and the code of an authenticator app (TOTP), or a passkey with its PIN. Ten single-use recovery codes are the way back without the phone.
- The delicate changes (new recovery codes, a new password, a passkey, a CLI token) ask you to confirm it's you again, with the strongest way you have.
- A backup never carries a user, a secret, a session or a token, and a file that holds one is refused. A restore signs every browser out and revokes every CLI token in the same transaction as the data; the enrollment stays. The file format did not change, so the backup stays at version 12.
- The authenticator's secret is sealed with AES-GCM under a key kept outside the database (`KRONOS_SECRET_KEY` or a key file).
- CLI tokens are read only or read and write, chosen for good when made. `bin/kronos.py` takes them from `KRONOS_<TARGET>_TOKEN`.

Hardening added on the way back, each with a test that goes red without it:
- A note no longer turns a quote inside a link into attributes of the link (it could run script in the page).
- Failed sign-ins under a name that does not exist pause only those attempts, never the owner's.
- With the key missing, any sign-in with a code answers 503 before the password is checked, so the answer no longer tells a right password from a wrong one.
- A code or a recovery code is spent once, even by two requests at the same time.
- The service worker keeps only the page itself, and signing out clears what it kept.
- The CLI does not follow a redirect, so the token only goes to the address it was given.
- `KRONOS_FORWARDED_ALLOW_IPS` says whose forwarded headers to believe (default `*`, as before).

Known limits: CLI tokens never expire (revoke them in Settings); deleting all data or restoring a backup does not ask you to confirm it's you. Turning it on in PROD needs `KRONOS_AUTH=on`, `KRONOS_COOKIE_SECURE=true` and `KRONOS_FORWARDED_ALLOW_IPS` set to NPM's address.

**Why.** Kronos trusts the network: there is no sign-in, and the CLI of Phase 32 and the chat bot write to PROD with
nothing but a URL. Logging from the phone outside the LAN (Phase 30) needs the app to be reachable from outside, and
that needs a door first.

**What.**
- **Off by default.** With auth off, today's deploys keep working as they are. With auth on, every page and every
  API call needs a session or a token, except the health check and the static files.
- **Signing in.** A passkey (WebAuthn) first, TOTP as the second way in, and ten single-use recovery codes. One
  user, set up on the first run with auth on. Whether a password exists at all is decided in the phase, and
  explained.
- **Sessions.** An `HttpOnly`, `Secure`, `SameSite` cookie with an idle and an absolute expiry, "sign out
  everywhere", and CSRF protection on every write made with the cookie.
- **Tokens for the CLI and agents.** Named, read or write, shown once, stored hashed, revocable from Settings, with
  the last time each was used. `bin/kronos.py` takes `KRONOS_TOKEN` and says plainly when one is missing or refused.
- **Limits.** Failed sign-ins and failed codes slow down and then lock for a while, without locking the owner out
  for good.
- **The access log.** Sign-ins, failures, new and revoked tokens, and which token wrote what, visible in Settings.
- **Backups.** A backup never carries a secret in a form that can be used. What a restore does with sessions and
  tokens is decided in the phase, and explained.

**Checks.** Everything above is proven with pytest and no browser: TOTP against a fixed clock, WebAuthn against a
software authenticator, tokens through the CLI as a subprocess. The browser tests are an extra.

**Not in this phase.** More than one user, OAuth or SSO, password reset by email, and exposing PROD to the internet
(that is a deploy decision, after the phase).

### Phase 60 — History and undo (idea, 2026-11-11)

**Status (2026-12-08).** Built outside this repo between 2026-12-02 and 12-04, and brought back on 2026-12-08 on top of Phase 74. It is on INT, waiting for confirmation.

What entered:
- Every write to the data (days, blocks, payouts, settings, templates, accounts, the tasks and their spans) is kept as a change set, with when, what it is called ("Logged a day"), who made it (you in a browser, or a CLI token by name) and every row before and after. The sign-in's own tables are never in it.
- Settings → General → History lists the changes as a ledger, newest first, and any of them can be undone. The undo is itself a change, so undoing it is a redo. A toast offers Undo right after a save, Ctrl+Z undoes the last change made from that tab, and `kronos history` and `kronos undo N` do the same from a terminal.
- An undo that a later change stands in the way of says which one, and offers to undo that first.
- Change sets older than `KRONOS_HISTORY_DAYS` (365) go, and at most the newest 5,000 are kept.
- Two tests keep it whole: every data table must be in the history, and every write must have a name in it.

Decided against the plan: the history does not travel in the backup; a restore is one more change set in it. A day does not show its versions side by side yet: the list shows what each change did to it.

**Why.** A day overwritten by mistake is gone today, unless a backup happens to hold it. Modern apps keep a version
history and let you go back.

**What.** Every write to a day, a block, a payout or a setting keeps the previous version, with when and from where
(the UI, the CLI, which token). A day shows its history and what changed between versions; any version can be
restored, and the restore is itself a new version. "Undo" reaches past the ribbon's last action. The history has a
retention and travels in the backup. With Phase 59 in place, the access log and the history name the same writer.

### Phase 61 — Your year in Kronos (idea, 2026-11-11)

**Why.** At the end of the year the numbers deserve a story, the way music apps wrap a year.

**What.** A sequence of cards, opened from the year dial or by itself in December: hours worked against the target,
the balance curve, the longest streak, the earliest start and the latest finish, the busiest week, the time off
taken, and what the freelance side earned after tax. Animated, with `prefers-reduced-motion` respected, and a PNG to
share with the amounts hidden by choice. The figures come from one endpoint per year, tested on its own.

### Phase 62 — The living background (idea, 2026-11-11)

**Why.** A touch of play: a field of characters behind the dashboard that ripples under the pointer like water.

**What.** Brass characters on a canvas, a ripple that follows the pointer or the finger and fades, and the field
quiet again a few seconds later. It stays at low contrast behind anything that has to be read, keeps within a frame
budget, pauses when the tab is hidden, is off with `prefers-reduced-motion`, and has a switch in Settings. It is the
one exception to "no canvas" of Phase 36, on purpose.

### Phase 36 — Tactile Kronos (idea, written 2026-11-02 at the end of the 34–35 review)

**Why.** Kronos already has a few things you *handle* rather than fill in: the rectangle you draw on
the Analytics chart, the click-and-drag that drafts time off, the leave slider, the quarter-hour
stepper. Everywhere else a number is still typed into a box. The question behind the freelance
work — *should I bill more, work less, is it worth it?* — is best answered by pulling on something
and watching the rest move. This phase turns the numbers that people explore (not the ones they
record) into things that can be dragged, and gives the recording surfaces one gesture where a
gesture is faster than a keyboard.

**Rules for every slice.** A drag is never the only way: the field stays, the keyboard works on the
handle (arrows step, shift+arrows step ×4, Home/End), and a screen reader gets the same value.
`prefers-reduced-motion` switches the springs off, never the feature. A drag that *records* (times,
blocks, drafts) snaps to the app's grain — 15 minutes, a whole day — and confirms with the ribbon
and its Undo; a drag that *explores* (rates, hours a week) changes nothing until it is released,
and says what it would change. Touch first: 44px handles, one finger drags, two fingers are the
page's. Nothing here moves the employee's numbers or the timesheet by itself.

**Slices, most valuable first.**

1. **The day ribbon (Log).** Built as Phase 46. Under the Employee card, the day as a strip from 06:00 to 24:00: the
   employee span as a brass bar, breaks as notches cut out of it, the freelance blocks as coin bars
   in their source colours, now as a hairline. Drag a bar's end to change the time, drag the bar to
   move it, drag a notch to move a break, drag in an empty stretch to add a block (the source
   picker pops under the finger). Snap to 15 min with a soft tick (`navigator.vibrate(8)` on the
   phone). The numbers in the form follow live; Save stays Save. This is the one slice that
   replaces typing for the common case — "I worked 9 to 18:45 with lunch at 14" is three gestures.
2. **Pull the calculator.** A slider under each of the three linked fields (hourly, daily, net)
   and under hours a day and billable days; dragging one reflows the other two with the same
   debounce and sequence guard the fields use. The waterfall bar becomes the handle: drag the edge
   of the *net* segment to a width and the hourly rate that gets there is written back — "to keep
   €40,000 net I'd need €112/h". A ghost of the year's real figures stays under the bar so the
   what-if is always compared with what is.
3. **Drag the plan (Freelance).** In the months chart the dashed planned bars have a handle: drag
   up or down and `hours a week` follows (the strip's input updates, saves on release). On the 130
   rail, drag the running quarter's payment up to see what gross the rest of the quarter needs.
4. **Drag the forecast (Dashboard).** The trajectory's Dec-31 point gets a handle: pull it to a
   balance and the dashed tail bends to it, the caption says the surplus per work day that lands
   there ("+0.35h a day from here"); release and it snaps back — exploring, not recording. The
   week strip's bars scrub: press and slide across the seven days to read each in the tooltip.
5. **Brush the year (Analytics).** Drag across the heatmap's cells to select a run of days: the
   chart below zooms to that range (the preset clears), the ledger follows. The same brush on the
   pinned copy. Shift+drag extends.
6. **Swipe the rows (Days, phone).** Swipe a day or a block left to reveal ✎ and ✕ (✕ with the
   ribbon's Undo), right to open it in Log. On the freelance side, long-press a row and drag it
   onto a source chip to re-bill it to that source (rate snapshot offered: keep the old rate, or
   take the new source's).
7. **Move a draft (Plan).** Drag a drafted block to other dates (the ledger row or the calendar
   cells), resize it by its ends; the projection card's number ticks while dragging.
8. **Paint the settings.** The work-week picker paints on drag (press Mon, slide to Fri). The
   target timeline becomes a stepped bar chart of hours over time: drag a step's height for the
   hours, its left edge for the date it started — the rows below stay the precise editor.
9. **The small stuff, everywhere.** Handles with a spring on release (`cubic-bezier(.34,1.56,.64,1)`,
   the app's existing curve), the number under a finger shown large in a floating tag while
   dragging, a tick at every snap, a longer haptic at the end of a range. The coin float and the
   bump already exist on the Log panel; the ribbon's Undo is the safety net for every recording
   gesture.

**What each slice needs.** 1, 5, 6 and 7 are frontend only (pointer events on the existing data,
the APIs already take everything). 2 needs nothing new from the API but one more field in the
answer of `POST /api/freelance/calc` for the inverse from a *net share*; 3 and 4 are frontend only
(the projection maths is already server-side; 4 computes its caption from the series it has). 8
touches no endpoint. Every slice gets Playwright tests driving the pointer (the chart's rectangle
test is the model) and a keyboard-parity test on the handle.

**Not in this phase.** Drag-to-reorder of anything (there is no order a user owns), gestures on
the timesheet pages (they are documents), and a canvas/WebGL anything — the hand-drawn SVG stays.

### Phase 28 — Log Without Typing (idea, spike first)

Kronos proposes the day from signals that already exist and Miguel only confirms it: the work PC's
power-on / power-off events, presence in Home Assistant, and optionally Anselmo over Telegram ("hoy
entré a las 8:30, comí 45 min"), with the local LLM extracting the times from the text.

- **Spike first, before any build:** do the signals give reliable start/end times or just noise?
  Compare a few weeks of signals against the logged days.
- A proposal is never an entry until confirmed; nothing overwrites a logged day.
- Boundary with **jornada**: Kronos is publicly mirrored and nothing from jornada may go into it.
  An idea of Kronos' own is fine; copying jornada's design is not.

### Phase 29 — BOE Resolution Discovery (planned)

Phase 27 left a yearly chore: add next year's BOE id to `BOE_RESOLUTIONS` each October. Find it
instead: search the BOE summary for the "relación de fiestas laborales para el año N" resolution,
check it parses like the fixtures, keep the hand-written table as the fallback.

- While there: Canarias' island holidays and Arán's substitution, which live in the table's
  footnotes and are not imported today.

### Phase 30 — Offline PWA (idea)

The service worker caches only the app shell. Queue writes made offline on the phone (clock in/out,
save a day) and sync them on reconnect, resolving conflicts per date. Serious frontend and e2e work;
worth it only if logging from the phone outside the LAN is common.

## Small items

- **Wrap-up after Phase 26 (2026-10-27):** `tests/unit/test_repo_hygiene.py` now enforces three
  rules by test — models ⇔ migrations (autogenerate diff empty after `upgrade head`), no "Phase N"
  in code, no mixed line endings; `tests/integration/test_backup_fidelity.py` proves backup → wipe →
  restore → backup is identical, which found that break time ranges were dropped by the backup
  (fixed, old files still load); `bin/smoke.py` checks the planner and the timesheet too.
- **PROD data from the Phase 27 check (2026-10-16):** 1-may is stored as `vacation`, and 12-jun /
  19-jun as holidays without a note. Left for Miguel to decide.
- **Pin graft (2026-12-05), once Phase 70 lands on `master`:** `.mcp.json` and `opencode.json` still
  start `@nanonets/graft` without a version, so every agent session runs the latest npm release, and
  `.claude/settings.json` still allows `npx graft`, `graft-dev` and `node dist/cli.js` without asking.
  Pin to `@nanonets/graft@<graft --version>` and keep only `Bash(graft:*)`, as in convoy `a9db5eb`.
  It matters more here than anywhere else: this repo is mirrored to a public GitHub repo.

---

## Architecture Notes

- All DB writes via `entries.py` router. Single `Entry` row per date (date is PK).
- Frontend: Alpine.js reactive, no build step. CSS: Pico CSS + custom variables.
- Templates: `index.html` + one partial per tab (`_tab_*.html`).
- Tests: pytest, e2e via `tests/e2e/`.
