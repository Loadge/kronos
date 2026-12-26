# Kronos design

The look Kronos already has, written down so the next session keeps it. Change the CSS and this file
together. How information is presented (page head, buttons, numbers, hints, empty states) is in
`UI_GUIDE.md`: read it before any UI change.

## Look

Dark antique brass, and only dark: Kronos has no light theme (Miguel, 2026-11-05) and no theme
switch; `<html data-theme="dark">` is fixed. The printable timesheet keeps its own light or dark
paper, a separate template. Everything comes from the `--k-*` variables at the top of
`backend/static/styles.css` (`--k-bg`, `--k-surface`, `--k-border`, `--k-text`, `--k-muted`,
`--k-brass`, plus one variable per day type and for surplus and deficit). Never write a raw colour in
a component.

- Headings and labels use small-caps with a little letter spacing, never upper case.
- Numbers (hours, money, dates in tables) use the `.metric` class: monospace with tabular figures.
- Brass is the one accent: the main action, the current thing, a hover. Paid-out freelance money has
  its own teal (`--paid`) and is never brass.
- On Freelance each idea has one colour: teal for money in, the red of a deficit for tax (the RETA too), `--k-spent` (mauve)
  for what the work costs and brass for what is yours. The colour goes on the icon, the figure and the stream.
- Weak information is muted, not smaller than 0.68rem. The labels of the phone's tab bar are the one
  exception, at 0.6rem: six of them have to fit a 320px screen, and each sits under its icon.

## Patterns to reuse

- A secondary, optional field is a `+ Add ...` button (`secondary outline`) that opens the field in
  place: breaks, notes. Nothing optional sits open on the page by default.
- A chip that states something and can be clicked is a small rounded outline in brass (`.fl-jump`,
  `.update-pill`). The same shape is used for "W45 in Weeks".
- A table separator names a period and sums it (`.month-sep`, `.week-sep`).
- The bezel (`.bz`) is a strip with one tick per week over the Weeks table: a map of the year and the
  way to open, close and reach weeks. Lit brass means open, teal means open and paid out.
- The day ribbon (`.dr`) draws the day in Days: a brass bar you can drag, notches for breaks, a flag where
  the target is reached, and the surplus in lit coin after it. It only writes what the time fields write.
- The year dial (`.yd`, `dial.js`) opens from the logo: the year as a chronograph whose outer ring turns,
  one day per detent. It is the one place with brushed metal: the `--k-metal-*` tokens stay inside it and the
  bezel of the Tasks tape (`.tp-bezel`, `.tp-knurl`), which wears the same brass and knurling.
- The Tasks tape (`.tp`) is one strip of time, one lane per task. A task takes one of seven colours
  (`--k-task-0` to `--k-task-6`) by its position. Mine is solid, the machine's is striped and a plan is dashed.
  It is the one page where nothing animates but a merge, a submit and a deleted task.
- Lists and accounts have their own pieces: the dotted handle that puts a list in order (`.grip`), the four
  account boxes of an income source (`.chain`, `.slot`), the account name that is dragged into a box
  (`.acct-chip`) and the seal that a Confirm drops in Weeks (`.seal`). `UI_GUIDE.md` describes each one
  under "Words you will meet".
- From 1100px a form card may have a rail beside it with the result and the main button. Below that
  it is one column.
- Less text: a card title does not need a hint line. If a label is clear, nothing explains it. Tabs
  are named, not counted; charts carry their caption in a `title`, not under them.
- The two lives wear a mark: the tie for the employee side, the bolt for freelance (card titles, the Weeks
  tabs, the Employee/Freelance switches, "Balance over time"). Both are drawn by Kronos and `aria-hidden`.
- Two charts that share a row fill the height the neighbouring column leaves, instead of leaving a
  hole (Analytics: Weekday pattern and Daily surplus under the balance chart).

## The ledger: how a list of things looks

Any list whose rows are things with a time or an amount (blocks, days, payouts, entries) is drawn as a
ledger. Miguel picked it on mockups for the list under the Tasks tape (2026-12-08), where the rows were
"indistinguishable from one another", and asked for the same look wherever it applies. The list of a
task (`.tp-list`) is the reference. Weeks (months engraved, a day or a block as a plate, the line of a
week of payouts) and the freelance blocks of Days follow it; `tests/e2e/test_ledger.py` holds them to it.
So does the History in Settings (`test_ledger_settings.py`): the spine is solid for a person
in a browser and striped for the CLI, and dashed for a change that was undone.
In a table the spine is drawn on the first cell (`--spine`), and on a phone on the row itself.

- **An engraved heading instead of a repeated column.** What several rows share (the day, the month, the
  week) is said once, above them: a small label in brass with letter spacing and a brass hairline
  (`--k-metal-line`) that runs to the end of the row. The sum of the group, when it has one, sits at the
  end of that line. The rows under it do not repeat the value.
