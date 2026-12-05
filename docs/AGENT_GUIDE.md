# Kronos for agents

You are an agent (a coding agent, a chat bot) asked to read or write time in Kronos. This is all
you need. Print it any time with `python bin/kronos.py guide`.

Kronos tracks one person's hours. It has two sides: employee days (`today`, `log`, `clock`,
`plan`; see `--help`) and freelance work. This guide is about the freelance side, where time
belongs to tasks.

## How to talk to it

```
python bin/kronos.py [--target local|int|prod] [--json] [--dry-run] <command> ...
```

- `--target`: `local` (default), `int` (a copy with no real data: try things there) or `prod`
  (the real one). `python bin/kronos.py targets` says where each points.
- `--json`: one JSON document on stdout instead of text. Use it when you parse the answer.
- `--dry-run`: prints the request a write would send and sends nothing. Use it before a write
  you are unsure of.
- Exit codes: 0 done, 1 Kronos refused (the message says why, in one sentence), 2 you called it
  wrong, 3 Kronos cannot be reached.
- Every command is one HTTP call or a few; the same API is at `/docs` of the server if you
  prefer it. Nothing here needs a browser.
- A write to `prod` takes a safety backup first. A write that only adds reuses one taken in
  the last ten minutes; one that changes or deletes always takes its own. Never restore,
  wipe or bulk-delete on `prod` unless the person asked for exactly that.

## The model

```
income source      who pays (hourly rate, currency)
  project          a piece of work for that source; carries the rules
    rule           from a date on: does machine time count, minimum hours, target hours,
                   and what a task pays (by the hour, or per task)
    task           one unit of work, with a range (it starts, it is submitted), then
                   accepted / rejected / given up
      my spans     blocks of my own time on the task (they are also my freelance hours);
                   one block can belong to several tasks (see "Two tasks at once")
      machine spans  time a machine worked on the task while I could be elsewhere
```

- **A task has a range**: it starts at a moment (`started_at`) and ends when it was submitted
  (`submitted_at`), or now while it is open. A new task starts now unless you say when
  (`task new --from`). **Time written on a task must lie inside its range**: my blocks on it, its
  machine spans and my running time. A block of mine with no task is not checked.
- **My time** is a block: a day, a start and an end ("HH:MM"), or just hours when the times are
  not known. A block may have no task: then it is only hours billed to the source.
- **Machine time** is a span with a start and an end that can be on different days. It is never
  my hours. Whether it counts for the task is the project's rule.
- **A block can be on several tasks.** It stays ONE block: my clock counts it once, each of its
  tasks counts it whole, and by the hour it bills once.
- **Task hours** = my blocks and, if the rule says so, its machine spans, with every overlap
  counted once. **My clock** of a day = my blocks only, which is what a client's timer shows.
- A rule applies from its date. A task uses the rule in force on the day it was submitted (today
  while it is open). When a client changes its rules, add a rule with the new date; never edit
  the past.
- Moments are local wall-clock time of the Kronos server, to the minute, written
  `2026-12-02T20:28` (or `20:28` for today). No time zones, no seconds.
- Span ids: `b12` is a block of mine, `m7` a machine span. `task day` prints them.

## What Kronos refuses, and what to do

