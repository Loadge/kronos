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
  one day per detent. It is the one place with brushed metal: the `--k-metal-*` tokens stay inside it.
- Lists and accounts have their own pieces: the dotted handle that puts a list in order (`.grip`), the four
  account boxes of an income source (`.chain`, `.slot`), the account name that is dragged into a box
  (`.acct-chip`) and the seal that a Confirm drops in Weeks (`.seal`). `UI_GUIDE.md` describes each one
  under "Words you will meet".
- The coin chip (`.fl-cut`) is a small pill in the coin gold with a coin on its left, for an amount that one press logs
  ("Finished $100.00"). It lifts on hover and presses on click, it is inert while its request is out, and a coin of the
  payout kind flies from it to the card's total. In Options the same pill is only shown (`.fl-cut--show`). Its plain
  sibling, with no coin and in muted outline, is "Other amount".
- The task chip (`.task-chip`, in `.fl-open` under the Dashboard's Freelance card) is a small outline pill with the task's name in figures, a bar of its hours against the project's target and "3.5h of 6h". The bar is brass, and the deficit colour while the task is under its project's minimum; with no target there is no bar. It lifts on hover, presses on click and fills its bar once when it appears; it is a sibling of the card's own button, never inside it. The arrival chip of a payout (`.arr`) is its dashed cousin: a date field, dashed while empty and solid teal once a day is set.
- From 1100px a form card may have a rail beside it with the result and the main button. Below that
  it is one column.
- Less text: a card title does not need a hint line. If a label is clear, nothing explains it. Tabs
  are named, not counted; charts carry their caption in a `title`, not under them.
- The two lives wear a mark: 👔 for the employee side, ⚡ for freelance (card titles, the Weeks tabs,
  the Employee/Freelance switches, "Balance over time"). Both are `aria-hidden`.
- Two charts that share a row fill the height the neighbouring column leaves, instead of leaving a
  hole (Analytics: Weekday pattern and Daily surplus under the balance chart).

## Motion

Kronos should feel tactile and alive. Every interaction answers: buttons lift on hover and press on
click, things that open or change animate briefly (about 150-300 ms), a figure that changes pulses
once. Motion that nobody triggered happens at most once. Every animation has a
`prefers-reduced-motion: reduce` override that turns it off. The one exception to the "at most once" is the
small second hand of the year dial, which ticks because it is a clock, and only while the dial is open.

Moments that deserve a reaction get a small one of brass: the big numbers roll like a mechanical counter
(`.odo`), a saved day is stamped on the calendar, the save that completes a week seals it in the toast, a
confirmed payout drops coins (one per €100, up to 40) from the seal in Weeks, or from the Confirm button in
"Payouts waiting", toward the Selected card in Weeks and toward the bolt of the Freelance card in Days, and a bead on the header's hairline
shows the hour of the day. Once the day has a start, the hairline is lit from the start to the bead, with a
tick where the day reaches its target.

A new feature that has no place to explain itself gets one callout, once per browser, then never again (the
logo's "press the logo to spin through your year"). A control whose use isn't obvious gets a "?" chip with
its explanation in plain words, as the day ribbon has next to "Employee".

## Version label and updates

The faint version label next to the title is the phase number (`backend/app/version.py`). The "Update ready"
pill is the only way the app tells the user that a newer build exists, and it never reloads the page
by itself.
