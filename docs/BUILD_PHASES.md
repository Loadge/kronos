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

---

## Open phases

Suggested order (2026-12-03; 31, 32, 33, 34 and 35 built, 34 and 35 confirmed and archived):
37 to 58 and 63 archived (57 superseded by 58); 65 to 70 (tasks and parallel time) come first, in that order;
59 is the next large one after them, with 60, 61 and 62 as ideas behind it; 28 after it (Anselmo logs through the
CLI Phase 32 delivered); 29 any time, and before next October; 36 (the tactile pass) in slices, each one a
weekend; 30 only if logging from the phone outside the LAN turns out to be common, and after 59.

### Tasks and parallel time: Phases 65 to 70 (planned 2026-12-03)

**Why.** A client now pays per task, and counts a task's time in its own way: the hours I work on it plus the hours
its machine works on it (a model writing an answer), even while I am on another task. Two or three tasks run at
once, so the hours of the tasks add up to more than my clock. Kronos only knows closed blocks of hours at a rate,
and the tasks were kept by hand, one file per task. The client's rules also change every few weeks. Phase 64 tried
this with blocks of money and shortcuts. It was built and cancelled on 2026-12-03: too many buttons, and concepts
that needed explaining.

**The idea.** Kronos records what happened and works out the rest.
- **Facts.** Who was on a task and when (me, or its machine), and what happened to the task (submitted, accepted,
  rejected). No rule of a client changes a fact.
- **How time counts**, per project: whether machine time counts, the hours under which a task is unpaid and the
  hours it aims for.
- **How it pays**, per project: an amount on submit, an amount on acceptance, and a rate per hour with the hours
  it applies to.

The two rules carry the date they start on, like the daily target. When the client changes them, a new rule is
added in Options and nothing is typed again; a task keeps the rule in force on the day it was submitted. Pay by
the hour, a fixed part plus capped hours, and a fixed amount per task are the same card with other numbers.
Kronos is mirrored publicly, so a client's rules and names are data typed in Options, never code, seeds or tests.

**Decisions (Miguel, three mockup rounds of 2026-12-03).**
- Three levels: source (who pays), project (the rules) and task. A source without projects works as it does today.
- My freelance hours of a day are my clock: my own blocks, as today, which is also what the client's timer shows.
  Task hours are a second figure, shown per task.
- A block of mine can belong to a task. My running time ("I'm here") is kept apart until it stops, and then it
  becomes blocks; "I'm here" on a task leaves the task I was on. The blocks of one day never overlap, and time
  that crosses midnight becomes two blocks (the first ends at 23:59, so the minute of midnight is lost).
- Machine time is a span of its own on a task. Its start and its end can be on different days, and it is never
  my hours.
- A machine span ends at the time of the last file its turn wrote, when the turn's download gives it. Without
  it, the span ends at the last time I saw it running. What comes after is not counted: a pause is not work.
- Task hours are my blocks and its machine spans joined, with every overlap counted once.
- Money follows the task's state and is never typed: the "on submit" amount on the day it is submitted, the "on
  acceptance" amount on the day of the verdict. A task under the minimum pays nothing; submitting it warns and
  goes ahead.
- A block of mine that has been running for more than 2 hours is asked about when I come back ("Still here?"),
  and every stop takes a time.
- Spans are written by the agent that runs the task's session, through the CLI, and by me with buttons. Every
  span can be corrected afterwards, by dragging its ends or typing its times.
- I type the client timer's total for a day, and Kronos shows the gap with my clock.
- The bench has a tab of its own (first planned as one Employee / Freelance switch; dropped on 2026-12-04).
- These phases land before Phase 59, which adapts when it comes back.

### Phase 65 — Tasks and their time

Data, API and CLI, with no new screen. From this phase on the task's session writes to Kronos instead of a file.

**What.**
- Projects under a source, each with its dated rule of how time counts. Tasks under a project. A block gains its
  task. My running time, one row at most, which no total counts until it stops. Machine spans, with how their
  end is known (a file, seen, typed) and when they were found finished.
- One function gives a task's figures: my hours, machine hours, task hours, and what is left to the minimum and
  to the target.
- The API for all of it, and `kronos.py task`: start and stop my time, start a machine span, mark it "still
  running", end it with a time and where the time comes from, submit, set the verdict, and print the task's log
  as a table.
- The backup goes up one version and the older ones still restore. The freelance CSV gains project and task.