- **A row is a plate.** Each row is a strip of `--k-surface` on the page, 3px from the next one, not a
  line of text between two hairlines.
- **A spine says whose it is.** The left edge of a row is 3px of the colour of what it belongs to: its
  task (`--k-task-*`), its income source, or surplus and deficit for a day.
- **The pattern of the spine says how real it is**, with the same three patterns as the blocks of the
  tape: solid is counted (mine, worked, paid out), striped is the machine's or an estimate, dashed is a
  plan. A row never needs a word to say which of the three it is, though "plan" may sit by its figure.
- **The figure of a row ends it.** Hours or money, in `.metric`, right-aligned at the end of the row.
  Brass when it counts, muted when it does not count yet (a plan), teal when it is money already paid
  out.
- **A kind is an icon and a word**, never a bare select: a person for mine, a chip for the machine.
- **One line for the head of the thing.** Its name, its one figure, its range and its actions share one
  line; the main action is the only solid brass button on it.

What it is not for: a form (the day's entry, the calculator), a chart, or a table whose columns are
compared down the page more than its rows are read across (the Weeks totals keep their columns).

## The enamel: how an idea and its state look

Miguel asked for colours and custom icons on Freelance (2026-12-25), with less text on the page, and picked
this from a mockup of three. The other pages took it in Phase 76, and no page draws an emoji any more (the roller
coaster of the logo is a joke, not a mark).

- **One icon and one colour per idea, everywhere it appears.** The icons are Kronos's own: a sprite of 24px
  symbols in `_icons.html`, drawn with a 1.6 line in the colour of the text around them (`icon()` in `_medal.html`).
- **An icon of an idea sits in a medallion** (`medal()`, `.medal`): a round enamel with a rim of brass.
- **The medallion says the state, so no word has to.** Filled with its colour is paid, a hollow and dashed ring
  is still to pay, and a group that is paid in part is filled up to that share. A share that is neither nothing
  nor all of it is drawn between 14 and 84%, so it never looks like either end.
- **A filled medallion can be pressed** where the payment can be taken back, and a hollow one has its
  "Mark paid" beside it. The accessible name says both the thing and the state.
- **The stream says the same**: solid is money that is paid, striped is money that is held for a payment to come.
  What came in and what is yours follow it too: they are solid as far as the money has reached the account.
- **The kinds of day follow it.** Work is a clock, vacation a sun, sick a thermometer, holiday a flag and flex a
  pair of scales, each in the colour that its days have on the calendars. Filled is a day that is logged, hollow is
  a day drafted in Plan, and a leave of some hours is filled up to its share of the day.
- **The money of a period too.** This week and this month on the Dashboard, and a week in Weeks, are one figure
  with the "In" medallion, filled as far as they are paid out.
- **Grey is left out.** A row that does not count (the eye of Freelance) loses its colour and its amount is
  struck through. Its fill stays, because it is still paid or still to pay.
- **A choice is not a state.** Where a category or a kind of day is picked (the expense form, Days, Plan) the ring is
  thin and solid, and the picked one has a thick ring of its colour. A medallion is never filled to say "selected".
- Icons of tools (options, export, calculator) are plain, with no medallion.

What it is not for: decoration. A page with nothing to pay and nothing to tell apart has no medallion.

## Motion

Kronos should feel tactile and alive. Every interaction answers: buttons lift on hover and press on
click, things that open or change animate briefly (about 150-300 ms), a figure that changes pulses
once. Motion that nobody triggered happens at most once. Every animation has a
`prefers-reduced-motion: reduce` override that turns it off. The one exception to the "at most once" is the
small second hand of the year dial, which ticks because it is a clock, and only while the dial is open.

Moments that deserve a reaction get a small one of brass: the big numbers roll like a mechanical counter
(`.odo`), a saved day is stamped on the calendar, the save that completes a week seals it in the toast, a
confirmed payout drops coins (one per €100, up to 40) from the seal in Weeks toward its Selected card (a payout is
no longer confirmed from Days, so no coin flies there), and a bead on the header's hairline
shows the hour of the day. Once the day has a start, the hairline is lit from the start to the bead, with a
tick where the day reaches its target.

A new feature that has no place to explain itself gets one callout, once per browser, then never again (the
logo's "press the logo to spin through your year"). A control whose use isn't obvious gets a "?" chip with
its explanation in plain words, as the day ribbon has next to "Employee".

## Version label and updates

The faint version label next to the title is the phase number (`backend/app/version.py`). The "Update ready"
pill is the only way the app tells the user that a newer build exists, and it never reloads the page
by itself.