| It says | Why | Do |
| --- | --- | --- |
| `it overlaps the block of 10:00-11:00 ...` | Two blocks of mine on one day cannot overlap, whatever their source or task | Shorten one (`task span move`), or adopt the one that exists (`task adopt`) instead of adding another |
| `it overlaps my running time on ...` | My time is running since before that block ends | Stop it first (`task leave --at T`), or ask the person |
| `... has not happened yet` | A machine span or my running time with a moment more than two minutes ahead of the server's clock; also time on an open task that ends ahead of it (`'task A' is still open: ... has not happened yet`) | Check the date you typed |
| `'task A' starts at 2026-12-02 19:07: this is before it` | Time earlier than the start of the task's range | The record says the task began earlier: move the start (`task start NAME --at T`) and write the span again. Otherwise the span is not this task's |
| `'task A' was submitted at 2026-12-04 17:30: this is after it` | Time later than the moment the task was submitted | Reopen it (`task reopen`), write the span, submit again with `--at` after its last span; or the span is not this task's |
| `'task A' has time from ...: it cannot start after that` | `task start` later than the first thing written on the task | Start it at or before that moment |
| `'task A' has time until ...: it cannot be submitted before that` | `task submit --at` before the task's last span ends | Submit at or after that moment |
| `already has a machine span that starts at ...` | The same span written twice (same task, start and label) | Nothing: it is there. Two machines that started in the same minute need different `--label`s |
| `nothing was written: it overlaps the block of ...` | `task span add` found a block of mine in the way; Kronos writes the whole span or none | Read `task day`, then move, adopt, shorten, or say it was both tasks with `--share` |
| `nothing was written: a block of another income source is in the way` | `--share` meets a block of another source | Two sources cannot share a minute: ask which it was |
| `I am not on that task` (exit 1) | `task leave NAME` of a task I am not on | `task` shows what I am on |
| `... belongs to another income source than the tasks I am on` | `task here --also` on a task of another source | Plain `task here` (the others stop), or ask |
| `the time on ... cannot stop there` | Stopping my running time would run over a block | Stop it earlier with `--at`, or move the block |
| `belongs to another income source` | A block can only take a task of its own source | Use a task of that source |
| `this task has time logged to it` | The API does not delete a task with time unless it is asked to take the time too | Leave it, give it a verdict, or `task rm` it if the person asked for the time to go |
| `... is not inside the block (...)` | `task span split --at` on or outside an end of the span | Give a moment between its start and its end, or leave `--at` out |

A refused write changes nothing, so a run that stops halfway can be read back (`task week`) and
continued. Repeating a command is safe: `task span add` of a block that is already there, on the
same task with the same times, says `kept ... already there` and exits 0, and the same machine
span twice is refused. The one exception is a block given as `--hours`: it has no times to
compare and **would** be added twice.

## Reading

```
python bin/kronos.py task                     # open and submitted tasks, with their hours
python bin/kronos.py task --all               # closed ones too
python bin/kronos.py task show "task A"       # one task: figures, its range and its log
                                              #   "task 8:30 (mine 4:56, machine 3:34) · target reached":
                                              #   task hours count every overlap once, so they can be
                                              #   less than mine plus machine
python bin/kronos.py task log "task A"        # the log alone, as a Markdown table
python bin/kronos.py task day 2026-12-02      # every span of a day, with ids and totals
python bin/kronos.py task week 2026-12-02     # the same, Monday to Sunday of that day's week
python bin/kronos.py project                  # projects and their rules
```

`task day` and `task week` list blocks without a task too. Each day's header carries my clock
and, per task, my minutes and its machine's on that day. They end with three kinds of total:
my clock per source, my minutes and the machine's per task, and the client timer where one was
typed. With `--json` the same comes as `spans`, `totals` and `client_timer`.

## Writing as it happens

```
python bin/kronos.py task here "task A"                 # I am on it from now; the others stop
python bin/kronos.py task leave                         # I am on no task
python bin/kronos.py task machine start "task A" --label 1A
python bin/kronos.py task machine seen "task A"         # still running, seen just now
python bin/kronos.py task machine end "task A" --source file --at 01:12
python bin/kronos.py task submit "task A"
python bin/kronos.py task verdict "task A" accepted
```

A machine span's end has a source: `file` (the time of the last file its run wrote: the best
one), `seen` (the last time it was seen running), `typed`. What comes after the end is a pause
and counts nothing.

## Writing the past