**Checks.** A Kronos without projects answers every figure as before, to the cent, and so do the databases of
`tests/fixtures/eras` after the migration. Two tasks in parallel with spans counted by hand give the task hours
and the clock of the hand count, with overlaps and a midnight in them.

**Not in this phase.** The money of a task (Phase 68): until then a block bills at its source's rate, with or
without a task. Refusing two blocks that overlap comes with the bench (Phase 66), where blocks are corrected:
here the buttons cannot make an overlap, and a block typed by hand is stored as typed.

**Known limits.** (Solved in Phase 67: a backup younger than ten minutes is reused.) A write to PROD from the
CLI takes a backup first, and the newest 50 are kept: a day of task
commands can fill that folder by itself. Whether those writes keep the rule is Miguel's call.

### Phase 66 — The bench

The page where the tasks are driven and corrected. It sits at the top of the Freelance page until Phase 70.

**What.**
- One lane per open task and one for me: my time solid, machine time pale, a pause as a gap. A gauge per task,
  with a notch at the minimum and a flag at the target.
- Three buttons per task: "I'm here", the machine's "Run" and "Done", and "Submit".
- Projects, their rule and tasks are created from the bench itself, with "+ New task". A submitted task folds
  to one line at the end of the bench, with "Accepted" and "Rejected" (Miguel, fourth mockup round).
- A chip says when I am on no task and every machine is running, which is when the client's timer has to stop.
- Correcting: drag the end of a span (5 minutes a step), click a span to type its times or delete it, with the
  ribbon's Undo. The keyboard does the same on the handle (the rules of Phase 36).
- "Still here?" on a block of mine left running, and the three ends a machine span can take.
- The client timer's total of the day, typed per source, and the gap with my clock of that source. The backup
  goes up to version 8 to carry it.
- Two blocks of mine on one day can no longer overlap, whatever their source: writing one over another is
  refused, and so is stopping my time over a block. A block that only changes its note is not checked, so
  older data that overlaps can still be fixed.
- The task's log, copied as a table.
- The page follows the server's clock, and works on a phone.

**Checks.** The geometry audit measures the bench at 1280 and 375 px. Pointer tests drag a span and the keyboard
test does the same. A planted bad style turns the audit red.

**Not in this phase.** Money (Phase 68) and a tab of its own (Phase 70).

### Phase 67 — Kronos for agents

Kronos is driven by an agent first and by a person second (Miguel, 2026-12-04). An agent with the CLI has to be
able to read any record of the past (a Markdown log, notes, a spreadsheet) and write it into Kronos, however many
calls it takes. Kronos does not import files: the formats never repeat, and an agent reads them better than a
parser would.

**What.**
- `kronos.py guide` prints `docs/AGENT_GUIDE.md`: the model, what Kronos refuses and what to do about it, and
  the recipe to rebuild a week from another record.
