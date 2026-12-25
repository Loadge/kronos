# History, backups and data

## History and undo

Every change to your data is kept, with what it changed: Settings → General → **History** lists
them newest first — *Logged a day*, *Changed 2026-04-14*, *Confirmed a payout*, *Changed the
settings*, *Restored a backup*, *Wiped all data* … — with who made it (you in a browser, or the
CLI) and each row before and after (*day 2026-04-14 changed: end_time 17:00 → 18:30 · break of
2026-04-14 added*). A save's toast offers **Undo** for a few seconds, and
<kbd>Ctrl</kbd>+<kbd>Z</kbd> undoes the last change made from that tab. `kronos history` and
`kronos undo N` do the same from a terminal.

**How it works.** Each request that writes is one *change set*; every row of the data tables it
inserts, updates or deletes is read from the database before and after — cascades, the bulk
statements of a wipe or a restore and the rows the database deletes along (`ON DELETE CASCADE`)
included — and stored in the same transaction as the change (a request that fails leaves no
trace). The history is not in a backup.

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
  (entries, planner drafts, accounts, freelance sources / blocks / payouts / expenses / tax years
  and tax payments, settings)
  that *Restore from file* reads back. CSV import sits next to it, and the CSV exports are
  buttons at the top of the Year tab.
- **From the API** — `GET /api/backup` and `POST /api/restore`.
- **From the host:**

  ```sh
  docker run --rm -v kronos-data:/data -v "$PWD":/out alpine \
    sh -c 'cp /data/kronos.db /out/kronos-$(date +%F).db'
  ```

> Restore **wipes existing data first**. SQLite checkpoints the WAL on connection close; for a
> tighter guarantee, stop the container before copying the file directly.

Backups are **version 13**. Version 13 brought what the freelance activity costs
(`freelance_expenses`) and the tax payments that were made (`freelance_tax_payments`), plus the
`start_date` of a tax year. All three are data, so a restore wipes them, and a file of version 12
or older restores without expenses, payments or start date. Version 12 stops anything from running: there is no `freelance_timers`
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
