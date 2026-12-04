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
    task           one unit of work: open, submitted, then accepted / rejected / given up
      my spans     blocks of my own time on the task (they are also my freelance hours)
      machine spans  time a machine worked on the task while I could be elsewhere
```

- **My time** is a block: a day, a start and an end ("HH:MM"), or just hours when the times are
  not known. A block may have no task: then it is only hours billed to the source.
- **Machine time** is a span with a start and an end that can be on different days. It is never
  my hours. Whether it counts for the task is the project's rule.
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
| `... has not happened yet` | A machine span or my running time with a moment more than two minutes ahead of the server's clock | Check the date you typed |
| `already has a machine span that starts at ...` | The same span written twice (same task, start and label) | Nothing: it is there. Two machines that started in the same minute need different `--label`s |
| `nothing was written: ... overlaps b12 ...` | `task span add` looked first and found a block of mine in the way | Read `task day`, then move, adopt or shorten |
| `the time on ... cannot stop there` | Stopping my running time would run over a block | Stop it earlier with `--at`, or move the block |
| `belongs to another income source` | A block can only take a task of its own source | Use a task of that source |
| `this task has time logged to it` | Tasks with time are not deleted | Leave it, or give it a verdict |

A refused write changes nothing, so a run that stops halfway can be read back (`task week`) and
continued. Repeating a command is safe: `task span add` of a block that is already there, on the
same task with the same times, says `kept ... already there` and exits 0, and the same machine
span twice is refused. The one exception is a block given as `--hours`: it has no times to
compare and **would** be added twice.

## Reading

```
python bin/kronos.py task                     # open and submitted tasks, with their hours
python bin/kronos.py task --all               # closed ones too
python bin/kronos.py task show "task A"       # one task: figures and its log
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
python bin/kronos.py task here "task A"                 # I am on it from now; the other task stops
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
python bin/kronos.py task submit "task A" --on 2026-11-25
python bin/kronos.py task verdict "task A" accepted --on 2026-11-28
python bin/kronos.py task client 2026-11-24 1:38  # what the client's timer showed that day
```

- A span of mine that crosses midnight becomes two blocks; the first ends at 23:59, so one
  minute is lost per midnight. That is expected.
- A block of mine is not checked against the clock: one dated ahead of today is stored as
  typed. Blocks are time that was worked, so check the dates of your record yourself.
- `task span move` on a machine span keeps how its end was known (`file`, `typed`) unless
  you pass `--end-source`; an end that was `seen` becomes `typed` when you move it.
- Projects and tasks must exist first: `project new NAME --source S [--machine] [--min-hours H]
  [--target-hours H] [--from DATE]` (and the money flags of "Money"), `task new NAME --project P`. Give the rule a `--from` on or
  before the first day you rebuild.
- Income sources are created by the person in the web page (Freelance options). If the one you
  need is missing, ask; do not invent one.

### Recipe: rebuild a week from another record

1. Read the record and write down, per task: my spans (day, start, end), machine spans (start,
   end, how the end is known), the day it was submitted and its verdict. If the record is
   ambiguous (a span with no end, two that overlap), ask the person; do not guess times.
   - **The record may claim the same minutes of mine on two tasks.** Kronos cannot hold both:
     my clock is in one place at a time. Ask which task it was. If nobody can answer now,
     write the span that started first, leave the other out and list it in your report.
     Machine spans may overlap anything, each other included.
   - **A span of mine with no end.** If it is today and the person is still on it, it is my
     running time: `task here NAME --at START`. Otherwise leave it out and ask.
   - A machine span carries a `--label` (40 characters) and no note. A remark about it ("end
     estimated") goes in your report.
2. `task week <a day of that week>`: see what Kronos already has. Blocks listed with
   `(no task)` that match your record are **adopted**, not added again.
3. Make sure the project, its rule (`--from` early enough) and the tasks exist.
4. Write the spans, oldest first. Add `--dry-run` to the first one to see the request.
5. Set what happened to each task: `task submit --on`, `task verdict --on`.
6. `task week` again and compare with the record: my clock per day, and per task my minutes and
   the machine's. `task show NAME` gives the task's hours as Kronos counts them (overlaps once)
   and what is left to its minimum and target.
7. Report to the person what you wrote, what you adopted, what you could not place and why.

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