- Time of the past, written without touching my running time: `task span add` (mine, with times or as hours,
  split at midnight; or a machine's, in one call), `task span move`, `task span rm`.
- `task adopt` gives a block that already exists to a task, since a block over another is refused.
- `task day` and `task week` read every span back with its id, and add up my clock per source and the minutes
  per task, so the agent can compare with its record. `task client` types the client timer's total of a day.
- A machine span written twice is refused, like a block over another, so a run that is repeated doubles nothing.
- A write to PROD reuses a safety backup younger than ten minutes. An agent that makes a hundred writes used to
  leave a hundred snapshots and push the older ones out of the 50 that are kept.

**Checks.** A week rebuilt from nothing and another rebuilt over blocks that already exist, with the totals of
a hand count. Every command line of the guide parses. An agent that has only the guide rebuilds a real day on a
local copy.

**Not in this phase.** Money (Phase 68). A screen to do the same by hand: the bench corrects one span at a time,
and that is enough for a person.

### Phase 68 — What a task pays

The rule and its figures come first through the API and the CLI; the card in Options comes with them.

**What.**
- The project's dated rule also says how it pays. "By the hour" is today's: the blocks bill at the source's
  rate. "Pays per task" has an amount on submit, an amount on acceptance and, behind `+ Add hourly part`, a
  rate with the hours it applies to (from an hour, up to an hour). One rule, one date: when the client changes
  how it counts or how it pays, a new rule is added and the tasks already submitted keep theirs.
- The money of a task follows its state and is never typed. Submitted: the amount on submit and the hourly
  part, on the day it was submitted. Accepted: the amount on acceptance, on the day of the verdict. Rejected:
  it keeps what the submit paid. Given up, or submitted under the minimum: nothing.
- A block of a task that is paid per task bills nothing by itself; its minutes are still my hours. Every sum
  reads the task's money as lines of their own, on the server and in the page (Weeks, Year, the Dashboard).
- Each task answers what it earned, what acceptance would add and its money per hour of mine, through the API
  and `kronos.py task`. The bench shows it on the folded line of a submitted task, and the rule card and the
  new-project form have the fields.
- The backup goes up to version 9 to carry the rule's new fields.

**Decided in the phase (Miguel said to decide, 2026-12-04).**
- A payout still wins its week: a source and week with a payout counts the payout and nothing else, so the
  events of tasks dated in that week are not added. A payout that covers tasks of several weeks is typed on
  the week it arrived, and the other weeks keep their events as estimates until someone types theirs. If the
  first real payout shows this is wrong, the rule changes here and in `money_lines`.
- What acceptance would add is shown on the task as its own figure and is not in the year's projection.
- A one-off extra has no field. It is typed as a payout of its week.

**Checks.** The three shapes of rule against figures worked out by hand, and a Kronos without tasks to the cent.

**Known limits.** The printed freelance timesheet lists blocks, so a task paid per task shows there with its
hours and no money. An open task's blocks bill 0 or the rate depending on the rule in force today, so a rule
added later with an earlier date changes what an open task shows. The API accepts a verdict dated before the
submission.

### Phase 69 — Shared time

Two tasks can be worked on at once, and then the same stretch of my time belongs to both (Miguel, 2026-12-04).
The first real log said so: about 77 minutes of three days were written down on two tasks. Until this phase
Kronos could not hold that: a block had one task, two blocks of a day could not overlap, and "I'm here" on a
task left the one I was on.

**What.**
- One block of mine can belong to several tasks. It is still one block: my clock counts it once, each of its
  tasks counts it whole, and by the hour it bills once. Two blocks of a day still never overlap; sharing is
  how parallel work is said.
- My running time can be on several tasks. "I'm here" on a task still leaves the others; "Also" on a task
  adds it. Each change closes the stretch before it as blocks shared by the tasks I was on.
- An agent writes my time over time that is already there with `task span add --share`: the blocks in the way
  are cut where they stick out and the part in common becomes shared, in one go. `task adopt --also` and
  `task adopt --off NAME` add and take one task on a block that exists.
- The bench draws a shared block in the lane of each of its tasks, names every task I am on in the chip, and
  "Delete" on a shared block only takes that task off it.
- The backup goes up to version 10.

**Checks.** The overlay and the timer against spans counted by hand. A Kronos without shared blocks answers
every figure as before, to the cent.

**Known limits.** By the hour a shared block bills once, to its first task, so the money per hour of mine of a
task that shares blocks divides the money of the blocks it is first on by all its hours.

### Phase 70 — The Tasks tab

The switch between an employee side and a freelance side is dropped (Miguel, 2026-12-04): it only moved tabs
around. In its place the bench gets a tab of its own and learns what it could not do: show a task that lasts
several days, and make time by hand.

**What.**
- A tab "Tasks", with the bench as its page. The Freelance page keeps the money.
- A task has a range: its start (day and time; the moment it was made, or the one it is given) and its end,
  which is the moment it was submitted, or now while it is open. Time written on a task has to lie inside its
  range. The start can be moved; the submission takes a time and no longer only a day.
- Every task shows its whole timeline on one axis shared by all of them, so what overlaps is seen. A midnight
  is a dashed line with its day and a change of band. Stretches of more than three hours with nothing in them
  are folded into a narrow strip that says how long they are.
- A double click on a lane makes a block of mine of 30 minutes there, ready to be dragged. Its row switches
  it between mine and the machine's.
- The client timer's total keeps its own day, with a small stepper.

**Decided on the mockup (Miguel, 2026-12-04).** A double click always makes a block of mine. A task starts
with the moment it is made and is corrected afterwards. The whole task is always shown. Midnight is marked
both ways, line and bands. Gaps over three hours fold. One axis for every task.

**Outside this repo.** The skill that runs a task's session stops writing the file and calls the CLI. It also
reads the end of a turn from the turn's download. That reading was consistent on four past turns and is not
proven: it needs one turn whose start is known.

### Phase 71 — Split, delete and one pill

The Tasks tab is less a stopwatch than a place to write down time whenever Miguel wants (2026-12-05): a
stretch is his, the machine's, or nothing. Three things were missing for that, plus one about the whole app.

**What.**
- A selected block has "Split": it is cut in half (snapped to 5 minutes) into two blocks of the same kind,
  which are then dragged apart to leave a gap. The API and the CLI take the moment of the cut, so an agent
  can cut anywhere. A shared block keeps its tasks on both halves.
- A gap is the absence of blocks. There is no third kind to store: to empty a stretch, delete the block
  (Undo as before) or split it and drag the halves apart.
- A task can be deleted from its card, with a confirmation that says how many blocks go with it, and from
  the CLI (`task rm`). Until now the API refused a task that had time; it still does unless asked to take
  the time with it. A block shared with another task stays on that one.
- The Employee / Freelance pill is one choice for the whole app. It is remembered between pages and visits,
  and it is shown only on the pages that have both sides (Weeks and Year today).

**Decided (Miguel, 2026-12-05).** Gaps are not stored: "más simple, igual de intuitivo". The pill is global
and hides where a page has one side only.

### Phase 72 — Tasks by hand

Tasks stops being a stopwatch (Miguel, 2026-12-07): "me lo voy a dejar corriendo sin querer y una tarea va a
ser monstruosamente larga y siempre tendré que estar arreglando detrás". Time on a task is written by hand,
mostly back in time, sometimes ahead. Nothing can be left running, because nothing runs.

**What.**
- The live clocks go, from the page, the API and the CLI: "I'm here", "Also", "Run / Done" with its three
  ends, "Still here?" and the chip. A block always has a start and an end. A machine span that is running
  when the migration runs is closed at that moment, and my running time becomes a block up to it.
- The page is a tape: one horizontal strip of time that scrolls left and right, in the brass of the year
  dial, with one lane per task (my blocks on the upper row, the machine's on the lower one, striped). Under
  it, the task that is picked: one figure (what counts against the target), its range as a text that opens
  to be typed, Submit, and the list of its blocks as plain lines. Only the picked block shows its fields.
- A block ahead of now is a plan: drawn dashed, and it counts no hours and no money until its time comes.
  Then it is a block like any other, without anybody touching it. A block that straddles now counts up to now.
- My blocks never overlap one another, whatever their tasks. A block of mine can belong to several tasks
  (a letter chip per task on its row), and then it is one block that shows on each of their lanes.
- The machine may overlap anything, except another machine block of its own task: two of those that overlap
  become one, from the earlier start to the later end. This also happens when a block of mine is turned
  into a machine block over one.
- A submitted task shows Accepted / Rejected / Reopen and what it pays.
- The client timer's total leaves the page. The API and the CLI keep it.

**Decided on the mockups (Miguel, 2026-12-07, five rounds).** No live clocks anywhere. Machine may overlap,
I may not. The future is a plan. Timeline plus list, scrolling, in the dial's style. Then, after "less is
more" (jakub.kr): no fixed pointer, no "block at pointer", one figure per task, list rows as text, no legend.
Motion only on what is rare (a merge, a task deleted, a submit); none on dragging, picking and scrolling.

**Variations to prove** (each with a test at the level that fits: rule, API, CLI, page).
- Overlap of mine: same task, another task, touching ends (allowed), across midnight, a shared block against
  a block of one of its tasks, moving, resizing, changing kind from machine to mine onto a block of mine.
- Machine merge: partial, one inside the other, a chain of three, touching ends (not merged), another task
  (not merged), on create, on move, on resize, on mine turned machine, on a shared block turned machine
  (it stays on one task), labels that differ.
- Plans: wholly ahead, straddling now, becoming real as the clock passes, in hours, in money, in the week
  totals, in the minimum, on a submitted task (refused), submit with plans ahead (refused).
- Range: before the start, after the submission, the start moved past the first block, a shared block
  that fits one task and not the other.
- Migration: nothing running, my time running on one task, on two, a machine running, both, a machine
  running for days, running time that would overlap a block written by hand, down and up again, a backup
  of the old version with live clocks restored into the new one.
- An agent: rebuild a past week, plan tomorrow, refused calls say why, the old live commands are gone
  and say what to use.
- The page: empty, one task, five tasks, a block of a few minutes, a task of two weeks, phone width,
  keyboard only, reduced motion.

**Built (2026-12-07), waiting for Miguel on INT.** Migration 0020 and backup version 12 close whatever was
running. A plan in another currency is saved without an exchange rate and takes the rate of its own day
when that day comes. `PUT /tasks/{id}` takes `submitted_at`, which is how the range text corrects it.

**After Miguel's first look on INT (2026-12-08).** Three things, landed as one `bugfix:` commit:
- An end of a block was hard to grab: the strip was 7px and the cursor never changed. It is 10px inside the
  block now plus 5px outside it, and the cursor says so before anything is pressed.
- The tape can be thrown: let go while it moves and it goes on by itself, with the friction of the year dial.
- The list under the tape is the table of the earlier mockup again: on a wide screen every block has its
  fields in view (day, start, end, kind, tasks, hours, note), with no need to pick it first. A phone keeps
  the lines of text, where only the picked one opens.

**Known limits.**
- A block entered as hours (no start and end) is not drawn on the tape or listed under it; it still counts.
- A project's rules (minimum, target, pay) are set by the API and the CLI only. The old page had cards for
  them; the tape does not.
- Machine blocks of one task that were already stored overlapping are not merged by the migration. They
  merge the next time one of them is written.
- A block of mine cannot cross midnight on the tape (the page says so). A machine block can.
- In Days and in the day panel, the row of a plan shows its whole hours with no "planned" word. Only the
  totals leave it out.
- The Tasks page has no screenshot baseline. Its look is held by the geometry audit.
- Not tried: touch on a real phone (double tap is written, not tested), Android.

### Phase 74 — The ledger

The list under the Tasks tape got a look of its own on 2026-12-08 (a heading per day, a plate with a
spine per block), and Miguel asked for the same wherever it applies, before the phases already written:
"quiero hacer los temas estéticos antes". `DESIGN.md` has the style under "The ledger". This phase takes
it to the lists of Weeks and to the freelance blocks of Days. It changes how they look and nothing else:
no figure, no column and no behaviour moves.

**What.**
- Weeks, both modes: a month is engraved once (its name in brass, a hairline, its sums at the end of the
  line) and no longer a band.
- Weeks, Employee: a day is a plate with a spine. The spine is green or red by the day's balance, muted
  when it is on target, and takes the colour of the day type on a day that is not work.
- Weeks, Freelance: the line of a week is teal and solid once it is paid out, brass and striped while it
  is an estimate. A block is a plate with the spine of its income source, dashed while it is a plan, and
  then its money is muted.
- Days: the freelance blocks of the day are plates with the same spines.
- On a phone a row is two lines, so the plate and the spine belong to the row, not to its cells.

**Decided on the mockups (Miguel, 2026-12-08).** Variant A of three for Tasks ("Ledger"), then the same
on mockups of Weeks, Days and the payouts. Left out on purpose: Dashboard and the Freelance page, which
are figures, charts and a calculator, and the Weeks table keeps its columns and its ISO dates.

**Variations to prove** (in `tests/e2e/test_ledger.py`, on a server with a frozen clock).
- A day: surplus, deficit, on target, vacation, sick, flex.
- A month: the label, the hairline between it and the sums, no band.
- A week of payouts: paid out, estimated.
- A block: counted, a plan, of a second source, of a week already paid out (its money is an estimate).
- The blocks of a day in Days: a plan and a block entered as hours.
- A phone, both modes: the spine is drawn once, nothing scrolls sideways.

**Known limits.**
- A holiday and a partial day are not in the test data; they take the same rule as the other day types.
- A week with several income sources draws a spine on each source line; the mockup showed one source.
- The mockup wrote a day as "Tue 8". The table keeps "2026-12-08 Tue": the date column is what its
  sorting and half the suite read.
- The screenshot baselines of Weeks and Days are Linux-only and were redone in this phase; look at them
  before trusting them.

### Phase 59 — Kronos away from home (planned 2026-11-11)

**Status (2026-12-04).** Built outside this repo, in a separate working copy, between 2026-12-02 and 12-04. It is still to be brought back here, from a session in `software`, once Phase 69 has landed, so the two lines of work do not collide. Until then nothing of it is in `master`.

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

**Status (2026-12-04).** Built outside this repo, in a separate working copy, between 2026-12-02 and 12-04. It is still to be brought back here, from a session in `software`, once Phase 69 has landed, so the two lines of work do not collide. Until then nothing of it is in `master`.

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

### Phase 32 — `kronos` CLI for Agents (built 2026-10-31, awaiting confirmation)

Kronos had no CLI: `bin/kctl.py` only starts disposable instances for verification. An agent (an
agentic coder, Anselmo) that wanted to read or log days had to click the web UI or touch the
database. Spec: one script, subcommands, `--json`; HTTP API only; `--target local|int|prod` with
URLs from env or a git-ignored file; every write with `--dry-run`; a write to PROD takes a backup
first; gaps in the API get filled in the API, never with a side door. Prerequisite of Phase 28.

**Process.** Interview first (four rounds, 19 questions; record in `docs/interview_spec.md`),
then one implementation pass, done in a Code Behaviors task and brought back on branch `phase32`
(2026-11-01). Not yet confirmed by Miguel or deployed; the archive
gets its summary when it is.

**What shipped.**
- `bin/kronos.py` (stdlib only, no packaging): reads `today` (the day + the three balances + the
  streaks), `balance`, `days --month|--from/--to`, `plan --year`, `config`, `targets`, `check`;
  writes `log` (work days; leave with `--hours`; `A..B` ranges and repeated dates for one leave
  type through the batch endpoint; `--replace` to overwrite, otherwise a logged date is an
  error), `clock in|out`, `plan add|rm|commit`, `holidays import`, `backup`, `restore --yes`.
  `--target`, `--json`, `--dry-run` before or after the command. Exit codes 0 / 1 API / 2 usage /
  3 unreachable or backup failed; `--json` errors as `{"error", "exit", "status"}`.
- **Targets:** `KRONOS_{LOCAL,INT,PROD}_URL` in the environment or `kronos.env` (git-ignored,
  `kronos.env.example` committed); env wins; `local` defaults to `http://localhost:8765`,
  `int`/`prod` have no default. Decided against a console entry point / `pip install` for now.
- **The PROD rule:** before a write to `prod` the CLI saves `GET /api/backup` to
  `backups/prod/kronos_backup_<UTC>.json` (`KRONOS_BACKUP_DIR` to move it), fails closed, keeps
  the newest 50 (only files of that exact name shape are pruned; a same-second write gets `-2`),
  skips under `--dry-run`, and has no `--no-backup`. `int` takes none. `restore` wipes first, so it
  backs up on every target and needs `--yes`. Rejected: a `--yes` on ordinary prod writes (an
  unattended bot would pass it always, so it would protect nothing).
- **API additions** (the UI can use them too): `POST /api/clock/in` and `/out` stamp the server's
  wall clock in `TZ` (one definition of "now" for a bot in a UTC container; a `date` other than
  today needs `at` — the first review found `clock out --date <future>` stamping 22:41 onto that
  day, and the CLI now refuses before any request too); `POST
  /api/entries/preview` validates and computes a day without writing it, with `exists`;
  `leave_hours` as the alternative to `fraction` on entries, batch, preview and plans, converted
  server-side against the target in force on each date (hours equal to the target are a whole
  day, more is a 422); `notes` on batch logging; `dry_run` on the clock endpoints.
- **Optimisations** (all seven agreed in the interview): the per-row `session.get` loops became
  one `IN` query or an anti-join (dashboard drafts, `list_plans`, `draft_plans`, `commit_plans`,
  batch, holiday import/preview, CSV import); `_whole_history` filters in SQL; `projection` reads
  the entries and the drafts once; `DailyTargetSchedule.for_date` is a binary search and
  `entry_to_out` resolves it once per day; `GZipMiddleware` and a one-year `Cache-Control` on
  `/static/vendor/*` (linked with a content-hash `?v=`, so a library bump is never served stale;
  service-worker cache bumped to v30); the dashboard's first paint fetches entries, drafts and
  streaks in parallel with the numbers; the migrations-vs-models test runs Alembic in-process on
  an in-memory database (`config.attributes["connection"]`) instead of spawning an interpreter.
- `deploy.sh` / `deploy-staging.sh` run `kronos check` after `smoke.py` and exclude `kronos.env`
  and `backups/` from the sync.

**Tests.** 35 unit (target resolution, env file, arguments, the `log` body, retention, the
fail-closed backup, formatting), 41 API (clock, preview, `leave_hours`, batch notes, gzip and
cache headers), 25 e2e running the CLI as a subprocess against the live server — the prod rule is
proven by aiming `KRONOS_PROD_URL` at that server: the snapshot exists, is version 2 and predates
the write; a dead port exits 3 with nothing written; `int` takes no backup; retention keeps 50.

**Known limits.** `int`/`prod` cannot be reached from the sandbox; the proof is by URL. The
holiday import needs the network the sandbox lacks (the CLI relays the API's 502). `plan rm` and
`plan commit` over many dates are one request per date / one request, respectively; `log` over a
range goes through `/batch` and so cannot carry times.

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