Use these to rebuild time from any other record (a Markdown log, notes, a spreadsheet, a
timer's export). They do not touch my running time, so they are safe while the person works.

```
python bin/kronos.py task span add "task A" --from 2026-11-24T19:07 --to 2026-11-24T19:16
python bin/kronos.py task span add "task A" --from 2026-11-24T23:10 --to 2026-11-25T00:40 --note "late"
python bin/kronos.py task span add "task A" --machine --from 2026-11-24T20:28 --to 2026-11-25T01:12 --label 1A --end-source file
python bin/kronos.py task span add "task B" --hours 2 --on 2026-11-26       # time with no times
python bin/kronos.py task span move b1 --to 19:20                          # one end, or both
python bin/kronos.py task span move m1 --to 2026-11-25T01:00
python bin/kronos.py task span rm b4
python bin/kronos.py task adopt b5 "task B"       # a block that already exists goes to a task
python bin/kronos.py task adopt b5 --off          # and off again
python bin/kronos.py task new "task C" --project Reviews --from 2026-11-24T19:07   # begun then
python bin/kronos.py task start "task A" --at 2026-11-24T19:07                     # move its start
python bin/kronos.py task submit "task A" --at 2026-11-25T17:30
python bin/kronos.py task submit "task A" --on 2026-11-25                         # that day at 23:59
python bin/kronos.py task verdict "task A" accepted --on 2026-11-28
python bin/kronos.py task client 2026-11-24 1:38  # what the client's timer showed that day
```

- `task span add` of my time is one call to the server: it writes the whole span or nothing, and
  repeating it changes nothing.
- A span of mine that crosses midnight becomes two blocks; the first ends at 23:59, so one
  minute is lost per midnight. That is expected.
- **A task's range holds its time.** A block of mine on a task, a machine span of it and my running
  time must lie between its start and its end (its submission, or now while it is open): dated
  ahead of now or before its start, Kronos refuses the write. A block with no task is not checked:
  it is stored as typed, so check the dates of your record yourself.
- `task span move` on a machine span keeps how its end was known (`file`, `typed`) unless
  you pass `--end-source`; an end that was `seen` becomes `typed` when you move it.
- Projects and tasks must exist first: `project new NAME --source S [--machine] [--min-hours H]
  [--target-hours H] [--from DATE]` (and the money flags of "Money"), `task new NAME --project P --from T`. Give the rule a `--from` on or
  before the first day you rebuild, and the task a `--from` at or before its first span (or move
  its start with `task start`) **before** writing any span: a task created without it starts now
  and refuses the past.
- Income sources are created by the person in the web page (Freelance options). If the one you
  need is missing, ask; do not invent one.

### Recipe: rebuild a week from another record

1. Read the record and write down, per task: my spans (day, start, end), machine spans (start,
   end, how the end is known), the day it was submitted and its verdict. If the record is
   ambiguous (a span with no end, two that overlap), ask the person; do not guess times.
   - **The record may claim the same minutes of mine on two tasks.** Ask whether it was really
     both at once. If it was, write the second with `--share`: the minutes become one block on
     both tasks (see "Two tasks at once"). If nobody can answer, leave the second out and list it in
     your report. Machine spans may overlap anything, each other included.
   - **A span of mine with no end.** If it is today and the person is still on it, it is my
     running time: `task here NAME --at START`. Otherwise leave it out and ask.
   - A machine span carries a `--label` (40 characters) and no note. A remark about it ("end
     estimated") goes in your report.
2. `task week <a day of that week>`: see what Kronos already has. Blocks listed with
   `(no task)` that match your record are **adopted**, not added again.
3. Make sure the project, its rule (`--from` early enough) and the tasks exist. Create each task
   with `--from` at or before its first span, or move it with `task start`.
4. Write the spans, oldest first. Add `--dry-run` to the first one to see the request.
5. Set what happened to each task: `task submit --at` (a moment after its last span; `--on` is
   that day at 23:59), `task verdict --on`.
6. `task week` again and compare with the record: my clock per day, and per task my minutes and
   the machine's. `task show NAME` gives the task's hours as Kronos counts them (overlaps once)
   and what is left to its minimum and target.
7. Report to the person what you wrote, what you adopted, what you could not place and why.

## Gaps, cuts and deleting a task

A gap is the absence of blocks: there is nothing to write. To open a gap inside a block, cut it in
two and move the halves apart, or `task span rm` it. To say that a stretch of a block was
something else, cut it where it changes and `task adopt` the piece.

```
python bin/kronos.py task span split b12                       # cut at the middle, to 5 minutes
python bin/kronos.py task span split b12 --at 10:30            # cut at 10:30 on the block's day
python bin/kronos.py task span split m7 --at 2026-11-25T00:00  # a machine span, at a moment
python bin/kronos.py task rm "task A" --dry-run                # says what would go, sends nothing
python bin/kronos.py task rm "task A"                          # the task, its machine spans, its blocks
```

- A cut keeps the first half's id and makes a new second half. The second half has the same task,
  every shared task, note and rate; for a machine span, the same label and the original end. The
  cut must lie strictly inside the span. A block given as `--hours` has no times to cut, and a
  machine span that still runs is refused until it ends. Totals do not change: the same minutes
  are counted.
- The first half of a machine span ends at the cut as `typed`; the second keeps how the end was
  known.
- `task rm` deletes the task, its machine spans, the blocks that are only its own and my running
  time on it. A block shared with other tasks stays on them. It prints what went. A plain
  `DELETE` of the API refuses a task with time (`this task has time logged to it`); the command
  asks for the time to go with it (`?with_time=true`), so use `--dry-run` first and run it only
  when the person asked.

## Two tasks at once

Sometimes the same stretch of my time belongs to two tasks (I am waiting on one while I work on the
other). Two blocks of mine still never overlap: sharing is how parallel work is said. A shared
block is ONE block with a first task and the others it is shared with (`also`).

- Every task counts the block whole in its own hours. My clock, the year's hours and the client
  timer's gap count it once. By the hour it bills once, and a per-task rule is decided by the
  block's first task.
- `task`, `task show`, `task day` and `task week` name all its tasks: `task A + task B`.

```
python bin/kronos.py task here "task A"                 # I am on A
python bin/kronos.py task here "task B" --also          # and on B too, from now: both run
python bin/kronos.py task leave "task A"                # only A stops; B goes on from now
python bin/kronos.py task span add "task B" --from 2026-11-24T10:30 --to 2026-11-24T11:30 --share
python bin/kronos.py task adopt b5 "task B" --also      # a block that exists gains task B
python bin/kronos.py task adopt b5 --off "task B"       # only B leaves the block
```

- `task here NAME` without `--also` means only this task: every other one I was on stops at that
  moment. `task leave` without a name stops everything. What I was on until then becomes blocks:
  one per day, first task the one I was on longest, the others shared.
- `task span add --share` writes my time from `--from` to `--to` on the task over what is there. A
  block of mine that overlaps is cut at the span's ends where it sticks out (the pieces keep its
  task, note and rate) and its part inside gains this task; the stretches no block covers become
  new blocks. It says what it did to each block: `added`, `kept ... already there`, `shared ...
  with task A`, `cut b4 ...`. A block of another income source in the way refuses the whole call.
  Repeating the command changes nothing. Without `--share`, a block in the way is refused.
- `task adopt ID NAME --also` adds a task to a block; without `--also` the task replaces the block's
  first one and the others stay. `task adopt ID --off NAME` takes only that task off; `--off` alone
  takes every task off.

## Money

Money is never typed. It follows from the task's state and the project's rule in force on the day the
task was submitted (today while it is open).

- **By the hour** (the default): a block bills its minutes at its source's rate, with or without a
  task. Nothing changes for it.
- **Per task** (`--per-task`): the task pays, and its blocks bill nothing by themselves (their
  minutes are still my hours). `--on-submit A` is earned the day it is submitted, `--on-accept A` the
  day it is accepted. `--hourly-rate R` adds an hourly part: R for each hour of the task above
  `--hourly-from H` (default 0) and up to `--hourly-cap H` (default no cap). Amounts are in the
  source's currency. The other flags are a usage error (exit 2) without `--per-task`, and so are the hourly limits
  without `--hourly-rate`.
- A rejected task keeps what it earned on submit and gets no acceptance; a task given up earns
  nothing. A task under its rule's minimum hours earns nothing: `task show` says `unpaid: under the
  minimum`.
- `task`, `task show` and the lines of `task week` end with the money; `task week --json` carries it
  as `totals.tasks[NAME].earned`. What is dated in the range counts: the submit and the hourly
  part on the day it was submitted, the acceptance on the day of the verdict.
- A **payout** is what a source really paid for an ISO week, and it replaces the estimate: in a week
  that has a payout, the task's money dated in that week is not added. Enter payouts in the web
  page.

```
python bin/kronos.py project new Reviews --source Northwind --per-task --on-submit 100 --on-accept 400
python bin/kronos.py project rule Reviews --from 2026-12-01 --per-task --on-submit 200 --hourly-rate 50 --hourly-from 6 --hourly-cap 8
python bin/kronos.py task show "task A"      # ... · earned 100.00 USD, 400.00 on acceptance
```

## What not to do

- Do not type money. What a task pays follows from its state and the project's rules.
- Do not delete and re-add to change a span: move it, so its id and note stay.
- Do not write to `prod` to try something: `int` and `local` exist for that.
- Do not stop the person's running time (`task leave`, or `task here` on another task) unless
  they asked: the commands under "Writing the past" never need it.
